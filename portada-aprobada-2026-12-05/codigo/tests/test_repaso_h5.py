"""Regresiones del repaso FIX26: conservación del libro."""
import pytest
from app import contabilidad
from app.db import sesion
from app.miva import sincronizar_sii as sync
from tests.test_sincronizacion_sii import P, RUT_EMPRESA, _estado, _guardar_clave, _sii, _documentos, cuenta, sin_limites
from tests.test_e1_1a import _vacio
from tests.test_miva import VENTAS
from tests.ayuda_sms import con_sms

@pytest.mark.parametrize("caso", ["ventas_validas", "ambos_vacios", "rut_propio"])
def test_h5_vacio_conserva_documentos_asientos_y_huella(cuenta, caso):
    cliente, eid = cuenta
    if caso == "rut_propio":
        assert con_sms(cliente).put("/api/empresa/sii", json={"rutSii": RUT_EMPRESA, "claveSii": "ClaveInventada1"}).status_code == 200
    else:
        _guardar_clave(cliente)
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    assert _estado(eid).verificado
    documentos = [(d.libro, d.folio, d.total) for d in _documentos(eid)]
    huellas = dict(_estado(eid).huellas)
    with sesion() as s:
        asientos = contabilidad.libro_diario(s, eid, P)
    proveedor = _vacio(ventas=VENTAS.encode("latin-1")) if caso == "ventas_validas" else _vacio()
    sync.sincronizar_empresa(eid, proveedor, periodos=[P])
    assert [(d.libro, d.folio, d.total) for d in _documentos(eid)] == documentos
    assert dict(_estado(eid).huellas) == huellas
    with sesion() as s:
        assert contabilidad.libro_diario(s, eid, P) == asientos



def test_h5_vacio_conserva_huella_con_lectura_desactualizada(cuenta):
    cliente, eid = cuenta
    _guardar_clave(cliente)
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    huellas = dict(_estado(eid).huellas)
    with sesion() as s:
        sync.estado_de(s, eid, para_escribir=True).lectura = "desactualizada"
    assert sync.sincronizar_empresa(eid, _vacio(), periodos=[P]) == "error"
    assert dict(_estado(eid).huellas) == huellas
    assert dict(_estado(eid).relecturas) == huellas
    assert sync.sincronizar_empresa(eid, _vacio(), periodos=[P]) == "error"
    assert dict(_estado(eid).huellas) == huellas
    assert dict(_estado(eid).relecturas) == huellas
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    assert not _estado(eid).relecturas


def test_h5_csv_sin_filas_no_borra_una_carga(cuenta):
    from app.miva.conector_sii import ConectorSimulado
    from tests.test_miva import COMPRAS
    cliente, eid = cuenta
    _guardar_clave(cliente)
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    documentos = [(d.libro, d.folio, d.total) for d in _documentos(eid)]
    huellas = dict(_estado(eid).huellas)
    cabecera = COMPRAS.splitlines()[0].encode("latin-1")
    proveedor = ConectorSimulado(respuestas={(RUT_EMPRESA, P, "compras"): cabecera})
    assert sync.sincronizar_empresa(eid, proveedor, periodos=[P]) == "error"
    assert [(d.libro, d.folio, d.total) for d in _documentos(eid)] == documentos
    assert dict(_estado(eid).huellas) == huellas


def test_h5_sobre_limite_no_pisa_huella_y_se_recuerda(cuenta):
    cliente, eid = cuenta
    _guardar_clave(cliente)
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    huellas = dict(_estado(eid).huellas)
    clave = f"{P}:compras"
    ej = sync._tomar_ejecucion(eid, False)
    try:
        trabajo = dict(huellas)
        sync._marcar(ej, {clave: sync.HUELLA_SOBRE_LIMITE}, trabajo)
        assert dict(_estado(eid).huellas) == huellas
        assert _estado(eid).limites_libro[clave] == huellas[clave]
        assert trabajo[clave] == sync.HUELLA_SOBRE_LIMITE
        trabajo = dict(huellas)
        sync._releer_con_la_lectura_vigente(ej, trabajo)
        assert trabajo[clave] == sync.HUELLA_SOBRE_LIMITE
    finally:
        sync._liberar(ej)
