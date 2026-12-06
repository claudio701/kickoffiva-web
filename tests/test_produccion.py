"""Configuración de producción: lo que debe exigirse para arrancar en Google Cloud y lo que cambia en producción
(cookies Secure, HSTS, IP real detrás de Cloudflare, límite de tamaño). Además: validación común a los trabajos,
interruptor de cargas del cliente (exigir_carga y filtro previo), detalle de auditoría, conflicto de escritura y
registros sin valores de la base. Las pruebas de `recifrar` pasaron a tests/test_admin_cifrado.py."""

import ast
import dataclasses
import io
import logging
import sys

import pytest
import yaml
from starlette.requests import Request

from app import config as modconfig
from app import seguridad
from app.config import RAIZ, Config

SECRETOS = {"LLAVE_DATOS": "ZW52dWVsdGEtcG9yLWttcw==", "LLAVE_HMAC": "b3RyYS1lbnZ1ZWx0YQ==", "RESEND_API_KEY": "re_prueba",
            "PROXY_SECRETO": "secreto-de-prueba-del-proxy-0123456789"}


def _entorno_produccion(monkeypatch, **extra):
    """Variables de deploy/env-produccion.yaml más los secretos que Cloud Run toma de Secret Manager."""
    variables = yaml.safe_load((RAIZ / "deploy" / "env-produccion.yaml").read_text(encoding="utf-8"))
    for nombre in ("LLAVE_SII", "LLAVE_SII_RSA", "DATABASE_URL", "ANTHROPIC_API_KEY", "CARGAS_CLIENTE"):
        monkeypatch.delenv(nombre, raising=False)
    for k, v in {**variables, **SECRETOS, **extra}.items():
        monkeypatch.setenv(k, str(v))
    return Config()


def test_env_produccion_yaml_arranca(monkeypatch):
    # Si al yaml le falta una variable obligatoria (como pasó con KMS_LLAVE_SII), Cloud Run no arranca
    cfg = _entorno_produccion(monkeypatch, ANTHROPIC_GOOGLE_CLOUD_WORKSPACE_ID="wrkspc_123")
    assert cfg.produccion and cfg.llaves_modo == "kms"
    assert cfg.validar() == []
    assert cfg.kms_llave_sii.endswith("/cryptoKeys/claves-sii")
    # versión económica: el Worker de Cloudflare pasa la IP real en X-Kio-IP (con balanceador sería cf-connecting-ip)
    assert cfg.ip_cabecera == "x-kio-ip"
    assert cfg.kiko_proveedor == "vertex" and cfg.vertex_proyecto
    # «el cliente no sube nada»: en producción quedan apagados la subida del libro, la del certificado y los asientos
    assert cfg.cargas_cliente == frozenset({"prescripcion", "remuneraciones"})
    assert cfg.max_cuerpo_bytes == 256 * 1024  # sin subidas de archivos, el tope por solicitud es 256 KB
    assert cfg.mantenimiento is False and cfg.clasificador_ia is False


def test_env_produccion_yaml_declara_los_interruptores():
    variables = yaml.safe_load((RAIZ / "deploy" / "env-produccion.yaml").read_text(encoding="utf-8"))
    assert variables["CARGAS_CLIENTE"] == "prescripcion,remuneraciones"
    assert variables["CLASIFICADOR_IA"] == "0" and variables["MANTENIMIENTO"] == "0"  # texto, como lo pide Cloud Run
    assert "CIFRADO_ACEPTA_V1" not in variables
    # la verificación por SMS queda cerrada a la vista (es también el valor por omisión en producción)
    assert variables["SMS_CANAL"] == "ninguno"
    assert all(isinstance(v, str) for v in variables.values())


def test_kidzalito_sin_configurar_avisa_pero_no_bota_el_sitio(monkeypatch):
    cfg = _entorno_produccion(monkeypatch, KIKO_PROVEEDOR="google_cloud", ANTHROPIC_GOOGLE_CLOUD_WORKSPACE_ID="")
    assert cfg.validar() == ["Kidzalito: falta ANTHROPIC_GOOGLE_CLOUD_WORKSPACE_ID"]


@pytest.mark.parametrize("cambio, esperado", [
    ({"RESEND_API_KEY": ""}, "RESEND_API_KEY"),
    ({"KMS_LLAVE_SII": ""}, "KMS_LLAVE_SII"),
    ({"LLAVES_MODO": "local"}, "LLAVES_MODO=kms"),
    ({"LLAVE_SII": "c2VjcmV0bw=="}, "LLAVE_SII vacía"),
    ({"SITIO": "http://www.kickoffiva.cl"}, "SITIO con https://"),
    ({"ORIGENES": "https://www.kickoffiva.cl,http://kickoffiva.cl"}, "ORIGENES solo con https://"),
    ({"CLOUD_SQL_USUARIO": ""}, "CLOUD_SQL_USUARIO"),
    ({"CLOUD_SQL_INSTANCIA": ""}, "CLOUD_SQL_INSTANCIA o DATABASE_URL"),
    ({"KIKO_PROVEEDOR": "otro"}, "KIKO_PROVEEDOR"),
    ({"PROXY_SECRETO": ""}, "PROXY_SECRETO"),
    ({"PROXY_SECRETO": "corto"}, "PROXY_SECRETO"),
])
def test_produccion_incompleta_no_arranca(monkeypatch, cambio, esperado):
    cfg = _entorno_produccion(monkeypatch, **cambio)
    with pytest.raises(RuntimeError, match=esperado):
        cfg.validar()


def test_fuera_de_produccion_no_exige_nada():
    assert Config().validar() == []
    assert Config().validar_trabajo() is None


# ---------- validación común a la web y a los trabajos (validar_trabajo) ----------

def test_trabajo_en_produccion_exige_llaves_kms_y_base_pero_no_lo_propio_de_la_web(monkeypatch):
    # Un trabajo (cifrar, recifrar, sincronizar) no recibe correo ni la llave de claves del SII: no se le exigen
    cfg = _entorno_produccion(monkeypatch, RESEND_API_KEY="", KMS_LLAVE_SII="", SITIO="http://x", CODIGO_CANAL="simulado")
    assert cfg.validar_trabajo() is None and cfg.validar_trabajo(con_llaves=True) is None
    with pytest.raises(RuntimeError, match="RESEND_API_KEY"):  # a la web sí
        cfg.validar()


