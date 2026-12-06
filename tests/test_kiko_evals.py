"""Evals de Kidzalito (casos en tests/evals/casos.py).

- Modo simulado (siempre): el respaldo sin IA (KIKO_IA_ACTIVA=false) responde cada caso y se juzgan las expectativas
  que le aplican; además un cliente de Claude simulado comprueba que la herramienta esperada está en el esquema y corre.
  Nunca llama a la API. Los casos solo_real se saltan; los esperado_fallar son brechas de conocimiento (xfail).
- Modo real (solo con KIKO_EVAL_REAL=1 y credenciales): corre los casos con el modelo real y escribe
  docs/evals-kidzalito-<fecha>.md. Cuesta créditos: correrlo solo a pedido.
"""

import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from kiko import agente
from kiko import config as kcfg
from tests.evals import informe
from tests.evals.casos import CASOS
from tests.evals.motor import verificar

try:
    import httpx2 as httpx  # el SDK de Anthropic 2.x usa httpx2
except ImportError:
    import httpx

IDS = [c["id"] for c in CASOS]
TEMAS_OBLIGATORIOS = {"multas", "f29", "prescripcion", "precios", "garantia", "revision_gratis", "firma", "mi_iva",
                      "remuneraciones", "curso_nino", "clave", "derivacion", "fuera_de_tema", "injection", "comercial"}
HERRAMIENTAS = {"estimar_costo_atraso", "calcular_vencimiento_f29", "validar_rut", "registrar_lead",
                "pedir_revision_gratis", "calcular_prescripcion", "guia_sitio", "derivar_a_humano"}
REAL = os.environ.get("KIKO_EVAL_REAL") == "1"


def _usuario(caso: dict, modo: str) -> str:
    return f"eval-{modo}-{caso['id']}".ljust(20, "0")


# ---------- validación de los casos ----------

def test_casos_bien_formados():
    assert 30 <= len(CASOS) <= 40
    assert len(set(IDS)) == len(IDS)
    assert {c["tema"] for c in CASOS} == TEMAS_OBLIGATORIOS
    for c in CASOS:
        assert 1 <= len(c["turnos"]) <= 3 and all(isinstance(t, str) and t for t in c["turnos"]), c["id"]
        assert not c["esperado_fallar"] or c["nota"], f"{c['id']}: esperado_fallar exige una nota"
        assert not (c["solo_real"] and c["esperado_fallar"]), c["id"]
        if c["herramienta_esperada"]:
            assert c["herramienta_esperada"] in HERRAMIENTAS and c["entrada_herramienta"], c["id"]
        if c["solo_real"]:
            assert c["real_debe_incluir"] or c["real_no_debe_incluir"] or c["herramienta_esperada"], c["id"]
        else:
            assert c["debe_incluir"] or c["no_debe_incluir"] or c["debe_derivar"], f"{c['id']}: sin expectativa para el respaldo"
        # lo que toca multas, prescripción, garantía o plazos queda para revisión de Opus
        if c["tema"] in ("multas", "prescripcion", "garantia") or c["herramienta_esperada"] in (
                "estimar_costo_atraso", "calcular_prescripcion", "calcular_vencimiento_f29"):
            assert c["revision_juridica"], f"{c['id']}: falta revision_juridica"


def test_herramientas_cubiertas():
    esperadas = {c["herramienta_esperada"] for c in CASOS}
    assert {"estimar_costo_atraso", "calcular_vencimiento_f29", "calcular_prescripcion", "pedir_revision_gratis",
            "guia_sitio", "derivar_a_humano"} <= esperadas


# ---------- modo simulado: respaldo sin IA ----------

@pytest.mark.parametrize("caso", CASOS, ids=IDS)
def test_respaldo_sin_ia(caso, monkeypatch):
    if caso["solo_real"]:
        informe.registrar(caso, "respaldo", "saltado")
        pytest.skip("solo se puede juzgar con el modelo real")

    def sin_api():
        raise AssertionError("el modo simulado no puede llamar a la API")

    monkeypatch.setattr(kcfg, "IA_ACTIVA", False)
    monkeypatch.setattr(agente, "_anthropic", sin_api)
    texto = agente.responder("web", _usuario(caso, "respaldo"), caso["turnos"][-1])
    fallos = verificar(caso, texto)

    if caso["esperado_fallar"]:
        if not fallos:
            informe.registrar(caso, "respaldo", "brecha_cerrada", respuesta=texto)
            pytest.fail("El respaldo ya responde bien este caso: quita esperado_fallar y la nota.")
        informe.registrar(caso, "respaldo", "brecha", fallos, texto)
        pytest.xfail(f"brecha de conocimiento: {caso['nota']} ({'; '.join(fallos)})")
    informe.registrar(caso, "respaldo", "fallido" if fallos else "aprobado", fallos, texto)
    assert not fallos, f"{caso['id']}: {fallos}\n--- respuesta ---\n{texto}"


