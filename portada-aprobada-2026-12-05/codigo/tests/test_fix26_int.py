"""Revisión de int-fix26 (28/29-11-2026): puntos 1, 2, 3, 4 y 7. Todo con respuestas simuladas y datos de ejemplo.

1. El dueño que entra con su RUT PERSONAL de representante queda verificado (como en main) y habilita la vía del
   mandatario sin pasar por soporte.
2. A los 30 días la verificación por clave no se borra antes de probar: se vuelve a probar la clave propia primero;
   solo un rechazo (ClaveInvalida/SinPermiso) la quita; un error pasajero sigue con el mandatario sin revocar.
3. y 4. Listas de observados cortadas guardan las que caben en la sincronización real; el aviso sale una vez.
7. Regla de oro: en el mismo período, una lectura de alertas que falla no borra las alertas guardadas."""

from datetime import datetime, timedelta, timezone

import pytest

from app.db import sesion
from app.miva import conector_sii as api
from app.miva import sincronizar_sii as sync
from tests.test_e1_1a import mandatario  # noqa: F401
from tests.test_sincronizacion_sii import (P, RUT_DUENA, RUT_EMPRESA, _documentos, _estado, _guardar_clave,  # noqa: F401
                                           _sii, cuenta, sin_limites)


def _reloj(monkeypatch):
    reloj = [datetime(2026, 11, 29, 12, tzinfo=timezone.utc)]
    monkeypatch.setattr(sync, "ahora", lambda: reloj[0])
    return reloj


def _representante_con_mandato(c, eid, monkeypatch):
    """La dueña entra con su RUT personal de representante (no el de la empresa) y la clave trae libros; después
    avisa el mandato."""
    reloj = _reloj(monkeypatch)
    _guardar_clave(c)
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    assert c.post("/api/sii/mandatario").status_code == 200
    return reloj


def _vias(conector):
    return [v for v, *_ in conector.llamadas]


OBSERVADO = {"detTipoDoc": 33, "detNroDoc": "9001", "detRutDoc": 77777777, "detDvDoc": "7", "detMntTotal": 1190}


def _con_observados(conector):
    """Los observados del mes llegan bien (no hacen falta las alertas guardadas para recordarlos)."""
    conector.registros_2_0 = {("observados_rcv", RUT_EMPRESA, P): [dict(OBSERVADO)]}
    return conector


# ---------------------------------------------------------------- punto 1

def test_p1_rut_personal_del_representante_verifica_y_habilita_el_mandatario(cuenta, mandatario):  # noqa: F811
    c, eid = cuenta
    _guardar_clave(c)  # RUT personal 11.111.111-1, no el de la empresa
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    est = _estado(eid)
    assert est.verificado is True and est.titularidad is True and sync.mandato_verificado(est)
    assert c.post("/api/sii/mandatario").status_code == 200
    sii = _sii()
    assert sync.sincronizar_empresa(eid, sii, periodos=[P]) == "ok"
    assert _vias(sii) and set(_vias(sii)) == {"mandatario"}  # la vía del mandatario se habilitó sola


# ---------------------------------------------------------------- punto 2 (y punto 1 con vencimiento)

def test_p2_dia_31_clave_buena_renueva_aunque_el_mandatario_funcione(cuenta, monkeypatch, mandatario):  # noqa: F811
    c, eid = cuenta
    reloj = _representante_con_mandato(c, eid, monkeypatch)
    reloj[0] += timedelta(days=31)
    sii = _sii()
    assert sync.sincronizar_empresa(eid, sii, periodos=[P]) == "ok"
    assert _vias(sii)[0] == "clave"  # vencida, la clave propia va primero
    est = _estado(eid)
    assert sync.mandato_verificado(est) and est.mandato_confirmado == reloj[0].isoformat()
    assert not sync._reprueba_pendiente(est, reloj[0])