def test_proceso_sin_llaves_en_produccion_no_las_exige_pero_si_la_base(monkeypatch):
    # El migrador (migrar, respaldar, compactar) no recibe llaves: valida con con_llaves=False
    sin_llaves = {"LLAVE_DATOS": "", "LLAVE_HMAC": "", "KMS_LLAVE": "", "LLAVES_MODO": "local", "RESEND_API_KEY": ""}
    cfg = _entorno_produccion(monkeypatch, **sin_llaves)
    assert cfg.validar_trabajo(con_llaves=False) is None
    with pytest.raises(RuntimeError, match="LLAVE_DATOS"):
        cfg.validar_trabajo()
    with pytest.raises(RuntimeError, match="LLAVE_DATOS"):
        cfg.validar_trabajo(con_llaves=True)
    for cambio, esperado in [({"CLOUD_SQL_USUARIO": ""}, "CLOUD_SQL_USUARIO"),
                             ({"CLOUD_SQL_INSTANCIA": ""}, "CLOUD_SQL_INSTANCIA o DATABASE_URL")]:
        with pytest.raises(RuntimeError, match=esperado):
            _entorno_produccion(monkeypatch, **sin_llaves, **cambio).validar_trabajo(con_llaves=False)
    monkeypatch.setenv("CLOUD_RUN_JOB", "kickoffiva-migrar")
    monkeypatch.setenv("ENTORNO", "desarrollo")
    with pytest.raises(RuntimeError, match="solo arranca con ENTORNO=produccion"):
        Config().validar_trabajo(con_llaves=False)


@pytest.mark.parametrize("cambio, esperado", [
    ({"LLAVES_MODO": "local"}, "LLAVES_MODO=kms"),
    ({"KMS_LLAVE": ""}, "KMS_LLAVE"),
    ({"LLAVE_DATOS": ""}, "LLAVE_DATOS"),
    ({"LLAVE_HMAC": ""}, "LLAVE_HMAC"),
    ({"CLOUD_SQL_USUARIO": ""}, "CLOUD_SQL_USUARIO"),
    ({"CLOUD_SQL_INSTANCIA": ""}, "CLOUD_SQL_INSTANCIA o DATABASE_URL"),
])
def test_trabajo_en_produccion_incompleto_no_arranca(monkeypatch, cambio, esperado):
    cfg = _entorno_produccion(monkeypatch, **cambio)
    with pytest.raises(RuntimeError, match=esperado):
        cfg.validar_trabajo()
    with pytest.raises(RuntimeError, match=esperado):  # la web exige lo mismo
        cfg.validar()


@pytest.mark.parametrize("variable", ["K_SERVICE", "CLOUD_RUN_JOB"])
@pytest.mark.parametrize("entorno", ["desarrollo", "pruebas", "Produccion", "producción", "prod", ""])
def test_en_cloud_run_sin_entorno_de_produccion_no_arranca(monkeypatch, variable, entorno):
    monkeypatch.setenv(variable, "kickoffiva-algo")
    monkeypatch.setenv("ENTORNO", entorno)
    cfg = Config()
    with pytest.raises(RuntimeError, match="solo arranca con ENTORNO=produccion"):
        cfg.validar()
    with pytest.raises(RuntimeError, match="solo arranca con ENTORNO=produccion"):
        cfg.validar_trabajo()


@pytest.mark.parametrize("variable", ["K_SERVICE", "CLOUD_RUN_JOB"])
def test_en_cloud_run_con_produccion_completa_arranca(monkeypatch, variable):
    cfg = _entorno_produccion(monkeypatch, ANTHROPIC_GOOGLE_CLOUD_WORKSPACE_ID="wrkspc_123", **{variable: "kickoffiva-algo"})
    assert cfg.validar() == [] and cfg.validar_trabajo() is None


def test_en_cloud_run_sin_entorno_se_aplica_toda_la_validacion_de_produccion(monkeypatch):
    # Antes, sin ENTORNO no se validaba nada. La imagen fija ENTORNO=produccion; si alguien lo cambia, no arranca.
    for nombre in ("K_SERVICE", "CLOUD_RUN_JOB"):
        monkeypatch.delenv(nombre, raising=False)
    monkeypatch.setenv("ENTORNO", "desarrollo")
    assert Config().validar() == []  # en el PC sigue sin exigir nada
    monkeypatch.setenv("K_SERVICE", "kickoffiva-web")
    with pytest.raises(RuntimeError):
        Config().validar()


@pytest.mark.parametrize("variable", ["CLASIFICADOR_IA", "MANTENIMIENTO"])
def test_interruptores_solo_admiten_0_o_1(monkeypatch, variable):
    for valor in ("0", "1", ""):
        monkeypatch.setenv(variable, valor)
        assert Config().validar() == []
    monkeypatch.setenv(variable, "true")
    with pytest.raises(RuntimeError, match=f"{variable} solo admite 0 o 1"):
        Config().validar_trabajo()
    with pytest.raises(RuntimeError, match=f"{variable} solo admite 0 o 1"):
        Config().validar_trabajo(con_llaves=False)


def test_interruptores_por_omision(monkeypatch):
    for nombre in ("CLASIFICADOR_IA", "MANTENIMIENTO", "CARGAS_CLIENTE", "MAX_CUERPO_BYTES"):
        monkeypatch.delenv(nombre, raising=False)
    cfg = Config()
    assert cfg.mantenimiento is False
    assert cfg.clasificador_ia is False  # nada sale hacia la IA mientras el dueño no lo apruebe
    assert cfg.cargas_cliente == frozenset({"prescripcion", "remuneraciones"})
    assert isinstance(cfg.cargas_cliente, frozenset)
    monkeypatch.setenv("CLASIFICADOR_IA", "1")
    assert Config().clasificador_ia is True


def test_aviso_de_produccion_por_tope_fijado_a_mano(monkeypatch):
    base = {"ANTHROPIC_GOOGLE_CLOUD_WORKSPACE_ID": "wrkspc_123"}
    avisos = _entorno_produccion(monkeypatch, MAX_CUERPO_BYTES="6291456", **base).validar()
    assert len(avisos) == 1 and "MAX_CUERPO_BYTES" in avisos[0]
    assert _entorno_produccion(monkeypatch, MAX_CUERPO_BYTES="6291456", CARGAS_CLIENTE="rcv", **base).validar() == []


