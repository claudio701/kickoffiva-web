"""Sincronización inmediata: apenas la persona conecta su empresa (o aprieta «Actualizar ahora»), la web pide a
Cloud Run que ejecute el Job del SII solo para esa empresa. Así los datos aparecen en un par de minutos, sin esperar
la pasada de cada 15 minutos (que queda como respaldo).

La web NO descifra nada: solo tiene permiso para lanzar el Job tal como está definido (`roles/run.invoker` sobre
ese Job, nunca `roles/run.jobsExecutorWithOverrides`). La clave la abre el Job, con su propia cuenta de servicio.

    SII_JOB_INMEDIATO = projects/PROYECTO/locations/REGION/jobs/kickoffiva-sync-sii-pendientes
    SII_SINCRONIZAR_LOCAL = 1   (solo desarrollo: corre la sincronización en un hilo del mismo proceso)

Un solo Job inmediato a la vez, para todas las empresas (lote 1D.4): apretar ocho veces «Actualizar ahora», o que
ocho empresas se conecten en el mismo minuto, no lanza ocho Jobs. El Job de pendientes toma toda la cola, y el ritmo
(SII_RITMO_POR_MINUTO) y el freno de 402/429 (SII_FRENO_402_429) son de cada proceso: dos Jobs a la vez sumarían sus
consultas al proveedor. Antes de lanzar se reserva el lanzamiento en la base (`_reservar`), en una transacción con
un candado global (PostgreSQL: `pg_advisory_xact_lock(CANDADO_LANZAMIENTO)`; SQLite: la reserva de escritura) y la
fila de estado de la empresa bloqueada, así que vale entre procesos e instancias de Cloud Run. La reserva queda en esa
fila (columna en claro `job_lanzado`, el momento del lanzamiento) y en `auditoria` (evento `sii_job_lanzado`, solo con
el número de la empresa). No se lanza otro:
- mientras CUALQUIER empresa tenga una ejecución en curso (`en_curso_desde` de hace menos de BLOQUEO): un Job de
  pendientes (lanzado desde aquí o por el Scheduler) o la pasada diaria sigue trabajando. La primera carga de una
  empresa pasa de ESPERA_JOB, así que la espera sola no alcanzaba (revisión de 1D.4);
- mientras se haya lanzado un Job hace menos de ESPERA_JOB, para cualquier empresa, aunque ese Job ya haya atendido a
  la suya (puede no haber partido o seguir con otras de la cola). Se mira la columna `job_lanzado` de todas las filas
  y también la auditoría (las reservas de esa ventana que siguen abiertas), porque «Eliminar
  mi cuenta» borra la fila con su reserva y la auditoría no se borra;
- ni más de MAX_LANZAMIENTOS_HORA por empresa (se cuentan los eventos de la última hora).
Mientras corre la pasada diaria no hay lanzamiento inmediato. El pedido nunca se pierde: queda en cola (`solicitada`)
y lo toma la pasada de cada 15 minutos. Lo que la web no controla es el Scheduler: si una ejecución de pendientes pasa
de 15 minutos, la siguiente del Scheduler corre a la vez (docs/SINCRONIZACION-SII.md, paso 5 de la receta).
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
from datetime import datetime, timedelta

from sqlalchemy import func, select, text, update
from sqlalchemy.orm import aliased

from ..config import config
from ..db import sesion
from ..modelos import Auditoria
from ..seguridad import detalle_auditoria
from .modelo_sii import SincronizacionSii

log = logging.getLogger("kickoffiva.sii")
API_RUN = "https://run.googleapis.com/v2/{job}:run"
EVENTO_LANZADO, EVENTO_NO_LANZADO = "sii_job_lanzado", "sii_job_no_lanzado"
ESPERA_JOB = timedelta(minutes=5)  # después de lanzar un Job (para cualquier empresa), lo que se espera antes de otro
MAX_LANZAMIENTOS_HORA = 6  # por empresa; sobre eso el pedido queda en cola para la pasada de cada 15 minutos
# Llave del candado de PostgreSQL que pone en fila los lanzamientos de todas las empresas. Fija entre procesos e
# instancias (hash() de Python cambia en cada proceso), como las de acceso_celular.py y rutas/kiko.py.
CANDADO_LANZAMIENTO = int.from_bytes(hashlib.sha256(b"sii_job_inmediato").digest()[:8], "big", signed=True)


class _LanzamientoIncierto(Exception):
    """El pedido a Cloud Run salió (o pudo salir), pero no llegó la respuesta: el Job quizás partió."""


def _lanzar_job(job: str, empresa_id: int) -> bool:
    """True si Cloud Run aceptó el lanzamiento y False si lo rechazó. Si la respuesta no llegó después de abrir la
    conexión (un timeout de lectura, por ejemplo), lanza _LanzamientoIncierto."""
    import google.auth
    import google.auth.transport.requests
    import httpx

    cred, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    cred.refresh(google.auth.transport.requests.Request())
    # Sin «overrides»: el Job corre con sus argumentos fijos («pendientes») y toma la empresa de la cola (la ruta ya
    # dejó `solicitada`). Así la cuenta de la web solo necesita `run.jobs.run` (roles/run.invoker sobre el Job) y NO
    # `run.jobs.runWithOverrides`: con ese permiso, quien controle la web puede ejecutar código propio con la cuenta
    # del Job (la única que descifra las claves del SII y recibe la clave del mandatario).
    try:
        r = httpx.post(API_RUN.format(job=job), headers={"Authorization": f"Bearer {cred.token}"}, timeout=8, json={})
    except (httpx.ConnectError, httpx.ConnectTimeout):
        raise  # la conexión no se abrió: el pedido no salió
    except httpx.HTTPError:
        raise _LanzamientoIncierto() from None  # sin el texto: podría traer la dirección o el token
    if r.status_code >= 300:
        log.error("No se pudo lanzar el Job del SII (HTTP %s)", r.status_code)
        return False
    return True


def _reservas_abiertas():
    fallo = aliased(Auditoria)
    cerrado = select(fallo.id).where(fallo.evento == EVENTO_NO_LANZADO,
                                     fallo.detalle["id"].as_integer() == Auditoria.id).exists()
    return select(Auditoria).where(Auditoria.evento == EVENTO_LANZADO, ~cerrado)


def _reservar(empresa_id: int) -> tuple[datetime, int] | None:
    """Decide si corresponde lanzar un Job para la empresa y, si corresponde, deja anotado el lanzamiento y devuelve
    su momento (None si no corresponde). Todo en una transacción que parte con un candado global y bloquea además la
    fila de estado de la empresa (SELECT ... FOR UPDATE). La fila de una empresa no frena a las otras; el candado sí:
    dos pedidos simultáneos, de la misma empresa o de dos distintas y aunque lleguen a instancias distintas, pasan de
    a uno, y el segundo ya ve el lanzamiento del primero en `job_lanzado` y en la auditoría."""
    from .sincronizar_sii import BLOQUEO, ahora, reservar_escritura

    with sesion() as s:
        if s.get_bind().dialect.name == "postgresql":
            # cada consulta ve lo confirmado por quien tenía el candado antes (no una foto anterior a la espera)
            s.connection(execution_options={"isolation_level": "READ COMMITTED"})
            # candado de la transacción, para todas las empresas: se suelta solo al confirmar o deshacer
            s.execute(text("SELECT pg_advisory_xact_lock(CAST(:llave AS BIGINT))"), {"llave": CANDADO_LANZAMIENTO})
        reservar_escritura(s)  # SQLite: sin bloqueo de fila, se reserva la escritura de toda la base antes de leer
        est = s.scalar(select(SincronizacionSii).where(SincronizacionSii.empresa_id == empresa_id).with_for_update()
                       .execution_options(populate_existing=True))
        if est is None:
            return None  # sin pedido registrado no hay nada que lanzar
        t = ahora()
        ocupado = s.scalar(select(SincronizacionSii.id).where(SincronizacionSii.en_curso_desde > t - BLOQUEO)
                           .limit(1))
        if ocupado is not None:
            # hay una ejecución trabajando, en esta empresa o en otra (Job de pendientes o pasada diaria): otro Job
            # sumaría su ritmo y su freno a los de ella. El pedido queda en la cola de 15 minutos
            return None
        reciente = s.scalar(select(SincronizacionSii.id).where(SincronizacionSii.job_lanzado > t - ESPERA_JOB)
                            .limit(1))
        abiertas = _reservas_abiertas().where(Auditoria.creado > t - ESPERA_JOB)
        if reciente is not None or s.scalar(abiertas.limit(1)) is not None:
            # hay un Job lanzado hace poco, para esta empresa o para otra: puede no haber partido o seguir con la cola
            return None
        en_la_hora = s.scalar(select(func.count()).select_from(Auditoria)
                              .where(Auditoria.evento == EVENTO_LANZADO, Auditoria.creado > t - timedelta(hours=1),
                                     Auditoria.detalle["empresa"].as_integer() == empresa_id))
        if en_la_hora >= MAX_LANZAMIENTOS_HORA:
            return None
        # Columna en claro, por UPDATE directo: no pasa por el control de versión del sobre (la fila está bloqueada
        # por esta transacción, así que nadie más la cambia entretanto)
        s.execute(update(SincronizacionSii).where(SincronizacionSii.id == est.id).values(job_lanzado=t)
                  .execution_options(synchronize_session=False))
        evento = Auditoria(evento=EVENTO_LANZADO, actor="web", creado=t,
                           detalle=detalle_auditoria(EVENTO_LANZADO, empresa=empresa_id))
        s.add(evento)
        s.flush()
        return t, evento.id


def _anotar_no_lanzado(empresa_id: int, reserva: tuple[datetime, int]) -> None:
    """El lanzamiento reservado no salió: se borra la reserva (solo si sigue siendo la de este pedido) y se anota,
    para que el próximo pedido pueda intentarlo de nuevo sin esperar. El evento lleva el reloj de la reserva
    (`ahora`), igual que el «lanzado» que cierra."""
    from .sincronizar_sii import ahora, reservar_escritura

    try:
        with sesion() as s:
            if s.get_bind().dialect.name == "postgresql":
                s.connection(execution_options={"isolation_level": "READ COMMITTED"})
                s.execute(text("SELECT pg_advisory_xact_lock(CAST(:llave AS BIGINT))"), {"llave": CANDADO_LANZAMIENTO})
            reservar_escritura(s)
            momento, evento_id = reserva
            # El mismo instante puede pertenecer a otra reserva: se compara también su evento.
            ultimo = s.scalar(select(Auditoria.id).where(
                Auditoria.evento == EVENTO_LANZADO, Auditoria.creado == momento,
                Auditoria.detalle["empresa"].as_integer() == empresa_id).order_by(Auditoria.id.desc()).limit(1))
            if ultimo == evento_id:
                s.execute(update(SincronizacionSii)
                          .where(SincronizacionSii.empresa_id == empresa_id, SincronizacionSii.job_lanzado == momento)
                          .values(job_lanzado=None).execution_options(synchronize_session=False))
            s.add(Auditoria(evento=EVENTO_NO_LANZADO, actor="web", creado=ahora(),
                            detalle=detalle_auditoria(EVENTO_NO_LANZADO, empresa=empresa_id, id=evento_id)))
    except Exception as x:  # noqa: BLE001
        log.error("No se pudo anotar el lanzamiento fallido: %s", type(x).__name__)


def sincronizar_ya(empresa_id: int) -> bool:
    """Pide la sincronización de una empresa ahora. Nunca falla hacia la persona: si no se puede, queda la pasada
    de cada 15 minutos. Devuelve True si se lanzó."""
    job = os.environ.get("SII_JOB_INMEDIATO", "").strip()
    try:
        if job:
            reserva = _reservar(empresa_id)
            if reserva is None:
                # un Job recién lanzado o una ejecución en curso (para cualquier empresa), o el tope por hora de la
                # empresa: el pedido queda en la cola de 15 minutos
                return False
            # síncrono y corto: en Cloud Run un hilo que sigue después de la respuesta puede quedar sin CPU
            lanzado = incierto = False
            try:
                lanzado = bool(_lanzar_job(job, empresa_id))
            except _LanzamientoIncierto:
                # Revisión de Codex de lo integrado, hallazgo 14: Cloud Run pudo aceptar el pedido y perderse la
                # respuesta. Si la reserva se borrara, el clic siguiente lanzaría un segundo Job antes de que este tome
                # una empresa (cada uno con su propio freno 402/429). Se conserva hasta que venza ESPERA_JOB; el pedido
                # sigue en la cola de 15 minutos igual.
                incierto = True
                log.warning("Lanzamiento del Job del SII sin respuesta: puede haber partido; la reserva queda hasta que "
                            "venza la espera")
            finally:
                if not lanzado and not incierto:
                    _anotar_no_lanzado(empresa_id, reserva)
            return lanzado
        if not config.produccion and os.environ.get("SII_SINCRONIZAR_LOCAL") == "1":
            from .sincronizar_sii import sincronizar_empresa

            threading.Thread(target=sincronizar_empresa, args=(empresa_id,), daemon=True).start()
            return True
    except Exception as x:  # noqa: BLE001 - un problema aquí no debe impedir guardar la conexión
        log.error("Sincronización inmediata no disponible: %s", type(x).__name__)
    return False
