"""Hallazgo 4: con tres respuestas simultáneas a la misma persona, una se pierde sin aviso a nadie.

`_guardar` reintenta UNA vez. Si la tercera instancia recarga la fila justo antes de que la segunda escriba su
reintento, su propio reintento tampoco calza y el turno se abandona (solo queda un aviso en el registro). La
persona recibió esa respuesta, pero el modelo ya no la ve en el turno siguiente.

Se arma el orden exacto con un gancho en `agente._fila` (determinista, sin hilos). Lo mismo pasa con hilos o
procesos reales; ver ENTREGA/salidas/06_pg_procesos.txt.

Integración final (21-11-2026): copiada de /home/claude/rev/f-p6/ENTREGA/pruebas/test_hallazgo_4.py; con la corrección 4 aplicada, pasa."""

import pytest
from sqlalchemy import text

from app.db import sesion
from kiko import agente


def _u(t):
    return {"role": "user", "content": t}


def _a(t):
    return {"role": "assistant", "content": [{"type": "text", "text": t}]}


def _textos(ms):
    return [m["content"] if isinstance(m["content"], str) else m["content"][0]["text"] for m in ms]


@pytest.fixture()
def conv():
    canal, uh = "web", agente.usuario_hash("web", "hallazgo-cuatro-tres-a-la-vez")
    with sesion() as s:
        s.execute(text("DELETE FROM conversaciones WHERE canal = :c AND usuario_hash = :u"), {"c": canal, "u": uh})
    yield canal, uh
    with sesion() as s:
        s.execute(text("DELETE FROM conversaciones WHERE canal = :c AND usuario_hash = :u"), {"c": canal, "u": uh})


def test_tres_respuestas_simultaneas_quedan_las_tres(conv, monkeypatch):
    agente._guardar(*conv, [], [_u("hola"), _a("¡Hola!")], None, None)
    leido = agente._cargar(*conv)  # las tres instancias leen lo mismo (versión 0)
    agente._guardar(*conv, leido[0], [_u("pregunta A"), _a("respuesta A")], leido[1], leido[2])  # A gana

    fila_original = agente._fila
    hecho = []

    def fila_con_b_en_medio(canal, uh):
        f = fila_original(canal, uh)  # C recarga (versión 1)...
        if not hecho:
            hecho.append(1)
            # ...y justo entonces B, que también leyó la versión 0, falla, recarga y escribe la versión 2
            agente._guardar(*conv, leido[0], [_u("pregunta B"), _a("respuesta B")], leido[1], leido[2])
        return f

    monkeypatch.setattr(agente, "_fila", fila_con_b_en_medio)
    agente._guardar(*conv, leido[0], [_u("pregunta C"), _a("respuesta C")], leido[1], leido[2])  # C
    monkeypatch.setattr(agente, "_fila", fila_original)

    guardado = _textos(agente._cargar(*conv)[0])
    for t in ("respuesta A", "respuesta B", "respuesta C"):
        assert t in guardado, f"se perdió «{t}»: quedó {guardado}"