# ---------- «el cliente no sube nada»: CARGAS_CLIENTE y exigir_carga ----------

@pytest.mark.parametrize("valor, esperado", [
    (None, {"prescripcion", "remuneraciones"}),
    ("", set()),  # definida y vacía: todo apagado, sin tocar código
    (" ", set()),
    ("rcv", {"rcv"}),
    ("rcv, Asientos ,CERTIFICADO", {"rcv", "asientos", "certificado"}),
    ("rcv,certificado,asientos,prescripcion,remuneraciones", {"rcv", "certificado", "asientos", "prescripcion", "remuneraciones"}),
])
def test_cargas_cliente_del_entorno(monkeypatch, valor, esperado):
    monkeypatch.delenv("CARGAS_CLIENTE", raising=False)
    if valor is not None:
        monkeypatch.setenv("CARGAS_CLIENTE", valor)
    cfg = Config()
    assert cfg.cargas_cliente == frozenset(esperado)
    assert cfg.validar() == [] and cfg.validar_trabajo() is None


@pytest.mark.parametrize("valor", ["todo", "rcv,rvc", "*", "prescripcion;remuneraciones", "si"])
def test_cargas_cliente_con_grupo_desconocido_no_arranca(monkeypatch, valor):
    monkeypatch.setenv("CARGAS_CLIENTE", valor)
    with pytest.raises(RuntimeError, match="grupos desconocidos"):
        Config().validar()
    with pytest.raises(RuntimeError, match="grupos desconocidos"):
        Config().validar_trabajo()


EN_PRODUCCION = ("prescripcion", "remuneraciones")  # lo que queda encendido en producción (deploy/env-produccion.yaml)


def _cargas(monkeypatch, *encendidas):
    """Las pruebas corren con todos los grupos encendidos (tests/conftest.py); lo apagado se prueba cambiando la
    configuración que ve app.seguridad."""
    monkeypatch.setattr(seguridad, "config", dataclasses.replace(modconfig.config, cargas_cliente=frozenset(encendidas)))


def test_en_las_pruebas_todos_los_grupos_estan_encendidos():
    assert modconfig.config.cargas_cliente == frozenset(modconfig.GRUPOS_CARGA)


@pytest.fixture()
def rutas_de_carga():
    """Una ruta por grupo, protegida como lo harán las rutas reales: dependencies=[Depends(exigir_carga(grupo))]."""
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient

    seguridad._cupo_carga_rechazada.reiniciar()
    a = FastAPI()
    ejecutadas = []
    for grupo in modconfig.GRUPOS_CARGA:
        def ruta(grupo=grupo):
            ejecutadas.append(grupo)
            return {"ok": grupo}
        a.post(f"/api/{grupo}", dependencies=[Depends(seguridad.exigir_carga(grupo))])(ruta)
    yield TestClient(a), ejecutadas
    seguridad._cupo_carga_rechazada.reiniciar()


def _rechazos():
    from sqlalchemy import select

    from app.db import sesion
    from app.modelos import Auditoria

    with sesion() as s:
        return [(a.actor, a.detalle) for a in s.scalars(select(Auditoria).where(Auditoria.evento == "carga_rechazada")
                                                        .order_by(Auditoria.id))]


MENSAJES = {
    "rcv": "En KickoffIVA no tienes que subir archivos: traemos tus compras y ventas directo desde el SII. "
           "Conecta tu empresa en \"Conexión con el SII\" y aparecen solas.",
    "certificado": "Por seguridad no recibimos archivos. Escribe tus deudas (período, tipo y fecha de vencimiento) "
                   "o escríbenos por WhatsApp y te ayudamos.",
    "asientos": "Tu contabilidad se arma sola con lo que llega del SII. Si necesitas un ajuste, escríbenos por "
                "WhatsApp y lo hace tu contador de Kickoff.",
    "prescripcion": "Esta función está en pausa. Escríbenos por WhatsApp y te ayudamos.",
    "remuneraciones": "Esta función está en pausa. Escríbenos por WhatsApp y te ayudamos.",
}


def test_exigir_carga_en_produccion_apaga_archivos_y_asientos(rutas_de_carga, monkeypatch):
    c, ejecutadas = rutas_de_carga
    _cargas(monkeypatch, *EN_PRODUCCION)
    assert seguridad.MENSAJES_CARGA == MENSAJES
    antes = _rechazos()
    for grupo in ("rcv", "certificado", "asientos"):
        r = c.post(f"/api/{grupo}")
        assert r.status_code == 403 and r.json() == {"detail": MENSAJES[grupo]}
    for grupo in ("prescripcion", "remuneraciones"):
        assert c.post(f"/api/{grupo}").json() == {"ok": grupo}
    assert ejecutadas == ["prescripcion", "remuneraciones"]  # las apagadas no llegaron a ejecutarse
    # cada rechazo deja un evento de auditoría con solo el grupo; lo permitido no deja nada
    assert _rechazos()[len(antes):] == [("web", {"grupo": "rcv"}), ("web", {"grupo": "certificado"}),
                                        ("web", {"grupo": "asientos"})]


@pytest.mark.parametrize("encendidos", [set(), {"rcv"}, {"certificado", "asientos"},
                                        {"rcv", "certificado", "asientos", "prescripcion", "remuneraciones"}])
def test_exigir_carga_sigue_al_interruptor_en_cada_solicitud(rutas_de_carga, monkeypatch, encendidos):
    c, ejecutadas = rutas_de_carga
    monkeypatch.setattr(seguridad, "config", dataclasses.replace(modconfig.config, cargas_cliente=frozenset(encendidos)))
    antes = len(_rechazos())
    for grupo in modconfig.GRUPOS_CARGA:
        r = c.post(f"/api/{grupo}")
        if grupo in encendidos:
            assert r.status_code == 200
        else:
            assert r.status_code == 403 and r.json() == {"detail": MENSAJES[grupo]}
    assert set(ejecutadas) == encendidos
    assert len(_rechazos()) - antes == len(modconfig.GRUPOS_CARGA) - len(encendidos)


