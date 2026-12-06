"""Hallazgo 2: variantes comunes de «te escribo mi clave del SII» que el filtro sin_claves no tapa.

Misma forma que tests/test_seguridad_chat_clave.py (auditoría M-01): la clave no debe llegar al modelo ni quedar en
la conversación guardada. Aquí con frases que la gente escribe de verdad, con RUT y clave juntos, otra palabra para
«contraseña», una «ñ» descompuesta (NFD) y un mensaje partido en dos.

Integración final (21-11-2026): copiada de /home/claude/rev/f-p6/ENTREGA/pruebas/test_hallazgo_2.py; con la corrección 2 aplicada, pasa."""

import hashlib
import unicodedata
from types import SimpleNamespace as NS

import pytest

from kiko import agente
from kiko import config as kcfg

CLAVE = "Tr1buto#2026"


@pytest.fixture()
def modelo(monkeypatch):
    enviados = []

    class Corredor:
        def __init__(self, **kw):
            enviados.append(kw)
            self._hecho = False

        def __iter__(self):
            return self

        def __next__(self):
            if self._hecho:
                raise StopIteration
            self._hecho = True
            return NS(content=[NS(type="text", text="No compartas tu clave por chat.")], stop_reason="end_turn")

        def generate_tool_call_response(self):
            return None

    monkeypatch.setattr(kcfg, "IA_ACTIVA", True)
    monkeypatch.setattr(agente, "_anthropic", lambda: NS(beta=NS(messages=NS(tool_runner=lambda **kw: Corredor(**kw)))))
    return enviados


FRASES = [
    f"Mi clave del SII es la siguiente: {CLAVE}",
    f"mi clave para el SII es {CLAVE}",
    f"la clave de mi empresa es {CLAVE}",
    f"clave sii de 12.345.678-5: {CLAVE}",            # RUT y clave juntos
    f"rut: 12.345.678-5 pass: {CLAVE}",
    f"contraseña sii {CLAVE}",
    f"clave - {CLAVE}",
    unicodedata.normalize("NFD", f"contraseña: {CLAVE}"),  # «ñ» como n + tilde combinada (teclados que mandan NFD)
]


@pytest.mark.parametrize("frase", FRASES)
def test_la_clave_no_llega_al_modelo_ni_a_la_conversacion(modelo, frase):
    sesion = "hallazgo2-" + hashlib.sha256(frase.encode()).hexdigest()[:16]
    agente.reiniciar("web", sesion)
    agente.responder("web", sesion, frase)
    assert CLAVE not in str(modelo[-1]["messages"]), f"la clave llegó al modelo: {frase!r}"
    assert CLAVE not in agente.exportar_historial("web", sesion), f"la clave quedó guardada: {frase!r}"


def test_mensaje_partido_la_clave_sola_en_el_segundo_mensaje(modelo):
    sesion = "hallazgo2-partido-0001"
    agente.reiniciar("web", sesion)
    agente.responder("web", sesion, "te paso mi clave del sii es")
    agente.responder("web", sesion, CLAVE)
    assert CLAVE not in str(modelo[-1]["messages"]), "la clave llegó al modelo en el segundo mensaje"
    assert CLAVE not in agente.exportar_historial("web", sesion), "la clave quedó en la conversación guardada"
