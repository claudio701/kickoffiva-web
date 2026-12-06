"""Sincronización automática con el SII: baja el Registro de Compras y Ventas de cada empresa conectada, lo carga
con el mismo parser de la subida manual y rehace la contabilidad. El cierre de IVA se calcula al vuelo desde los
documentos, así que queda al día apenas termina la carga.

Corre como Cloud Run Job aparte (`kickoffiva-sync-sii`), con su propia cuenta de servicio: es la única que puede
DESCIFRAR la llave KMS `claves-sii` y la única que recibe la clave del Mandatario Digital de Kickoff. La web solo
cifra y deja la empresa «pendiente».

    python -m app.miva.sincronizar_sii diario              todas las empresas conectadas (Cloud Scheduler, 1 vez al día)
    python -m app.miva.sincronizar_sii pendientes          solo las recién conectadas o con «Actualizar ahora» (cada 15 min)
    python -m app.miva.sincronizar_sii empresa ID [AAAA-MM] una empresa (soporte)

Vías, en orden: 1) Mandatario Digital (art. 9 inc. 3 del Código Tributario): el profesional de Kickoff entra con
su propio RUT y clave (SII_MANDATARIO_RUT / SII_MANDATARIO_CLAVE); 2) la clave del contribuyente guardada cifrada.

Lo que queda escrito:
- El estado de cada empresa va en `sincronizaciones_sii`. En claro, solo marcas de tiempo, contadores y estados de
  máquina; lo que trae contenido (cuántos documentos llegaron, qué meses tienen datos, avisos, situación tributaria
  y la marca «mandato verificado») va dentro del sobre cifrado de la fila (app/miva/modelo_sii.py).
- El texto para la persona no se guarda: la columna `mensaje_codigo` lleva una clave del catálogo MENSAJES.
- Registros (logs) y auditoría sin contenido: número interno de la empresa, estado y nombre del error (o su frase fija,
  si la armó el conector: conector_sii.motivo_registrable). Nunca un RUT, un folio, un monto, un nombre ni una clave.
- Un 402 o un 429 del proveedor (o su freno) deja la empresa en espera hasta la pasada diaria: no se reintenta cada
  15 minutos, porque diez 402/429 seguidos bloquean la conexión 24 horas. La marca que dura es el evento de auditoría
  `sii_sincronizacion_espera` (en la fila de estado se ve igual que otro «SII no disponible»). Si el 402/429 llega en
  una lectura extra, las lecturas extra que faltan de esa empresa no se piden y el resultado sigue «ok».
- El trabajo corre sin nadie mirando: ante la duda no usa una credencial y deja la empresa pendiente con su mensaje.

Etapa 1, lote 1A (PLAN-BASE-SII-2026-11-26.md):
- Qué meses se piden (plan_de_periodos): el actual y el anterior; los que dejó a medias una racha de fallas (1A.1); y
  la historia hasta completar un año, de a dos meses por pasada diaria (1A.6). La primera vez, solo los dos meses.
- Al tercer intento fallido seguido la empresa sale de la cola de 15 minutos y espera la pasada diaria (1A.2). Una
  clave rechazada o «sin permiso» deja la cuenta en cero: el intento siguiente es de una conexión nueva.
- Si el SII rechaza la clave del mandatario de Kickoff, la vía se corta al primer rechazo, en este proceso y en los
  siguientes, hasta `python -m app.admin levantar-mandatario` (1A.3).
- Más de 1.000 documentos de un tipo en el mes (RcvSobreLimite): «error» con el mensaje «interno», fuera de la cola de
  15 minutos (1A.4).
- Un libro cuya respuesta llega vacía conserva la carga anterior; la consulta queda por revisar.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import re
import sys
import threading
import traceback
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from .. import cifrado, claves_sii, sobre
from .. import rut as rutmod
from ..claves_sii import descifrar as descifrar_sii
from ..config import config
from ..db import resumen_error, sesion
from ..modelos import Auditoria, Documento, Empresa
from ..seguridad import EVENTO_EMPRESA_BORRADA, EVENTO_MANDATO_RETIRADO, EVENTO_MANDATO_VENCIDO, detalle_auditoria
from . import carga, cierre, conector_sii, rcv
from .conector_sii import (ClaveInvalida, ConectorNoConfigurado, Credencial, LIBROS, ProveedorSinCupo, SiiNoDisponible,
                           SinPermiso)
from .modelo_sii import SincronizacionSii

log = logging.getLogger("kickoffiva.sii")
# Bibliotecas de conexión HTTP: en nivel informativo anotan la dirección completa de cada llamada, y el RUT de la
# empresa va en la dirección del proveedor del SII. En este trabajo quedan en nivel de aviso (igual que en la web).
REGISTRADORES_HTTP = ("httpx", "httpcore", "httpx2", "httpcore2")
EVENTO, EVENTO_REEMPLAZADA = "sii_sincronizacion", "sii_sincronizacion_reemplazada"
# Resultado de un 402/429 del proveedor (o de su freno) que dejó la empresa en espera hasta la pasada diaria. Va EN VEZ
# de EVENTO, con el mismo detalle (empresa y estado): el último evento «sii_sincronizacion*» de la empresa dice si
# sigue en espera. Es la marca que dura de esa espera: no hay columna para ella y en la fila de estado se ve igual que
# otro «SII no disponible» (error + sii_caido + `solicitada` vacía, lo mismo que deja un 409 en la pasada diaria).
# También lo deja un libro con más de 1.000 documentos de un tipo (RcvSobreLimite, lote 1A.4), con el mensaje «interno».
EVENTO_ESPERA = "sii_sincronizacion_espera"
MESES_PRIMERA_VEZ = 12  # se mantiene cargado un año (el remanente de IVA lo necesita); llega en varias pasadas (1A.6)
BLOQUEO = timedelta(minutes=30)  # si un proceso murió a medias, otro puede tomar la empresa después de esto
# Tope de reintentos (lote 1A.2): al tercer intento fallido seguido la empresa sale de la cola de 15 minutos y espera la
# pasada diaria (15 min, 15 min y después un día). Así un error que se repite no gasta consultas cada 15 minutos. Un
# «ok», una clave rechazada o «sin permiso» dejan la cuenta en cero (`_guardar`).
MAX_INTENTOS_COLA = 3
# Primera carga en dos tiempos (lote 1A.6): la primera vez, el mes actual y el anterior; la historia hasta completar
# MESES_PRIMERA_VEZ llega en las pasadas siguientes, de a estos meses por pasada (plan_de_periodos).
MESES_HISTORIA_POR_PASADA = 2
# Los meses «frescos»: el actual y el anterior, que toda corrida pide (hay facturas que llegan tarde y el IVA del mes
# anterior se declara hasta el 20 o el 28). Ahí un libro con más de 1.000 documentos corta la corrida (1A.4, D4).
MESES_FRESCOS = 2
CHILE = ZoneInfo("America/Santiago")
# Marcas en `huellas` (dentro del sobre) para los libros que se pidieron y no dejaron un archivo cargado. Con ellas la
# historia sabe qué meses ya pidió y no los vuelve a pedir. Solo las deja la sincronización automática; una corrida con
# períodos fijos (soporte: `empresa ID AAAA-MM`) no las escribe. Nunca son iguales a la huella de un archivo (64
# hexadecimales), así que un archivo que llega después se carga.
HUELLA_SIN_RESPUESTA = "sin_respuesta"  # el conector no supo decir si hay documentos (None): no se borra nada
# El proveedor confirmó vacío pero «todo vacío no borra» no dejó aplicarlo y no había nada guardado. Cuando una corrida
# trae datos (el proveedor sí está entregando los libros de la empresa), estas marcas se borran y esos meses se vuelven
# a pedir: si el vacío era un mandato que todavía no funcionaba, sus libros no se pierden.
HUELLA_VACIO_SIN_CONFIRMAR = "vacio_sin_confirmar"
# Más de 1.000 documentos de un tipo en un mes de la historia o de la racha (RcvSobreLimite): sin la consulta
# asíncrona no se puede traer, y pedirlo cada día solo gasta consultas. Queda por revisar (registro WARNING). Si ya
# había carga, el límite se registra por separado sin reemplazar la huella del archivo.
HUELLA_SOBRE_LIMITE = "sobre_limite"
# Un libro cargado con una VERSION_LECTURA anterior queda pendiente de relectura en el sobre. Esta marca se usa en la
# copia de trabajo para que la planificación lo vuelva a pedir, sin perder la huella de la carga anterior.
HUELLA_RELEER = "releer"
MARCAS = frozenset({HUELLA_SIN_RESPUESTA, HUELLA_VACIO_SIN_CONFIRMAR, HUELLA_SOBRE_LIMITE, HUELLA_RELEER})
# Una marca HUELLA_SIN_RESPUESTA vence a los tantos días de la última vez que se puso (revisión de Codex de lo
# integrado, hallazgo 3): el proveedor pudo fallar ese día (un resumen vacío con un estado del SII que no es 0) y el mes
# tendría documentos. Así se vuelve a pedir una vez por semana, sin gastar una consulta cada día.
REINTENTO_SIN_RESPUESTA = timedelta(days=7)


def huella_vacia() -> str:
    """La huella de un libro que quedó en cero por un vacío confirmado: la de un archivo vacío (lleva VERSION_LECTURA)."""
    return rcv.huella_libro(b"")


# Catálogo de frases para la persona. La base guarda solo la clave (columna `mensaje_codigo`); el texto se arma al
# mostrar. Toda llamada a `_guardar` pasa una de estas claves, o None.
MENSAJES = {
    "pendiente": "Estamos trayendo tus datos del SII. Toma un par de minutos.",
    "sin_conector": "Recibimos tu conexión. Estamos activando la lectura automática de tu empresa: no tienes que hacer nada.",
    # 26-11-2026 (B8): sin mandar a la clave, que puede seguir «En preparación», y sin prometer WhatsApp a quien no
    # dejó su número. FRASES_ANTIGUAS (app/cifrado_total.py) y la migración 0014 guardan la frase antigua a propósito.
    "por_verificar": "Recibimos tu aviso. Antes de leer tus datos con el mandato confirmamos contigo que la empresa es "
                     "tuya; te contactamos por WhatsApp o por correo.",
    "clave_invalida": "El SII no aceptó tu clave. Si la cambiaste, escríbela de nuevo.",
    "sin_permiso": "Aún no vemos tu autorización en el SII, o venció. Revisa que Kickoff aparezca como tu Mandatario Digital.",
    "sii_caido": "El SII no respondió. Lo intentamos de nuevo solos más tarde.",
    "archivo_raro": "El SII entregó un archivo que no pudimos leer. Ya estamos revisando.",
    "interno": "Tuvimos un problema al traer tus datos. Ya estamos revisando.",
}


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def _utc(d: datetime | None) -> datetime | None:
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


def hoy_chile() -> datetime:
    """La hora del trabajo (`ahora`, en UTC) en Chile: de ella salen los meses que se piden."""
    return ahora().astimezone(CHILE)


def periodos_a_bajar(primera_vez: bool, hoy: datetime | None = None) -> list[str]:
    """Del más nuevo al más antiguo. Con `primera_vez`, los MESES_PRIMERA_VEZ meses que la sincronización mantiene
    cargados (el año que necesita el remanente de IVA); si no, el mes actual y el anterior (hay facturas que llegan
    tarde y el IVA del mes anterior se declara hasta el 20 o el 28). Qué meses pide cada corrida automática lo decide
    `plan_de_periodos`."""
    p = f"{(hoy or hoy_chile()):%Y-%m}"
    meses = [p]
    for _ in range((MESES_PRIMERA_VEZ if primera_vez else MESES_FRESCOS) - 1):
        meses.append(cierre._anterior(meses[-1]))
    return meses


def _cubierto(huellas: dict, periodo: str) -> bool:
    """El mes ya se pidió entero: sus dos libros tienen huella (de un archivo cargado) o una marca. HUELLA_RELEER no
    cuenta: ese libro se leyó con una regla anterior y se vuelve a pedir."""
    return all(huellas.get(f"{periodo}:{libro}") not in (None, HUELLA_RELEER) for libro in LIBROS)


def plan_de_periodos(ultima_ok: datetime | None, huellas: dict, hoy: datetime | None = None,
                     vencidas: frozenset | set = frozenset()) -> tuple[list[str], list[str]]:
    """Meses que pide una corrida automática, del más nuevo al más antiguo: (refresco, historia).

    - Refresco: siempre el mes actual y el anterior. Además, si la última corrida buena fue antes (una racha de fallas,
      lote 1A.1), los meses desde el de esa corrida que ya estaban cargados: se cargaron a medias (enero cargado el 15
      de enero no trae lo que llegó después). Los meses de la racha que nunca se pidieron entran como historia.
    - Historia (lote 1A.6): la primera vez no hay; después, en cada pasada, los MESES_HISTORIA_POR_PASADA meses más
      nuevos que todavía no se han pedido, dentro de los MESES_PRIMERA_VEZ. Un mes que ya tiene sus dos libros
      (huella o marca) no se vuelve a pedir (1A.2). Así la primera carga hace unas 35 consultas en vez de 194, y un año
      de historia o una racha larga se reparten en varias pasadas diarias (riesgo 5 del plan).
    Un libro marcado con más de 1.000 documentos (HUELLA_SOBRE_LIMITE) no se vuelve a pedir, ni dentro de una racha.
    Los primeros MESES_FRESCOS del refresco son los frescos; los que siguen son de la racha (`_bajar` cuenta con eso).

    Revisión de Codex de lo integrado: un libro con HUELLA_RELEER no está cubierto (hallazgo 1), y un mes con un libro
    en `vencidas` (su HUELLA_SIN_RESPUESTA venció, `_sin_respuesta_vencidas`) vuelve a la historia aunque esté cubierto,
    salvo que tenga un libro con HUELLA_SOBRE_LIMITE (hallazgo 3)."""
    hoy = hoy or hoy_chile()
    objetivo = periodos_a_bajar(True, hoy)
    fresco = objetivo[:MESES_FRESCOS]
    if ultima_ok is None:
        return fresco, []
    desde = cierre._anterior(f"{_utc(ultima_ok).astimezone(CHILE):%Y-%m}")

    def sobre_limite(p: str) -> bool:
        return any(huellas.get(f"{p}:{libro}") == HUELLA_SOBRE_LIMITE for libro in LIBROS)

    def por_pedir(p: str) -> bool:
        if not _cubierto(huellas, p):
            return True
        return not sobre_limite(p) and any(f"{p}:{libro}" in vencidas for libro in LIBROS)

    anteriores = objetivo[MESES_FRESCOS:]
    refresco = fresco + [p for p in anteriores if p >= desde and _cubierto(huellas, p) and not sobre_limite(p)]
    historia = [p for p in anteriores if p not in refresco and por_pedir(p)]
    # Los meses que ya salieron de la ventana y se leyeron con una VERSION_LECTURA anterior también se releen, después
    # de los de la ventana (revisión de Codex de lo integrado, hallazgo 1)
    viejos = sorted({k[:7] for k, v in huellas.items() if v == HUELLA_RELEER and k[:7] < objetivo[-1]}, reverse=True)
    return refresco, (historia + viejos)[:MESES_HISTORIA_POR_PASADA]


def _sin_respuesta_vencidas(huellas: dict, fechas: dict, hoy: datetime | None = None) -> set[str]:
    """Libros con una marca HUELLA_SIN_RESPUESTA puesta hace REINTENTO_SIN_RESPUESTA o más, o sin fecha (de antes de la
    revisión): su mes se vuelve a pedir (revisión de Codex de lo integrado, hallazgo 3). `fechas` es el campo
    `sin_respuesta` del sobre."""
    limite = (hoy or hoy_chile()).date() - REINTENTO_SIN_RESPUESTA

    def vencida(clave: str) -> bool:
        try:
            return date.fromisoformat(fechas.get(clave) or "") <= limite
        except (TypeError, ValueError):
            return True

    return {k for k, v in huellas.items() if v == HUELLA_SIN_RESPUESTA and vencida(k)}


def _referencia_racha(est: SincronizacionSii) -> datetime | None:
    """Desde cuándo cuenta una racha de fallas (1A.1): la última pasada automática buena (`revisada`). Una corrida con
    períodos fijos (soporte) mueve `ultima_ok`, que ve la persona, pero no esta referencia: si no, los meses cargados a
    medias antes de la racha ya no se volverían a pedir (revisión de Codex de lo integrado, hallazgo 12). Una fila de
    antes de la revisión (sin `revisada`) usa `ultima_ok`."""
    if est.revisada is None:
        return est.ultima_ok
    return datetime.fromisoformat(est.revisada) if est.revisada else None


def credencial_mandatario() -> Credencial | None:
    """La clave del mandatario solo existe en el entorno del Job (Secret Manager), nunca en la web."""
    r, clave = os.environ.get("SII_MANDATARIO_RUT", "").strip(), os.environ.get("SII_MANDATARIO_CLAVE", "")
    if not r or not rutmod.valido(r):
        return None
    referencia = os.environ.get("SII_MANDATARIO_SECRET_VERSION", "").strip()
    if referencia:
        from . import secreto_mandatario
        if clave or not secreto_mandatario.version_valida(referencia):
            return None
        try:
            clave = secreto_mandatario.acceder_version(referencia)
        except ValueError:
            return None
        return Credencial("mandatario", rutmod.normalizar(r), clave, referencia)
    if config.produccion or not clave:
        return None
    return Credencial("mandatario", rutmod.normalizar(r), clave)


# ---------------------------------------------------------------- corte del Mandatario Digital (lote 1A.3)
# Si el SII rechaza la clave del mandatario de Kickoff, seguir probándola con cada empresa puede hacer que el SII la
# bloquee, y entonces se cae la vía para todos los clientes. Al primer ClaveInvalida por esa vía la credencial no se usa
# más en el proceso y queda el evento durable conector_sii.EVENTO_MANDATARIO_BLOQUEADO, con solo la huella HMAC de la
# credencial (sin RUT ni clave). Cada proceso lee esos eventos la primera vez que va a usar la credencial: si su huella
# coincide con un corte que no se levantó, no la usa. Cambiar la clave en Secret Manager cambia la huella. La marca se
# levanta con `python -m app.admin levantar-mandatario ID`, que agrega EVENTO_MANDATARIO_LEVANTADO con {"id": ID} (la
# auditoría solo admite agregar). Mientras dura el corte, las empresas sin clave propia quedan en «error» con el mensaje
# «interno», fuera de la cola de 15 minutos, sin una sola consulta al SII.
EVENTO_MANDATARIO_LEVANTADO = "sii_mandatario_levantado"
ESPERA_PRIMER_INGRESO = 300  # segundos que un hilo espera el primer ingreso de otro con la misma credencial


def marcas_vigentes(s) -> dict[int, str]:
    """Cortes del mandatario que no se han levantado: {número del evento de auditoría: huella de la credencial}."""
    cortes, levantados = {}, set()
    eventos = (conector_sii.EVENTO_MANDATARIO_BLOQUEADO, EVENTO_MANDATARIO_LEVANTADO)
    for a in s.scalars(select(Auditoria).where(Auditoria.evento.in_(eventos)).order_by(Auditoria.id)):
        d = a.detalle if isinstance(a.detalle, dict) else {}
        if a.evento == conector_sii.EVENTO_MANDATARIO_BLOQUEADO:
            huella = d.get(conector_sii.DETALLE_HUELLA_CREDENCIAL)
            if isinstance(huella, str):
                cortes[a.id] = huella
        elif isinstance(d.get("id"), int):
            levantados.add(d["id"])
    return {i: h for i, h in cortes.items() if i not in levantados}


class _CorteMandatario:
    """Estado del corte en este proceso, por huella de la credencial: «probando» (un hilo hace el primer ingreso y los
    demás esperan su resultado, así varios hilos a la vez no prueban una clave mala), «probada» o «cortada». Lo que dice
    la auditoría se lee una vez por huella y por proceso."""

    PROBANDO, PROBADA, CORTADA = "probando", "probada", "cortada"

    def __init__(self):
        self._cond = threading.Condition()
        self._estado: dict[str, str] = {}
        self._leidas: set[str] = set()
        # quién hace el primer ingreso de cada huella: solo ese hilo puede soltarlo (revisión de 1A, hallazgo 4)
        self._probador: dict[str, int] = {}
        # cortes de este proceso cuyo evento durable todavía no se guardó (revisión de Codex, hallazgo 15)
        self._sin_guardar: set[str] = set()

    def entrar(self, huella: str, *, versionado: bool = False) -> bool:
        """True si este hilo puede usar la credencial (si nadie la había probado, este hace el primer ingreso y debe
        terminar con `probada`, `cortar` o `soltar`). False si está cortada. Si el primer ingreso de otro hilo no
        termina a tiempo, SiiNoDisponible: esta empresa se reintenta como cualquier SII que no respondió."""
        with self._cond:
            if huella not in self._leidas:
                with sesion() as s:
                    marcas = marcas_vigentes(s)
                    vigente = huella in marcas.values()
                    if versionado and marcas:
                        filas = s.scalars(select(Auditoria).where(Auditoria.id.in_(list(marcas))))
                        vigente = vigente or any(not isinstance(a.detalle, dict)
                                                 or a.detalle.get("revision") != "version_fija" for a in filas)
                self._leidas.add(huella)
                if vigente:
                    self._estado[huella] = self.CORTADA
                    log.critical("La vía del Mandatario Digital está cortada: el SII rechazó antes su clave. No se usa "
                                 "hasta levantar la marca (python -m app.admin levantar-mandatario)")
            if not self._cond.wait_for(lambda: self._estado.get(huella) != self.PROBANDO, timeout=ESPERA_PRIMER_INGRESO):
                raise SiiNoDisponible()
            estado = self._estado.get(huella)
            if estado == self.CORTADA:
                return False
            if estado is None:
                self._estado[huella] = self.PROBANDO
                self._probador[huella] = threading.get_ident()
            return True

    def exigir_vigente(self, huella: str) -> None:
        with self._cond:
            if self._estado.get(huella) == self.CORTADA:
                raise ClaveInvalida()

    def probada(self, huella: str) -> None:
        with self._cond:
            if self._estado.get(huella) == self.PROBANDO:
                self._estado[huella] = self.PROBADA
                self._probador.pop(huella, None)
                self._cond.notify_all()

    def soltar(self, huella: str) -> None:
        """El primer ingreso terminó sin saber si la clave sirve (p. ej. el SII no respondió): otro hilo puede probar.
        Solo lo suelta el hilo que lo hace. Un hilo que se cansó de esperar (SiiNoDisponible en `entrar`) también pasa
        por aquí, y no puede borrar el primer ingreso de otro que sigue en curso: el siguiente hilo que espera probaría
        la misma clave en paralelo."""
        with self._cond:
            if self._estado.get(huella) == self.PROBANDO and self._probador.get(huella) == threading.get_ident():
                del self._estado[huella]
                del self._probador[huella]
                self._cond.notify_all()

    def cortar(self, huella: str) -> bool:
        """Corta la credencial en este proceso. True si recién se cortó (hay que dejar el evento durable: queda
        pendiente de guardar hasta `guardado`)."""
        with self._cond:
            nuevo = self._estado.get(huella) != self.CORTADA
            self._estado[huella] = self.CORTADA
            self._probador.pop(huella, None)
            if nuevo:
                self._sin_guardar.add(huella)
            self._cond.notify_all()
            return nuevo

    def tomar_sin_guardar(self, huella: str) -> bool:
        """True si el evento durable de este corte falta y le toca a este hilo guardarlo (uno a la vez). Si falla, lo
        devuelve con `sin_guardar`."""
        with self._cond:
            if huella not in self._sin_guardar:
                return False
            self._sin_guardar.discard(huella)
            return True

    def sin_guardar(self, huella: str) -> None:
        with self._cond:
            self._sin_guardar.add(huella)

    def olvidar(self) -> None:
        """Lo que sabe un proceso nuevo: nada (para las pruebas)."""
        with self._cond:
            self._estado.clear()
            self._leidas.clear()
            self._probador.clear()
            self._sin_guardar.clear()
            self._cond.notify_all()


_CORTE = _CorteMandatario()


class _ConectorMandatario:
    """El conector, mientras se usa la clave del mandatario. La primera descarga que responde prueba que la clave sirve
    (también «sin permiso» para esa empresa o «más de 1.000 documentos»: el ingreso funcionó) y deja seguir a los hilos
    que esperaban. ClaveInvalida y los demás errores los atiende sincronizar_empresa."""

    def __init__(self, conector, huella: str, comprobar=None):
        self._conector, self._huella = conector, huella
        self._comprobar = comprobar or (lambda: None)  # Codex E2, hallazgo 5: antes de cada consulta nueva

    def descargar(self, credencial, *argumentos):
        _CORTE.exigir_vigente(self._huella)
        self._comprobar()
        try:
            contenido = self._conector.descargar(credencial, *argumentos)
        except (SinPermiso, conector_sii.RcvSobreLimite):
            _CORTE.probada(self._huella)
            raise
        _CORTE.probada(self._huella)
        return contenido

    def __getattr__(self, nombre):
        valor = getattr(self._conector, nombre)
        if not callable(valor):
            return valor

        def consultar(*argumentos, **opciones):
            self._comprobar()
            return valor(*argumentos, **opciones)

        return consultar


def _cortar_mandatario(huella: str, versionado: bool = False) -> None:
    """Primer ClaveInvalida por la vía del mandatario: la corta en este proceso y deja el evento durable y el registro
    CRITICAL (riesgo 4 del plan: una marca falsa corta la vía para todos; por eso se puede levantar)."""
    if _CORTE.cortar(huella):
        log.critical("SII rechazó la clave del Mandatario Digital de Kickoff: la vía del mandatario no se usa más en "
                     "este proceso ni en los siguientes hasta levantar la marca (python -m app.admin "
                     "levantar-mandatario)")
    _guardar_corte(huella, versionado)  # si otro hilo ya la cortó, solo si su marca no se alcanzó a guardar


def _guardar_corte(huella: str, versionado: bool = False) -> None:
    """Deja el evento durable del corte, si falta. Si la base falla, el corte vale igual en este proceso y la marca
    queda pendiente: la reintenta la próxima empresa que llegue a la vía cortada, sin consultar al SII. Antes no se
    reintentaba y el proceso siguiente volvía a probar la clave rechazada (revisión de Codex de lo integrado,
    hallazgo 15)."""
    if not _CORTE.tomar_sin_guardar(huella):
        return
    evento = conector_sii.EVENTO_MANDATARIO_BLOQUEADO
    try:
        with sesion() as s:
            campos = {conector_sii.DETALLE_HUELLA_CREDENCIAL: huella}
            if versionado:
                campos["revision"] = "version_fija"
            s.add(Auditoria(evento=evento, actor=(os.environ.get("CLOUD_RUN_JOB") or "sync-sii")[:80],
                            detalle=detalle_auditoria(evento, **campos)))
    except Exception as x:  # noqa: BLE001 - el corte en este proceso ya vale; se registra sin contenido
        _CORTE.sin_guardar(huella)
        log.error("No se guardó la marca del corte del mandatario (se reintenta con la próxima empresa): %s",
                  _sin_contenido(x))


def reservar_escritura(s) -> None:
    """SQLite (desarrollo y pruebas) no tiene bloqueo de fila e ignora FOR UPDATE: para que «leer y después
    escribir» no se intercale con otra conexión, se reserva la escritura de la base antes de leer (BEGIN IMMEDIATE),
    si la transacción aún no escribió nada. En PostgreSQL no hace nada: ahí manda el FOR UPDATE de la fila."""
    if s.get_bind().dialect.name != "sqlite":
        return
    s.flush()  # lo pendiente de la sesión se escribe primero: si escribe algo, la reserva ya queda tomada
    if not s.connection().connection.driver_connection.in_transaction:
        s.execute(text("BEGIN IMMEDIATE"))


def estado_de(s, empresa_id: int, para_escribir: bool = False) -> SincronizacionSii:
    """Fila de estado de la empresa (la crea si falta). Por omisión NO bloquea: es una lectura común.

    Con `para_escribir=True` la lee con bloqueo de fila (SELECT ... FOR UPDATE en PostgreSQL; en SQLite, reservando
    la escritura) y vuelve a traerla de la base aunque la sesión ya la tuviera cargada (`populate_existing`): quien
    va a cambiar el sobre, la solicitud o la configuración queda en fila con el Job que guarda su resultado, y nadie
    trabaja sobre una copia vieja ni pisa al otro."""
    q = select(SincronizacionSii).where(SincronizacionSii.empresa_id == empresa_id)
    if para_escribir:
        reservar_escritura(s)
        q = q.with_for_update().execution_options(populate_existing=True)
    e = s.scalar(q)
    if e is None:
        # Dos peticiones pueden ver a la vez que falta (FOR UPDATE no bloquea una fila que no existe) y crearla: la
        # segunda choca con la restricción única. Se crea en un punto de guardado y, si choca, se lee la que creó la
        # otra (revisión de Codex de lo integrado, hallazgo 19).
        try:
            with s.begin_nested():
                e = SincronizacionSii(empresa_id=empresa_id, estado="sin_conectar", huellas={}, intentos_fallidos=0,
                                      documentos=0)
                s.add(e)
        except IntegrityError:
            e = s.scalar(q)
            if e is None:
                raise
    if para_escribir and e.estado == "clave_invalida" and e.clave_rechazada is None:
        # Una fila anterior solo registraba el rechazo en el estado compartido con el mandato.
        e.clave_rechazada = _version_clave(s.get(Empresa, empresa_id))
    return e


# Decisión del dueño (H1): la verificación que dio la clave guardada (también la del representante con su RUT
# personal) se vuelve a probar cuando su última evidencia tiene más de estos días. Vencer no borra nada: la corrida
# siguiente prueba primero la clave propia y después el mandatario; solo un rechazo de esa clave (ClaveInvalida o
# SinPermiso) quita la verificación. Un error pasajero (SII caído, respuesta ilegible) no la quita.
VIGENCIA_MANDATO_PROPIO = timedelta(days=30)
# Lote 2A.2: la verificación del mandato (por soporte o por la clave) deja de valer a los 12 meses de su inicio
# (`inicio_mandato`, sellado en el sobre como `mandato_desde`). Renovar con la clave cada 30 días no mueve el inicio.
# Desde el mes 11 queda «por vencer» (`estado_mandato`). Al vencer, la corrida siguiente la quita (evento
# EVENTO_MANDATO_VENCIDO) sin borrar datos; si la clave guardada sigue trayendo libros de la empresa, esa misma corrida
# la vuelve a acreditar con un inicio nuevo. Avisar a la persona (correo/WhatsApp) es un envío: queda para después.
VIGENCIA_MANDATO_MESES = 12
AVISO_MANDATO_MESES = 11
# EVENTO_MANDATO_VENCIDO (seguridad.py): lo deja `_revisar_vigencia_mandato` al quitar una verificación vencida


def _mas_meses(d: datetime, meses: int) -> datetime:
    """La misma fecha `meses` después; si ese mes no tiene el día (31, 29 de febrero), el último día del mes."""
    total = d.month - 1 + meses
    anio, mes = d.year + total // 12, total % 12 + 1
    siguiente = date(anio + (mes == 12), mes % 12 + 1, 1)
    return d.replace(year=anio, month=mes, day=min(d.day, (siguiente - timedelta(days=1)).day))


def _inicio_sellado(est: SincronizacionSii) -> datetime | None:
    """El `mandato_desde` del sobre, solo si es de la `revision_mandato` actual y legible."""
    d = est.mandato_desde
    if not (isinstance(d, dict) and d.get("rev") == (est.revision_mandato or 0)):
        return None
    try:
        f = datetime.fromisoformat(d.get("t") or "")
    except (TypeError, ValueError):
        return None
    return f if f.tzinfo is not None else None


def inicio_mandato(est: SincronizacionSii) -> datetime | None:
    """Inicio de la cadena de verificación vigente (lote 2A.2): el `mandato_desde` del sobre si es de la
    `revision_mandato` actual; si no (fila anterior al lote o soporte volvió a decidir con `admin verificar-mandato`,
    que sube la revisión), la columna `mandatario_verificado`. None si no hay verificación."""
    if est.mandatario_verificado is None:
        return None
    return _inicio_sellado(est) or _utc(est.mandatario_verificado)


def vencimiento_mandato(est: SincronizacionSii) -> datetime | None:
    """Momento en que la verificación deja de valer (inicio + VIGENCIA_MANDATO_MESES); None sin verificación."""
    inicio = inicio_mandato(est)
    return _mas_meses(inicio, VIGENCIA_MANDATO_MESES) if inicio is not None else None


def _fijar_inicio_mandato(est: SincronizacionSii, inicio: datetime) -> None:
    est.mandato_desde = {"t": _utc(inicio).isoformat(), "rev": est.revision_mandato or 0}


def _confirmacion_por_clave(est: SincronizacionSii) -> datetime | None:
    """Momento de la última evidencia de la clave guardada (sellado en el sobre); None si no hay o es ilegible."""
    fuente = est.mandato_fuente
    if fuente is None:  # compatibilidad hasta que el Job revise esta fila bajo bloqueo
        return _utc(est.mandatario_verificado) if est.mandatario_verificado is not None else None
    if fuente != "clave":
        return None
    try:
        fecha = datetime.fromisoformat(est.mandato_confirmado or "")
    except ValueError:
        return None
    return fecha if fecha.tzinfo is not None else None


def mandato_verificado(est: SincronizacionSii, *, momento: datetime | None = None) -> bool:
    """La fecha en claro permite buscar. La procedencia y la confirmación automática se sellan en el sobre. Una
    verificación por clave con más de VIGENCIA_MANDATO_PROPIO sigue verificada hasta que la clave se vuelva a probar
    (`_reprueba_pendiente`)."""
    if (est.mandatario_verificado is None or est.verificado is not True or est.titularidad is not True
            or est.mandato_bloqueado is True):
        return False
    t = momento or ahora()
    if t >= vencimiento_mandato(est):  # lote 2A.2: 12 meses desde el inicio, por soporte o por clave
        return False
    if est.mandato_fuente == "soporte":
        return True
    fecha = _confirmacion_por_clave(est)
    return fecha is not None and fecha <= t


def estado_mandato(est: SincronizacionSii, *, momento: datetime | None = None) -> str:
    """Para mostrar o avisar (lote 2A.2): "sin_verificar", "vigente", "por_vencer" (desde el mes
    AVISO_MANDATO_MESES de la cadena, también con fuente=clave: la renovación cada 30 días no mueve el inicio) o
    "vencido" (las marcas siguen puestas pero pasaron los 12 meses; la corrida siguiente las quita)."""
    t = momento or ahora()
    if mandato_verificado(est, momento=t):
        return "por_vencer" if t >= _mas_meses(inicio_mandato(est), AVISO_MANDATO_MESES) else "vigente"
    if (est.mandatario_verificado is not None and est.verificado is True and est.titularidad is True
            and est.mandato_bloqueado is not True and t >= vencimiento_mandato(est)):
        return "vencido"
    return "sin_verificar"


def _reprueba_pendiente(est: SincronizacionSii, momento: datetime | None = None) -> bool:
    """¿La verificación vino de la clave guardada y su última evidencia ya tiene más de VIGENCIA_MANDATO_PROPIO? Toca
    volver a probar esa clave antes que el mandatario. La que dio soporte no vence."""
    t = momento or ahora()
    if not mandato_verificado(est, momento=t) or est.mandato_fuente == "soporte":
        return False
    return t > _confirmacion_por_clave(est) + VIGENCIA_MANDATO_PROPIO


def _ultima_decision_mandato(s, empresa_id: int) -> str | None:
    """La última decisión de soporte sobre esa empresa. Lo anterior a un EVENTO_EMPRESA_BORRADA de ese mismo número
    es de otra empresa: SQLite reutiliza números (riesgo 3 del lote 2B, menor 13 de la revisión)."""
    evento = s.scalar(select(Auditoria.evento).where(
        Auditoria.evento.in_(("mandato_desverificado", "mandato_verificado", EVENTO_EMPRESA_BORRADA)),
        Auditoria.detalle["empresa"].as_integer() == empresa_id,
    ).order_by(Auditoria.id.desc()).limit(1))
    return None if evento == EVENTO_EMPRESA_BORRADA else evento


def _mandato_bloqueado(s, est: SincronizacionSii) -> bool:
    """Recupera la última decisión administrativa si la fila precede a la marca cifrada."""
    if est.mandato_bloqueado is None:
        est.mandato_bloqueado = _ultima_decision_mandato(s, est.empresa_id) == "mandato_desverificado"
    return est.mandato_bloqueado


def _quitar_verificacion_mandato(est: SincronizacionSii) -> None:
    est.mandatario_verificado = est.mandato_confirmado = est.mandato_fuente = None
    est.mandato_desde = est.mandato_evidencia = None
    est.verificado = est.titularidad = False


# Nombre público para el módulo de borrado (riesgo 2 del lote 2B: usaba la privada)
quitar_verificacion_mandato = _quitar_verificacion_mandato


def _actor() -> str:
    """La ejecución del trabajo (Codex E2, hallazgo 13; lote 2C.4): CLOUD_RUN_EXECUTION, el trabajo o «sync-sii»."""
    from ..supresiones import actor_ejecucion

    return actor_ejecucion("sync-sii")


EVENTO_ACCESO = "sii_acceso"  # empresa, via (VIAS_SII), estado (resultado del intento): uno por credencial probada


def _auditar_acceso(ej: Ejecucion, resultado: str) -> None:
    """Cada intento de acceso al SII, en su propia transacción y sin exigir el bloqueo: queda aunque la pasada pierda
    la empresa antes de guardar. Si la base falla, se registra sin contenido y la pasada sigue."""
    try:
        with sesion() as s:
            s.add(Auditoria(evento=EVENTO_ACCESO, actor=_actor(), detalle=detalle_auditoria(
                EVENTO_ACCESO, empresa=ej.empresa_id, via=ej.via_auditoria, estado=resultado)))
    except Exception as x:  # noqa: BLE001
        log.error("No se auditó un acceso al SII (empresa=%s): %s", ej.empresa_id, _sin_contenido(x))


def otras_cuentas_verificadas(s, empresa_id: int) -> list[int]:
    """Lote 2A.1: otras empresas (de otras cuentas) con el mismo RUT y la columna `mandatario_verificado` puesta.
    No abre sus sobres: una fila ajena dañada no puede tumbar la corrida de esta empresa."""
    rut_hash = s.scalar(select(Empresa.rut_hash).where(Empresa.id == empresa_id))
    if rut_hash is None:
        return []
    return sorted(s.scalars(select(SincronizacionSii.empresa_id)
                            .join(Empresa, Empresa.id == SincronizacionSii.empresa_id)
                            .where(Empresa.rut_hash == rut_hash, Empresa.id != empresa_id,
                                   SincronizacionSii.mandatario_verificado.is_not(None))).all())


def _llave_rut(rut_hash: str) -> int:
    """Llave (bigint con signo) del candado de transacción de PostgreSQL para un RUT: sale de su huella de búsqueda."""
    return int.from_bytes(hashlib.sha256(f"kickoffiva-rut:{rut_hash}".encode()).digest()[:8], "big", signed=True)


def _serializar_por_rut(s, empresa_id: int) -> None:
    """Revisión de Codex de la Etapa 2, hallazgo 1. Quien puede acreditar o retirar la verificación de un RUT (el
    guardado del trabajo, `admin verificar-mandato`) toma primero un candado de transacción por RUT
    (`pg_advisory_xact_lock`) y recién después bloquea filas de sincronización. Sin él, dos cuentas del mismo RUT que
    acreditan a la vez no se ven (cada una bloquea su fila y no encuentra otra verificada) o se bloquean en ciclo al
    retirarse una a la otra. Se suelta al terminar la transacción. En SQLite no hace nada: BEGIN IMMEDIATE ya deja una
    sola transacción de escritura a la vez."""
    if s.get_bind().dialect.name != "postgresql":
        return
    rut_hash = s.scalar(select(Empresa.rut_hash).where(Empresa.id == empresa_id))
    if rut_hash:
        s.execute(text("SELECT pg_advisory_xact_lock(:llave)"), {"llave": _llave_rut(rut_hash)})


def _retirar_otras_cuentas(s, empresa_id: int) -> list[int]:
    """Lote 2A.1, «una sola cuenta verificada por RUT», controlado en el código sin tocar UNIQUE (usuario_id,
    rut_hash): cuando la clave guardada de esta cuenta acredita la empresa POR PRIMERA VEZ (no al renovar), las otras
    cuentas con el mismo RUT pierden la verificación. Gana la última que demostró acceso a los libros de la empresa (la
    otra conserva su propia clave, si la tiene, y puede volver a acreditarse con ella). Basta vaciar la columna en
    claro: sin ella `mandato_verificado` es falso, y no hace falta abrir sobres ajenos. Queda el evento
    EVENTO_MANDATO_RETIRADO por cada una. Las verificaciones de soporte (`admin verificar-mandato`) no pasan por aquí:
    soporte revisa a mano que no haya otra (`otras_cuentas_verificadas`)."""
    otras = otras_cuentas_verificadas(s, empresa_id)
    if otras:
        # Revisión de Codex de la Etapa 2, hallazgo 2: la pasada en vuelo de la cuenta desplazada pierde su bloqueo en
        # esta misma transacción (columnas en claro, sin abrir su sobre): su próxima escritura termina en
        # BloqueoPerdido y no guarda nada traído con el mandatario. Lo sellado (procedencia, inicio) se limpia la
        # próxima vez que el trabajo tome esa fila (`_revisar_vigencia_mandato`, hallazgo 3).
        s.execute(update(SincronizacionSii).where(SincronizacionSii.empresa_id.in_(otras))
                  .values(mandatario_verificado=None, en_curso_desde=None, en_curso_por=None)
                  .execution_options(synchronize_session=False))
        for otra in otras:
            s.add(Auditoria(evento=EVENTO_MANDATO_RETIRADO, actor=_actor(),
                            detalle=detalle_auditoria(EVENTO_MANDATO_RETIRADO, empresa=otra)))
        log.warning("Empresa=%s: acreditada con la clave guardada; se retira la verificación del mandato de otras "
                    "cuentas con el mismo RUT (empresas=%s)", empresa_id, otras)
    return otras


def _revisar_vigencia_mandato(s, est: SincronizacionSii, t: datetime) -> bool:
    """Fija la procedencia de una fila antigua y quita una verificación que ya no vale. Devuelve True si la
    verificación por clave venció y toca volver a probar la clave propia (no se borra nada aquí)."""
    if _mandato_bloqueado(s, est):
        # Una versión anterior pudo rehabilitar una revocación antes de existir la marca cifrada.
        _quitar_verificacion_mandato(est)
        return False
    if est.mandatario_verificado is None and (est.verificado or est.titularidad or est.mandato_fuente
                                              or est.mandato_desde):
        # retirada por otra cuenta del mismo RUT (`_retirar_otras_cuentas` solo vacía la columna): se limpia lo
        # sellado, o una procedencia «soporte» vieja impediría acreditarla de nuevo con su clave (Codex E2, hallazgo 3)
        _quitar_verificacion_mandato(est)
        return False
    if est.mandatario_verificado is None or est.verificado is not True or est.titularidad is not True:
        return False
    if est.mandato_fuente is None:
        fecha = _utc(est.mandatario_verificado)
        # La fecha sola no acredita soporte. Se necesita una decisión administrativa y el sello previo.
        if est.revision_mandato and _ultima_decision_mandato(s, est.empresa_id) == "mandato_verificado":
            est.mandato_fuente = "soporte"
        else:
            est.mandato_fuente, est.mandato_confirmado = "clave", fecha.isoformat()
    if _inicio_sellado(est) is None:
        # fila anterior al lote 2A: el inicio queda sellado antes de que una renovación con la clave mueva la columna
        # en claro. Una fecha futura en la columna no es evidencia: sin ella hay que acreditar de nuevo (Codex E2,
        # hallazgo 4; desde la revisión, `admin verificar-mandato` sella el inicio al otorgar).
        if inicio_mandato(est) > t:
            log.warning("Empresa=%s: la verificación del mandato trae un inicio futuro sin sellar; se quita",
                        est.empresa_id)
            _quitar_verificacion_mandato(est)
            return False
        _fijar_inicio_mandato(est, inicio_mandato(est))
    if not mandato_verificado(est, momento=t):
        if estado_mandato(est, momento=t) == "vencido":
            log.info("Empresa=%s: la verificación del mandato cumplió %s meses; se quita sin borrar datos",
                     est.empresa_id, VIGENCIA_MANDATO_MESES)
            s.add(Auditoria(evento=EVENTO_MANDATO_VENCIDO, actor=_actor(),
                            detalle=detalle_auditoria(EVENTO_MANDATO_VENCIDO, empresa=est.empresa_id)))
        _quitar_verificacion_mandato(est)
        return False
    return _reprueba_pendiente(est, t)


def _misma_clave(ej: Ejecucion, e: Empresa) -> bool:
    return bool(ej.version is not None and ej.version[2] is not None and ej.version[2] == _version_clave(e))


def _credenciales(e: Empresa, est: SincronizacionSii) -> list[Credencial]:
    """Vías posibles para esta empresa, en orden de preferencia. La clave del contribuyente se descifra recién
    aquí (KMS lo permite solo a la cuenta del Job) y no sale de la memoria del proceso."""
    vias = []
    # El mandato es a Kickoff, no a la cuenta: sin verificar que la cuenta es de esa empresa, cualquiera podría
    # registrar el RUT de un cliente que ya nos autorizó y recibir sus libros.
    if est.mandatario_avisado and est.mandatario_verificado is not None and est.verificado is not True:
        log.critical("Empresa=%s: mandato marcado como verificado solo en la columna en claro, sin la marca del "
                     "sobre; no se usa la clave del mandatario", e.id)
    if est.mandatario_avisado and mandato_verificado(est) and (m := credencial_mandatario()):
        vias.append(m)
    if (e.sii_clave_cifrada and est.estado != "clave_invalida"
            and est.clave_rechazada != _version_clave(e)):
        if claves_sii.es_sobre(e.sii_clave_cifrada):  # cifrada en el navegador: solo este Job puede abrirla
            try:
                r, clave = claves_sii.abrir_sobre(e.sii_clave_cifrada, e.id)
            except claves_sii.SobreInvalido as x:
                log.error("Sobre de clave SII inválido empresa=%s: %s", e.id, type(x).__name__)
                if not vias:  # sin mandato que la reemplace, hay que pedirle la clave de nuevo
                    raise SobreRechazado() from None
                return vias
            vias.append(Credencial("clave", r, clave))
        elif e.sii_rut_cifrado:
            vias.append(Credencial("clave", descifrar_sii(e.sii_rut_cifrado, e.id, "rut"),
                                   descifrar_sii(e.sii_clave_cifrada, e.id, "clave")))
    return vias


class SobreRechazado(Exception):
    """El sobre con la clave no se pudo abrir o no corresponde a la empresa: hay que pedirla de nuevo."""


class BloqueoPerdido(Exception):
    """El bloqueo de esta ejecución venció y otra tomó la empresa: esta ya no puede escribir ni liberar nada."""


@dataclass
class Ejecucion:
    """Una corrida de la sincronización de una empresa. Su identidad como dueña del bloqueo son dos valores que
    escribió al tomar la empresa: `marca` (lo que dejó en `en_curso_desde`; se mueve cada vez que renueva) y `por`
    (identificador al azar que dejó en `en_curso_por`; no cambia en toda la corrida). Toda escritura, la renovación y
    la liberación exigen que la fila siga teniendo los dos: si otra corrida tomó la empresa, cambiaron. `version` es
    lo que la persona había pedido y configurado cuando la corrida partió (ver `_version`). `en_cola` lo deja
    `_guardar`: si, con el resultado ya guardado, la empresa quedó en la cola de 15 minutos (`solicitada` puesta)."""
    empresa_id: int
    marca: datetime
    por: str
    version: tuple | None = None
    en_cola: bool | None = None
    cargas_manuales: dict = field(default_factory=dict)
    # Lote 2A.3: la vía de la credencial con que se intentó entrar al SII (seguridad.VIAS_SII); va a la auditoría
    via_auditoria: str | None = None
    # Codex E2, hallazgo 5: la vía de la credencial que se está usando ("mandatario" o "clave"). Con el mandatario,
    # cada consulta nueva y cada escritura exigen que la autorización siga vigente en ese momento (`_via_autorizada`).
    via_en_uso: str | None = None


def via_de(cred: Credencial, rut_empresa: str) -> str:
    """Vía para la auditoría (lote 2A.3, seguridad.VIAS_SII): «mandatario» (Kickoff con su RUT), «clave_propia» (la
    clave guardada entra con el RUT de la empresa) o «clave_tercero» (entra otro RUT, p. ej. el personal del
    representante). Es un código cerrado: nunca el RUT."""
    if cred.via == "mandatario":
        return "mandatario"
    return "clave_propia" if conector_sii._entra_la_empresa(cred, rut_empresa) else "clave_tercero"


def _version_clave(e: Empresa) -> str | None:
    return hashlib.sha256(e.sii_clave_cifrada.encode()).hexdigest() if e.sii_clave_cifrada else None


def _version(e: Empresa, est: SincronizacionSii) -> tuple:
    """Solicitud y configuración vigentes: «Actualizar ahora» (solicitada), aviso de mandato y clave guardada.
    Si cambian mientras una corrida trabaja, el resultado de esa corrida es de una versión anterior."""
    return _utc(est.solicitada), _utc(est.mandatario_avisado), _version_clave(e), est.revision_mandato


def _tomar_ejecucion(empresa_id: int, solo_solicitada: bool = False) -> Ejecucion | None:
    """Marca la empresa como «en curso» y devuelve la ejecución dueña del bloqueo; None si otro proceso la está
    sincronizando. Es un solo UPDATE condicional: aunque la pasada diaria y la de pendientes partan juntas, solo
    una gana (en PostgreSQL la segunda espera el bloqueo de fila y, al revaluar, ya no cumple la condición).

    `solo_solicitada` (el Job de pendientes): además el pedido tiene que seguir vigente (`solicitada` puesta) en el
    mismo UPDATE. Ese Job toma la lista de empresas al partir: si otro Job ya atendió una (limpió `solicitada`, quizás
    por un 429), no se vuelve a consultar al proveedor por ella (revisión de Codex de lo integrado, hallazgo 13)."""
    try:
        with sesion() as s:
            estado_de(s, empresa_id)  # crea la fila si no existe (lectura sin bloqueo)
    except IntegrityError:
        pass  # otro proceso (la web o la otra pasada) la creó en el mismo instante: ya existe
    t, por = ahora(), sobre.nuevo_sello()
    condiciones = [SincronizacionSii.empresa_id == empresa_id,
                   or_(SincronizacionSii.en_curso_desde.is_(None), SincronizacionSii.en_curso_desde < t - BLOQUEO)]
    if solo_solicitada:
        condiciones.append(SincronizacionSii.solicitada.is_not(None))
    with sesion() as s:
        r = s.execute(update(SincronizacionSii).where(*condiciones).values(en_curso_desde=t, en_curso_por=por))
        return Ejecucion(empresa_id, t, por) if r.rowcount == 1 else None


def _tomar(empresa_id: int) -> bool:
    """Marca la empresa como «en curso». Falso si otro proceso la está sincronizando."""
    return _tomar_ejecucion(empresa_id) is not None


def _es_de(ej: Ejecucion) -> tuple:
    """Condición SQL «la fila sigue tomada por esta ejecución»: misma marca y mismo identificador."""
    return (SincronizacionSii.empresa_id == ej.empresa_id, SincronizacionSii.en_curso_desde == ej.marca,
            SincronizacionSii.en_curso_por == ej.por)


def _exigir_bloqueo(s, ej: Ejecucion) -> SincronizacionSii:
    """Dentro de la transacción que va a escribir: lee la fila de estado con bloqueo de fila y comprueba que el
    bloqueo sigue siendo de esta ejecución. En PostgreSQL el FOR UPDATE deja en espera a quien quiera tomar la
    empresa hasta que esta transacción termine: o la otra ejecución ya la tomó (y aquí no se escribe nada), o la
    toma después de que esta escritura quedó completa. Nunca se mezclan. La fila se trae siempre de la base
    (`populate_existing`): lo que la web haya cambiado en el sobre hasta este momento ya viene incluido."""
    reservar_escritura(s)
    est = s.scalar(select(SincronizacionSii).where(*_es_de(ej)).with_for_update()
                   .execution_options(populate_existing=True))
    if est is None:
        raise BloqueoPerdido()
    if ej.version is not None and (est.revision_mandato or 0) != (ej.version[3] or 0):
        # Revisión B2: la purga, el retiro de la clave o del mandato (invalidar_pasada_en_vuelo) o una decisión de
        # soporte (admin verificar-mandato) subieron la revisión: lo que esta pasada trae en memoria (credenciales,
        # libros) es de antes y no se escribe. `revision_mandato` vive en el sobre: por eso se compara aquí y no en
        # la condición SQL de `_es_de`.
        raise BloqueoPerdido()
    if not _via_autorizada(est, ej):
        raise BloqueoPerdido()
    return est


def _via_autorizada(est: SincronizacionSii, ej: Ejecucion) -> bool:
    """Codex E2, hallazgo 5: lo traído con la clave del mandatario solo se guarda (y solo se sigue consultando) si en
    este momento la empresa mantiene el aviso y la verificación vigente. El paso del tiempo no cambia la revisión: una
    pasada que tomó la vía un minuto antes del vencimiento no puede seguir después."""
    if ej.via_en_uso != "mandatario":
        return True
    return est.mandatario_avisado is not None and mandato_verificado(est, momento=ahora())


def _comprobar_via(ej: Ejecucion) -> None:
    """Antes de cada consulta con el mandatario: la pasada sigue siendo dueña, con la misma revisión, y la vía sigue
    autorizada. Lectura sin bloqueo (la escritura vuelve a comprobarlo bajo bloqueo en `_exigir_bloqueo`)."""
    with sesion() as s:
        est = s.scalar(select(SincronizacionSii).where(*_es_de(ej)).execution_options(populate_existing=True))
        if (est is None or (ej.version is not None and (est.revision_mandato or 0) != (ej.version[3] or 0))
                or not _via_autorizada(est, ej)):
            raise BloqueoPerdido()


def invalidar_pasada_en_vuelo(s, empresa_id: int) -> SincronizacionSii:
    """Revisión B2, para el lote 2B: llamar DENTRO de la transacción que purga los datos del SII de la empresa o le
    quita la clave o el mandato, ANTES de borrar nada. Toma la fila de estado con bloqueo de fila (FOR UPDATE; en
    SQLite, BEGIN IMMEDIATE), suelta el bloqueo de la pasada que esté corriendo (`en_curso_desde` y `en_curso_por` a
    NULL), saca la empresa de la cola de 15 minutos (`solicitada` a NULL) y sube `revision_mandato`. Desde que la
    transacción se confirma, toda escritura de esa pasada (libros, marcas, registros 2.0, resultado) y su renovación
    terminan en BloqueoPerdido, y su liberación no toca nada: no puede volver a escribir lo que se acaba de purgar con
    las credenciales que tenía en memoria. En PostgreSQL, si la pasada estaba escribiendo, esto espera a que termine
    su transacción; lo que alcanzó a escribir lo borra la purga que sigue. No quita la verificación ni borra datos:
    eso lo decide quien llama. Devuelve la fila (bloqueada), para que quien llama siga en la misma transacción."""
    est = estado_de(s, empresa_id, para_escribir=True)
    inicio = _inicio_sellado(est)  # la cadena del mandato (2A.2) no se reinicia por subir la revisión
    est.en_curso_desde = est.en_curso_por = None
    est.solicitada = None
    est.revision_mandato = (est.revision_mandato or 0) + 1
    if inicio is not None:
        _fijar_inicio_mandato(est, inicio)
    return est


def _renovar(ej: Ejecucion) -> None:
    """Avisa que la ejecución sigue viva (mueve la marca al momento actual) o descubre que perdió la empresa.
    Así una corrida larga pero sana no vence a los 30 minutos, y una que ya no es dueña deja de pedirle al SII."""
    t = ahora()
    with sesion() as s:
        r = s.execute(update(SincronizacionSii).where(*_es_de(ej)).values(en_curso_desde=t))
        if r.rowcount != 1:
            raise BloqueoPerdido()
    ej.marca = t  # recién con la transacción confirmada


def _liberar(ej: Ejecucion) -> None:
    """Suelta la empresa solo si el bloqueo sigue siendo de esta ejecución (nunca el de otra). Es un UPDATE directo
    de columnas en claro, no pasa por el modelo: no choca con el control de versión del sobre aunque la web haya
    cambiado la fila, así que la empresa nunca queda tomada 30 minutos por un guardado rechazado."""
    with sesion() as s:
        s.execute(update(SincronizacionSii).where(*_es_de(ej)).values(en_curso_desde=None, en_curso_por=None))


def _una_vez_mas(operacion):
    """Regla de los trabajos para toda escritura de un sobre: si otro proceso cambió la fila entre la lectura y el
    guardado (StaleDataError), se repite UNA vez. `operacion` abre su propia sesión, así que el segundo intento
    vuelve a leer la fila de la base. Si vuelve a fallar, el error sube."""
    try:
        return operacion()
    except StaleDataError:
        log.warning("Una fila cambió mientras se guardaba: se vuelve a leer y se reintenta una vez")
        return operacion()


def _cargar_libro(ej: Ejecucion, periodo: str, libro: str, lineas: list, huella: str) -> int:
    """Una sola transacción: exige el bloqueo, carga el libro y anota su huella en el sobre del estado. Así el
    sobre dice siempre qué archivo está cargado de verdad: la carga del Job y la subida manual de la web (que borra
    la huella de ese libro) pasan de a una por la fila de estado y ninguna deja la huella de la otra."""
    with sesion() as s:
        est = _exigir_bloqueo(s, ej)  # sin el bloqueo no se escribe ni un documento
        particion = carga.huella_particion(ej.empresa_id, periodo, libro)
        anteriores = [d for d in s.scalars(select(Documento).where(Documento.empresa_id == ej.empresa_id,
                                                                     Documento.particion_hash == particion))
                      if d.periodo == periodo and d.libro == libro]
        if anteriores:
            def identidades(filas):
                claves = {}
                for fila in filas:
                    if (libro == "ventas" and fila.tipo_dte in conector_sii.NOMBRES_TOTALES
                            and fila.folio.strip() == conector_sii.FOLIO_TOTAL and not fila.rut and not fila.fecha):
                        clave = (fila.tipo_dte, conector_sii.FOLIO_TOTAL, "")
                        if clave in claves:
                            return None
                        claves[clave] = None
                        continue
                    if (not fila.tipo_dte or not fila.folio or not fila.fecha
                            or not rutmod.valido(fila.rut)):
                        return None
                    clave = carga._clave(fila.tipo_dte, fila.folio, fila.rut)
                    if not clave[1] or clave in claves:
                        return None
                    claves[clave] = fila.fecha
                return claves

            previas, nuevas = identidades(anteriores), identidades(lineas)
            if (previas is None or nuevas is None
                    or any(k not in nuevas or nuevas[k] != fecha for k, fecha in previas.items())):
                raise SiiNoDisponible("identidad de documentos incierta")
        n = carga.cargar(s, ej.empresa_id, periodo, libro, lineas, origen="sii")
        clave = f"{periodo}:{libro}"
        est.huellas = {**(est.huellas or {}), clave: huella}
        if clave in (est.relecturas or {}):
            est.relecturas = {k: v for k, v in est.relecturas.items() if k != clave}
        if clave in (est.limites_libro or {}):
            est.limites_libro = {k: v for k, v in est.limites_libro.items() if k != clave}
        return n


@dataclass
class _Bajada:
    """Lo que dejó `_bajar` en una corrida: documentos cargados, si algún libro trajo un archivo (aunque fuera igual al
    de la última vez: el proveedor sí está entregando los libros de la empresa), los libros con VACIO_CONFIRMADO, los
    meses de la historia que se completaron y si el proveedor quedó sin cupo (402/429) en la historia."""
    documentos: int = 0
    con_datos: bool = False
    vacios: list[tuple[str, str]] = field(default_factory=list)
    historia: list[str] = field(default_factory=list)
    sin_cupo: bool = False


def _pisa(marca: str, actual: str | None) -> bool:
    """Indica si la marca se aplica; un límite sobre una carga se guarda por separado."""
    return actual is None or actual == HUELLA_RELEER or (marca == HUELLA_SOBRE_LIMITE and actual != marca)


def _marcar(ej: Ejecucion, marcas: dict[str, str], huellas: dict) -> None:
    """Anota marcas (MARCAS) en el sobre del estado, solo en los libros que todavía no tienen huella ni marca (salvo
    HUELLA_SOBRE_LIMITE, ver `_pisa`): la huella de un archivo ya cargado no se pisa. Una transacción con el bloqueo.
    Cada HUELLA_SIN_RESPUESTA que queda, nueva o repetida, lleva la fecha de hoy en el campo `sin_respuesta`: desde
    ahí cuenta REINTENTO_SIN_RESPUESTA (revisión de Codex de lo integrado, hallazgo 3)."""
    hoy = f"{hoy_chile():%Y-%m-%d}"

    def hacer():
        with sesion() as s:
            est = _exigir_bloqueo(s, ej)
            actuales = est.huellas or {}
            limites = {k: v for k, v in (est.limites_libro or {}).items() if actuales.get(k) == v}
            limites.update({k: actuales[k] for k, v in marcas.items()
                            if v == HUELLA_SOBRE_LIMITE and _es_huella_de_archivo(actuales.get(k))})
            if limites != (est.limites_libro or {}):
                est.limites_libro = limites
            nuevas = {k: v for k, v in marcas.items() if _pisa(v, actuales.get(k))
                      and not (v == HUELLA_SOBRE_LIMITE and _es_huella_de_archivo(actuales.get(k)))}
            if nuevas:
                est.huellas = {**actuales, **nuevas}
            quedan = {**actuales, **nuevas}
            vistas = est.sin_respuesta or {}
            fechas = {k: hoy for k, v in marcas.items()
                      if v == HUELLA_SIN_RESPUESTA and quedan.get(k) == v and vistas.get(k) != hoy}
            if fechas:
                est.sin_respuesta = {**vistas, **fechas}

    _una_vez_mas(hacer)
    for k, v in marcas.items():
        if _pisa(v, huellas.get(k)):
            huellas[k] = v


def _es_huella_de_archivo(valor) -> bool:
    return isinstance(valor, str) and re.fullmatch(r"[0-9a-f]{64}", valor) is not None


def _releer_con_la_lectura_vigente(ej: Ejecucion, huellas: dict) -> None:
    """Marca por separado los archivos pendientes, conservando las huellas de las cargas anteriores."""
    def hacer() -> dict:
        with sesion() as s:
            est = _exigir_bloqueo(s, ej)
            actuales = dict(est.huellas or {})
            pendientes = {k: v for k, v in (est.relecturas or {}).items() if actuales.get(k) == v}
            if est.lectura != rcv.VERSION_LECTURA:
                pendientes.update({k: v for k, v in actuales.items() if _es_huella_de_archivo(v)})
                est.lectura = rcv.VERSION_LECTURA
            if pendientes != (est.relecturas or {}):
                est.relecturas = pendientes
            limites = {k: v for k, v in (est.limites_libro or {}).items() if actuales.get(k) == v}
            if limites != (est.limites_libro or {}):
                est.limites_libro = limites
            return {k: HUELLA_SOBRE_LIMITE if k in limites else HUELLA_RELEER if k in pendientes else v
                    for k, v in actuales.items()}

    actuales = _una_vez_mas(hacer)
    huellas.clear()
    huellas.update(actuales)


def _bajar_periodo(conector, cred: Credencial, ej: Ejecucion, rut_empresa: str, periodo: str, huellas: dict,
                   b: _Bajada, marcar: bool, de_la_historia: bool = False) -> None:
    """Los dos libros de un mes. En un mes de la historia o de la racha (`de_la_historia`), RcvSobreLimite no corta la
    corrida: el libro queda marcado (HUELLA_SOBRE_LIMITE)."""
    marcas = {}
    for libro in LIBROS:
        clave = f"{periodo}:{libro}"
        try:
            contenido = conector.descargar(cred, rut_empresa, periodo, libro)
        except conector_sii.RcvSobreLimite as x:
            if not de_la_historia:
                raise
            _renovar(ej)
            log.warning("Empresa=%s: un mes de la historia trae más de 1.000 documentos de un tipo (%s); queda marcado y "
                        "no se vuelve a pedir (por revisar)", ej.empresa_id, conector_sii.motivo_registrable(x))
            marcas[clave] = HUELLA_SOBRE_LIMITE
            continue
        _renovar(ej)  # la descarga puede tardar: si entretanto otra ejecución tomó la empresa, hasta aquí llega esta
        if contenido is conector_sii.VACIO_CONFIRMADO:
            b.vacios.append((periodo, libro))  # se decide al final de la corrida (_aplicar_vacios)
            continue
        if not contenido:
            marcas[clave] = HUELLA_SIN_RESPUESTA  # no se sabe si hay documentos: no se borra lo que haya
            continue
        # lleva VERSION_LECTURA: si cambia cómo se leen los montos, el mismo archivo se vuelve a leer una vez
        huella = rcv.huella_libro(contenido)
        if huellas.get(clave) == huella:
            b.con_datos = True
            continue
        leido, lineas = rcv.leer(contenido, estricto=True)
        if leido != libro:
            raise rcv.RCVInvalido("Se pidió un libro y llegó el otro.")
        b.documentos += _una_vez_mas(lambda: _cargar_libro(ej, periodo, libro, lineas, huella))
        b.con_datos = True
        huellas[clave] = huella
    if marcar and marcas:
        _marcar(ej, marcas, huellas)


def _bajar(conector, cred: Credencial, ej: Ejecucion, rut_empresa: str, periodos: list[str], huellas: dict,
           historia: list[str] = (), marcar: bool = False) -> _Bajada:
    """Baja y carga cada libro. Si un archivo es idéntico al de la última vez no se toca nada (así la pasada diaria
    no rehace asientos sin motivo). `huellas` es la copia de trabajo de esta corrida (lo que había al partir más lo
    que va cargando); en la base, la huella de cada libro se guarda junto con su carga. Después de cada descarga
    confirma que la empresa sigue siendo suya, y cada carga lo exige en su transacción.

    None («sin respuesta») no borra nada. VACIO_CONFIRMADO (el proveedor confirmó `data: []`) tampoco se aplica aquí:
    se anota, y `_aplicar_vacios` conserva las cargas anteriores al final de la corrida. Con
    `marcar` (la sincronización automática) los libros que no dejan un archivo cargado quedan con su marca (MARCAS).

    Primero `periodos` (el refresco: cualquier error corta la corrida, como siempre, salvo un RcvSobreLimite en un mes
    de la racha) y después `historia` (lote 1A.6):
    ahí un SII que no responde, un 402/429 o un archivo ilegible no cambia el resultado de los meses nuevos. El mes
    que falla se vuelve a pedir en la pasada diaria siguiente y la historia sigue con el anterior; un 402/429 sí la para.
    Una clave rechazada o sin permiso sí corta: es la conexión."""
    b = _Bajada()
    for i, periodo in enumerate(periodos):
        # En la corrida automática, después de los meses frescos vienen los de la racha (plan_de_periodos), que ya
        # tenían huella. Un mes que pasó los 1.000 documentos después de cargarse queda marcado igual que en la
        # historia, sin cortar la corrida (revisión de 1A, hallazgo 2). En los meses frescos sí corta (1A.4, D4).
        _bajar_periodo(conector, cred, ej, rut_empresa, periodo, huellas, b, marcar,
                       de_la_historia=marcar and i >= MESES_FRESCOS)
    for periodo in historia:
        try:
            _bajar_periodo(conector, cred, ej, rut_empresa, periodo, huellas, b, marcar, de_la_historia=True)
        except (SiiNoDisponible, rcv.RCVInvalido) as x:
            motivo = conector_sii.motivo_registrable(x) if isinstance(x, SiiNoDisponible) else type(x).__name__
            log.warning("Empresa=%s: un mes de la historia no se pudo traer (%s); sigue en la próxima pasada diaria",
                        ej.empresa_id, motivo)
            if isinstance(x, ProveedorSinCupo):
                b.sin_cupo = True
                break  # con el proveedor sin cupo, cada consulta más es otro 402/429
            # Revisión de Codex de lo integrado, hallazgo 11: la falla puede ser de ese libro (un archivo ilegible, un
            # detalle que no cuadra) y repetirse cada día. Con un `break`, el mes más nuevo de la historia frenaba a
            # todos los anteriores para siempre; ahora queda sin marca (se vuelve a pedir) y se sigue con el anterior.
            continue
        b.historia.append(periodo)
    return b


def _hay_documentos(s, empresa_id: int, periodo: str, libro: str) -> bool:
    """¿Hay documentos guardados de ese libro y período? Se buscan por la huella de la partición y manda lo de adentro."""
    particion = carga.huella_particion(empresa_id, periodo, libro)
    return any(d.periodo == periodo and d.libro == libro
               for d in s.scalars(select(Documento).where(Documento.empresa_id == empresa_id,
                                                          Documento.particion_hash == particion)))


def _libro_vacio(ej: Ejecucion, periodo: str, libro: str, huellas: dict, marcar: bool) -> bool:
    """Conserva una carga anterior ante un vacío; si no hay carga, registra el vacío sin confirmar."""
    clave = f"{periodo}:{libro}"

    def aplicar() -> tuple[bool, str | None]:
        with sesion() as s:
            est = _exigir_bloqueo(s, ej)
            actuales = dict(est.huellas or {})
            if (est.cargas_manuales or {}).get(clave) != ej.cargas_manuales.get(clave):
                return True, actuales.get(clave)
            hay = _hay_documentos(s, ej.empresa_id, periodo, libro)
            if hay:
                return True, actuales.get(clave)
            actual = actuales.get(clave)
            nueva = (HUELLA_VACIO_SIN_CONFIRMAR if actual in (None, HUELLA_RELEER) else actual) if marcar else actual
            if nueva is None:
                actuales.pop(clave, None)
            else:
                actuales[clave] = nueva
            if actuales != (est.huellas or {}):
                est.huellas = actuales
            return False, nueva

    retenido, valor = _una_vez_mas(aplicar)
    if valor is None:
        huellas.pop(clave, None)
    else:
        huellas[clave] = valor
    return retenido


def _aplicar_vacios(ej: Ejecucion, cred: Credencial, b: _Bajada, verificada: bool, huellas: dict,
                    marcar: bool = False, rut_empresa: str = "") -> list:
    """Conserva libros anteriores ante una respuesta vacía y devuelve los que tenían documentos.

    Con `marcar` y una corrida que trajo datos, se borran las marcas HUELLA_VACIO_SIN_CONFIRMAR de antes: esos meses
    se vuelven a pedir (plan_de_periodos), ahora que el proveedor sí entrega los libros de la empresa."""
    retenidos = [(p, l) for p, l in b.vacios if _libro_vacio(ej, p, l, huellas, marcar)]
    if marcar and b.con_datos and HUELLA_VACIO_SIN_CONFIRMAR in huellas.values():
        def quitar():
            with sesion() as s:
                est = _exigir_bloqueo(s, ej)
                est.huellas = {k: v for k, v in (est.huellas or {}).items() if v != HUELLA_VACIO_SIN_CONFIRMAR}

        _una_vez_mas(quitar)
        for k in [k for k, v in huellas.items() if v == HUELLA_VACIO_SIN_CONFIRMAR]:
            del huellas[k]
    return retenidos


@dataclass
class _Extras:
    """Las lecturas extra de una empresa en una corrida: base de datos 2.0, avisos y situación tributaria. Si en una de
    ellas el proveedor responde 402 o 429, o salta su freno (ProveedorSinCupo), las que faltan no se piden: cada
    consulta más sería otro rechazo, y diez seguidos bloquean la conexión 24 horas (el freno propio corta recién a los
    8 y parte de cero en la ejecución siguiente). El RCV ya cargado vale igual y el resultado sigue «ok»; cada lectura
    que no se pide se trata igual que una que falló."""
    sin_cupo: bool = False
    observados_recientes: list | None = None

    def anotar(self, nombre: str, x: Exception) -> None:
        if isinstance(x, ProveedorSinCupo) and not self.sin_cupo:
            self.sin_cupo = True
            log.warning("Proveedor sin cupo en la lectura %s (%s): las demás lecturas extra de esta empresa no se "
                        "piden en esta corrida", nombre, conector_sii.motivo_registrable(x))


def _alertas(conector, cred: Credencial, rut_empresa: str, periodo: str, extras: _Extras | None = None) -> dict | None:
    """Pendientes de acuse y observadas del mes. Si falla, la sincronización igual vale: los avisos son un extra."""
    pedir = getattr(conector, "alertas", None)
    if pedir is None or (extras is not None and extras.sin_cupo):
        return None
    try:
        con_observados = getattr(conector, "alertas_con_observados", None)
        if con_observados and extras is not None:
            r = con_observados(cred, rut_empresa, periodo, extras.observados_recientes)
        else:
            r = pedir(cred, rut_empresa, periodo)
    except ClaveInvalida:
        raise  # la clave se corta o se pide de nuevo en sincronizar_empresa (revisión de Codex, hallazgo 6)
    except conector_sii.ErrorSII as x:
        log.warning("Sin avisos del SII: %s", type(x).__name__)
        if extras is not None:
            extras.anotar("alertas", x)
        return None
    return {"periodo": periodo, **r} if r else None


def _situacion(conector, cred: Credencial, rut_empresa: str, extras: _Extras | None = None) -> dict | None:
    """Estado de los F29 y las DJ. Igual que los avisos: si falla o el proveedor no lo ofrece, la sincronización
    del RCV vale igual y la pantalla simplemente no muestra la sección."""
    pedir = getattr(conector, "situacion", None)
    if pedir is None or (extras is not None and extras.sin_cupo):
        return None
    try:
        # siempre se limpia aquí, venga del conector que venga: solo estados conocidos, sin HTML ni montos raros
        return conector_sii.normalizar_situacion(pedir(cred, rut_empresa))
    except ClaveInvalida:
        raise  # como en `_alertas`
    except conector_sii.ErrorSII as x:
        log.warning("Sin situación tributaria: %s", type(x).__name__)
        if extras is not None:
            extras.anotar("situacion", x)
        return None


def _escribir(ej: Ejecucion, operacion) -> None:
    """Una transacción que exige el bloqueo de la empresa y aplica `operacion(s)`."""
    def hacer():
        with sesion() as s:
            _exigir_bloqueo(s, ej)
            operacion(s)

    _una_vez_mas(hacer)


def _registros_2_0(conector, cred: Credencial, ej: Ejecucion, rut_empresa: str, periodos: list[str],
                   extras: _Extras | None = None) -> None:
    """Base de datos 2.0: el resto de lo que el SII tiene de la empresa (app/miva/registros_sii.py). Igual que los
    avisos, es un extra: si una lectura falla o el conector no la ofrece, el RCV ya cargado vale igual y esa parte
    queda como estaba. Solo lecturas: nada de esto escribe en el SII. Los registros nombran la lectura y la clase
    del error, nunca un dato. Con un 402/429 del proveedor, las lecturas que faltan no se piden (`_Extras`)."""
    from . import registros_sii as reg

    extras = extras if extras is not None else _Extras()

    def leer(nombre: str, *args):
        pedir = getattr(conector, nombre, None)
        if pedir is None:
            return None
        # El detalle del Registro ya bajó con el libro: ConectorApi.detalle_rcv(..., "REGISTRO") lo entrega desde la
        # memoria, sin consultar al proveedor. Ese sí se lee aunque el proveedor esté sin cupo.
        if extras.sin_cupo and not (nombre == "detalle_rcv" and args[2:3] == ("REGISTRO",)):
            return None
        try:
            return pedir(cred, rut_empresa, *args)
        except ClaveInvalida:
            # Revisión de Codex de lo integrado, hallazgo 6: el SII rechazó la clave. No es un extra que falló: seguir
            # pidiendo con ella arriesga que el SII la bloquee. Sube a sincronizar_empresa, que corta la vía del
            # mandatario al primer rechazo (1A.3) o deja la empresa en «clave_invalida».
            raise
        except BloqueoPerdido:
            raise  # la vía dejó de estar autorizada o la pasada perdió la empresa (Codex E2, hallazgo 5)
        except conector_sii.ErrorSII as x:
            log.warning("Sin %s del SII: %s", nombre, type(x).__name__)
            extras.anotar(nombre, x)
            # F29 con un 402/429 en el listado o el detalle (ProveedorSinCupoParcial): los estados que ya llegaron
            # se guardan igual; las demás lecturas extra ya no se piden
            return getattr(x, "parcial", None)
        except Exception as x:  # noqa: BLE001 - un extra no tumba la sincronización; nunca se copia el mensaje
            log.error("Lectura %s del SII falló: %s", nombre, _sin_contenido(x))
            return None

    def guardar(nombre: str, operacion) -> bool:
        try:
            _escribir(ej, operacion)
            return True
        except BloqueoPerdido:
            raise
        except Exception as x:  # noqa: BLE001 - un extra no tumba la sincronización; se registra sin contenido
            log.error("No se guardó %s (empresa=%s): %s", nombre, ej.empresa_id, _sin_contenido(x))
            return False

    eid = ej.empresa_id
    for periodo in periodos:
        for libro in LIBROS:
            detalle = leer("detalle_rcv", periodo, libro, "REGISTRO")
            if detalle:
                guardar("detalle_rcv", lambda s, p=periodo, l=libro, d=detalle: reg.completar_registro(s, eid, p, l, d))
        for vista, estado in (("PENDIENTE", "pendiente"), ("NO_INCLUIR", "no_incluir"), ("RECLAMADO", "reclamado")):
            detalle = leer("detalle_rcv", periodo, "compras", vista)
            if detalle is not None:
                guardar("detalle_rcv", lambda s, p=periodo, e=estado, d=detalle:
                        reg.guardar_fuera_del_registro(s, eid, p, "compras", e, d))
        resumen, observados = leer("resumen_rcv", periodo), leer("observados_rcv", periodo)
        aceptados = [None]

        def guardar_resumen(s):
            h = reg.huella_periodo("rcv_resumenes", eid, periodo)
            fila = s.scalar(select(reg.ResumenRcv).where(reg.ResumenRcv.empresa_id == eid,
                                                         reg.ResumenRcv.periodo_hash == h))
            # los aceptados (lista completa y coherente con la anterior) alimentan las alertas; a guardar_resumen
            # llegan en bruto, para que una lista cortada sin ninguna guardada guarde las que caben (lote 3B)
            aceptados[0] = reg.observados_validos(observados, fila.observados if fila else None)
            reg.guardar_resumen(s, eid, periodo, resumen, observados)

        if guardar("resumen_rcv", guardar_resumen) and periodo == max(periodos):
            extras.observados_recientes = aceptados[0]
        _renovar(ej)
    f29 = leer("f29", list(periodos))
    guardar("f29", lambda s: reg.guardar_f29(s, eid, f29))
    giros = leer("giros")
    guardar("giros", lambda s: reg.guardar_giros(s, eid, giros))
    anotaciones = leer("anotaciones")
    guardar("anotaciones", lambda s: reg.guardar_anotaciones(s, eid, anotaciones))
    cumplimiento = leer("cumplimiento")
    guardar("cumplimiento", lambda s: reg.guardar_cumplimiento(s, eid, cumplimiento))
    contribuyente = leer("contribuyente")
    guardar("contribuyente", lambda s: reg.guardar_contribuyente(s, eid, contribuyente))
    # La consulta entrega las empresas de QUIEN ENTRA. Con el mandatario sería la lista de todos los clientes de Kickoff,
    # y con la clave de otra persona (p. ej. su contador), la de esa persona: solo se pide si entra la propia empresa
    # (lote 1A.7). Si no, solo se retiran las filas cuya procedencia sigue sin acreditar.
    entra_la_empresa = cred.via == "clave" and conector_sii._entra_la_empresa(cred, rut_empresa)
    autorizadas = leer("empresas_autorizadas") if entra_la_empresa else []
    guardar("empresas_autorizadas", lambda s: reg.guardar_autorizadas(s, eid, autorizadas, propia=entra_la_empresa))


def _sin_contenido(x: BaseException) -> str:
    """Lo que se puede registrar de un error inesperado: su clase (o el resumen sin valores, si es de la base de
    datos) y el camino de llamadas. Nunca su mensaje: puede traer un RUT, un monto o un texto del SII."""
    camino = "".join(traceback.format_tb(x.__traceback__)).rstrip()
    return f"{resumen_error(x) or type(x).__name__}\n{camino}"


def sincronizar_empresa(empresa_id: int, conector=None, periodos: list[str] | None = None,
                        solo_solicitada: bool = False) -> str:
    """Sincroniza una empresa y devuelve el estado en que quedó. Con `solo_solicitada` (el Job de pendientes), solo si
    su pedido sigue vigente al tomarla; si otro Job ya lo atendió, devuelve «sin_pedido» sin consultar nada."""
    conector = conector or conector_sii.obtener()
    with sesion() as s:
        if s.get(Empresa, empresa_id) is None:
            return "sin_empresa"
    ej = _tomar_ejecucion(empresa_id, solo_solicitada)
    if ej is None:
        if solo_solicitada:
            with sesion() as s:
                if estado_de(s, empresa_id).solicitada is None:
                    return "sin_pedido"
        return "en_curso"
    try:
        with sesion() as s:
            est = _exigir_bloqueo(s, ej)
            reprueba = _revisar_vigencia_mandato(s, est, ahora())
            e = s.get(Empresa, empresa_id)
            ej.version = _version(e, est)  # lo pedido y configurado al partir: lo que llegue después es más nuevo
            rut_empresa = e.abrir()["rut"]
            referencia = _referencia_racha(est)  # desde cuándo cuenta una racha de fallas (hallazgo 12)
            huellas = dict(est.huellas or {})
            lectura, fechas_sin_respuesta = est.lectura, dict(est.sin_respuesta or {})
            estado_previo, codigo_previo, mandato_avisado = est.estado, est.mensaje_codigo, est.mandatario_avisado is not None
            ej.cargas_manuales = est.cargas_manuales or {}
            propia_rechazada = bool(ej.version[2] and est.clave_rechazada == ej.version[2])
            try:
                vias = _credenciales(e, est)
                if reprueba and not any(c.via == "clave" for c in vias):
                    # Vencida y sin una clave propia que volver a probar (la borró, su sobre no abre o ya fue
                    # rechazada): se quita la verificación antes de usar el mandatario, sin borrar datos.
                    _quitar_verificacion_mandato(est)
                    reprueba = False
                    vias = _credenciales(e, est)
            except SobreRechazado:
                if reprueba:  # el sobre de la clave propia no abre: tampoco hay clave que volver a probar
                    _quitar_verificacion_mandato(est)
                    reprueba = False
                vias = None
            verificado = mandato_verificado(est)
            # La verificación se conserva en el resultado de la corrida.
            verificada = est.verificado is True
        if vias is None:
            return _guardar(ej, "clave_invalida", "clave_invalida", exito=False)
        if not vias:
            if estado_previo == "clave_invalida" or propia_rechazada:
                # se conserva el mensaje que tenía (si es una clave vigente del catálogo)
                return _guardar(ej, "clave_invalida", codigo_previo if estado_previo == "clave_invalida"
                                and codigo_previo in MENSAJES else "clave_invalida",
                                exito=False, contar=False)
            if mandato_avisado and not verificado:
                # espera que Kickoff confirme que la cuenta es de esa empresa (python -m app.admin verificar-mandato)
                return _guardar(ej, "pendiente", "por_verificar", exito=False, contar=False, sin_cola=True)
            if mandato_avisado:
                # la persona ya autorizó, pero este Job aún no tiene la clave del mandatario: problema nuestro
                # en producción la clave llega solo por SII_MANDATARIO_SECRET_VERSION (docs/REPASO-FIX26-H12.md), y la vía
                # se cierra si además se monta SII_MANDATARIO_CLAVE
                log.critical("Vía del mandatario sin credencial en el Job: revisar SII_MANDATARIO_RUT y "
                             "SII_MANDATARIO_SECRET_VERSION (y que no venga SII_MANDATARIO_CLAVE); empresa=%s espera",
                             empresa_id)
                return _guardar(ej, "pendiente", "sin_conector", exito=False, contar=False)
            return _guardar(ej, "sin_conectar", None, exito=False)
        # Con períodos fijos (soporte, pruebas) se piden esos y nada más. Si no, el plan de la corrida automática: el
        # mes actual, el anterior, lo que dejó a medias una racha de fallas y un poco de historia (lotes 1A.1 y 1A.6).
        _releer_con_la_lectura_vigente(ej, huellas)  # incluye los libros pendientes de una corrida anterior
        automatica = not periodos
        historia: list[str] = []
        if automatica:
            periodos, historia = plan_de_periodos(referencia, huellas,
                                                  vencidas=_sin_respuesta_vencidas(huellas, fechas_sin_respuesta))
        ultimo_error, mandatario_cortado, por_revisar = None, False, False
        rechazo_clave = False
        # Verificación por clave vencida (decisión del dueño, H1): la clave propia va primero aunque el mandatario
        # funcione. Si el SII la rechaza, el mandatario ya no entra; si falla por algo pasajero, sigue el mandatario y
        # la verificación queda como estaba (se vuelve a probar en la corrida siguiente).
        if reprueba:
            vias = sorted(vias, key=lambda c: c.via != "clave")
        hay_mandatario = any(c.via == "mandatario" for c in vias)
        aplazado = None  # el error pasajero de la clave propia, si el mandatario tampoco llega a responder
        for cred in vias:
            huella_mandatario = None
            # Codex E2, hallazgo 13: cada intento con una credencial queda en la auditoría con su vía y su resultado,
            # aunque la pasada no llegue a guardar (bloqueo perdido, error inesperado)
            intentado, acceso = False, "interrumpida"
            if cred.via == "mandatario" and rechazo_clave:
                continue  # la clave que verificó la empresa fue rechazada: el mandatario no le entrega libros
            try:
                con = conector
                if cred.via == "mandatario":
                    huella_mandatario = conector_sii.huella_credencial(cred)
                    versionado = cred.version_secreto is not None
                    if not (_CORTE.entrar(huella_mandatario, versionado=True) if versionado
                            else _CORTE.entrar(huella_mandatario)):
                        mandatario_cortado = True  # cortada (lote 1A.3): ni se intenta; sigue la clave propia, si hay
                        _guardar_corte(huella_mandatario, versionado)  # si su marca durable no se alcanzó a guardar
                        continue
                    con = _ConectorMandatario(conector, huella_mandatario, lambda: _comprobar_via(ej))
                ej.via_en_uso = cred.via
                ej.via_auditoria = via_de(cred, rut_empresa)
                intentado = True
                bajada = _bajar(con, cred, ej, rut_empresa, periodos, huellas, historia, marcar=automatica)
                if _aplicar_vacios(ej, cred, bajada, verificada, huellas, marcar=automatica, rut_empresa=rut_empresa):
                    # No se borró nada. Si hay otra vía (la clave propia después del
                    # mandatario), se pregunta con ella; si no, la empresa queda por revisar.
                    log.warning("Empresa=%s: el proveedor respondió sin documentos en un libro con datos guardados: "
                                "se conserva la carga; por revisar", empresa_id)
                    ultimo_error, por_revisar, acceso = ("error", "interno"), True, "por_revisar"
                    continue
                n = bajada.documentos
                extras = _Extras()  # un 402/429 en una lectura extra corta las que faltan (no el resultado «ok»)
                extras.sin_cupo = bajada.sin_cupo  # un 402/429 en la historia también
                _registros_2_0(con, cred, ej, rut_empresa, periodos + bajada.historia, extras)
                avisos = _alertas(con, cred, rut_empresa, max(periodos), extras)  # avisos del mes más reciente
                situacion = _situacion(con, cred, rut_empresa, extras)
                acceso = "ok"
                return _guardar(ej, "ok", None, exito=True, via=cred.via, documentos=n, alertas=avisos,
                                situacion=situacion, refresco=automatica,
                                periodo_alertas=max(periodos),
                                evidencia_clave=bajada.con_datos)
            except ClaveInvalida:
                acceso = "clave_invalida"
                if cred.via == "mandatario":
                    # la clave de Kickoff no sirve: es problema nuestro, no de la persona. Se corta la vía (1A.3).
                    _cortar_mandatario(huella_mandatario, cred.version_secreto is not None)
                    ultimo_error, mandatario_cortado = ("error", "interno"), True
                else:
                    rechazo_clave = True
                    ultimo_error = ("clave_invalida", "clave_invalida")
            except SinPermiso:
                rechazo_clave = cred.via == "clave"
                ultimo_error, acceso = ("sin_permiso", "sin_permiso"), "sin_permiso"
            except ConectorNoConfigurado:
                acceso = "sin_conector"
                return _guardar(ej, "pendiente", "sin_conector", exito=False, contar=False)
            except conector_sii.RcvSobreLimite as x:
                # Va ANTES que SiiNoDisponible, del que hereda (lote 1A.4). Un tipo con más de 1.000 documentos en el
                # mes: sin el flujo asíncrono (apagado hasta la prueba real) el libro no se puede traer, y reintentar
                # cada 15 minutos no sirve. Cubre también RcvAsincronoPendiente (contrato 0.5).
                acceso = "sobre_limite"
                return _sobre_limite(ej, conector_sii.motivo_registrable(x))
            except SiiNoDisponible as x:
                # El registro lleva el motivo técnico solo si es una frase fija del conector («HTTP 402: créditos
                # insuficientes», «HTTP 401: sesión del SII caída», «ReadTimeout»…); cualquier otro texto se anota con
                # el nombre de su clase. Nunca un RUT, una clave, un token, un nombre ni la respuesta del proveedor.
                # 402 (créditos insuficientes o IP en uso por otra conexión), 429 o el freno propio (ProveedorSinCupo):
                # reintentar cada 15 minutos repetiría el mismo rechazo y el proveedor bloquea la conexión 24 horas
                # tras diez 402/429 seguidos (el freno del conector vive en memoria y parte de cero en cada ejecución).
                # Por eso la empresa sale de la cola de 15 minutos (`solicitada` en blanco, como con «por verificar»)
                # y espera la pasada diaria, que sí la incluye. No hay columna para «esperar hasta» y no se cambia el
                # esquema; el estado sigue «error» con `sii_caido` porque la pantalla y el texto público dependen de
                # él. La marca que dura es el evento de auditoría EVENTO_ESPERA. Si la persona pidió algo durante la
                # corrida, o aprieta «Actualizar ahora» después, vuelve a la cola: es su pedido.
                motivo = conector_sii.motivo_registrable(x)
                acceso = "sin_cupo" if isinstance(x, ProveedorSinCupo) else "sii_caido"
                if reprueba and cred.via == "clave" and hay_mandatario and not isinstance(x, ProveedorSinCupo):
                    # al volver a probar la clave propia: un SII caído no la revoca y sigue el mandatario. Un 402/429
                    # no se repite con otra vía (el proveedor bloquea la conexión tras varios seguidos).
                    log.warning("Empresa=%s: SII no disponible al volver a probar la clave propia (%s); sigue el "
                                "mandatario y la verificación se conserva", empresa_id, motivo)
                    aplazado = lambda m=motivo: _sii_no_disponible(ej, m, espera=False)  # noqa: E731
                    continue
                return _sii_no_disponible(ej, motivo, espera=isinstance(x, ProveedorSinCupo))
            except rcv.RCVInvalido as x:
                # solo la clase: el mensaje de un archivo ilegible no se registra
                log.error("RCV ilegible empresa=%s: %s", empresa_id, type(x).__name__)
                acceso = "archivo_raro"
                if reprueba and cred.via == "clave" and hay_mandatario:
                    # al volver a probar la clave propia: una respuesta ilegible no la revoca; sigue el mandatario
                    aplazado = lambda: _guardar(ej, "error", "archivo_raro", exito=False)  # noqa: E731
                    continue
                return _guardar(ej, "error", "archivo_raro", exito=False)
            finally:
                if huella_mandatario is not None:
                    _CORTE.soltar(huella_mandatario)  # si este hilo hacía el primer ingreso y no se supo nada
                if intentado:
                    _auditar_acceso(ej, acceso)
        if aplazado is not None and ultimo_error is None:
            return aplazado()  # la clave propia falló por algo pasajero y el mandatario no alcanzó a responder
        if ultimo_error is None:
            # la única vía era el mandatario y está cortada: no se consultó al SII
            log.warning("Empresa=%s: la vía del Mandatario Digital está cortada; queda en error sin consultar al SII y "
                        "fuera de la cola de 15 minutos", empresa_id)
            return _guardar(ej, "error", "interno", exito=False, contar=False, sin_cola=True)
        # con el mandatario cortado, o con todo vacío por revisar, la empresa sale de la cola de 15 minutos: reintentar
        # no sirve hasta levantar la marca o hasta que Kickoff lo revise
        return _guardar(ej, ultimo_error[0], ultimo_error[1], exito=False, sin_cola=mandatario_cortado or por_revisar,
                        rechazo_clave=rechazo_clave)
    except BloqueoPerdido:
        log.warning("Empresa=%s: el bloqueo venció y otra ejecución la tomó; esta termina sin escribir", empresa_id)
        return "en_curso"
    except Exception as x:  # noqa: BLE001
        log.error("Error sincronizando empresa=%s: %s", empresa_id, _sin_contenido(x))
        try:
            _guardar(ej, "error", "interno", exito=False)
        except BloqueoPerdido:
            return "en_curso"
        return "error"
    finally:
        _liberar(ej)


def _sii_no_disponible(ej: Ejecucion, motivo: str, espera: bool) -> str:
    """Guarda un «SII no disponible» (estado `error`, mensaje `sii_caido`) y deja en el registro el motivo técnico y
    adónde quedó la empresa, según la fila ya guardada: en la cola de 15 minutos solo si `solicitada` quedó puesta (un
    pedido pendiente de la persona); si no, la retoma la pasada diaria. En la pasada diaria casi ninguna empresa tiene
    un pedido pendiente: «sigue en la cola» sería falso. Con `espera` (402/429 o freno) la empresa sale de la cola de
    15 minutos, salvo que la persona haya pedido algo durante la corrida (su pedido manda)."""
    try:
        estado = _guardar(ej, "error", "sii_caido", exito=False, espera=espera)
    except Exception:  # el motivo no se pierde aunque el resultado no se guarde (p. ej. otra ejecución tomó la empresa)
        log.warning("Empresa=%s: SII no disponible (%s); el resultado no se alcanzó a guardar", ej.empresa_id, motivo)
        raise
    if espera and not ej.en_cola:
        log.warning("Empresa=%s queda en espera hasta la pasada diaria, sin reintentos cada 15 minutos: %s",
                    ej.empresa_id, motivo)
    elif espera:
        log.warning("Empresa=%s: proveedor sin cupo (%s); hay un pedido nuevo de la persona: sigue en la cola de 15 "
                    "minutos", ej.empresa_id, motivo)
    elif ej.en_cola:
        log.warning("Empresa=%s: SII no disponible (%s); sigue en la cola de 15 minutos", ej.empresa_id, motivo)
    else:
        log.warning("Empresa=%s: SII no disponible (%s); no está en la cola de 15 minutos: se reintenta en la pasada "
                    "diaria", ej.empresa_id, motivo)
    return estado


def _sobre_limite(ej: Ejecucion, motivo: str) -> str:
    """Más de 1.000 documentos de un tipo en el mes (conector_sii.RcvSobreLimite, lote 1A.4). Estado «error» con el
    mensaje «interno» («Tuvimos un problema al traer tus datos. Ya estamos revisando.», decisión D4: sin texto nuevo),
    fuera de la cola de 15 minutos (`solicitada` en blanco) y con el evento EVENTO_ESPERA, igual que un 402/429: la
    retoma la pasada diaria. Cuenta como intento fallido (1A.2). El registro lleva la frase fija del conector para que
    Kickoff lo revise. Si la persona pidió algo durante la corrida, su pedido manda y sigue en la cola."""
    try:
        estado = _guardar(ej, "error", "interno", exito=False, espera=True)
    except Exception:
        log.warning("Empresa=%s: RCV con más de 1.000 documentos de un tipo en el mes (%s); el resultado no se alcanzó "
                    "a guardar", ej.empresa_id, motivo)
        raise
    if ej.en_cola:
        log.warning("Empresa=%s: RCV con más de 1.000 documentos de un tipo en el mes (%s); hay un pedido nuevo de la "
                    "persona: sigue en la cola de 15 minutos", ej.empresa_id, motivo)
    else:
        log.warning("Empresa=%s: RCV con más de 1.000 documentos de un tipo en el mes (%s); queda en error sin "
                    "reintentos cada 15 minutos hasta la pasada diaria (por revisar)", ej.empresa_id, motivo)
    return estado


def _combinar_situacion(anterior: dict | None, nueva: dict) -> dict:
    """Una lectura parcial actualiza lo conocido sin eliminar las entradas ausentes."""
    anterior = anterior if isinstance(anterior, dict) else {}
    salida = dict(anterior)
    for campo, claves in (("f29", ("periodo",)), ("dj", ("nombre", "anio")),
                          ("avisos", ("tipo", "texto", "fecha"))):
        existentes = [dict(x) for x in (anterior.get(campo) or []) if isinstance(x, dict)]
        posiciones = {tuple(x.get(k) for k in claves): i for i, x in enumerate(existentes)}
        for dato in nueva.get(campo, []) or []:
            if not isinstance(dato, dict):
                continue
            identidad = tuple(dato.get(k) for k in claves)
            if identidad in posiciones:
                i = posiciones[identidad]
                existentes[i].update({k: v for k, v in dato.items() if v is not None})
            else:
                posiciones[identidad] = len(existentes)
                existentes.append(dict(dato))
        salida[campo] = existentes
    return salida


def _guardar(ej: Ejecucion, estado: str, mensaje_codigo: str | None, exito: bool, via: str | None = None,
             documentos: int = 0, contar: bool = True, alertas: dict | None = None, situacion: dict | None = None,
             sin_cola: bool = False, espera: bool = False, refresco: bool = False,
             periodo_alertas: str | None = None, evidencia_clave: bool = False,
             rechazo_clave: bool = False) -> str:
    """Guarda el resultado de la ejecución `ej` y devuelve el estado en que quedó la empresa. `mensaje_codigo` es
    una clave del catálogo MENSAJES (o None): el texto nunca se guarda.

    Solo escribe si la ejecución sigue siendo dueña del bloqueo (si no, BloqueoPerdido y no se toca nada). La fila
    se lee con bloqueo y recién traída de la base: lo que la web haya cambiado en el sobre (por ejemplo la huella
    que borra una subida manual) se conserva, porque aquí solo se asignan los campos propios de este resultado.

    Si mientras trabajaba la persona pidió o configuró algo nuevo (otra clave, «Actualizar ahora», aviso o retiro
    del mandato), ese pedido manda: se conservan su solicitud, su estado y su mensaje, y de este resultado solo
    queda lo que sí ocurrió. Las huellas de los libros no se tocan aquí: cada una se guardó junto con su carga
    (`_cargar_libro`). Un resultado sin éxito no abre ni vuelve a sellar el sobre: escribe solo columnas en claro.

    `espera`: un 402/429 del proveedor o su freno. Como `sin_cola` (sale de la cola de 15 minutos) y además la
    auditoría lo anota como EVENTO_ESPERA. Al terminar deja en `ej.en_cola` si la empresa quedó en la cola.

    `refresco`: el éxito es de una corrida automática, que hizo el refresco completo: mueve `revisada`, desde donde
    cuenta una racha de fallas (`_referencia_racha`). Uno con períodos fijos mueve solo `ultima_ok`."""
    if mensaje_codigo is not None and mensaje_codigo not in MENSAJES:
        raise ValueError("mensaje_codigo debe ser una clave del catálogo MENSAJES (o None), no un texto.")
    empresa_id = ej.empresa_id

    def guardar() -> tuple[str, bool, bool]:
        tope = False
        with sesion() as s:
            _serializar_por_rut(s, empresa_id)  # antes de cualquier fila: puede retirar a otras cuentas (hallazgo 1)
            est = _exigir_bloqueo(s, ej)  # bloquea la fila: una solicitud nueva espera o ya se ve aquí, nunca a medias
            t = ahora()
            empresa = s.get(Empresa, empresa_id)
            vigente = ej.version is None or _version(empresa, est) == ej.version
            misma_clave = _misma_clave(ej, empresa)
            misma_revision = misma_clave and ej.version[3] == est.revision_mandato
            if estado == "clave_invalida" and misma_clave:
                est.clave_rechazada = ej.version[2]
            elif est.estado == "clave_invalida" and not est.clave_rechazada:
                est.clave_rechazada = _version_clave(empresa)
            if rechazo_clave and misma_revision and est.mandato_fuente == "clave":
                _quitar_verificacion_mandato(est)
            est.ultimo_intento = t
            if exito:  # lo que sí ocurrió queda, con la versión del pedido que sea
                est.documentos = documentos
                anteriores = est.alertas or {}
                if periodo_alertas and anteriores.get("periodo") == periodo_alertas:
                    # Regla de oro: en el mismo período, una lectura de alertas que falló (None) o que vino sin una
                    # parte (p. ej. el resumen PENDIENTE con estado malo) no borra ni pisa lo guardado: se fusiona.
                    est.alertas = {**anteriores, **(alertas or {}), "periodo": periodo_alertas}
                else:
                    est.alertas = alertas
                if situacion is not None:  # si esta vez no se pudo consultar, se conserva la última conocida
                    est.situacion = {**_combinar_situacion(est.situacion, situacion), "actualizada": t.isoformat()}
                anterior = est.ultima_ok
                est.ultima_ok, est.via = t, via
                if refresco:
                    est.revisada = t.isoformat()
                elif est.revisada is None:
                    # primera corrida con períodos fijos de una fila de antes de la revisión: la racha sigue contando
                    # desde la última pasada buena que había (hallazgo 12); "" si no había ninguna
                    est.revisada = _utc(anterior).isoformat() if anterior is not None else ""
                if (via == "clave" and misma_revision and (documentos > 0 or evidencia_clave)
                        and not _mandato_bloqueado(s, est)):
                    ya = mandato_verificado(est, momento=t)
                    inicio = inicio_mandato(est) if ya else None  # renovar no mueve el inicio de la cadena (2A.2)
                    est.verificado = True
                    if not ya:
                        _retirar_otras_cuentas(s, empresa_id)  # una sola cuenta verificada por RUT (2A.1)
                    if not ya or est.mandato_fuente != "soporte":  # una procedencia sin verificación vigente no manda
                        _fijar_inicio_mandato(est, inicio or t)
                        est.mandato_evidencia = ej.via_auditoria  # clave_propia o clave_tercero (2A.1)
                        # La lectura válida de un libro de la empresa acredita la clave, aunque la huella ya exista.
                        # Vale con cualquier clave guardada que traiga sus libros, también la del representante que
                        # entra con su RUT personal (como en main); `_entra_la_empresa` queda solo para la lista de
                        # empresas autorizadas (1A.7).
                        est.titularidad = True
                        est.mandatario_verificado = t
                        est.mandato_fuente, est.mandato_confirmado = "clave", t.isoformat()
            if vigente:
                est.estado, est.mensaje_codigo = estado, mensaje_codigo
                if sin_cola or espera:
                    # no se reintenta cada 15 minutos: «por verificar» vuelve a la cola al verificar el mandato; un
                    # 402/429 del proveedor espera la pasada diaria
                    est.solicitada = None
                if exito:
                    est.intentos_fallidos, est.solicitada = 0, None
                elif estado in ("clave_invalida", "sin_permiso", "sin_conectar"):
                    # No se reintenta hasta que la persona haga algo: escribir otra clave, revisar el mandato y volver
                    # a avisar, conectar. El intento siguiente es de una conexión nueva y el tope de reintentos cuenta
                    # desde cero; si no, quien escribió mal su clave dos veces tendría un solo intento con la buena
                    # (revisión de 1A, hallazgo 5). La web lo deja en cero solo al guardar una clave nueva.
                    est.solicitada, est.intentos_fallidos = None, 0
                elif contar:
                    est.intentos_fallidos = (est.intentos_fallidos or 0) + 1
                    if est.intentos_fallidos >= MAX_INTENTOS_COLA and est.solicitada is not None:
                        # tope de reintentos (lote 1A.2): un error que se repite no se pide cada 15 minutos para
                        # siempre; espera la pasada diaria. «Actualizar ahora» le da un intento más.
                        est.solicitada, tope = None, True
            # Auditoría: la empresa, el estado y, si la corrida llegó a intentar una, la vía con que se entró al SII
            # (lote 2A.3: mandatario, clave_propia o clave_tercero; seguridad.VIAS_SII). Nunca la cantidad de
            # documentos. Un resultado que llegó tarde (reemplazado por un pedido más nuevo) queda con su propio
            # nombre de evento, y también la espera por un 402/429 (la única marca que dura de esa espera).
            evento = EVENTO_REEMPLAZADA if not vigente else EVENTO_ESPERA if espera else EVENTO
            claves = {"empresa": empresa_id, "estado": estado}
            if ej.via_auditoria is not None:
                claves["via"] = ej.via_auditoria
            s.add(Auditoria(evento=evento, actor=_actor(), detalle=detalle_auditoria(evento, **claves)))
            return (estado if vigente else est.estado), est.solicitada is not None, tope

    resultado, ej.en_cola, tope = _una_vez_mas(guardar)
    if tope:
        log.warning("Empresa=%s: %s intentos fallidos seguidos; sale de la cola de 15 minutos y espera la pasada diaria",
                    empresa_id, MAX_INTENTOS_COLA)
    return resultado


def empresas_a_sincronizar(solo_pendientes: bool) -> list[int]:
    with sesion() as s:
        q = (select(Empresa.id).outerjoin(SincronizacionSii, SincronizacionSii.empresa_id == Empresa.id)
             .where(or_(Empresa.sii_clave_cifrada.is_not(None), SincronizacionSii.mandatario_avisado.is_not(None))))
        if solo_pendientes:
            q = q.where(SincronizacionSii.solicitada.is_not(None))
        else:
            # clave rechazada: esperar a que la persona la cambie (si no, el SII puede bloquearla por intentos)
            q = q.where(or_(SincronizacionSii.estado.is_(None), SincronizacionSii.estado != "clave_invalida",
                            SincronizacionSii.mandatario_avisado.is_not(None)))
            q = q.order_by(SincronizacionSii.ultimo_intento.asc().nulls_first())
        return list(s.scalars(q.order_by(Empresa.id)))


def mi_parte(ids: list[int], tarea: int | None = None, total: int | None = None) -> list[int]:
    """Con un Cloud Run Job de varias tareas en paralelo (--tasks=N), cada tarea toma las empresas que le tocan
    (id módulo N). Cloud Run pone CLOUD_RUN_TASK_INDEX y CLOUD_RUN_TASK_COUNT."""
    tarea = int(os.environ.get("CLOUD_RUN_TASK_INDEX", "0")) if tarea is None else tarea
    total = max(1, int(os.environ.get("CLOUD_RUN_TASK_COUNT", "1")) if total is None else total)
    return [i for i in ids if i % total == tarea]


def correr(solo_pendientes: bool, conector=None, paralelo: int | None = None) -> dict[str, int]:
    """Sincroniza las empresas que corresponden. Dentro de cada tarea trabaja con varios hilos a la vez
    (SII_PARALELO, 4 por defecto); el bloqueo por empresa evita que dos hilos o tareas tomen la misma."""
    from concurrent.futures import ThreadPoolExecutor

    conector = conector or conector_sii.obtener()
    paralelo = paralelo or max(1, int(os.environ.get("SII_PARALELO", "4")))
    cuenta: dict[str, int] = {}
    ids = mi_parte(empresas_a_sincronizar(solo_pendientes))
    with ThreadPoolExecutor(max_workers=paralelo) as hilos:
        for r in hilos.map(lambda i: sincronizar_empresa(i, conector, solo_solicitada=solo_pendientes), ids):
            cuenta[r] = cuenta.get(r, 0) + 1
    log.info("Sincronización SII (%s): %s", "pendientes" if solo_pendientes else "diaria", cuenta)
    return cuenta


def comprobar_arranque() -> None:
    """Antes de hacer nada: configuración de un trabajo con llaves (en Cloud Run no se parte sin ENTORNO=produccion
    ni sin las llaves envueltas por KMS) y autoprueba del cifrado contra la fila testigo de ESTA base. Con una llave
    que falta, mal envuelta o que no es la de esta base, lanza y el trabajo termina sin leer ni escribir nada."""
    config.validar_trabajo(con_llaves=True)
    with sesion() as s:
        cifrado.autoprueba(s)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO)
    for nombre in REGISTRADORES_HTTP:  # la dirección de cada llamada al proveedor lleva el RUT de la empresa
        logging.getLogger(nombre).setLevel(logging.WARNING)
    comprobar_arranque()
    p = argparse.ArgumentParser(prog="python -m app.miva.sincronizar_sii")
    sub = p.add_subparsers(dest="orden", required=True)
    sub.add_parser("diario")
    sub.add_parser("pendientes")
    una = sub.add_parser("empresa")
    una.add_argument("id", type=int)
    una.add_argument("periodo", nargs="?")
    a = p.parse_args(argv)
    if a.orden == "empresa":
        print(sincronizar_empresa(a.id, periodos=[cierre.normalizar_periodo(a.periodo)] if a.periodo else None))
        return 0
    print(correr(solo_pendientes=a.orden == "pendientes"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