@pytest.mark.parametrize("error, estado", [(api.ClaveInvalida, "clave_invalida"), (api.SinPermiso, "sin_permiso")])
def test_p2_dia_31_rechazo_de_la_clave_propia_revoca_sin_borrar(cuenta, monkeypatch, mandatario, error,  # noqa: F811
                                                                  estado):
    c, eid = cuenta
    reloj = _representante_con_mandato(c, eid, monkeypatch)
    huellas, docs = _estado(eid).huellas, len(_documentos(eid))
    reloj[0] += timedelta(days=31)
    sii = _sii(errores={RUT_DUENA: error()})
    assert sync.sincronizar_empresa(eid, sii, periodos=[P]) == estado
    assert set(_vias(sii)) == {"clave"}  # el mandatario ya no entra
    est = _estado(eid)
    assert est.mandatario_verificado is None and not est.titularidad and not sync.mandato_verificado(est)
    assert est.huellas == huellas and len(_documentos(eid)) == docs  # ningún dato borrado


@pytest.mark.parametrize("pasajero", [api.SiiNoDisponible, lambda: sync.rcv.RCVInvalido("ilegible")],
                         ids=["sii_caido", "ilegible"])
def test_p2_dia_31_error_pasajero_de_la_clave_sigue_con_el_mandatario_sin_revocar(cuenta, monkeypatch,  # noqa: F811
                                                                                 mandatario, pasajero):
    c, eid = cuenta
    reloj = _representante_con_mandato(c, eid, monkeypatch)
    docs = len(_documentos(eid))
    reloj[0] += timedelta(days=31)
    sii = _sii()
    descargar = sii.descargar

    def responder(cred, *args):
        if cred.via == "clave":
            sii.llamadas.append((cred.via, *args))
            raise pasajero()
        return descargar(cred, *args)

    sii.descargar = responder
    assert sync.sincronizar_empresa(eid, sii, periodos=[P]) == "ok"
    assert "clave" in _vias(sii) and "mandatario" in _vias(sii)
    est = _estado(eid)
    assert sync.mandato_verificado(est) and est.titularidad is True  # no se revocó
    assert sync._reprueba_pendiente(est, reloj[0])  # la clave se vuelve a probar en la próxima corrida
    assert len(_documentos(eid)) == docs


def test_p2_dia_31_sii_caido_en_todo_conserva_el_mandato(cuenta, monkeypatch, mandatario):  # noqa: F811
    c, eid = cuenta
    reloj = _representante_con_mandato(c, eid, monkeypatch)
    reloj[0] += timedelta(days=31)
    sii = _sii()

    def caido(cred, *args):
        sii.llamadas.append((cred.via, *args))
        raise api.SiiNoDisponible()

    sii.descargar = caido
    assert sync.sincronizar_empresa(eid, sii, periodos=[P]) == "error"
    assert _estado(eid).mensaje_codigo == "sii_caido"
    assert sync.mandato_verificado(_estado(eid))


# ---------------------------------------------------------------- punto 3

def test_p3_observados_cortados_sin_ninguno_guardado_guardan_los_que_caben_en_la_sincronizacion(cuenta, monkeypatch,  # noqa: F811
                                                                                              caplog):
    from sqlalchemy import select

    from app.miva import registros_sii as reg

    c, eid = cuenta
    _guardar_clave(c)
    monkeypatch.setattr(reg, "MAX_LISTA", 1)
    sii = _sii()
    sii.registros_2_0 = {("observados_rcv", RUT_EMPRESA, P): [dict(OBSERVADO), {**OBSERVADO, "detNroDoc": "9002"}]}
    caplog.set_level("WARNING")
    assert sync.sincronizar_empresa(eid, sii, periodos=[P]) == "ok"
    with sesion() as s:
        fila = s.scalar(select(reg.ResumenRcv).where(reg.ResumenRcv.empresa_id == eid,
                                                     reg.ResumenRcv.periodo_hash == reg.huella_periodo(
                                                         "rcv_resumenes", eid, P)))
        assert [o["folio"] for o in fila.abrir()["observados"]] == ["9001"]
    assert sum("(observados)" in r.getMessage() for r in caplog.records) == 1  # el aviso sale una vez


