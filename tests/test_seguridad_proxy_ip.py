"""Auditoría 21-11-2026, hallazgo A-01: la cabecera de IP real solo vale si la app rechaza lo que no pasa por el
Worker de Cloudflare. La dirección run.app es alcanzable directo: sin PROXY_SECRETO cualquiera inventa su «IP».

Dos vías, las dos cerradas en producción por la misma exigencia (config.validar()):
- la cabecera de IP real (IP_CLIENTE_CABECERA), que quien entra directo escribe a su gusto;
- con PROXIES_CONFIABLES >= 2 y una entrada directa hay un solo salto real: el penúltimo valor de X-Forwarded-For
  lo escribe el propio cliente.
Los trabajos (validar_trabajo) no atienden solicitudes y no reciben el secreto: no se les exige.
"""

import dataclasses
import os
import subprocess
import sys

import pytest
import yaml

from app.config import LARGO_MINIMO_PROXY_SECRETO, RAIZ, Config

BASE = dict(entorno="produccion", sitio="https://www.kickoffiva.cl", origenes=["https://www.kickoffiva.cl"],
            llaves_modo="kms", kms_llave="k", llave_datos="d", llave_hmac="h", kms_llave_sii="s", llave_sii="",
            llave_sii_rsa="", sii_clave_en_claro=False, resend_api_key="re_x", codigo_canal="whatsapp",
            cloud_sql_instancia="p:r:i",
            cloud_sql_usuario="u", proxies_confiables=1, kiko_proveedor="vertex", vertex_proyecto="p")
SECRETO = "s" * 40


def _cfg(**cambios) -> Config:
    return dataclasses.replace(Config(), **{**BASE, **cambios})


def test_cabecera_de_ip_sin_secreto_no_arranca():
    with pytest.raises(RuntimeError, match="PROXY_SECRETO"):
        _cfg(ip_cabecera="x-kio-ip", proxy_secreto="").validar()


def test_secreto_corto_no_arranca():
    with pytest.raises(RuntimeError, match="PROXY_SECRETO"):
        _cfg(ip_cabecera="x-kio-ip", proxy_secreto="1234").validar()


def test_cabecera_de_ip_con_secreto_arranca():
    assert _cfg(ip_cabecera="x-kio-ip", proxy_secreto="s" * 40).validar() == []


def test_sin_cabecera_de_ip_no_exige_secreto():
    # Cloud Run directo, sin Cloudflare: la IP sale de X-Forwarded-For y no hay cabecera que inventar
    assert _cfg(ip_cabecera="", proxy_secreto="").validar() == []


def test_directo_a_run_app_no_entra_ni_cuenta_como_otra_ip(monkeypatch):
    """Con el secreto puesto, la solicitud que no trae X-Kio-Proxy se rechaza antes de llegar a los límites."""
    from fastapi import FastAPI, Request
    from fastapi.testclient import TestClient

    from app import seguridad

    monkeypatch.setenv("PROXY_SECRETO", "s" * 40)
    monkeypatch.setattr(seguridad, "config", dataclasses.replace(seguridad.config, ip_cabecera="x-kio-ip"))
    a = FastAPI()

    @a.get("/ip")
    def ip(request: Request):
        return {"ip": seguridad.ip_cliente(request)}

    a.add_middleware(seguridad.SoloPorProxy)
    c = TestClient(a)
    assert c.get("/ip", headers={"X-Kio-IP": "198.51.100.7"}).status_code == 403
    r = c.get("/ip", headers={"X-Kio-IP": "198.51.100.7", "X-Kio-Proxy": "s" * 40})
    assert r.status_code == 200 and r.json() == {"ip": "198.51.100.7"}


# ---------------------------------------------------------------- integración sobre la validación en dos partes

def test_el_largo_minimo_es_32():
    assert LARGO_MINIMO_PROXY_SECRETO == 32
    with pytest.raises(RuntimeError, match="PROXY_SECRETO de 32 caracteres o más"):
        _cfg(ip_cabecera="x-kio-ip", proxy_secreto="s" * 31).validar()
    assert _cfg(ip_cabecera="x-kio-ip", proxy_secreto="s" * 32).validar() == []


def test_el_secreto_con_espacios_alrededor_no_cuenta_de_mas(monkeypatch):
    # el valor se recorta al leerlo (igual que lo hace SoloPorProxy): 31 caracteres más un salto de línea no alcanzan
    monkeypatch.setenv("PROXY_SECRETO", "s" * 31 + "\n")
    assert Config().proxy_secreto == "s" * 31
    with pytest.raises(RuntimeError, match="PROXY_SECRETO"):
        _cfg(ip_cabecera="x-kio-ip", proxy_secreto=Config().proxy_secreto).validar()


