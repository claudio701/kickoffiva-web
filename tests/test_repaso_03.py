from app import admin
from app.db import sesion
from app.miva import sincronizar_sii as sync
from tests.test_sincronizacion_sii import P, _estado, _guardar_clave, _sii, cuenta, sin_limites  # noqa: F401
from tests.test_e1_1a import mandatario  # noqa: F401


def test_repaso_3_revocacion_anterior_sigue_hasta_orden_explicita(cuenta):
    cliente, eid = cuenta
    _guardar_clave(cliente)
    assert admin.verificar_mandato(eid, quitar=True)
    with sesion() as db:
        # Simula un sobre anterior al campo nuevo.
        est = sync.estado_de(db, eid, para_escribir=True)
        est.mandato_bloqueado = None
        datos = est.abrir()
        datos.pop('mandato_bloqueado', None)
        est.sellar(datos)
    assert sync.sincronizar_empresa(eid, _sii(), [P]) == 'ok'
    assert _estado(eid).verificado is False
    assert _estado(eid).mandato_bloqueado is True
    assert admin.verificar_mandato(eid)
    assert _estado(eid).verificado is True


def test_repaso_3_retiro_historico_no_usa_mandatario_ya_revalidado(cuenta, mandatario):
    cliente, eid = cuenta
    _guardar_clave(cliente)
    cliente.post('/api/sii/mandatario')
    assert admin.verificar_mandato(eid, quitar=True)
    with sesion() as db:
        est = sync.estado_de(db, eid, para_escribir=True)
        est.mandato_bloqueado = None
        datos = est.abrir()
        datos.pop('mandato_bloqueado', None)
        est.sellar(datos)
        # Una corrida antigua pudo volver a activar la verificación tras el retiro.
        est.verificado = est.titularidad = True
        est.mandatario_verificado = sync.ahora()
    conector = _sii()
    assert sync.sincronizar_empresa(eid, conector, [P]) == 'ok'
    assert all(via != 'mandatario' for via, *_ in conector.llamadas)
    est = _estado(eid)
    assert est.mandatario_verificado is None and est.verificado is False
