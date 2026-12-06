"""Hallazgo 2 (revisión i-final): volver a contratar (mismo RUT) a quien se dio de baja BORRA sus liquidaciones pasadas.

`servicio.guardar_trabajador` hace `s.delete(otro)` con la ficha dada de baja del mismo RUT («se reemplaza la ficha
antigua»), y `remuneraciones_mes.trabajador_id` tiene `ON DELETE CASCADE` (app/modelos.py:419): la base borra en
silencio todos los meses guardados de esa persona (liquidaciones ya pagadas y declaradas). Lo mismo pasa al EDITAR la
ficha de otro trabajador y escribirle el RUT de alguien dado de baja.

Corre con el conftest del repositorio (copiar a tests/). Falla hoy.
"""

import uuid

import pytest
from sqlalchemy import func, select

from app.db import sesion
from app.miva import cuentas
from app.modelos import RemuneracionMes
from app.remuneraciones import parametros

OCT = "2026-10"


@pytest.fixture(scope="module", autouse=True)
def indicadores():
    with sesion() as s:
        parametros.cargar_archivo(s)


def _ficha(rut, nombre, sueldo, ingreso="2024-03-01"):
    return {"rut": rut, "nombres": nombre, "apellido_paterno": "Prueba", "apellido_materno": "", "sexo": "M",
            "nacionalidad": "0", "fecha_ingreso": ingreso, "fecha_termino": "", "contrato": "indefinido",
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
    cliente.post("/api/auth/register", json={"nombre": "Empleadora", "email": f"h2-{uuid.uuid4().hex[:6]}@example.com",
                                             "password": "clave-segura-1", "consentimiento": {"terminos": True}})
    assert cliente.post("/api/empresas", json={"nombre": "Pyme Dos", "rut": "76.086.428-5"}).status_code == 201
    return cliente


def _meses_guardados(trabajador_id: int) -> int:
    with sesion() as s:
        return s.scalar(select(func.count()).select_from(RemuneracionMes)
                        .where(RemuneracionMes.trabajador_id == trabajador_id))


def test_recontratar_no_borra_las_liquidaciones_pasadas(empresa):
    b = empresa.post("/api/remuneraciones/trabajadores", json=_ficha("9.876.543-3", "Beto", 900_000)).json()
    assert empresa.put(f"/api/remuneraciones/mes?periodo={OCT}",
                       json={"items": [dict(MES, trabajador_id=b["id"])]}).status_code == 200
    assert _meses_guardados(b["id"]) == 1
    assert empresa.get(f"/api/remuneraciones/liquidacion/{b['id']}?periodo={OCT}").status_code == 200
    # baja en noviembre y, meses después, vuelve a trabajar en la misma empresa
    assert empresa.delete(f"/api/remuneraciones/trabajadores/{b['id']}").status_code == 200
    r = empresa.post("/api/remuneraciones/trabajadores", json=_ficha("9.876.543-3", "Beto", 950_000, "2027-02-01"))
    assert r.status_code == 201
    # la liquidación de octubre (pagada y declarada) tiene que seguir existiendo
    assert _meses_guardados(b["id"]) == 1, "la liquidación de octubre de Beto desapareció de remuneraciones_mes"
    assert empresa.get(f"/api/remuneraciones/liquidacion/{b['id']}?periodo={OCT}").status_code == 200


def test_editar_el_rut_de_otro_no_borra_las_liquidaciones_del_dado_de_baja(empresa):
    b = empresa.post("/api/remuneraciones/trabajadores", json=_ficha("9.876.543-3", "Beto", 900_000)).json()
    c = empresa.post("/api/remuneraciones/trabajadores", json=_ficha("12.345.678-5", "Carla", 800_000)).json()
    empresa.put(f"/api/remuneraciones/mes?periodo={OCT}", json={"items": [dict(MES, trabajador_id=b["id"])]})
    assert _meses_guardados(b["id"]) == 1
    assert empresa.delete(f"/api/remuneraciones/trabajadores/{b['id']}").status_code == 200
    # error de tipeo al corregir la ficha de Carla: le pone el RUT de Beto
    r = empresa.put(f"/api/remuneraciones/trabajadores/{c['id']}", json=_ficha("9.876.543-3", "Carla", 800_000))
    assert r.status_code in (200, 422)  # rechazar el RUT repetido también vale; lo que no vale es borrar
    assert _meses_guardados(b["id"]) == 1, "la liquidación de octubre de Beto desapareció al editar a Carla"
