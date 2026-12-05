"""Proveedores externos. Kiko puede usar Claude por la API de Anthropic, por Google Cloud (operado por Anthropic) o
por Vertex AI. El correo sale por Resend: de un envío fallido queda en el registro solo el código de respuesta."""

import dataclasses
import logging

import httpx
import pytest

from app import correo
from kiko import agente
from kiko import config as kcfg


def _con_proveedor(monkeypatch, proveedor):
    monkeypatch.setattr(kcfg, "PROVEEDOR", proveedor)
    monkeypatch.setattr(kcfg, "VERTEX_PROYECTO", "kickoffiva-prod")
    monkeypatch.setenv("ANTHROPIC_GOOGLE_CLOUD_PROJECT", "kickoffiva-prod")
    monkeypatch.setenv("ANTHROPIC_GOOGLE_CLOUD_WORKSPACE_ID", "wrkspc_prueba")
    monkeypatch.setattr(agente, "_cliente", None)


def test_anthropic_usa_respaldo_en_servidor(monkeypatch):
    _con_proveedor(monkeypatch, "anthropic")
    assert type(agente._anthropic()).__name__ == "Anthropic"
    assert agente._opciones_respaldo() == {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    monkeypatch.setattr(agente, "_cliente", None)


def test_vertex_usa_middleware(monkeypatch):
    _con_proveedor(monkeypatch, "vertex")
    import anthropic
    monkeypatch.setattr(anthropic, "AnthropicVertex", lambda **kw: kw)
    kw = agente._anthropic()
    assert kw["project_id"] == "kickoffiva-prod" and kw["region"] == "global"
    assert type(kw["middleware"][0]).__name__ == "BetaRefusalFallbackMiddleware"
    assert agente._opciones_respaldo() == {}  # Vertex rechaza el parámetro fallbacks
    monkeypatch.setattr(agente, "_cliente", None)


def test_google_cloud(monkeypatch):
    _con_proveedor(monkeypatch, "google_cloud")
    import anthropic
    monkeypatch.setattr(anthropic, "AnthropicGoogleCloud", lambda **kw: "cliente-gc")
    assert agente._anthropic() == "cliente-gc"
    assert agente._opciones_respaldo()["fallbacks"] == "default"
    monkeypatch.setattr(agente, "_cliente", None)


# ---------- correo (Resend) ----------

PARA, ASUNTO, TEXTO = "ana.perez@example.com", "Tu código es 482913", "Hola Ana Pérez: tu código de ingreso es 482913."


def test_correo_error_de_resend_deja_solo_el_codigo_de_respuesta(monkeypatch, caplog):
    enviado = {}

    def post(url, **kw):
        enviado.update(kw["json"])
        # el proveedor repite en su respuesta parte de lo enviado
        cuerpo = '{"name":"validation_error","message":"Invalid `to` field: ana.perez@example.com (Tu código es 482913)"}'
        return httpx.Response(422, text=cuerpo, request=httpx.Request("POST", url))

    monkeypatch.setattr(correo, "config", dataclasses.replace(correo.config, resend_api_key="re_llave_de_prueba"))
    monkeypatch.setattr(correo.httpx, "post", post)
    with caplog.at_level(logging.DEBUG), pytest.raises(correo.CorreoNoEnviado) as error:
        correo.enviar(PARA, ASUNTO, TEXTO)
    assert enviado["to"] == [PARA] and enviado["subject"] == ASUNTO and enviado["text"] == TEXTO
    assert str(error.value) == "Resend 422"
    assert [r.getMessage() for r in caplog.records if r.name == "kickoffiva.correo"] == ["Resend respondió 422"]
    for dato in (PARA, "ana.perez", "482913", "Ana Pérez", "validation_error", "Invalid", "re_llave_de_prueba"):
        assert dato not in caplog.text, dato


def test_correo_sin_llave_en_cloud_run_no_escribe_el_correo_en_el_registro(monkeypatch, caplog):
    assert correo.config.resend_api_key == "" and not correo.config.produccion  # entorno de pruebas
    for variable in ("K_SERVICE", "CLOUD_RUN_JOB"):
        monkeypatch.delenv("K_SERVICE", raising=False)
        monkeypatch.delenv("CLOUD_RUN_JOB", raising=False)
        monkeypatch.setenv(variable, "kickoffiva-app")
        with caplog.at_level(logging.DEBUG), pytest.raises(correo.CorreoNoEnviado):
            correo.enviar(PARA, ASUNTO, TEXTO)
    assert not [r for r in caplog.records if r.name == "kickoffiva.correo"]
    for dato in (PARA, "482913", "Ana Pérez"):
        assert dato not in caplog.text, dato
    # fuera de Cloud Run y sin llave (computador de desarrollo) el correo va a la consola, para poder probar
    monkeypatch.delenv("K_SERVICE", raising=False)
    monkeypatch.delenv("CLOUD_RUN_JOB", raising=False)
    with caplog.at_level(logging.DEBUG):
        correo.enviar(PARA, ASUNTO, TEXTO)
    assert "[desarrollo] correo NO enviado" in caplog.text and "482913" in caplog.text