def test_exigir_carga_en_la_aplicacion_responde_con_el_formato_del_sitio(cliente, monkeypatch):
    # Con los manejadores de app.main el 403 sale como {"error": mensaje}, igual que el resto de la API
    from fastapi import Depends

    from app.main import app

    _cargas(monkeypatch, *EN_PRODUCCION)
    app.post("/api/_prueba_carga_rcv", dependencies=[Depends(seguridad.exigir_carga("rcv"))])(lambda: {"ok": True})
    try:
        r = cliente.post("/api/_prueba_carga_rcv")
        assert r.status_code == 403 and r.json() == {"error": MENSAJES["rcv"]}
        assert r.headers["x-content-type-options"] == "nosniff"
    finally:
        app.router.routes[:] = [x for x in app.router.routes if getattr(x, "path", "") != "/api/_prueba_carga_rcv"]


def test_exigir_carga_grupo_desconocido_falla_al_definir_la_ruta():
    for malo in ("otra", "", "RCV", "rcv "):
        with pytest.raises(ValueError, match="Grupo de carga desconocido"):
            seguridad.exigir_carga(malo)
    assert seguridad.exigir_carga("rcv") is seguridad.exigir_carga("rcv")  # una sola dependencia por grupo
    assert seguridad.exigir_carga("rcv") is not seguridad.exigir_carga("asientos")


def test_exigir_carga_responde_403_aunque_falle_la_auditoria(rutas_de_carga, monkeypatch):
    from app import db

    def sin_base():
        raise RuntimeError("base caída")

    monkeypatch.setattr(db, "sesion", sin_base)
    _cargas(monkeypatch, *EN_PRODUCCION)
    c, ejecutadas = rutas_de_carga
    r = c.post("/api/rcv")
    assert r.status_code == 403 and r.json() == {"detail": MENSAJES["rcv"]} and ejecutadas == []


def test_exigir_carga_no_deja_llenar_la_auditoria(rutas_de_carga, monkeypatch):
    # La auditoría no se puede borrar: una ruta sin sesión no puede servir para llenarla. El 403 no cambia.
    c, _ = rutas_de_carga
    _cargas(monkeypatch, *EN_PRODUCCION)
    monkeypatch.setattr(seguridad._cupo_carga_rechazada, "maximo", 3)
    antes = len(_rechazos())
    for _ in range(10):
        assert c.post("/api/rcv").status_code == 403
    assert len(_rechazos()) - antes == 3
    assert c.post("/api/asientos").status_code == 403  # el tope es por grupo
    assert len(_rechazos()) - antes == 4
    assert seguridad.AUDITORIA_CARGA_POR_MINUTO == 60


# ---------- filtro previo: las cargas apagadas se rechazan antes de leer el cuerpo ----------

UN_MEGA = 1024 * 1024


def _asgi(app, metodo, camino, largo=UN_MEGA):
    """Llama a una aplicación ASGI a mano, con un cuerpo declarado de `largo` bytes que nadie debería pedir."""
    import asyncio

    lecturas, enviado = [], []

    async def receive():
        lecturas.append(1)
        return {"type": "http.request", "body": b"x" * largo, "more_body": False}

    async def send(mensaje):
        enviado.append(mensaje)

    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": metodo, "path": camino,
             "raw_path": camino.encode(), "query_string": b"", "scheme": "http", "server": ("testserver", 80),
             "client": ("10.0.0.1", 1234),
             "headers": [(b"content-length", str(largo).encode()), (b"content-type", b"multipart/form-data; boundary=x")]}
    asyncio.run(app(scope, receive, send))
    estado = next(m["status"] for m in enviado if m["type"] == "http.response.start")
    cuerpo = b"".join(m.get("body", b"") for m in enviado if m["type"] == "http.response.body")
    return estado, cuerpo.decode(), len(lecturas)


@pytest.mark.parametrize("camino, grupo", [("/api/rcv", "rcv"), ("/api/prescripcion/certificado", "certificado"),
                                           ("/api/contabilidad/asientos", "asientos"), ("/api/rcv/", "rcv")])
def test_filtro_previo_rechaza_la_carga_apagada_sin_leer_el_cuerpo(monkeypatch, camino, grupo):
    import json

    seguridad._cupo_carga_rechazada.reiniciar()
    llegaron = []

    async def interior(scope, receive, send):  # la aplicación que hay detrás del filtro
        llegaron.append(scope["path"])
        await receive()
        await seguridad.JSONResponse({"ok": True})(scope, receive, send)

    filtro = seguridad.FiltroPrevio(interior)
    _cargas(monkeypatch, *EN_PRODUCCION)
    antes = len(_rechazos())
    estado, cuerpo, lecturas = _asgi(filtro, "POST", camino)
    assert estado == 403 and json.loads(cuerpo) == {"error": MENSAJES[grupo]}
    assert lecturas == 0 and llegaron == []  # 1 MB declarado y el programa no pidió ni un byte
    assert _rechazos()[antes:] == [("web", {"grupo": grupo})]
    # otro método o una ruta vecina no se tocan, y con el grupo encendido pasa
    assert _asgi(filtro, "GET", camino)[0] == 200 and _asgi(filtro, "POST", camino + "x")[0] == 200
    _cargas(monkeypatch, *EN_PRODUCCION, grupo)
    estado, _, lecturas = _asgi(filtro, "POST", camino)
    assert estado == 200 and lecturas == 1 and len(_rechazos()) == antes + 1


