"""Respaldo local de Kidzalito: cuando la IA falla (cuota, 429, sin credenciales) responde las preguntas
frecuentes con la base de conocimiento local, con link a la página correcta, o deriva al WhatsApp del equipo."""

import json
from datetime import date

import pytest
from sqlalchemy import select

from app.db import sesion
from app.modelos import Conversacion
from kiko import agente, respaldo
from kiko import config as kcfg

WA = f"https://wa.me/{kcfg.WHATSAPP_HUMANO}"


@pytest.mark.parametrize("pregunta, tema, ruta", [
    ("¿Cuánto cuesta?", "precios", "/#precios"),
    ("cuanto sale el servicio", "precios", "/#precios"),
    ("Me llegó una MULTA del SII 😰", "multa", "/servicios/rebaja-multas/"),
    ("cuánto cuesta rebajar una multa", "multa", "/servicios/rebaja-multas/"),
    ("tengo el F29 atrasado hace 6 meses", "f29_atrasado", "/servicios/regularizacion-f29/"),
    ("no he declarado iva", "f29_atrasado", "/servicios/regularizacion-f29/"),
    ("¿Cuándo vence el F29?", "vencimiento_f29", "/mi-iva"),
    ("me anotaron en el sii y no puedo facturar", "anotacion", "/servicios/levantamiento-anotaciones/"),
    ("tengo una deuda con tesorería", "convenio_tesoreria", "/servicios/convenio-tesoreria/"),
    ("mi deuda de tesoreria prescribe?", "prescripcion", "/revision-gratis"),  # 03-12-2026: sin herramienta en Mi IVA
    ("¿Qué es el IVA?", "que_es_iva", "/mi-iva"),
    ("diferencia entre boleta y factura", "boleta_factura", "/curso"),
    ("quiero registrarme", "registro", "/mi-iva#registro"),
    ("necesito un contador", "plan_contador", "/#precios"),
    ("quiero firmar «No más abusos»", "peticion", "/firma"),  # voluntaria: se explica y se da la página
    ("quiero una revisión gratis", "revision_gratis", "/revision-gratis"),
    ("cómo hago las liquidaciones de sueldo y previred", "remuneraciones", "/#precios"),  # 03-12-2026: solo en el plan
    ("¿les tengo que dar mi clave del SII?", "clave_sii", "/mi-iva"),
    ("¿ustedes son del SII?", "quienes_somos", "/"),
    ("curso para mi hijo", "curso", "/curso"),
])
def test_preguntas_tipicas(pregunta, tema, ruta):
    r = respaldo.buscar(pregunta)
    assert r is not None and r.tema == tema
    assert r.link == kcfg.SITIO + ruta
    texto = respaldo.responder(pregunta)
    assert kcfg.SITIO + ruta in texto and WA in texto
    assert len(texto) < 1200  # respuesta corta


def test_sin_coincidencia_deriva_a_whatsapp():
    for pregunta in ("¿cuál es la capital de Francia?", "asdf qwerty", "   "):
        assert respaldo.buscar(pregunta) is None
        assert WA in respaldo.responder(pregunta)


def test_saludo():
    assert respaldo.buscar("hola") is None
    saludo = respaldo.responder("¡Hola!")  # 22-11-2026: el chat ya no se presenta como Kidzalito
    assert "Kiko, el asistente con IA de Kickoff" in saludo and "Kidzalito" not in saludo  # 06-12-2026: decisión del dueño


def test_normaliza_tildes_y_signos():
    assert respaldo.normalizar("¿Cuánto CUESTA la Revisión?") == "cuanto cuesta la revision"


def test_precios_son_los_publicados():
    texto = respaldo.responder("precios")
    for monto in ("$500.000", "$189.000", "$129.000", "$249.000"):
        assert monto in texto


def test_no_promete_resultados_ni_da_ruts():
    import re
    for tema in respaldo.TEMAS:
        t = respaldo.normalizar(tema.respuesta)
        assert not re.search(r"\b\d{1,2}\.?\d{3}\.?\d{3}-[\dk]\b", tema.respuesta.lower())  # ningún RUT
        assert "te aseguramos" not in t and "seguro que ganas" not in t and "100%" not in tema.respuesta


def test_proximo_vencimiento():
    assert "octubre vence el viernes 20 de noviembre" in respaldo.proximo_vencimiento(date(2026, 11, 9))
    assert "noviembre vence" in respaldo.proximo_vencimiento(date(2026, 11, 25))


def _cliente_con_error(estado: int):
    import anthropic
    try:
        import httpx2 as httpx  # el SDK de Anthropic 2.x usa httpx2
    except ImportError:
        import httpx

    def api(request):
        return httpx.Response(estado, json={"type": "error", "error": {"type": "rate_limit_error" if estado == 429
                                                                       else "api_error", "message": "cuota 0"}})

    return anthropic.Anthropic(api_key="sk-prueba", max_retries=0,
                               http_client=httpx.Client(transport=httpx.MockTransport(api)))


@pytest.mark.parametrize("estado", [429, 500])
def test_agente_usa_respaldo_si_falla_la_api(estado):
    agente._cliente = _cliente_con_error(estado)
    try:
        r = agente.responder("web", "sesionrespaldo12345", "¿Cuánto cuesta rebajar una multa?")
        assert "$189.000" in r and "/servicios/rebaja-multas/" in r
        # el turno de respaldo no se guarda: la IA retoma limpio cuando vuelva
        with sesion() as s:
            assert s.scalar(select(Conversacion).where(
                Conversacion.usuario_hash == agente.usuario_hash("web", "sesionrespaldo12345"))) is None
    finally:
        agente._cliente = None


def test_agente_sin_proveedor_configurado(monkeypatch):
    def falla():
        raise RuntimeError("sin credenciales")
    monkeypatch.setattr(agente, "_anthropic", falla)
    assert WA in agente.responder("whatsapp", "56900000001", "¿cuál es la capital de Francia?")
    r = agente.responder("whatsapp", "56900000001", "quiero firmar la petición")
    assert "Firmar es voluntario" in r and "/firma" in r and "/revision-gratis" in r and "cerrada" not in r


def test_si_el_respaldo_falla_queda_el_mensaje_tecnico(monkeypatch):
    monkeypatch.setattr(agente, "_anthropic", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    monkeypatch.setattr(respaldo, "responder", lambda texto: json.loads("no es json"))
    assert agente.responder("web", "sesionrespaldo99999", "hola") == agente.ERROR_TECNICO