# ---------------------------------------------------------------- punto 4

@pytest.mark.parametrize("funcion, nombre", [("guardar_anotaciones", "anotaciones"),
                                             ("guardar_cumplimiento", "cumplimiento")])
def test_p4_listas_cortadas_dejan_el_aviso(cuenta, monkeypatch, caplog, funcion, nombre):  # noqa: F811
    from app.miva import registros_sii as reg

    _, eid = cuenta
    monkeypatch.setattr(reg, "MAX_LISTA", 1)
    caplog.set_level("WARNING")
    with sesion() as s:
        assert getattr(reg, funcion)(s, eid, [{"a": 1}, {"b": 2}]) == 0
    assert sum(f"({nombre})" in r.getMessage() for r in caplog.records) == 1


def test_p4_autorizadas_cortadas_dejan_el_aviso(cuenta, monkeypatch, caplog):  # noqa: F811
    from app.miva import registros_sii as reg

    _, eid = cuenta
    monkeypatch.setattr(reg, "MAX_LISTA", 1)
    caplog.set_level("WARNING")
    with sesion() as s:
        assert reg.guardar_autorizadas(s, eid, [{"usrEmpRut": 1}, {"usrEmpRut": 2}], propia=True) == 0
    assert sum("(empresas autorizadas)" in r.getMessage() for r in caplog.records) == 1


# ---------------------------------------------------------------- punto 7

def test_p7_alertas_que_fallan_en_el_mismo_periodo_no_borran_las_guardadas(cuenta, monkeypatch):  # noqa: F811
    c, eid = cuenta
    _guardar_clave(c)
    sii = _con_observados(_sii())
    sii.avisos[(RUT_EMPRESA, P)] = {"pendientes": {"cantidad": 2}}
    assert sync.sincronizar_empresa(eid, sii, periodos=[P]) == "ok"
    assert _estado(eid).alertas == {"periodo": P, "pendientes": {"cantidad": 2}}
    otro = _con_observados(_sii())

    def falla(*_):
        raise api.SiiNoDisponible()

    otro.alertas = falla
    assert sync.sincronizar_empresa(eid, otro, periodos=[P]) == "ok"
    assert _estado(eid).alertas == {"periodo": P, "pendientes": {"cantidad": 2}}


def test_p7_mismo_periodo_se_fusiona_y_otro_periodo_reemplaza(cuenta, monkeypatch):  # noqa: F811
    c, eid = cuenta
    _guardar_clave(c)
    sii = _con_observados(_sii())
    sii.avisos[(RUT_EMPRESA, P)] = {"pendientes": {"cantidad": 2}, "observados": {"cantidad": 1}}
    assert sync.sincronizar_empresa(eid, sii, periodos=[P]) == "ok"
    otro = _con_observados(_sii())
    otro.avisos[(RUT_EMPRESA, P)] = {"pendientes": {"cantidad": 3}}
    assert sync.sincronizar_empresa(eid, otro, periodos=[P]) == "ok"
    assert _estado(eid).alertas == {"periodo": P, "pendientes": {"cantidad": 3}, "observados": {"cantidad": 1}}
    with sesion() as s:  # lo guardado es de otro período: el mes nuevo lo reemplaza
        sync.estado_de(s, eid, para_escribir=True).alertas = {"periodo": "2026-09", "observados": {"cantidad": 4}}
    tercero = _con_observados(_sii())
    tercero.avisos[(RUT_EMPRESA, P)] = {"pendientes": {"cantidad": 1}}
    assert sync.sincronizar_empresa(eid, tercero, periodos=[P]) == "ok"
    assert _estado(eid).alertas == {"periodo": P, "pendientes": {"cantidad": 1}}
