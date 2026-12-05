"""Giros: respuesta incompleta no borra atributos conocidos."""
from app.db import sesion
from app.miva import registros_sii as reg
from tests.test_sincronizacion_sii import cuenta, sin_limites


def test_giro_incompleto_conserva_saldo_y_fecha(cuenta):
    _, eid = cuenta
    with sesion() as s: reg.guardar_giros(s, eid, [{"folio": "123", "saldo": 100, "fecha_emision": "2026-10-01", "estado": "Pendiente"}])
    with sesion() as s: reg.guardar_giros(s, eid, [{"folio": "123", "estado": "Pagado"}])
    with sesion() as s: actual = reg.leer(s, eid)["giros"][0]
    assert actual["estado"] == "Pagado" and actual["saldo"] == 100 and actual["fecha_emision"]
