"""Revisión de P6, hallazgo 7: los correos del servicio no pueden salir como «Campaña No más abusos» (se decidió el
21-11-2026, con la petición entonces cerrada, y sigue igual con la petición voluntaria desde el 24-11-2026). Decisión
del dueño (21-11-2026): remitente «KickoffIVA <avisos@kickoffiva.cl>» (variable REMITENTE_AVISOS).

Lo usan sin remitente los avisos de prescripción al cliente (app/prescripcion/tramite.py), la carta de oposición
que va al acreedor (app/rutas/abogado.py) y los correos de la petición (app/rutas/firmas.py). La variable antigua
REMITENTE_FIRMAS se lee como respaldo, a menos que todavía nombre la petición «No más abusos» (así quedó en
producción: deploy/GOOGLE-CLOUD.md, tabla de variables).

Integración final: copiada de /home/claude/rev/f-p6/ENTREGA/pruebas/test_hallazgo_7.py y adaptada al nombre nuevo
del campo (`remitente_firmas` pasó a `remitente_avisos`)."""

import dataclasses

import httpx
import pytest

from app import correo
from app.config import Config


def _enviar(monkeypatch, cfg) -> str:
    enviado = {}

    def post(url, **kw):
        enviado.update(kw["json"])
        return httpx.Response(200, json={"id": "x"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(correo, "config", dataclasses.replace(cfg, resend_api_key="re_llave_de_prueba"))
    monkeypatch.setattr(correo.httpx, "post", post)
    correo.enviar("cliente@example.com", "Tu causa de prescripción avanzó", "Hola…")
    return enviado["from"]


@pytest.mark.parametrize("avisos, firmas, esperado", [
    (None, "Campaña No más abusos <firmas@kickoffiva.cl>", "KickoffIVA <avisos@kickoffiva.cl>"),  # valor antiguo de REMITENTE_FIRMAS en producción
    (None, None, "KickoffIVA <avisos@kickoffiva.cl>"),
    ("KickoffIVA <otra@kickoffiva.cl>", "Campaña No más abusos <firmas@kickoffiva.cl>", "KickoffIVA <otra@kickoffiva.cl>"),
    (None, "Ambiente de prueba KickoffIVA <firmas@kickoffiva.cl>", "Ambiente de prueba KickoffIVA <firmas@kickoffiva.cl>"),
])
def test_el_remitente_por_omision_no_es_la_campana_cerrada(monkeypatch, avisos, firmas, esperado):
    for nombre, valor in (("REMITENTE_AVISOS", avisos), ("REMITENTE_FIRMAS", firmas)):
        if valor is None:
            monkeypatch.delenv(nombre, raising=False)
        else:
            monkeypatch.setenv(nombre, valor)
    remitente = _enviar(monkeypatch, Config())
    assert remitente == esperado
    assert "No más abusos" not in remitente and "abusos" not in remitente.lower()


def test_el_codigo_de_acceso_sigue_con_su_propio_remitente():
    assert Config().remitente_acceso == "KickoffIVA <acceso@kickoffiva.cl>"