def test_filtro_previo_en_la_aplicacion_real_con_archivo_de_1_mb(cliente, monkeypatch):
    from starlette.formparsers import MultiPartParser

    async def no_se_lee(self):
        raise AssertionError("el programa empezó a leer el archivo")

    seguridad._cupo_carga_rechazada.reiniciar()
    archivo = {"archivo": ("libro.csv", b"x" * UN_MEGA, "text/csv")}
    # con el grupo encendido (así corren las pruebas) la ruta atiende: sin sesión, 401
    assert cliente.post("/api/rcv?periodo=2026-11", files={"archivo": ("libro.csv", b"a;b\n", "text/csv")}).status_code == 401
    _cargas(monkeypatch, *EN_PRODUCCION)
    monkeypatch.setattr(MultiPartParser, "parse", no_se_lee)
    assert seguridad.tope_cuerpo() == 256 * 1024  # el archivo además pasa del tope: igual recibe el mensaje del grupo
    antes = len(_rechazos())
    for r, grupo in [(cliente.post("/api/rcv?periodo=2026-11", files=archivo), "rcv"),
                     (cliente.post("/api/prescripcion/certificado", files=archivo), "certificado"),
                     (cliente.post("/api/contabilidad/asientos", content=b"x" * UN_MEGA,
                                   headers={"Content-Type": "application/json"}), "asientos")]:
        assert r.status_code == 403 and r.json() == {"error": MENSAJES[grupo]}, grupo
        assert r.headers["x-content-type-options"] == "nosniff" and "content-security-policy" in r.headers
    assert _rechazos()[antes:] == [("web", {"grupo": "rcv"}), ("web", {"grupo": "certificado"}), ("web", {"grupo": "asientos"})]
    # lo que no es carga sigue: la API atiende y un cuerpo grande en otra ruta sigue siendo 413
    assert cliente.get("/api/auth/yo").status_code == 401
    assert cliente.post("/api/firmas", content=b"x" * UN_MEGA, headers={"Content-Type": "application/json"}).status_code == 413
    # y la mantención manda sobre todo lo de /api/
    monkeypatch.setattr(seguridad, "config", dataclasses.replace(seguridad.config, mantenimiento=True))
    assert cliente.post("/api/rcv?periodo=2026-11", files=archivo).status_code == 503


def test_rutas_del_filtro_previo_existen_en_la_aplicacion(cliente):
    # Si una ruta cambia de nombre o de método, el filtro dejaría de cubrirla sin avisar.
    # Con el grupo encendido la ruta responde algo propio (401 sin sesión, 422 sin archivo), nunca 404 ni 405.
    assert seguridad.RUTAS_DE_CARGA == {("POST", "/api/rcv"): "rcv", ("POST", "/api/prescripcion/certificado"): "certificado",
                                        ("POST", "/api/contabilidad/asientos"): "asientos"}
    for (metodo, camino) in seguridad.RUTAS_DE_CARGA:
        assert cliente.request(metodo, camino).status_code in (401, 422), camino
    assert cliente.post("/api/esta-ruta-no-existe").status_code == 404


# ---------- conflicto de escritura (control de versión de los sobres) ----------

def test_dato_cambiado_por_otro_proceso_responde_409(cliente):
    from sqlalchemy.orm.exc import StaleDataError

    from app.main import app

    def choca():
        raise StaleDataError("UPDATE statement on table 'empresas' expected to update 1 row(s); 0 were matched.")

    app.put("/api/_prueba_conflicto")(choca)
    try:
        r = cliente.put("/api/_prueba_conflicto")
        assert r.status_code == 409
        assert r.json() == {"error": "Estos datos cambiaron mientras los editabas. Recarga la página e inténtalo de nuevo."}
        assert r.headers["x-content-type-options"] == "nosniff"
    finally:
        app.router.routes[:] = [x for x in app.router.routes if getattr(x, "path", "") != "/api/_prueba_conflicto"]


# ---------- detalle de auditoría: lista cerrada de claves ----------

@pytest.mark.parametrize("evento, detalle", [
    ("verificar_base", {"revision": "0015"}), ("verificar_base", {"revision": None}),
    ("exportar_firmas", {"filas": 1200}), ("recifrar", {"filas": 0, "llave": "9a3737c4"}),
    ("respaldar", {"uri": "gs://kickoffiva-respaldos/2026-11-21/kickoffiva.sql.gz"}),
    ("buscar_firma", {"encontrada": True}), ("borrar_firma", {"id": 7}), ("borrar_firma", {"id": 7, "contactos": 1}),
    ("feedback_chat", {"util": 3, "no_util": 1}), ("rol_abogado_asignado", {"usuario": 5}),
    ("mandato_verificado", {"empresa": 9}), ("sii_sincronizacion", {"empresa": 9, "estado": "clave_invalida"}),
    ("contrato_generado", {"empresa": 9, "formato": "docx"}), ("liquidaciones_generadas", {"empresa": 9, "trabajadores": 4}),
    ("previred_generado", {"empresa": 9, "lineas": 12}), ("abogado_aprobar", {"causa": 3, "estado": "por_revisar"}),
    ("eliminar_cuenta", {"empresas": 2}), ("prescripcion_diagnostico", {"id": 11}), ("carga_rechazada", {"grupo": "rcv"}),
    ("parametros_remu", {"periodos": ["2026-10", "2026-11"]}), ("evento_sin_detalle", {}),
    ("limpiar", {"firmas_pendientes": 1, "conversaciones": 2, "mensajes_procesados": 3, "sesiones": 4, "codigos_acceso": 5}),
    ("prescripcion_diario", {"abiertas": 1, "por_revisar": 0, "aprobadas_sin_presentar": 0, "vencen_en_3_dias": 0,
                             "urgentes": 0, "sernac_abiertos": 0, "silencios_tgr": 0}),
    ("cifrado_total", {"documentos": 500, "asientos": 480, "usuarios": 3, "lineas_asiento": 1500, "llaves_testigo": 1}),
    ("cifrado_total_ejecutar", {"documentos": 500, "filas": 983}),
])
def test_detalle_de_auditoria_admitido(evento, detalle):
    assert seguridad.detalle_auditoria(evento, **detalle) == detalle


