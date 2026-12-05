"""Hallazgo 8: la revisión gratis guarda el contacto (y avisa al equipo) antes de guardar el consentimiento, en otra
transacción. Si el consentimiento no se guarda, queda la solicitud con nombre, RUT y caso, sin la prueba de la
autorización que exige la Ley 21.719, y la persona recibe un 500 que la invita a reintentar (contacto repetido).

Mismo orden en `pedir_revision_gratis` del asistente (kiko/herramientas.py:262-278).

Integración final (21-11-2026): copiada de /home/claude/rev/f-p6/ENTREGA/pruebas/test_hallazgo_8.py; con la corrección 8 aplicada, pasa."""

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import consentimientos
from app.db import sesion
from app.modelos import Contacto
from app.rutas import revision as rv
from kiko.herramientas import Contexto, crear_herramientas

BUENA = {"nombre": "Rosa Díaz", "rut": "11.111.111-1", "email": "hallazgo8@example.com", "telefono": "+56 9 1234 5678",
         "que_pasa": "Me llegó una multa", "mandato": False, "acepta": True}


def _contactos():
    with sesion() as s:
        return s.scalar(select(func.count()).select_from(Contacto))


@pytest.fixture()
def consentimiento_que_falla(monkeypatch):
    def falla(*a, **k):
        raise RuntimeError("la base rechazó la fila de consentimientos")
    monkeypatch.setattr(consentimientos, "registrar", falla)


def test_formulario_no_deja_contacto_sin_consentimiento(consentimiento_que_falla):
    from app.main import app

    rv._limite._marcas.clear()
    cliente = TestClient(app, headers={"Origin": "http://testserver"}, raise_server_exceptions=False)
    antes = _contactos()
    r = cliente.post("/api/revision", json=BUENA)
    assert r.status_code == 500
    assert _contactos() == antes, "quedó la solicitud guardada sin su consentimiento"


def test_asistente_no_deja_contacto_sin_consentimiento(consentimiento_que_falla):
    h = {t.name: t for t in crear_herramientas(Contexto("web", "sesion-hallazgo8-0001", ""))}
    antes = _contactos()
    with pytest.raises(Exception):
        h["pedir_revision_gratis"].call({"nombre": "Rosa Díaz", "rut": "11.111.111-1", "correo": "h8b@example.com",
                                         "que_pasa": "Multa", "acepta_revision": "si"})
    assert _contactos() == antes, "quedó la solicitud guardada sin su consentimiento"
