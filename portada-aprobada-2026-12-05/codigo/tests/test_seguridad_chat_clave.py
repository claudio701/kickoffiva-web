"""Auditoría 21-11-2026, hallazgo M-01: una clave escrita en el chat no viaja al proveedor de IA ni se guarda."""

from types import SimpleNamespace as NS

from kiko import agente
from kiko import config as kcfg


def test_la_clave_no_llega_al_modelo_ni_a_la_conversacion(monkeypatch):
    enviado = {}

    class Corredor:
        def __init__(self, **kw):
            enviado.update(kw)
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
    sesion = "c" * 32
    agente.reiniciar("web", sesion)
    agente.responder("web", sesion, "mi rut es 12.345.678-5 y mi clave del sii es Tr1buto#2026")
    assert "Tr1buto#2026" not in str(enviado["messages"])
    assert "[clave omitida]" in str(enviado["messages"])
    assert "no la repitas" in str(enviado["system"]).lower()
    assert "Tr1buto#2026" not in agente.exportar_historial("web", sesion)
