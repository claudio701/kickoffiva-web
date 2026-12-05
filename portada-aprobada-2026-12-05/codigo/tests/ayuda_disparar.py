"""Ayuda para las pruebas que lanzan el Job del SII desde la web (app/miva/disparar.py, lote 1D.4).

La regla «un Job inmediato a la vez» mira el estado de TODAS las empresas de la base y la auditoría, y la base se
comparte entre pruebas (y entre archivos). Cada prueba que lanza parte y termina sin reservas: las que dejan otras
pruebas son de Jobs de mentira, y una que quedara con el reloj adelantado frenaría los lanzamientos de las pruebas
siguientes, de cualquier archivo, por 10 a 20 minutos reales.
"""

from __future__ import annotations

from sqlalchemy import func, select, update

from app.db import motor, sesion
from app.miva import disparar
from app.miva.modelo_sii import SincronizacionSii
from app.modelos import Auditoria
from app.seguridad import detalle_auditoria

def sin_reservas() -> None:
    """Cierra cada reserva de prueba, incluidas las creadas con un reloj adelantado."""
    with motor().begin() as con:
        con.execute(update(SincronizacionSii.__table__)
                    .values(job_lanzado=None, en_curso_desde=None, en_curso_por=None))
    with sesion() as s:
        for evento in s.scalars(disparar._reservas_abiertas()).all():
            detalle = detalle_auditoria(disparar.EVENTO_NO_LANZADO, empresa=evento.detalle["empresa"], id=evento.id)
            s.add(Auditoria(evento=disparar.EVENTO_NO_LANZADO, actor="web", creado=evento.creado, detalle=detalle))


def sin_reservas_vigentes() -> bool:
    """¿Quedó la base sin nada que frene un lanzamiento con el reloj real? Ninguna fila con `job_lanzado` reciente (ni
    «del futuro») ni con una ejecución en curso, y en la auditoría el último evento de la ventana no es un «lanzado»."""
    from app.miva.sincronizar_sii import BLOQUEO, ahora

    t = ahora()
    with sesion() as s:
        filas = s.scalar(select(func.count()).select_from(SincronizacionSii)
                         .where((SincronizacionSii.job_lanzado > t - disparar.ESPERA_JOB)
                                | (SincronizacionSii.en_curso_desde > t - BLOQUEO)))
        abiertas = disparar._reservas_abiertas().where(Auditoria.creado > t - disparar.ESPERA_JOB)
        return filas == 0 and s.scalar(abiertas.limit(1)) is None
