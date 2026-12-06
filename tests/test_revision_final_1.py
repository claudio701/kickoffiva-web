"""Hallazgo 1 (revisión i-final): dar de baja a un trabajador lo saca de los meses YA PAGADOS.

`servicio.vigentes` filtra `Trabajador.activo IS TRUE`, y lo usan `liquidaciones()`, `resumen()`, `asiento_del_mes()`,
el libro de remuneraciones, el lote de liquidaciones y el archivo de Previred. La ruta de baja dice «Las liquidaciones
pasadas se conservan», pero desde la baja:
  - el archivo de Previred y el libro de remuneraciones de un mes ya calculado salen SIN ese trabajador (montos menores,
    sin error);
  - si se recalcula ese mes para otra persona, el asiento contable del mes se rehace sin su sueldo.

Corre con el conftest del repositorio (copiar a tests/). Falla hoy.
"""

import uuid

import pytest
from sqlalchemy import select

from app import contabilidad
from app.db import sesion
from app.miva import cuentas
from app.modelos import Asiento
from app.remuneraciones import parametros

OCT = "2026-10"


@pytest.fixture(scope="module", autouse=True)
def indicadores():
    with sesion() as s:
        parametros.cargar_archivo(s)


def _ficha(rut, nombre, sueldo):
    return {"rut": rut, "nombres": nombre, "apellido_paterno": "Prueba", "apellido_materno": "", "sexo": "M",
            "nacionalidad": "0", "fecha_ingreso": "2024-03-01", "fecha_termino": "", "contrato": "indefinido",
            "tipo_trabajador": "0", "afp": "05", "salud": "07", "jornada": "1", "horas_semanales": 42,
            "sueldo_base": sueldo, "gratificacion": "legal", "colacion": 0, "movilizacion": 0,
            "cargas_simples": 0, "cargas_maternales": 0, "cargas_invalidas": 0, "tramo": ""}


MES = {"dias": 30, "horas_extra": 0, "bonos": 0, "otros_no_imponibles": 0, "anticipo": 0, "ausencia": "",
       "ausencia_desde": "", "ausencia_hasta": "", "rima": 0}


@pytest.fixture()
def empresa(cliente, monkeypatch):
    from app.rutas import miva as rutas_miva
    rutas_miva._limite_registro._marcas.clear()
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    cliente.post("/api/auth/register", json={"nombre": "Empleadora", "email": f"h1-{uuid.uuid4().hex[:6]}@example.com",
                                             "password": "clave-segura-1", "consentimiento": {"terminos": True}})
    assert cliente.post("/api/empresas", json={"nombre": "Pyme Uno", "rut": "76.086.428-5"}).status_code == 201
    return cliente


def _gasto_remu(empresa_id: int, periodo: str) -> int:
    """Debe de la cuenta 5.2.02 (Remuneraciones) en los asientos «remu» del período."""
    with sesion() as s:
        total = 0
        for a in s.scalars(select(Asiento).where(Asiento.empresa_id == empresa_id,
                                                 Asiento.periodo_hash == contabilidad.huella_periodo(empresa_id, periodo))):
            if a.origen == "remu":
                total += sum(d for c, d, _ in a.lineas if c == "5.2.02")
        return total


def test_baja_no_cambia_previred_libro_ni_asiento_de_un_mes_ya_pagado(empresa):
    a = empresa.post("/api/remuneraciones/trabajadores", json=_ficha("12.345.678-5", "Ana", 800_000)).json()
    b = empresa.post("/api/remuneraciones/trabajadores", json=_ficha("9.876.543-3", "Beto", 900_000)).json()
    r = empresa.put(f"/api/remuneraciones/mes?periodo={OCT}",
                    json={"items": [dict(MES, trabajador_id=a["id"]), dict(MES, trabajador_id=b["id"])]})
    assert r.status_code == 200 and r.json()["trabajadores"] == 2
    eid = empresa.get("/api/empresa").json()["id"]
    previred_antes = empresa.get(f"/api/remuneraciones/previred?periodo={OCT}").content
    libro_antes = empresa.get(f"/api/remuneraciones/libro?periodo={OCT}&formato=csv").content.decode("utf-8")
    gasto_antes = _gasto_remu(eid, OCT)
    assert previred_antes.count(b"\r\n") == 2 and "Beto" in libro_antes

    # Beto deja la empresa en noviembre: se le da de baja (octubre ya se pagó con él)
    assert empresa.delete(f"/api/remuneraciones/trabajadores/{b['id']}").status_code == 200

    # Octubre no debería cambiar: es un mes ya pagado y declarado en Previred
    previred_despues = empresa.get(f"/api/remuneraciones/previred?periodo={OCT}").content
    libro_despues = empresa.get(f"/api/remuneraciones/libro?periodo={OCT}&formato=csv").content.decode("utf-8")
    # se corrige el bono de Ana en octubre: el asiento del mes se rehace
    empresa.put(f"/api/remuneraciones/mes?periodo={OCT}", json={"items": [dict(MES, trabajador_id=a["id"], bonos=1000)]})
    gasto_despues = _gasto_remu(eid, OCT)

    fallas = []
    if previred_despues.count(b"\r\n") != 2:
        fallas.append(f"Previred de octubre: {previred_antes.count(b'\r\n')} líneas antes, "
                      f"{previred_despues.count(b'\r\n')} después de la baja")
    if "Beto" not in libro_despues:
        fallas.append("el libro de remuneraciones de octubre ya no trae a Beto")
    if gasto_despues < gasto_antes:
        fallas.append(f"asiento de octubre: gasto en remuneraciones {gasto_antes} antes, {gasto_despues} después")
    assert not fallas, "; ".join(fallas)
