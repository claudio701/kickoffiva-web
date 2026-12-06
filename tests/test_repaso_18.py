from app.miva import conector_sii as api
from tests.test_conector_api_documentado import CRED, RESUMEN, _api, _Respuesta
from tests.test_sincronizacion_sii import RUT_EMPRESA, P


def test_resumen_estado_interior_erroneo_no_se_guarda():
    estados = iter([2, 0])
    con, cli = _api(lambda url: _Respuesta({'respEstado': {'codRespuesta': 0},
                       'data': {'respEstado': {'codRespuesta': next(estados)}, 'data': []}}), url_resumen=RESUMEN)
    con.resumen(CRED, RUT_EMPRESA, P, 'compras')
    res = con.resumen(CRED, RUT_EMPRESA, P, 'compras')
    assert res['respEstado']['codRespuesta'] == 0
    assert len(cli.pedidos) == 2


def test_resumen_estado_nulo_explicito_no_confirma_ni_se_guarda():
    con, cli = _api(lambda url: _Respuesta({'data': {'respEstado': None, 'data': []}}), url_resumen=RESUMEN)
    assert con.descargar(CRED, RUT_EMPRESA, P, 'compras') is None
    assert con.descargar(CRED, RUT_EMPRESA, P, 'compras') is None
    assert len(cli.pedidos) == 2
