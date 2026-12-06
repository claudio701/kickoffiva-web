from app import admin
from app.db import sesion
from app.modelos import Empresa
from app.miva import sincronizar_sii as sync
from tests.test_sincronizacion_sii import P, _estado, _guardar_clave, _sii, cuenta, sin_limites  # noqa: F401
from tests.test_e1_1a import mandatario  # noqa: F401


def test_repaso_10_exito_del_mandatario_conserva_rechazo_historico(cuenta, mandatario):
    cliente, eid = cuenta
    _guardar_clave(cliente)
    cliente.post('/api/sii/mandatario')
    assert admin.verificar_mandato(eid)
    with sesion() as db:
        est = sync.estado_de(db, eid, para_escribir=True)
        est.estado = 'clave_invalida'
        est.clave_rechazada = None
        version = sync._version_clave(db.get(Empresa, eid))
    assert sync.sincronizar_empresa(eid, _sii(), [P]) == 'ok'
    est = _estado(eid)
    assert est.clave_rechazada == version
    with sesion() as db:
        assert all(c.via != 'clave' for c in sync._credenciales(db.get(Empresa, eid), sync.estado_de(db, eid)))
