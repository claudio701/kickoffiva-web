"""F29: preservar antecedentes cuando no se informan de nuevo."""
from app.db import sesion
from app.miva import registros_sii as reg
from tests.test_sincronizacion_sii import cuenta, sin_limites


def test_f29_parcial_no_borra_folio_eventos_observaciones(cuenta):
    _, eid = cuenta
    inicial = {"periodo": "202610", "estado": "sin_observaciones", "folio": "123",
               "eventos": [{"descripcion": "Recepción"}], "observaciones": [{"descripcion": "Pendiente"}]}
    with sesion() as s: reg.guardar_f29(s, eid, [inicial])
    with sesion() as s: reg.guardar_f29(s, eid, [{"periodo": "202610", "estado": "con_observaciones"}])
    with sesion() as s: actual = reg.leer(s, eid)["f29"][0]
    assert actual["estado"] == "con_observaciones"
    assert actual["folio"] == "123"
    assert actual["eventos"][0]["descripcion"] == "Recepción"
    assert actual["observaciones"][0]["descripcion"] == "Pendiente"
