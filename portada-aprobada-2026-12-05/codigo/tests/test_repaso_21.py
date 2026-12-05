from sqlalchemy import select
from app.db import sesion
from app.modelos import Auditoria
from app.seguridad import detalle_auditoria
from app.miva import disparar, sincronizar_sii as sync
from tests.ayuda_disparar import sin_reservas
from tests.test_sincronizacion_sii import cuenta


def test_fallo_de_reserva_antigua_no_libera_otra_con_igual_reloj(cuenta):
    _, eid = cuenta
    sin_reservas()
    try:
        with sesion() as db:
            sync.estado_de(db, eid)
        anterior = disparar._reservar(eid)
        momento, id_anterior = anterior
        with sesion() as db:
            db.add(Auditoria(evento=disparar.EVENTO_LANZADO, actor='web', creado=momento,
                             detalle=detalle_auditoria(disparar.EVENTO_LANZADO, empresa=eid)))
        disparar._anotar_no_lanzado(eid, anterior)
        with sesion() as db:
            assert sync.estado_de(db, eid).job_lanzado is not None
    finally:
        sin_reservas()
