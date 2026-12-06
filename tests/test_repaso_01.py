from app import admin
from app.db import sesion
from app.miva import sincronizar_sii as sync
from tests.test_sincronizacion_sii import P, _estado, _guardar_clave, _sii, cuenta, sin_limites  # noqa: F401


def test_repaso_1_clave_reemplazada_no_verifica(cuenta):
    cliente, eid = cuenta
    _guardar_clave(cliente)
    conector = _sii()
    descargar = conector.descargar
    cambiado = False
    def reemplazar(*args):
        nonlocal cambiado
        if not cambiado:
            cambiado = True
            _guardar_clave(cliente, 'ClaveNuevaSimulada')
        return descargar(*args)
    conector.descargar = reemplazar
    sync.sincronizar_empresa(eid, conector, [P])
    assert _estado(eid).verificado is False


def test_repaso_1_sin_version_inicial_no_verifica(cuenta):
    cliente, eid = cuenta
    _guardar_clave(cliente)
    ej = sync._tomar_ejecucion(eid)
    try:
        sync._guardar(ej, 'ok', None, exito=True, via='clave', documentos=1)
        assert _estado(eid).verificado is False
    finally:
        sync._liberar(ej)

