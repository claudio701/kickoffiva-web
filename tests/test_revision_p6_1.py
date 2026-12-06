"""Hallazgo 1: un argumento inválido del modelo en una herramienta deja en el registro los datos de la persona.

El ejecutor de herramientas del SDK de Anthropic (anthropic.lib.tools._beta_runner) captura la excepción de la
herramienta y la anota con log.exception: la traza encadenada trae el ValidationError de pydantic con el valor
recibido (nombre, RUT, teléfono, resumen). kiko/agente.py no silencia ese registrador. Se prueba de punta a punta
con agente.responder y el SDK real, contra un transporte HTTP simulado (sin red).

Integración final (21-11-2026): copiada de /home/claude/rev/f-p6/ENTREGA/pruebas/test_hallazgo_1.py; con la corrección 1 aplicada, pasa."""

import json
import logging

import anthropic
import httpx2 as httpx  # el SDK 2.x usa httpx2
import pytest

from kiko import agente
from kiko import config as kcfg


def _mensaje(contenido, stop):
    return {"id": "msg_x", "type": "message", "role": "assistant", "model": kcfg.MODELO, "content": contenido,
            "stop_reason": stop, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}


@pytest.fixture()
def api_simulada(monkeypatch):
    def preparar(entrada_herramienta, herramienta="registrar_lead"):
        respuestas = [
            _mensaje([{"type": "tool_use", "id": "toolu_1", "name": herramienta, "input": entrada_herramienta}], "tool_use"),
            _mensaje([{"type": "text", "text": "Listo, te contactamos."}], "end_turn"),
        ]

        def manejar(pedido: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=respuestas.pop(0) if respuestas else respuestas[-1])

        cliente = anthropic.Anthropic(api_key="sk-prueba", max_retries=0,
                                      http_client=httpx.Client(transport=httpx.MockTransport(manejar)))
        monkeypatch.setattr(kcfg, "IA_ACTIVA", True)
        monkeypatch.setattr(kcfg, "PROVEEDOR", "anthropic")
        monkeypatch.setattr(agente, "_cliente", cliente)
    return preparar


def _registrado(caplog):
    formato = logging.Formatter()
    return "\n".join(r.getMessage() + "\n" + (formato.formatException(r.exc_info) if r.exc_info else "")
                     for r in caplog.records)


def test_argumento_de_tipo_errado_no_deja_el_telefono_en_el_registro(api_simulada, caplog):
    # el modelo manda el teléfono como número (pasa con modelos reales de vez en cuando)
    api_simulada({"nombre": "Marta Rojas Pérez", "interes": "rebaja_multa", "resumen": "Multa de $400.000 del SII",
                  "acepta_recordatorios_whatsapp": "si", "telefono": 56911112222})
    with caplog.at_level(logging.INFO):
        r = agente.responder("web", "hallazgo-uno-sesion-0001", "quiero cotizar la rebaja de una multa")
    assert r == "Listo, te contactamos."
    registrado = _registrado(caplog)
    for dato in ("56911112222",):
        assert dato not in registrado, f"{dato!r} quedó en el registro:\n{registrado[-1500:]}"


def test_argumento_faltante_no_deja_nombre_ni_resumen_en_el_registro(api_simulada, caplog):
    # falta un argumento obligatorio (acepta_recordatorios_whatsapp): pydantic muestra la entrada completa
    api_simulada({"nombre": "Marta Rojas Pérez", "interes": "rebaja_multa",
                  "resumen": "RUT 12.345.678-5, debo $4.500.000", "correo": "marta@example.com"})
    with caplog.at_level(logging.INFO):
        agente.responder("web", "hallazgo-uno-sesion-0002", "quiero cotizar")
    registrado = _registrado(caplog)
    for dato in ("Marta", "12.345.678-5", "4.500.000", "marta@example.com"):
        assert dato not in registrado, f"{dato!r} quedó en el registro:\n{registrado[-1500:]}"
