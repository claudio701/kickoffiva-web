"""Los campos ausentes o listas parciales del contribuyente no borran datos."""
import pytest
from app.db import sesion
from app.miva import registros_sii as registros
from tests.test_sincronizacion_sii import cuenta, sin_limites

@pytest.mark.parametrize("lectura", ["ausente", "vacia", "parcial"])
def test_contribuyente_conserva_listas_y_campo_existentes(cuenta, lectura):
    _, eid = cuenta
    inicial = {"razon_social": "Empresa", "actividades": [{"codigo": "1", "descripcion": "Una"}, {"codigo": "2", "descripcion": "Dos"}],
               "sucursales": [{"codigo": "1", "direccion": "Una"}, {"codigo": "2", "direccion": "Dos"}]}
    nuevo = {"regimen": "Propyme"}
    if lectura == "vacia":
        nuevo.update(actividades=[], sucursales=[])
    if lectura == "parcial":
        nuevo.update(actividades=[{"codigo": "1"}], sucursales=[{"codigo": "1"}])
    with sesion() as s:
        assert registros.guardar_contribuyente(s, eid, inicial)
    with sesion() as s:
        assert registros.guardar_contribuyente(s, eid, nuevo)
    with sesion() as s:
        guardado = registros.leer(s, eid)["contribuyente"]
    assert guardado["razon_social"] == "Empresa"
    assert {x["codigo"] for x in guardado["actividades"]} == {"1", "2"}
    assert {x["codigo"] for x in guardado["sucursales"]} == {"1", "2"}
    assert guardado["actividades"][0]["descripcion"] == "Una"
    assert guardado["sucursales"][0]["direccion"] == "Una"