@pytest.mark.parametrize("cabecera, saltos", [("x-kio-ip", 1), ("x-kio-ip", 2), ("cf-connecting-ip", 2), ("", 2), ("", 3)])
def test_los_trabajos_no_necesitan_el_secreto_del_proxy(cabecera, saltos):
    """Los trabajos comparten deploy/env-produccion.yaml con la web pero no reciben PROXY_SECRETO (no atienden
    solicitudes): validar_trabajo() no lo exige, con llaves y sin ellas; la web sí."""
    cfg = _cfg(ip_cabecera=cabecera, proxies_confiables=saltos, proxy_secreto="")
    assert cfg.validar_trabajo() is None and cfg.validar_trabajo(con_llaves=False) is None
    with pytest.raises(RuntimeError, match="PROXY_SECRETO"):
        cfg.validar()


def test_fuera_de_produccion_no_se_exige():
    for entorno in ("desarrollo", "pruebas"):
        assert _cfg(entorno=entorno, ip_cabecera="x-kio-ip", proxies_confiables=2, proxy_secreto="").validar() == []


def test_el_secreto_no_sale_al_mostrar_la_configuracion():
    assert SECRETO not in repr(_cfg(ip_cabecera="x-kio-ip", proxy_secreto=SECRETO))


# ---------------------------------------------------------------- segunda vía: X-Forwarded-For con un salto de más

@pytest.mark.parametrize("saltos", [2, 3])
def test_dos_saltos_sin_cabecera_de_ip_tambien_exigen_el_secreto(saltos):
    with pytest.raises(RuntimeError, match="PROXY_SECRETO"):
        _cfg(ip_cabecera="", proxies_confiables=saltos, proxy_secreto="").validar()
    with pytest.raises(RuntimeError, match="PROXY_SECRETO"):
        _cfg(ip_cabecera="", proxies_confiables=saltos, proxy_secreto="corto").validar()
    assert _cfg(ip_cabecera="", proxies_confiables=saltos, proxy_secreto=SECRETO).validar() == []


def _app_con_limite(monkeypatch, **config):
    """Aplicación mínima con el paso obligado por el proxy y un límite por IP de 3 solicitudes, como el del ingreso."""
    from fastapi import FastAPI, Request
    from fastapi.testclient import TestClient

    from app import seguridad

    monkeypatch.setenv("PROXY_SECRETO", SECRETO)
    monkeypatch.setattr(seguridad, "config", dataclasses.replace(seguridad.config, **config))
    limite = seguridad.LimiteMemoria(maximo=3, ventana_seg=600)
    a = FastAPI()

    @a.post("/entrar")
    def entrar(request: Request):
        limite.revisar(seguridad.ip_cliente(request))
        return {"ip": seguridad.ip_cliente(request)}

    a.add_middleware(seguridad.SoloPorProxy)
    return TestClient(a)


def test_segunda_via_directo_con_x_forwarded_for_inventado_no_entra(monkeypatch):
    """Configuración del guion p01b del auditor (PROXIES_CONFIABLES=2, sin cabecera de IP). Entrando directo, el
    primer valor de X-Forwarded-For lo inventa el cliente: con el secreto exigido, esas solicitudes no entran."""
    c = _app_con_limite(monkeypatch, ip_cabecera="", proxies_confiables=2)
    directos = [c.post("/entrar", headers={"X-Forwarded-For": f"198.51.100.{i + 1}, 203.0.113.9"}).status_code
                for i in range(40)]
    assert directos == [403] * 40  # ninguno llegó al límite ni contó como «otra IP»
    # por el Worker (trae el secreto): la IP es la que agregó el salto de confianza y el límite sí corta
    por_worker = [c.post("/entrar", headers={"X-Kio-Proxy": SECRETO, "X-Forwarded-For": "203.0.113.9, 192.0.2.1"}).status_code
                  for _ in range(5)]
    assert por_worker == [200, 200, 200, 429, 429]


