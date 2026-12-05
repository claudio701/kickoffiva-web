"""Guarda leads y derivaciones en la base de datos (cifrados) y avisa al equipo si hay URL de notificación.

Todo lo que la persona dijo va dentro del sobre del contacto: nombre, RUT, correo, teléfono, resumen y también el
interés o motivo y la urgencia. En claro quedan solo el código al azar, el tipo y el canal, que es lo único que
viaja en el aviso al equipo.
"""

from __future__ import annotations

import logging
import uuid

import httpx

from app.db import sesion
from app.modelos import Contacto

from . import config

log = logging.getLogger("kiko.registro")

TIPOS = ("lead", "derivacion")
CANALES = ("web", "whatsapp")  # lista cerrada: la columna `canal` va en claro


def guardar(tipo: str, datos: dict) -> str:
    """tipo: "lead" o "derivacion"; datos["canal"]: "web" o "whatsapp". Devuelve el id del registro."""
    if tipo not in TIPOS:
        raise ValueError("tipo inválido")
    canal = datos.get("canal")
    if canal not in CANALES:
        raise ValueError("canal inválido")
    id_ = f"{tipo[:3].upper()}-{uuid.uuid4().hex[:8]}"
    with sesion() as s:
        c = Contacto(id=id_, tipo=tipo, canal=canal)
        c.sellar(datos)
        s.add(c)
    _notificar(id_, tipo, canal)
    return id_


def leer(id_: str) -> dict | None:
    with sesion() as s:
        c = s.get(Contacto, id_)
        return None if c is None else c.abrir()


def _notificar(id_: str, tipo: str, canal: str) -> None:
    if not config.URL_NOTIFICACION:
        return
    # El aviso sale del sistema: lleva solo el código, el tipo y el canal. Ni nombre, ni interés o motivo, ni
    # urgencia: el detalle se lee en la base, cifrado.
    aviso = {"id": id_, "tipo": tipo, "canal": canal}
    try:
        httpx.post(config.URL_NOTIFICACION, json=aviso, timeout=5).raise_for_status()
    except httpx.HTTPError as e:
        # El registro ya quedó guardado; un aviso fallido no debe cortar la conversación. Sin la traza: el mensaje
        # del error trae la dirección de notificación completa.
        log.error("No se pudo notificar el contacto %s (%s)", id_, type(e).__name__)
