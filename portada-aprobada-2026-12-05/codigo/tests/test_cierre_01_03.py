"""Vigencia de la titularidad obtenida con una clave SII."""
from datetime import datetime, timedelta, timezone

import pytest

from app import admin
from app.db import sesion
from app.miva import conector_sii as api, sincronizar_sii as sync
from app.modelos import Empresa
from tests.ayuda_sms import con_sms
from tests.test_e1_1a import mandatario  # noqa: F401
from tests.test_sincronizacion_sii import P, RUT_EMPRESA, _documentos, _estado, _sii, cuenta, sin_limites  # noqa: F401


def _clave(c, valor="ClaveSimulada"):
    assert con_sms(c).put("/api/empresa/sii", json={"rutSii": RUT_EMPRESA, "claveSii": valor}).status_code == 200


def _alta_automatica(cuenta, monkeypatch):
    c, eid = cuenta
    reloj = [datetime(2026, 11, 29, 12, tzinfo=timezone.utc)]
    monkeypatch.setattr(sync, "ahora", lambda: reloj[0])
    _clave(c)
    assert sync.sincronizar_empresa(eid, _sii(), [P]) == "ok"
    assert sync.mandato_verificado(_estado(eid))
    return c, eid, reloj


def test_vigencia_estricta_y_fecha_en_claro_no_renueva(cuenta, monkeypatch):
    """Decisión del dueño (H1): vencer no quita la verificación; deja pendiente volver a probar la clave propia."""
    _, eid, reloj = _alta_automatica(cuenta, monkeypatch)
    reloj[0] += timedelta(days=30)
    assert sync.mandato_verificado(_estado(eid)) and not sync._reprueba_pendiente(_estado(eid))
    reloj[0] += timedelta(microseconds=1)
    with sesion() as s:
        sync.estado_de(s, eid, para_escribir=True).mandatario_verificado = reloj[0]
    assert sync.mandato_verificado(_estado(eid)) and sync._reprueba_pendiente(_estado(eid))


@pytest.mark.parametrize("perdida", ["ausente", "ilegible"])
def test_expira_antes_de_salir_sin_credencial_util(cuenta, monkeypatch, perdida):
    c, eid, reloj = _alta_automatica(cuenta, monkeypatch)
    assert c.post("/api/sii/mandatario").status_code == 200
    huellas = _estado(eid).huellas
    if perdida == "ausente":
        with sesion() as s:
            s.get(Empresa, eid).sii_clave_cifrada = None
    else:
        def ilegible(*_):
            raise sync.claves_sii.SobreInvalido("prueba")
        monkeypatch.setattr(sync.claves_sii, "es_sobre", lambda _: True)
        monkeypatch.setattr(sync.claves_sii, "abrir_sobre", ilegible)
    reloj[0] += timedelta(days=31)
    prov = _sii()
    sync.sincronizar_empresa(eid, prov, [P])
    est = _estado(eid)
    assert est.mandatario_verificado is None and not est.titularidad
    assert not prov.llamadas and est.huellas == huellas and _documentos(eid)


@pytest.mark.parametrize("error", [None, api.ClaveInvalida, api.SinPermiso])
@pytest.mark.parametrize("intercalada", [False, True])
def test_renueva_o_revoca_solo_con_la_clave_probada(cuenta, monkeypatch, error, intercalada):
    c, eid, reloj = _alta_automatica(cuenta, monkeypatch)
    anterior = sync._utc(_estado(eid).mandatario_verificado)
    reloj[0] += timedelta(days=12)
    prov = _sii()
    descargar = prov.descargar
    def responder(*args):
        if intercalada and not prov.llamadas:
            _clave(c, "OtraClaveSimulada")
        if error:
            raise error()
        return descargar(*args)
    prov.descargar = responder
    sync.sincronizar_empresa(eid, prov, [P])
    est = _estado(eid)
    if intercalada:
        assert sync._utc(est.mandatario_verificado) == anterior and sync.mandato_verificado(est)
    elif error:
        assert est.mandatario_verificado is None and not sync.mandato_verificado(est)
    else:
        assert sync._utc(est.mandatario_verificado) == reloj[0]
    assert _documentos(eid)


def test_fija_procedencia_historica_de_soporte_antes_de_renovar(cuenta, monkeypatch):
    c, eid = cuenta
    _clave(c)
    assert admin.verificar_mandato(eid)
    # dentro de los 12 meses de vigencia (lote 2A.2); una más antigua ya venció
    antigua = datetime.now(timezone.utc) - timedelta(days=200)
    with sesion() as s:
        est = sync.estado_de(s, eid, para_escribir=True)
        est.mandato_fuente = est.mandato_confirmado = None
        est.mandatario_verificado = antigua
    assert sync.sincronizar_empresa(eid, _sii(), [P]) == "ok"
    est = _estado(eid)
    assert est.abrir().get("mandato_fuente") == "soporte"
    assert sync._utc(est.mandatario_verificado) == antigua and sync.mandato_verificado(est)


def test_rechazo_de_misma_clave_se_registra_si_soporte_interviene(cuenta, monkeypatch):
    _, eid, _ = _alta_automatica(cuenta, monkeypatch)
    with sesion() as s:
        version = sync._version_clave(s.get(Empresa, eid))
    conector = _sii()
    def responder(*_):
        assert admin.verificar_mandato(eid)
        raise api.ClaveInvalida()
    conector.descargar = responder
    # Revisión B2 (lote 2A): la decisión de soporte sube la revisión y la pasada en vuelo pierde el bloqueo; su rechazo
    # no se registra (la pasada siguiente vuelve a probar esa clave). La decisión de soporte queda.
    assert sync.sincronizar_empresa(eid, conector, [P]) == "en_curso"
    est = _estado(eid)
    assert est.clave_rechazada != version and est.en_curso_desde is None
    assert est.mandato_fuente == "soporte" and sync.mandato_verificado(est)

