"""Hallazgo 3 (revisión i-final): `python -m app.admin abogado CORREO` da el rol a una cuenta cuyo correo nadie
verificó, y esa cuenta pasa a ver la bandeja con TODOS los casos de prescripción (nombre, RUT, deudas de cada cliente).

El registro con contraseña (y el registro por celular, que anota el correo solo como contacto) no verifica el correo.
Quien se registre primero con el correo de un abogado que todavía no tiene cuenta queda con esa fila; si Kickoff corre
la orden sin la confirmación manual que pide el docstring, el rol cae en la cuenta del intruso. El código podría
exigir la prueba que ya existe (`email_verificado`, que deja el ingreso con código al correo) y no lo hace.

Corre con el conftest del repositorio (copiar a tests/). Falla hoy.
"""

import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app import admin
from app.miva import cuentas
from app.prescripcion import tramite

HOY = date(2026, 11, 8)
DEUDA_TGR = {"periodo": "2021-03", "tipoImpuesto": "IVA (F29)", "folio": "998877", "fechaVencimiento": "2021-04-20"}


@pytest.fixture()
def entorno(monkeypatch):
    from app.rutas import miva as rutas_miva
    from app.rutas import prescripcion as rutas_presc
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    monkeypatch.setattr(rutas_presc, "hoy", lambda: HOY)
    monkeypatch.setattr(tramite, "hoy", lambda: HOY)
    monkeypatch.setattr(tramite.correo, "enviar", lambda *a, **k: None)
    rutas_miva._limite_registro._marcas.clear()
    rutas_presc._limite._marcas.clear()
    correo_abogado = f"abogada-{uuid.uuid4().hex[:6]}@kickoff.cl"
    monkeypatch.setenv("ABOGADOS_KICKOFF", correo_abogado)
    return correo_abogado


def test_el_rol_de_abogado_no_cae_en_una_cuenta_con_el_correo_sin_verificar(entorno):
    from app.main import app
    correo_abogado = entorno
    # un cliente cualquiera con un caso en la bandeja
    cliente = TestClient(app, headers={"Origin": "http://testserver"})
    assert cliente.post("/api/auth/register", json={"nombre": "Cliente Real", "email": f"c-{uuid.uuid4().hex[:6]}@example.com",
                                                    "password": "clave-segura-1",
                                                    "consentimiento": {"terminos": True}}).status_code == 201
    assert cliente.post("/api/prescripcion/diagnosticos", json={
        "categoria": "tesoreria", "deudas": [DEUDA_TGR],
        "persona": {"nombre": "Cliente Real Uno", "rut": "12.345.678-5"}}).status_code == 201

    # el intruso se registra antes que la abogada, con el correo de ella (nadie lo verifica)
    intruso = TestClient(app, headers={"Origin": "http://testserver"})
    assert intruso.post("/api/auth/register", json={"nombre": "Intruso", "email": correo_abogado,
                                                    "password": "clave-del-intruso",
                                                    "consentimiento": {"terminos": True}}).status_code == 201
    assert intruso.get("/api/abogado/causas").status_code == 403  # el correo solo no basta (bien)

    # Kickoff corre la orden con el correo de su abogada: la orden no exige que el correo esté verificado
    try:
        asignado = admin.rol_abogado(correo_abogado)
    except Exception:  # noqa: BLE001 - negarse con un error también es no asignar
        asignado = False
    bandeja = intruso.get("/api/abogado/causas")
    assert not (asignado and bandeja.status_code == 200), (
        "el rol de abogado quedó en una cuenta cuyo correo nadie verificó; esa cuenta ve "
        f"{len(bandeja.json().get('causas', []))} casos con nombre y RUT de clientes")