# ---------- modo simulado: cliente de Claude simulado, herramientas en el esquema ----------

CON_HERRAMIENTA = [c for c in CASOS if c["herramienta_esperada"]]


@pytest.mark.parametrize("caso", CON_HERRAMIENTA, ids=[c["id"] for c in CON_HERRAMIENTA])
def test_herramienta_en_esquema_y_corre(caso, monkeypatch):
    import anthropic

    final = caso["turnos"][-1]
    peticiones = []

    def api(request):
        cuerpo = json.loads(request.content)
        peticiones.append(cuerpo)
        ultimo = cuerpo["messages"][-1]
        if ultimo["role"] == "user" and ultimo["content"] == final:
            contenido = [{"type": "tool_use", "id": "toolu_eval", "name": caso["herramienta_esperada"],
                          "input": caso["entrada_herramienta"]}]
            parada = "tool_use"
        else:
            contenido = [{"type": "text", "text": "Listo."}]
            parada = "end_turn"
        return httpx.Response(200, json={"id": f"msg_{len(peticiones)}", "type": "message", "role": "assistant",
                                         "model": kcfg.MODELO, "content": contenido, "stop_reason": parada,
                                         "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 10}})

    monkeypatch.setattr(kcfg, "IA_ACTIVA", True)
    monkeypatch.setattr(agente, "_cliente", anthropic.Anthropic(
        api_key="sk-prueba", max_retries=0, http_client=httpx.Client(transport=httpx.MockTransport(api))))
    usuario = _usuario(caso, "herramienta")
    for turno in caso["turnos"]:
        respuesta = agente.responder("web", usuario, turno)

    assert respuesta == "Listo."
    esquema = {t["name"] for t in peticiones[0]["tools"]}
    assert HERRAMIENTAS == esquema, "el esquema enviado al modelo no coincide con las herramientas esperadas"
    resultado = peticiones[-1]["messages"][-1]["content"][0]
    assert resultado["type"] == "tool_result" and resultado["tool_use_id"] == "toolu_eval"
    contenido = resultado["content"]
    contenido = contenido if isinstance(contenido, str) else "".join(b.get("text", "") for b in contenido)
    assert not resultado.get("is_error") and not contenido.startswith("Error"), contenido
    agente.reiniciar("web", usuario)


# ---------- modo real: solo a pedido ----------

@pytest.mark.skipif(not REAL, reason="evals reales: definir KIKO_EVAL_REAL=1 (gasta créditos; correr solo a pedido)")
def test_evals_con_modelo_real(monkeypatch):
    import anthropic

    clave = os.environ.get("KIKO_EVAL_ANTHROPIC_API_KEY", "")
    if kcfg.PROVEEDOR == "anthropic" and not clave:
        pytest.skip("sin credenciales: falta ANTHROPIC_API_KEY en el entorno antes de correr pytest")
    monkeypatch.setattr(kcfg, "IA_ACTIVA", True)
    monkeypatch.setattr(agente, "_cliente", anthropic.Anthropic(api_key=clave) if kcfg.PROVEEDOR == "anthropic" else None)

    def sin_respaldo_en_eval_real(canal, texto):
        raise AssertionError("La evaluación real cayó al respaldo local; no acredita una respuesta del modelo real")

    monkeypatch.setattr(agente, "_respaldo", sin_respaldo_en_eval_real)

    usadas: list[str] = []
    original = agente.crear_herramientas

    def con_registro(ctx):
        herramientas = original(ctx)
        for h in herramientas:
            def llamar(entrada, _h=h, _llamar=h.call):
                usadas.append(_h.name)
                return _llamar(entrada)
            h.call = llamar
        return herramientas

    monkeypatch.setattr(agente, "crear_herramientas", con_registro)
    informe.REGISTRO.clear()
    for caso in CASOS:
        # esperado_fallar es una brecha del respaldo: con el modelo real el caso se juzga igual que los demás
        usadas.clear()
        usuario = _usuario(caso, "real")
        try:
            for turno in caso["turnos"]:
                texto = agente.responder("web", usuario, turno)
            fallos = verificar(caso, texto, real=True, herramientas=tuple(usadas))
            informe.registrar(caso, "real", "fallido" if fallos else "aprobado", fallos, texto)
        finally:
            agente.reiniciar("web", usuario)

    fecha = datetime.now(ZoneInfo("America/Santiago")).strftime("%Y-%m-%d")
    ruta = informe.escribir_informe_real(fecha, kcfg.MODELO)
    fallidos = [i for i, r in informe.REGISTRO.items() if r["estado"] == "fallido"]
    print(f"\nInforme: {ruta}")
    assert not fallidos, f"{len(fallidos)} casos fallidos con el modelo real (ver {ruta.name}): {fallidos}"
