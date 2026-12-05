"""Hallazgo 8. La versión sube EN MEMORIA en el momento de modificar el sobre (`_sobre_marcar`), no al guardar. Si
entre la modificación y el guardado se recarga o vence solo `version` (`s.refresh(x, ["version"])`,
`s.expire(x, ["version"])`), el UPDATE sale con la misma versión que leyó: el sobre cambia pero la versión no sube,
y la escritura cruzada de otro proceso que leyó antes PISA el cambio sin StaleDataError.
La prueba exige el StaleDataError (regla 4 del encargo) y hoy FALLA.

Integración final (21-11-2026): copiada de /home/claude/rev/a-cripto/ENTREGA/pruebas/test_hallazgo_8.py; con la corrección 8 (app/sobre.py) aplicada, pasan."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.orm.exc import StaleDataError

from app.db import _fabrica, sesion
from app.miva.modelo_sii import SincronizacionSii
from app.modelos import Empresa, Usuario


@pytest.mark.parametrize("como", ["refresh", "expire"])
def test_recargar_solo_la_version_no_debe_desactivar_el_control_de_escrituras_cruzadas(como):
    with sesion() as s:
        u = Usuario(email_hash=uuid.uuid4().hex * 2)
        u.sellar({"nombre": "Prueba"})
        s.add(u)
        s.flush()
        e = Empresa(usuario_id=u.id, rut_hash=uuid.uuid4().hex * 2)
        s.add(e)
        s.flush()
        est = SincronizacionSii(empresa_id=e.id)
        s.add(est)
        s.flush()
        sid = est.id
    web, trabajo = _fabrica()(), _fabrica()()
    try:
        est_web, est_trabajo = web.get(SincronizacionSii, sid), trabajo.get(SincronizacionSii, sid)
        est_trabajo.documentos  # el trabajo ya leyó la fila (versión 1)
        est_web.alertas = {"periodo": "2026-10"}
        getattr(web, como)(est_web, ["version"])
        web.commit()
        est_trabajo.documentos = 120
        with pytest.raises(StaleDataError):
            trabajo.commit()
    finally:
        web.close()
        trabajo.close()
    with sesion() as s:
        assert s.get(SincronizacionSii, sid).alertas == {"periodo": "2026-10"}, "se perdió el cambio de la web"
