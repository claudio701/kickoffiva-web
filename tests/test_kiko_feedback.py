"""Feedback «me sirvió / no me sirvió» del chat: validación, origen, límite de uso, nada de datos personales y resumen admin.

Desde el cierre de los defectos 13 y 14 del 18-11: un voto solo vale si la sesión recibió antes una respuesta del
chat (uno por respuesta), y el motivo se elige de una lista (no se guarda texto libre).

Con el cifrado total el motivo ya no es una columna: va dentro del sobre de la fila (`motivo_cifrado`), que se sella
siempre, con motivo o sin él. `f.motivo` se lee igual que antes, pero no se puede usar en una consulta.
"""

from datetime import timezone

import pytest
from sqlalchemy import delete, select, text

from app import admin
from app.db import sesion
from app.modelos import FeedbackChat, MensajeProcesado
from app.rutas import kiko as rk
from app.seguridad import LimiteMemoria

SESION = "abcdef1234567890ABCD"


@pytest.fixture(autouse=True)
def limpio(monkeypatch):
    monkeypatch.setattr(rk, "_limite_feedback", LimiteMemoria(maximo=20, ventana_seg=300))
    monkeypatch.setattr(rk, "_limite_chat", LimiteMemoria(maximo=100, ventana_seg=300))
    monkeypatch.setattr(rk.agente, "responder", lambda canal, usuario, texto, nombre="": f"eco: {texto}")
    with sesion() as s:
        s.execute(delete(FeedbackChat))
        s.execute(delete(MensajeProcesado).where(MensajeProcesado.id_hash.in_(rk._huellas_respuestas(SESION))))


def _conversar(cliente, veces=1):
    """La sesión recibe `veces` respuestas reales del chat (agente simulado): recién entonces puede votar."""
    for _ in range(veces):
        assert cliente.post("/api/chat", json={"sesion": SESION, "mensaje": "consulta"}).status_code == 200


def _filas():
    with sesion() as s:
        return list(s.scalars(select(FeedbackChat).order_by(FeedbackChat.id)))


def test_422_sesion_invalida_o_campos_de_mas(cliente):
    assert cliente.post("/api/chat/feedback", json={"sesion": "x", "util": True}).status_code == 422
    assert cliente.post("/api/chat/feedback", json={"sesion": SESION}).status_code == 422
    assert cliente.post("/api/chat/feedback", json={"sesion": SESION, "util": "quizás"}).status_code == 422
    # solo {sesion, util, motivo?}: nada del texto de la conversación
    assert cliente.post("/api/chat/feedback", json={"sesion": SESION, "util": True, "mensaje": "mi RUT es 1"}).status_code == 422
    assert cliente.post("/api/chat/feedback", json={"sesion": SESION, "util": True, "motivo": "x" * 201}).status_code == 422
    assert _filas() == []


def test_403_origen_ajeno(cliente):
    r = cliente.post("/api/chat/feedback", json={"sesion": SESION, "util": True}, headers={"Origin": "https://malo.example"})
    assert r.status_code == 403
    assert _filas() == []


def test_200_guarda_voto(cliente):
    _conversar(cliente, 2)
    assert cliente.post("/api/chat/feedback", json={"sesion": SESION, "util": True}).json() == {"ok": True}
    assert cliente.post("/api/chat/feedback", json={"sesion": SESION, "util": False, "motivo": "no_entendi"}).status_code == 200
    a, b = _filas()
    assert (a.util, a.motivo) == (True, None)
    assert (b.util, b.motivo) == (False, "no_entendi")
    assert a.respuesta_id != b.respuesta_id and a.respuesta_id.split("-")[0] == b.respuesta_id.split("-")[0]
    assert a.creado is not None


def test_el_voto_se_sella_siempre_con_motivo_o_sin_el(cliente):
    _conversar(cliente, 3)
    for cuerpo in ({"util": True}, {"util": False}, {"util": False, "motivo": "no_respondio"}):
        assert cliente.post("/api/chat/feedback", json={"sesion": SESION, **cuerpo}).status_code == 200
    sin_motivo, negativo_sin_motivo, con_motivo = _filas()
    assert [f.abrir() for f in (sin_motivo, negativo_sin_motivo, con_motivo)] == [
        {"motivo": None}, {"motivo": None}, {"motivo": "no_respondio"}]
    with sesion() as s:
        crudas = s.execute(text("SELECT util, sello, version, motivo_cifrado FROM feedback_chat ORDER BY id")).all()
    # las tres filas tienen sobre, sello propio y el mismo largo: por la base no se sabe cuál trae motivo
    assert all(f.motivo_cifrado.startswith("v2.") and len(f.sello) == 22 and f.version == 1 for f in crudas)
    assert len({f.sello for f in crudas}) == 3 and len({len(f.motivo_cifrado) for f in crudas}) == 1
    assert len({f.motivo_cifrado for f in crudas}) == 3
    # el motivo no es una columna: usarlo en una consulta es un error, no un resultado vacío
    with pytest.raises(TypeError):
        select(FeedbackChat).where(FeedbackChat.motivo == "no_respondio")
    with pytest.raises(TypeError):
        select(FeedbackChat).where(FeedbackChat.motivo.is_not(None))


