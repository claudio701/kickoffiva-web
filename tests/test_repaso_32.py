"""Situación tributaria: una parte no vacía no borra las otras."""
from app.db import sesion
from app.miva import sincronizar_sii as sync
from tests.test_sincronizacion_sii import P, RUT_EMPRESA, _estado, _guardar_clave, _sii, cuenta, sin_limites


def test_situacion_parcial_no_borra_bloques_anteriores(cuenta):
    cliente, eid = cuenta
    _guardar_clave(cliente)
    with sesion() as s:
        sync.estado_de(s, eid, para_escribir=True).situacion = {"f29": [{"periodo": "2026-09", "estado": "declarado"}],
            "dj": [{"nombre": "DJ1", "anio": "2025", "estado": "declarada"}], "avisos": [{"tipo": "multa", "texto": "Pendiente"}]}
    sii = _sii()
    sii.situaciones = {RUT_EMPRESA: {"f29": [{"periodo": "202610", "estado": "declarado"}]}}
    assert sync.sincronizar_empresa(eid, sii, periodos=[P]) == "ok"
    actual = _estado(eid).situacion
    assert {x["periodo"] for x in actual["f29"]} == {"2026-09", "2026-10"}
    assert len(actual["dj"]) == len(actual["avisos"]) == 1
