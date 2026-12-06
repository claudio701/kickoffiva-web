"""Hallazgo 4 (revisión i-final): el PPM del cierre redondea «al par» (redondeo bancario), no mitad hacia arriba.

`cierre.calcular` hace `(Decimal(base) * tasa / 100).quantize(Decimal(1))`, que usa ROUND_HALF_EVEN (el contexto por
omisión de Decimal). Con 1.000.200 de ventas netas y tasa 0,25 % el PPM es 2.500,5: el cierre dice 2.500. El resto del
sistema redondea mitad hacia arriba (el remanente reajustado en este mismo archivo, las cotizaciones en
remuneraciones/calculo.py: «no el redondeo bancario de Python»). Diferencia de 1 peso en el total a pagar, sin aviso.

Corre con el conftest del repositorio (copiar a tests/). Falla hoy.
"""

import uuid
from datetime import date

from app.db import sesion
from app.miva import carga, cuentas
from app.miva.rcv import Linea


def test_ppm_redondea_mitad_hacia_arriba(cliente, monkeypatch):
    from app.rutas import miva as rutas_miva
    rutas_miva._limite_registro._marcas.clear()
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    assert cliente.post("/api/auth/register", json={
        "nombre": "Pyme Ppm", "email": f"h4-{uuid.uuid4().hex[:6]}@example.com", "password": "clave-segura-1",
        "consentimiento": {"terminos": True}, "empresa": {"nombre": "Pyme Ppm", "rut": "76.086.428-5"}}).status_code == 201
    assert cliente.put("/api/empresa", json={"tasaPpm": 0.25}).status_code == 200
    eid = cliente.get("/api/empresa").json()["id"]
    with sesion() as s:
        carga.cargar(s, eid, "2026-10", "ventas",
                     [Linea(33, "1", date(2026, 10, 3), "76.111.111-6", "Cliente", 0, 1_000_200, 190_038, 1_190_238)],
                     origen="sii")
    r = cliente.get("/api/cierre/actual?periodo=2026-10").json()
    # 1.000.200 × 0,25 / 100 = 2.500,5 → 2.501 (mitad hacia arriba)
    assert r["ppm"] == 2501, f"PPM {r['ppm']} (2.500,5 redondeado al par)"
