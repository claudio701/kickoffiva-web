"""Conservación de documentos fuera del Registro."""
import pytest
from app.db import sesion
from app.miva import registros_sii as registros
from tests.test_conector_api_documentado import P, VENTA
from tests.test_sincronizacion_sii import cuenta, sin_limites

@pytest.mark.parametrize("lectura", ["vacia", "ilegible", "parcial", "truncada"])
def test_vista_incierta_no_borra_documentos(cuenta, lectura):
    _, eid = cuenta
    filas = [dict(VENTA, detTipoDoc=33, detNroDoc=1), dict(VENTA, detTipoDoc=33, detNroDoc=2)]
    def guardar(s, datos):
        return registros.guardar_fuera_del_registro(s, eid, P, "compras", "pendiente", datos)
    with sesion() as s:
        guardar(s, filas)
    nuevo = {"vacia": [], "ilegible": [{"detNroDoc": 1}], "parcial": filas[:1],
             "truncada": filas * (registros.MAX_LISTA + 1)}[lectura]
    with sesion() as s:
        guardar(s, nuevo)
    with sesion() as s:
        assert len(registros.leer(s, eid)["fuera_del_registro"]) == 2