@pytest.mark.parametrize("evento, detalle", [
    # claves que describen a la persona o su actividad: no se escriben en una tabla que no se borra
    ("liquidacion_generada", {"empresa": 9, "periodo": "2026-11"}), ("prescripcion_diagnostico", {"id": 1, "categoria": "jpl"}),
    ("finiquito_generado", {"empresa": 9, "causal": "art161"}), ("sii_sincronizacion", {"empresa": 9, "documentos": 42}),
    # la vía (lote 2A.3) solo como código cerrado y solo en los eventos del SII
    ("sii_sincronizacion", {"empresa": 9, "via": "clave"}), ("sii_sincronizacion", {"empresa": 9, "via": "11111111-1"}),
    ("clave_sii_guardada", {"empresa": 9, "via": "mandatario"}), ("x", {"nombre": "ZZCANARIO"}), ("x", {"rut": "11111111-1"}),
    ("x", {"email": "a@example.invalid"}), ("x", {"monto": 918273641}), ("x", {"detalle": {"empresa": 1}}),
    # «periodos» solo en parametros_remu; los conteos de un evento solo en ese evento
    ("recifrar", {"periodos": ["2026-11"]}), ("parametros_remu", {"periodos": "2026-11"}),
    ("parametros_remu", {"periodos": ["noviembre"]}), ("recifrar", {"firmas_pendientes": 1}),
    ("limpiar", {"abiertas": 1}), ("limpiar", {"documentos": 1}), ("cifrado_totalx", {"documentos": 1}),
    ("buscar_firma", {"contactos": 1}), ("borrar_firma", {"contactos": "LEA-1234abcd"}),
    # valores que no son números internos, booleanos ni códigos cortos
    ("x", {"empresa": "11.111.111-1"}), ("x", {"empresa": -1}), ("x", {"empresa": True}), ("x", {"empresa": 1.5}),
    ("x", {"empresa": None}), ("x", {"id": "7"}), ("x", {"filas": [1]}), ("x", {"encontrada": 1}), ("x", {"encontrada": "si"}),
    ("x", {"estado": "texto libre con espacios"}), ("x", {"estado": "x" * 41}), ("x", {"estado": ""}), ("x", {"estado": 5}),
    ("x", {"formato": "pdf\n"}), ("x", {"grupo": "rcv; DROP"}), ("x", {"uri": "gs://deposito/archivo con espacios"}),
    ("x", {"llave": None}), ("limpiar", {"sesiones": "muchas"}),
    # nombre de evento
    ("Evento", {}), ("evento con espacios", {}), ("e" * 41, {}), ("", {}), (None, {}),
])
def test_detalle_de_auditoria_rechazado(evento, detalle):
    with pytest.raises(ValueError) as e:
        seguridad.detalle_auditoria(evento, **detalle)
    for valor in ("ZZCANARIO", "11111111-1", "918273641", "example.invalid", "art161"):
        assert valor not in str(e.value)  # el error nombra la clave, no copia el valor


def test_claves_de_auditoria_son_las_aprobadas():
    assert set(seguridad.CLAVES_AUDITORIA) == {
        "empresa", "empresas", "usuario", "causa", "id", "estado", "formato", "revision", "llave", "encontrada", "uri",
        "util", "no_util", "grupo", "filas", "trabajadores", "lineas"}
    assert set(seguridad.CONTEOS_AUDITORIA) == {"limpiar", "prescripcion_diario", "cifrado_total", "borrar_firma"}
    assert seguridad.CONTEOS_AUDITORIA["borrar_firma"] == {"contactos"}
    for prohibida in ("periodo", "periodos", "categoria", "causal", "documentos", "via"):
        assert prohibida not in seguridad.CLAVES_AUDITORIA


# ---------- tope por solicitud según las cargas ----------

def test_tope_por_solicitud_baja_a_256_kb_sin_subidas_de_archivos(monkeypatch):
    monkeypatch.delenv("MAX_CUERPO_BYTES", raising=False)
    for cargas, esperado in [(None, 256 * 1024), ("", 256 * 1024), ("asientos,prescripcion,remuneraciones", 256 * 1024),
                             ("rcv", 6 * 1024 * 1024), ("certificado", 6 * 1024 * 1024),
                             ("rcv,certificado,prescripcion", 6 * 1024 * 1024)]:
        monkeypatch.delenv("CARGAS_CLIENTE", raising=False)
        if cargas is not None:
            monkeypatch.setenv("CARGAS_CLIENTE", cargas)
        assert Config().max_cuerpo_bytes == esperado, cargas
    monkeypatch.delenv("CARGAS_CLIENTE", raising=False)
    monkeypatch.setenv("MAX_CUERPO_BYTES", "1000")  # fijado a mano, manda
    assert Config().max_cuerpo_bytes == 1000
    monkeypatch.setenv("MAX_CUERPO_BYTES", "0")  # 0 = sin límite, como antes
    assert Config().max_cuerpo_bytes == 0


def test_tope_por_solicitud_en_la_aplicacion_sigue_a_las_cargas(cliente, monkeypatch):
    cuerpo = b"x" * (300 * 1024)  # entre 256 KB y 6 MB
    cabeceras = {"Content-Type": "application/json"}
    # en las pruebas las subidas están encendidas: 6 MB
    assert seguridad.tope_cuerpo() == modconfig.config.max_cuerpo_bytes == 6 * 1024 * 1024
    assert cliente.post("/api/firmas", content=cuerpo, headers=cabeceras).status_code != 413
    assert cliente.post("/api/firmas", content=b"x" * (6 * 1024 * 1024 + 1), headers=cabeceras).status_code == 413
    _cargas(monkeypatch, *EN_PRODUCCION)  # como en producción, sin subidas de archivos: 256 KB, en cada solicitud
    assert seguridad.tope_cuerpo() == 256 * 1024
    assert cliente.post("/api/firmas", content=cuerpo, headers=cabeceras).status_code == 413
    assert cliente.post("/api/firmas", content=b"x" * (255 * 1024), headers=cabeceras).status_code != 413


# ---------- cookies y cabeceras en producción ----------

def test_cookie_de_sesion_secure_en_produccion(monkeypatch):
    from app.rutas import miva

    prod = dataclasses.replace(modconfig.config, entorno="produccion")
    monkeypatch.setattr(miva, "config", prod)
    cookie = miva._con_cookie({"ok": True}, "token-de-prueba").headers["set-cookie"]
    assert "Secure" in cookie and "HttpOnly" in cookie and "SameSite=strict" in cookie
    borrada = miva._sin_cookie(miva.JSONResponse({})).headers["set-cookie"]
    assert "Secure" in borrada and "Max-Age=0" in borrada


def test_hsts_solo_en_produccion(cliente, monkeypatch):
    assert "strict-transport-security" not in cliente.get("/").headers
    monkeypatch.setattr(seguridad, "config", dataclasses.replace(modconfig.config, entorno="produccion"))
    h = cliente.get("/").headers
    assert h["strict-transport-security"].startswith("max-age=63072000")
    assert "upgrade-insecure-requests" in h["content-security-policy"]


def test_cuerpo_demasiado_grande(cliente):
    from app.config import config

    r = cliente.post("/api/firmas", content=b"x" * (config.max_cuerpo_bytes + 1),
                     headers={"Content-Type": "application/json"})
    assert r.status_code == 413
    assert r.headers["x-content-type-options"] == "nosniff"  # también lleva las cabeceras de seguridad


# ---------- IP real del cliente ----------

