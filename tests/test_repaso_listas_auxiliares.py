"""Conservación de listas auxiliares SII ante lecturas inciertas."""
import pytest
from app.db import sesion
from app.miva import registros_sii as registros
from tests.test_sincronizacion_sii import cuenta, sin_limites

@pytest.mark.parametrize("clase", ["anotaciones", "cumplimiento"])
@pytest.mark.parametrize("lectura", ["vacia", "ilegible", "parcial", "truncada"])
def test_listas_auxiliares_conservan_filas_anteriores(cuenta, clase, lectura):
    _, eid = cuenta
    datos = ([{"anotacion": "A"}, {"anotacion": "B"}] if clase == "anotaciones" else
             [{"requisito": "A"}, {"requisito": "B"}])
    guardar = getattr(registros, "guardar_" + clase)
    with sesion() as s:
        guardar(s, eid, datos)
    con_problema = {"vacia": [], "ilegible": [{"otro": "dato"}], "parcial": datos[:1],
                    "truncada": datos * (registros.MAX_LISTA + 1)}[lectura]
    with sesion() as s:
        guardar(s, eid, con_problema)
    with sesion() as s:
        assert len(registros.leer(s, eid)[clase]) == 2