def test_primera_via_directo_con_cabecera_de_ip_inventada_no_entra(monkeypatch):
    """Configuración del guion p01 del auditor (IP_CLIENTE_CABECERA=x-kio-ip). Entrando directo con una X-Kio-IP
    distinta en cada intento: con el secreto exigido, ninguna entra; por el Worker, la misma IP real se frena."""
    c = _app_con_limite(monkeypatch, ip_cabecera="x-kio-ip", proxies_confiables=1)
    directos = [c.post("/entrar", headers={"X-Forwarded-For": "203.0.113.9", "X-Kio-IP": f"198.51.100.{i + 1}"}).status_code
                for i in range(60)]
    assert directos == [403] * 60
    # un secreto equivocado tampoco entra
    assert c.post("/entrar", headers={"X-Kio-Proxy": SECRETO + "x", "X-Kio-IP": "198.51.100.1"}).status_code == 403
    # el Worker reemplaza X-Kio-IP por la IP real del visitante: desde la misma IP, el cuarto intento se frena
    por_worker = [c.post("/entrar", headers={"X-Kio-Proxy": SECRETO, "X-Kio-IP": "203.0.113.9"}).status_code for _ in range(5)]
    assert por_worker == [200, 200, 200, 429, 429]


# ---------------------------------------------------------------- deploy/env-produccion.yaml y arranque del proceso

def _yaml_produccion() -> dict:
    return yaml.safe_load((RAIZ / "deploy" / "env-produccion.yaml").read_text(encoding="utf-8"))


def test_el_archivo_de_produccion_no_trae_el_secreto_pero_si_lo_necesita():
    variables = _yaml_produccion()
    # es un secreto: llega desde Secret Manager, nunca con valor en el archivo de variables
    assert "PROXY_SECRETO" not in variables
    # y con las variables de ese archivo la web lo exige: confía en una cabecera de IP y declara dos saltos
    assert variables["IP_CLIENTE_CABECERA"] == "x-kio-ip" and variables["PROXIES_CONFIABLES"] == "2"
    texto = (RAIZ / "deploy" / "env-produccion.yaml").read_text(encoding="utf-8")
    assert "PROXY_SECRETO" in texto  # nombrado en el comentario de los secretos, sin valor


def _proceso(codigo: str, **secretos) -> subprocess.CompletedProcess:
    """Proceso nuevo con las variables de deploy/env-produccion.yaml y secretos de mentira (como en Cloud Run)."""
    conservar = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "TMPDIR", "TEMP", "TMP", "HOME")}
    env = {**conservar, **{k: str(v) for k, v in _yaml_produccion().items()}, "PYTHON_DOTENV_DISABLED": "1",
           "PYTHONIOENCODING": "utf-8", "LLAVE_DATOS": "ZW52dWVsdGEtcG9yLWttcw==", "LLAVE_HMAC": "b3RyYS1lbnZ1ZWx0YQ==",
           "RESEND_API_KEY": "re_prueba", "ANTHROPIC_GOOGLE_CLOUD_WORKSPACE_ID": "wrkspc_123", **secretos}
    return subprocess.run([sys.executable, "-B", "-c", codigo], cwd=RAIZ, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120, stdin=subprocess.DEVNULL)


def test_la_web_de_produccion_no_arranca_sin_el_secreto_del_proxy():
    """Proceso aparte, con el archivo de producción: `import app.main` termina en la validación, antes de abrir la
    base o de pedir nada a KMS."""
    web = "import app.main; print('ARRANCO')"
    for secretos in ({}, {"PROXY_SECRETO": ""}, {"PROXY_SECRETO": "corto"}, {"PROXY_SECRETO": "s" * 31}):
        r = _proceso(web, **secretos)
        assert r.returncode != 0 and "ARRANCO" not in r.stdout, secretos
        assert "Configuración de producción incompleta: PROXY_SECRETO de 32 caracteres o más" in r.stderr, r.stderr[-800:]
    # con el secreto, la validación de la web pasa (el arranque completo necesita KMS y la base: no se prueba aquí)
    validar = "from app.config import config; print('AVISOS', config.validar())"
    r = _proceso(validar, PROXY_SECRETO=SECRETO)
    assert r.returncode == 0 and "AVISOS []" in r.stdout, r.stderr[-800:]
    assert SECRETO not in r.stdout + r.stderr


def test_un_trabajo_de_produccion_arranca_sin_el_secreto_del_proxy():
    trabajo = "from app.config import config; config.validar_trabajo(); config.validar_trabajo(con_llaves=False); print('ARRANCO')"
    r = _proceso(trabajo)
    assert r.returncode == 0 and "ARRANCO" in r.stdout, r.stderr[-800:]
