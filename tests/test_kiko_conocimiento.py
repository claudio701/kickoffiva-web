"""Bandera KIKO_IA_ACTIVA (apagada -> respaldo; encendida -> agente con API simulada; textos del sitio) y fuente
única de conocimiento (respaldo, FAQ de la portada y prompt leen de kiko/conocimiento.py)."""

import re

import pytest
from fastapi.testclient import TestClient

from app.config import _ia_activa
from app.main import app
from app.rutas import paginas
from kiko import agente, conocimiento, respaldo
from kiko import config as kcfg

try:
    import httpx2 as httpx_  # el SDK de Anthropic 2.x usa httpx2
except ImportError:
    import httpx as httpx_

import anthropic


def _cliente(estado: int, cuerpo: dict):
    llamadas = []

    def api(request):
        llamadas.append(request)
        return httpx_.Response(estado, json=cuerpo)

    c = anthropic.Anthropic(api_key="sk-prueba", max_retries=0, http_client=httpx_.Client(transport=httpx_.MockTransport(api)))
    return c, llamadas


# Huella de kiko.conocimiento.FAQ tomada de la versión publicada, antes del cifrado total (21-11-2026), con el único
# cambio aprobado por el dueño el 26-11-2026: «Con tu empresa conectada al SII,» en la respuesta del día 28 (B1).
# (La huella anterior era 28804030b5ace081c0c6ee5dae588ff0dde66df0c693611d99e302258f8e6559.)
# decisión del dueño 03-12-2026: sin Mandatario Digital en la primera versión; la respuesta de «¿Tengo que darles mi clave
# del SII?» pasó al texto de cumplimiento del flujo con clave (huella anterior: b7614844…caad2992e)
HUELLA_FAQ = "f8f221f977289c9e1e869a3527df0c30115999aeb05eb9044a101e61c145e11c"
TEXTO_APAGADA = "escríbele al asistente y te conectamos con el equipo por WhatsApp"
TEXTO_ACTIVA = "te responde aquí mismo, en el chat"


# ---------- bandera ----------

@pytest.mark.parametrize("valor, credencial, esperado", [
    ("false", "sk-x", False), ("0", "sk-x", False), ("NO", "sk-x", False), ("off", "sk-x", False),
    ("true", "", True), ("1", "", True), ("", "sk-x", True), ("", "", False),
])
def test_bandera_por_defecto_y_explicita(monkeypatch, valor, credencial, esperado):
    monkeypatch.setenv("KIKO_IA_ACTIVA", valor)
    monkeypatch.setenv("ANTHROPIC_API_KEY", credencial)
    assert _ia_activa("anthropic") is esperado


