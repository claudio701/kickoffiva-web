"""Regresiones de conciliación y estado del detalle, repaso H6."""
import pytest
from app.miva import conector_sii as sii
from tests.test_sincronizacion_sii import cuenta, sin_limites
from tests.test_conector_api_documentado import CRED, P, RUT_EMPRESA, FILA_VENTA, VENTA, RESUMEN, SIN_PARAMETROS, _api, _csv, _Respuesta


def con(resumen, detalle, **kw):
    return _api(lambda url: _Respuesta({"data": [resumen]} if "/resumen/" in url else detalle),
                url_resumen=RESUMEN, **kw)[0]


@pytest.mark.parametrize("capa", ["externa", "interna"])
def test_h6_estado_de_detalle_no_exitoso_no_entrega_filas(capa):
    estado = {"codRespuesta": 2}
    detalle = {"data": {"respEstado": estado, "data": [VENTA]}} if capa == "interna" else {"respEstado": estado, "data": [VENTA]}
    with pytest.raises(sii.SiiNoDisponible):
        con(FILA_VENTA, detalle).descargar(CRED, RUT_EMPRESA, P, "ventas")


@pytest.mark.parametrize("incluir", [True, False])
def test_h6_anulado_acepta_sumatoria_completa_o_sin_anulado(incluir):
    anulado = dict(VENTA, detNroDoc=2, detAnulado="A")
    factor = 2 if incluir else 1
    resumen = dict(FILA_VENTA, rsmnTotDoc=2, rsmnMntNeto=100*factor, rsmnMntIVA=19*factor, rsmnMntTotal=119*factor)
    assert con(resumen, {"data": [VENTA, anulado]}).descargar(CRED, RUT_EMPRESA, P, "ventas")


def test_h6_anulado_no_oculta_montos_inconsistentes():
    anulado = dict(VENTA, detNroDoc=2, detAnulado="A")
    resumen = dict(FILA_VENTA, rsmnTotDoc=2, rsmnMntNeto=100, rsmnMntIVA=38, rsmnMntTotal=119)
    with pytest.raises(sii.SiiNoDisponible):
        con(resumen, {"data": [VENTA, anulado]}).descargar(CRED, RUT_EMPRESA, P, "ventas")


def test_h6_uso_comun_informado_en_ambos_lados_debe_coincidir():
    detalle = dict(VENTA, detIVAUsoComun=7)
    resumen = dict(FILA_VENTA, rsmnIVAUsoComun=5)
    with pytest.raises(sii.SiiNoDisponible):
        con(resumen, {"data": [detalle]}).descargar(CRED, RUT_EMPRESA, P, "compras")


def test_h6_iva_rcv_csv_se_compara_si_no_hay_uso_comun():
    fila = _csv("33", "123", "100", "18", "119")
    with pytest.raises(sii.SiiNoDisponible):
        con(FILA_VENTA, {"data": [fila]}, url=SIN_PARAMETROS).descargar(CRED, RUT_EMPRESA, P, "ventas")


def test_h6_desacuerdo_conserva_libro_y_huella(cuenta):
    from app.miva import sincronizar_sii as sync
    from tests.test_sincronizacion_sii import _estado, _guardar_clave, _sii, _documentos
    cliente, eid = cuenta
    _guardar_clave(cliente)
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    documentos = [(d.libro, d.folio, d.total) for d in _documentos(eid)]
    huellas = dict(_estado(eid).huellas)
    resumen = dict(FILA_VENTA, rsmnMntIVA=99)
    proveedor = con(resumen, {"data": [VENTA]})
    assert sync.sincronizar_empresa(eid, proveedor, periodos=[P]) == "error"
    assert [(d.libro, d.folio, d.total) for d in _documentos(eid)] == documentos
    assert dict(_estado(eid).huellas) == huellas