def _request(cabeceras: dict) -> Request:
    return Request({"type": "http", "method": "GET", "path": "/", "client": ("10.0.0.1", 1234),
                    "headers": [(k.lower().encode(), v.encode()) for k, v in cabeceras.items()]})


def test_ip_detras_de_cloudflare(monkeypatch):
    monkeypatch.setattr(seguridad, "config", dataclasses.replace(
        modconfig.config, ip_cabecera="cf-connecting-ip", proxies_confiables=2))
    # XFF: lo que inventa el cliente, la IP real, el nodo de Cloudflare y el balanceador
    xff = "1.1.1.1, 200.1.2.3, 172.70.1.1, 34.1.1.1"
    assert seguridad.ip_cliente(_request({"cf-connecting-ip": "200.1.2.3", "x-forwarded-for": xff})) == "200.1.2.3"
    # un valor que no es IP no se usa: se cae a contar saltos desde el final
    assert seguridad.ip_cliente(_request({"cf-connecting-ip": "<script>", "x-forwarded-for": xff})) == "172.70.1.1"


def test_ip_sin_cabecera_configurada_ignora_cf_connecting_ip(monkeypatch):
    monkeypatch.setattr(seguridad, "config", dataclasses.replace(modconfig.config, ip_cabecera="", proxies_confiables=2))
    r = _request({"cf-connecting-ip": "9.9.9.9", "x-forwarded-for": "9.9.9.9, 200.1.2.3, 34.1.1.1"})
    assert seguridad.ip_cliente(r) == "200.1.2.3"


# ---------- registros y errores sin datos ----------

def test_create_engine_siempre_con_hide_parameters():
    from app import db

    arbol = ast.parse((RAIZ / "app" / "db.py").read_text(encoding="utf-8"))
    llamadas = [n for n in ast.walk(arbol) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "create_engine"]
    assert len(llamadas) == 3  # Cloud SQL, SQLite y PostgreSQL por URL
    for llamada in llamadas:
        opciones = {k.arg: k.value for k in llamada.keywords}
        assert isinstance(opciones.get("hide_parameters"), ast.Constant) and opciones["hide_parameters"].value is True
    assert db.motor().hide_parameters is True


MARCA = "zzcanario" + "9" * 55  # 64 caracteres: cabe en una columna de huella


def _duplicado():
    """Error real de la base: el mismo id de mensaje dos veces (tabla sin sobre; nada queda guardado)."""
    from sqlalchemy import insert
    from sqlalchemy.exc import IntegrityError

    from app.db import sesion
    from app.modelos import MensajeProcesado

    with pytest.raises(IntegrityError) as e:
        with sesion() as s:
            s.execute(insert(MensajeProcesado).values(id_hash=MARCA))
            s.execute(insert(MensajeProcesado).values(id_hash=MARCA))
    return e.value


def _registrar(accion, formato=None) -> str:
    salida = io.StringIO()
    h = logging.StreamHandler(salida)
    h.setFormatter(formato or logging.Formatter("%(levelname)s %(name)s %(message)s"))
    registro = logging.getLogger("uvicorn.error.prueba-p0")
    registro.addHandler(h)
    try:
        accion(registro)
    finally:
        registro.removeHandler(h)
    return salida.getvalue()


def test_error_real_de_la_base_no_deja_valores_en_el_registro():
    from app import db
    from app.main import _FormatoCloudLogging

    exc = _duplicado()
    assert "hidden due to hide_parameters" in str(exc)  # SQLAlchemy ya no copia los valores de la sentencia
    resumen = db.resumen_error(exc)
    assert resumen.startswith("error de base de datos IntegrityError") and MARCA not in resumen
    if db.es_postgres():
        assert "sqlstate=23505" in resumen and "tabla=mensajes_procesados" in resumen
        assert MARCA in str(exc)  # el servidor sí escribe el valor en su mensaje: por eso no se registra

    def acciones(registro):
        try:
            raise exc
        except Exception as e:
            registro.exception("Error no controlado en %s", "/api/x")  # como app.main y como el servidor web
            registro.error("fallo: %s", e)
            registro.error(e)
            registro.warning("fallo %(e)s", {"e": e})

    for formato in (None, _FormatoCloudLogging()):
        texto = _registrar(acciones, formato)
        assert MARCA not in texto
        assert texto.count("error de base de datos IntegrityError") == 4
        assert "Error no controlado en /api/x" in texto and "test_produccion.py" in texto  # queda el camino de llamadas


def test_error_de_base_fabricado_con_valores_del_servidor_no_llega_al_registro():
    # Lo que escribe PostgreSQL en su mensaje (ejecutado: salidas/02-experimento-errores-postgresql.log)
    from sqlalchemy.exc import IntegrityError

    from app import db

    class ErrorDelServidor(Exception):
        sqlstate = "23505"

    servidor = ErrorDelServidor('duplicate key value violates unique constraint "x"\n'
                                "DETAIL:  Key (rut)=(ZZCANARIO-11111111-1) already exists.")
    exc = IntegrityError("INSERT INTO t VALUES (%s)", ("ZZCANARIO-parametro",), servidor, hide_parameters=True)
    assert "ZZCANARIO-11111111-1" in str(exc)  # hide_parameters solo no alcanza
    assert db.resumen_error(exc) == "error de base de datos IntegrityError ErrorDelServidor sqlstate=23505"

    def encadenado(registro):
        try:
            try:
                raise exc
            except IntegrityError:
                raise RuntimeError("falló al guardar")  # el error de la base queda como contexto de otro
        except RuntimeError:
            registro.exception("Error no controlado")

    texto = _registrar(encadenado)
    assert "ZZCANARIO" not in texto and "error de base de datos IntegrityError" in texto and "(RuntimeError)" in texto

    # pg8000 entrega los campos del servidor como diccionario
    exc2 = IntegrityError("INSERT", (), Exception({"C": "23514", "M": "violates check", "D": "Failing row contains (ZZCANARIO).",
                                                   "t": "documentos", "n": "ck_documentos_formato"}), hide_parameters=True)
    assert db.resumen_error(exc2) == ("error de base de datos IntegrityError Exception sqlstate=23514 tabla=documentos "
                                      "restriccion=ck_documentos_formato")
    # un «nombre» con forma de dato no se copia
    exc3 = IntegrityError("INSERT", (), Exception({"C": "23514", "t": "ZZCANARIO 11.111.111-1"}), hide_parameters=True)
    assert "ZZCANARIO" not in db.resumen_error(exc3)