def test_bandera_segun_proveedor(monkeypatch):
    monkeypatch.delenv("KIKO_IA_ACTIVA", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.setenv("VERTEX_PROYECTO", "")
    assert _ia_activa("vertex") is False
    monkeypatch.setenv("VERTEX_PROYECTO", "kickoffiva-prod")
    assert _ia_activa("vertex") is True
    monkeypatch.delenv("ANTHROPIC_GOOGLE_CLOUD_PROJECT", raising=False)
    assert _ia_activa("google_cloud") is False


def test_modelo_por_defecto_es_sonnet(monkeypatch):
    monkeypatch.delenv("KIKO_MODELO", raising=False)
    from app.config import Config
    assert Config().kiko_modelo == "claude-sonnet-5-5"


def test_apagada_va_directo_al_respaldo(monkeypatch):
    monkeypatch.setattr(kcfg, "IA_ACTIVA", False)

    def no_debe_llamarse():
        raise AssertionError("con la IA apagada no se debe crear el cliente de la API")
    monkeypatch.setattr(agente, "_anthropic", no_debe_llamarse)
    r = agente.responder("web", "sesionapagada123456", "¿Cuánto cuesta rebajar una multa?")
    assert conocimiento.PRECIOS["rebaja_multa"] in r and "/servicios/rebaja-multas/" in r


def test_encendida_usa_el_agente_con_api_simulada(monkeypatch):
    monkeypatch.setattr(kcfg, "IA_ACTIVA", True)
    cliente, llamadas = _cliente(200, {
        "id": "msg_1", "type": "message", "role": "assistant", "model": kcfg.MODELO, "stop_reason": "end_turn",
        "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1},
        "content": [{"type": "text", "text": "Respuesta de la IA simulada"}]})
    monkeypatch.setattr(agente, "_cliente", cliente)
    r = agente.responder("web", "sesionencendida12345", "¿Cuánto cuesta rebajar una multa?")
    assert llamadas and r == "Respuesta de la IA simulada"


def test_encendida_con_api_caida_igual_usa_respaldo(monkeypatch):
    monkeypatch.setattr(kcfg, "IA_ACTIVA", True)
    cliente, _ = _cliente(500, {"type": "error", "error": {"type": "api_error", "message": "cuota 0"}})
    monkeypatch.setattr(agente, "_cliente", cliente)
    assert "$189.000" in agente.responder("web", "sesioncaida1234567", "¿Cuánto cuesta rebajar una multa?")


@pytest.mark.parametrize("activa", [False, True])
def test_textos_del_sitio_siguen_la_bandera(monkeypatch, activa):
    """22-11-2026: el chat se invita solo desde la portada; el curso (para niños) ya no lo ofrece. Textos aprobados por
    el dueño el 03-12-2026: el cierre de la portada ya no cambia con la bandera (revisión gratis y WhatsApp) y no
    invita al chat con los textos de antes."""
    monkeypatch.setattr(kcfg, "IA_ACTIVA", activa)
    html = TestClient(app).get("/").text.replace("&nbsp;", " ")
    assert "Pide tu revisión gratis registrándote, o escríbenos al WhatsApp +56 9 9001 4371" in html
    assert TEXTO_ACTIVA not in html and TEXTO_APAGADA not in html
    curso = TestClient(app).get("/curso").text
    assert TEXTO_ACTIVA not in curso and "kiko-widget.js" not in curso and "data-abrir-" not in curso


# ---------- fuente única ----------

def test_faq_de_la_portada_es_la_del_modulo():
    assert paginas.FAQ is conocimiento.FAQ


def test_respaldo_usa_los_valores_del_modulo(monkeypatch):
    monkeypatch.setitem(conocimiento.VALORES, "precio_multa", "$111.111")
    monkeypatch.setitem(conocimiento.VALORES, "garantia_pct", 77)
    assert "$111.111" in respaldo.responder("¿cuánto cuesta rebajar una multa?")
    assert "77% de lo que pagaste por el levantamiento" in respaldo.responder("me anotaron en el sii y no puedo facturar")


def test_prompt_lee_los_valores_del_modulo(monkeypatch):
    monkeypatch.setitem(conocimiento.VALORES, "precio_f29", "$222.222")
    assert "$222.222" in conocimiento.prompt_sistema()
    base = agente.PROMPT_BASE
    for monto in conocimiento.PRECIOS.values():
        assert monto in base
    assert "{{" not in base


def test_las_tres_fuentes_coinciden_en_precios_y_garantia():
    prompt = conocimiento.prompt_sistema()
    precios = respaldo.responder("precios")
    g = conocimiento.GARANTIA
    faq = " ".join(p["pregunta"] + p["respuesta"] for p in conocimiento.FAQ)
    for monto in conocimiento.PRECIOS.values():
        assert monto in prompt and monto in precios
    assert f"{g['porcentaje_fee']}%" in prompt and f"{g['dias_habiles']} días hábiles" in prompt
    assert f"{g['porcentaje_fee']}%" in faq and f"{g['dias_habiles']} días hábiles" in faq
    assert f"{g['porcentaje_fee']}%" in respaldo.responder("garantía de la anotación, me anotaron")


def test_la_garantia_se_dice_como_en_la_portada_sin_la_palabra_fee():
    """La portada dice «Te devolvemos el 50% de lo que pagaste por el levantamiento»: el asistente usa esa forma."""
    forma = f"el {conocimiento.GARANTIA['porcentaje_fee']}% de lo que pagaste por el levantamiento"
    faq = next(p["respuesta"] for p in conocimiento.FAQ if "anotación" in p["pregunta"])
    assert forma in faq  # texto publicado, sin cambios
    prompt = conocimiento.prompt_sistema()
    assert prompt.count(forma) == 2
    for pregunta in ("me anotaron en el sii y no puedo facturar", "¿cuál es la garantía del levantamiento de anotaciones?"):
        assert forma in respaldo.responder(pregunta)
    sin_fee = re.compile(r"\bfee\b", re.IGNORECASE)
    assert not sin_fee.search(prompt)
    assert not any(sin_fee.search(t.respuesta) for t in respaldo.TEMAS)
    assert not any(sin_fee.search(g["que_es"] + g["paso_siguiente"]) for g in conocimiento.GUIA_SITIO.values())


def test_las_preguntas_frecuentes_publicadas_no_cambiaron():
    """«Texto publicado: no modificar sin aprobación». Huella de las 7 preguntas y respuestas tal como estaban."""
    import hashlib
    import json

    assert len(conocimiento.FAQ) == 7
    huella = hashlib.sha256(json.dumps(conocimiento.FAQ, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    assert huella == HUELLA_FAQ