def test_no_guarda_datos_personales(cliente):
    _conversar(cliente, 2)
    # texto libre: se rechaza entero y no queda nada (antes se guardaba «limpio», pero legible por SQL)
    r = cliente.post("/api/chat/feedback", json={
        "sesion": SESION, "util": False,
        "motivo": "escríbanme a juan@correo.cl o al +56 9 1234 5678, mi RUT 12.345.678-9\nrol 1234-2020"})
    assert r.status_code == 422 and "lista" in r.json()["error"]
    assert _filas() == []
    assert cliente.post("/api/chat/feedback", json={"sesion": SESION, "util": False, "motivo": "otro"}).status_code == 200
    (f,) = _filas()
    todo = " ".join(str(getattr(f, c.name)) for c in FeedbackChat.__table__.columns)
    for dato in ("juan", "correo.cl", "5678", "12.345", "1234-2020", SESION):
        assert dato not in todo
    assert f.motivo == "otro" and f.motivo in rk.MOTIVOS
    # la tabla no tiene columnas para sesión, IP ni conversación, y el motivo ya no se lee en la base: va en el sobre
    assert {c.name for c in FeedbackChat.__table__.columns} == {"id", "util", "sello", "version", "motivo_cifrado",
                                                                "respuesta_id", "creado"}
    assert f.motivo_cifrado.startswith("v2.") and f.abrir() == {"motivo": "otro"}
    assert cliente.post("/api/chat/feedback", json={"sesion": SESION, "util": False, "motivo": "no_respondio"}).status_code == 200
    with sesion() as s:
        crudo = " ".join(str(v) for fila in s.execute(text("SELECT * FROM feedback_chat")).all() for v in fila)
    for clave in ("no_respondio", "No respondió"):
        assert clave not in crudo


def test_sanear_motivo():
    assert rk.sanear_motivo(None) is None and rk.sanear_motivo("  \n\t ") is None
    assert rk.sanear_motivo("a\x00b\x07c") == "a b c"
    assert len(rk.sanear_motivo("palabra " * 50)) <= 120


def test_429_limite_por_ip(cliente, monkeypatch):
    _conversar(cliente, 5)
    monkeypatch.setattr(rk, "_limite_feedback", LimiteMemoria(maximo=3, ventana_seg=300))
    codigos = [cliente.post("/api/chat/feedback", json={"sesion": SESION, "util": True}).status_code for _ in range(5)]
    assert codigos == [200, 200, 200, 429, 429]
    assert len(_filas()) == 3


def test_limite_de_votos_por_sesion(cliente, monkeypatch):
    _conversar(cliente, 3)
    monkeypatch.setattr(rk, "_MAX_VOTOS_POR_SESION", 2)
    codigos = [cliente.post("/api/chat/feedback", json={"sesion": SESION, "util": True}).status_code for _ in range(3)]
    assert codigos == [200, 200, 429]


def test_vista_admin_resume(cliente, capsys):
    """Depende de `admin.resumen_feedback` (app/admin.py, paquete P7): lee las últimas filas por `id` descendente,
    las abre y se queda con las que traen motivo. El formato de salida es el de siempre."""
    vacio = admin.resumen_feedback()
    assert vacio == {"util": 0, "no_util": 0, "total": 0, "porcentaje_util": None, "ultimos_motivos": []}
    _conversar(cliente, 5)
    cliente.post("/api/chat/feedback", json={"sesion": SESION, "util": True})
    cliente.post("/api/chat/feedback", json={"sesion": SESION, "util": False, "motivo": "muy_larga"})
    cliente.post("/api/chat/feedback", json={"sesion": SESION, "util": False, "motivo": "no_respondio"})
    cliente.post("/api/chat/feedback", json={"sesion": SESION, "util": True})   # los últimos dos, sin motivo:
    cliente.post("/api/chat/feedback", json={"sesion": SESION, "util": False})  # no cuentan como «con comentario»
    r = admin.resumen_feedback()
    assert set(r) == {"util", "no_util", "total", "porcentaje_util", "ultimos_motivos"}
    assert (r["util"], r["no_util"], r["total"], r["porcentaje_util"]) == (2, 3, 5, 40.0)
    creado = _filas()[0].creado  # el día se da en UTC en los dos motores (PostgreSQL entrega la zona de la sesión)
    hoy = (creado.astimezone(timezone.utc) if creado.tzinfo else creado).date().isoformat()
    assert r["ultimos_motivos"] == [{"fecha": hoy, "util": False, "motivo": "no_respondio"},
                                    {"fecha": hoy, "util": False, "motivo": "muy_larga"}]  # el más reciente primero
    assert [m["motivo"] for m in admin.resumen_feedback(ultimos=1)["ultimos_motivos"]] == ["no_respondio"]
    admin.main(["feedback-chat"])
    salida = capsys.readouterr().out
    # Solo se exige la línea de totales: el diseño (c.8) deja los motivos fuera de la salida del trabajo, salvo
    # que se pidan en una terminal interactiva; eso lo decide app/admin.py (P7).
    assert "2 me sirvió, 3 no me sirvió" in salida