def test_errores_que_no_son_de_la_base_se_registran_sin_su_mensaje():
    """Antes (decisión D3 de P0) los errores que no eran de la base se registraban completos. La revisión
    criptográfica (hallazgo 6) mostró que su mensaje puede traer datos del cliente o contenido descifrado
    (`date.fromisoformat`, `raise … from None` que Starlette repone como causa): gana la privacidad. Se registra la
    clase de cada excepción de la cadena y el camino de llamadas, nunca el mensaje."""
    from app import db

    assert db.resumen_error(ValueError("x")) is None and db.error_de_base(None) is None
    dato = "ZZCANARIO " + "12.345.678-5 " + str(1500000)  # armado en tiempo de ejecución: no está en el código

    def accion(registro):
        try:
            try:
                raise KeyError(dato)
            except KeyError:
                raise ValueError(dato) from None  # oculto con from None: igual no puede aparecer
        except ValueError as e:
            registro.exception("Error no controlado")
            registro.error("fallo: %s", e)

    texto = _registrar(accion)
    assert "ZZCANARIO" not in texto and "12.345.678-5" not in texto and "1500000" not in texto
    assert "Error no controlado" in texto and "error sin detalle" in texto and "ValueError" in texto
    assert "in accion" in texto  # el camino de llamadas sí queda: sirve para encontrar el error


def test_error_no_atrapado_de_la_base_no_imprime_valores(capsys):
    from sqlalchemy.exc import OperationalError

    exc = OperationalError("SELECT 1", (), Exception("DETAIL: Failing row contains (ZZCANARIO)."), hide_parameters=True)
    try:
        raise exc
    except OperationalError:
        sys.excepthook(*sys.exc_info())  # lo que hace Python cuando un trabajo termina con un error sin atrapar
    err = capsys.readouterr().err
    assert "ZZCANARIO" not in err and "OperationalError: error de base de datos OperationalError" in err
    try:
        raise KeyError("otra cosa")
    except KeyError:
        sys.excepthook(*sys.exc_info())
    assert "otra cosa" in capsys.readouterr().err  # lo demás se imprime como siempre


def test_bibliotecas_http_no_registran_cada_llamada():
    import app.main  # noqa: F401  (configura los registros al cargar)

    for nombre in ("httpx", "httpcore", "httpx2", "httpcore2"):
        registro = logging.getLogger(nombre)
        assert registro.level == logging.WARNING, nombre
        assert not registro.isEnabledFor(logging.INFO) and registro.isEnabledFor(logging.WARNING)


def test_el_servidor_arranca_sin_registro_de_acceso():
    docker = (RAIZ / "Dockerfile").read_text(encoding="utf-8")
    orden = docker[docker.index("CMD exec uvicorn"):]
    assert "--no-access-log" in orden and "app.main:app" in orden
    assert "ENV ENTORNO=produccion" in docker  # en Cloud Run el proceso no parte con otro entorno


def test_env_example_documenta_los_interruptores():
    ejemplo = (RAIZ / ".env.example").read_text(encoding="utf-8")
    for nombre in ("CARGAS_CLIENTE", "CLASIFICADOR_IA", "MANTENIMIENTO", "MAX_CUERPO_BYTES", "llaves_testigo"):
        assert nombre in ejemplo
    assert "CIFRADO_ACEPTA_V1" not in ejemplo  # ese interruptor no existe: abrir nunca acepta v1
    activas = [l.split("=", 1)[0] for l in ejemplo.splitlines() if l and not l.startswith("#")]
    # ninguno queda activo en el ejemplo: copiarlo como .env no enciende ni apaga nada por accidente
    assert not {"CARGAS_CLIENTE", "CLASIFICADOR_IA", "MANTENIMIENTO"} & set(activas)
    # el canal de la verificación por SMS va junto al del código para entrar, con sus cuatro valores, y dice que en
    # producción parte en «ninguno»
    assert "SMS_CANAL" in activas and "CODIGO_CANAL" in activas
    bloque = ejemplo[ejemplo.index("CODIGO_CANAL="):ejemplo.index("SMS_CANAL=")]
    for valor in ("simulado", "ninguno", "whatsapp", "identity_platform", "En producción parte en «ninguno»"):
        assert valor in bloque, valor
    # el canal whatsapp no se da por listo: la plantilla de Meta todavía espera su aprobación (por eso ACCESO_CELULAR
    # sigue en "0" en deploy/env-produccion.yaml), y con SMS_CANAL=whatsapp antes de esa aprobación cada envío falla
    assert "aprobada por Meta" not in ejemplo
    assert "aprobada por Meta" not in (RAIZ / "app" / "config.py").read_text(encoding="utf-8")  # ni en su comentario
    assert "Solo sirve cuando Meta haya aprobado" in bloque and "ACCESO_CELULAR" in bloque
    # el remitente vigente es REMITENTE_AVISOS: el ejemplo no propone uno que el código descarta («No más abusos»)
    assert "REMITENTE_AVISOS" in activas and "REMITENTE_FIRMAS" not in activas


# ---------- base de datos ----------

def test_limites_de_conexion_postgres(monkeypatch):
    from app import db

    assert db.parametros_inicio() == {"statement_timeout": "15000", "lock_timeout": "5000",
                                      "idle_in_transaction_session_timeout": "30000"}
    monkeypatch.setattr(db, "config", dataclasses.replace(modconfig.config, db_timeout_consulta_ms=0))
    assert "statement_timeout" not in db.parametros_inicio()


def test_verificar_base_segun_motor():
    from app.admin import verificar_base
    from app.db import es_postgres

    r = {nombre: (ok, detalle) for nombre, ok, detalle in verificar_base()}
    if es_postgres():
        for control in ("sin permiso de DDL", "auditoría no se modifica", "auditoría no se borra",
                        "indicadores solo lectura", "triggers"):
            assert r[control][0] is True, (control, r[control])
    else:
        assert r["permisos y triggers"][0] is None
    assert "migraciones al día" in r  # la base de pruebas se crea con create_all, sin alembic_version
    assert r["filas"][0] and "firmas_confirmadas=" in r["filas"][1] and "diagnosticos_prescripcion=" in r["filas"][1]
