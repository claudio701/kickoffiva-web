"""Hallazgo 6 (revisión i-final): los períodos no tienen rango. `cierre.normalizar_periodo` acepta cualquier año de 4
cifras (0000 a 9999):
  - remuneraciones con 9999-12 o 0000-01: `calculo.ultimo_dia` arma `date(10000, 1, 1)` o `date(0, 1, 1)` y la ruta
    responde 500 (error no controlado en el registro) en vez de 422;
  - el cierre con 9999-12 recorre ~95.000 meses y, si hay remanente, devuelve cada mes en `mesesSinUtm` (≈1 MB por
    solicitud, CPU de la instancia), al alcance de cualquier cuenta.
El informe del remanente (g-remanente §4.6) ya recomendaba acotar el período en app/rutas/miva.py; no se hizo.

Corre con el conftest del repositorio (copiar a tests/). Falla hoy.
"""

import uuid
from datetime import date

from fastapi.testclient import TestClient

from app.db import sesion
from app.miva import carga, cuentas
from app.miva.rcv import Linea


def test_periodos_fuera_de_rango_dan_422_y_no_recorren_milenios(monkeypatch):
    from app.main import app
    from app.rutas import miva as rutas_miva
    rutas_miva._limite_registro._marcas.clear()
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    c = TestClient(app, headers={"Origin": "http://testserver"}, raise_server_exceptions=False)
    assert c.post("/api/auth/register", json={
        "nombre": "Pyme Periodo", "email": f"h6-{uuid.uuid4().hex[:6]}@example.com", "password": "clave-segura-1",
        "consentimiento": {"terminos": True}, "empresa": {"nombre": "Pyme Periodo", "rut": "76.086.428-5"}}).status_code == 201
    eid = c.get("/api/empresa").json()["id"]
    with sesion() as s:  # una compra deja remanente que se arrastra
        carga.cargar(s, eid, "2026-10", "compras",
                     [Linea(33, "1", date(2026, 10, 3), "76.111.111-6", "Proveedor", 0, 1_000_000, 190_000, 1_190_000)],
                     origen="sii")
    fallas = []
    for p in ("9999-12", "0000-01"):
        r = c.get(f"/api/remuneraciones/mes?periodo={p}")
        if r.status_code != 422:
            fallas.append(f"remuneraciones/mes?periodo={p} → {r.status_code}")
    r = c.get("/api/cierre/actual?periodo=9999-12")
    if r.status_code == 200:
        fallas.append(f"cierre 9999-12 → 200 con {len(r.json()['mesesSinUtm'])} meses y {len(r.content)} bytes")
    assert not fallas, "; ".join(fallas)
