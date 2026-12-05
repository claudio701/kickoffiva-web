"""Canal WhatsApp (Cloud API de Meta): validar el webhook, leer mensajes y responder."""

from __future__ import annotations

import hashlib
import hmac
import logging
from dataclasses import dataclass

import httpx
from sqlalchemy.exc import IntegrityError

from app.cifrado import cifrador
from app.db import sesion
from app.modelos import MensajeProcesado

from . import config

log = logging.getLogger("kiko.whatsapp")

LARGO_MAXIMO = 4096  # límite de un mensaje de texto en la Cloud API
CONTEXTO_MENSAJE = "wa_mensaje"


def huella_mensaje(id_mensaje: str) -> str:
    """Huella con llave (HMAC) del id de un mensaje de WhatsApp: lo que se guarda en `mensajes_procesados`."""
    return cifrador().indice(id_mensaje, CONTEXTO_MENSAJE)


def _primera_vez(id_mensaje: str) -> bool:
    """Meta reintenta webhooks y puede haber varias instancias: la base decide quién atiende el mensaje."""
    id_hash = huella_mensaje(id_mensaje)
    try:
        with sesion() as s:
            s.add(MensajeProcesado(id_hash=id_hash))
        return True
    except IntegrityError:
        return False


@dataclass
class Entrante:
    id: str
    telefono: str
    nombre_perfil: str
    tipo: str
    texto: str


def firma_valida(cuerpo: bytes, firma: str | None) -> bool:
    if not config.WA_APP_SECRET:
        log.warning("WHATSAPP_APP_SECRET no está configurado: se rechazan todos los webhooks")
        return False
    if not firma or not firma.startswith("sha256="):
        return False
    esperada = hmac.new(config.WA_APP_SECRET.encode(), cuerpo, hashlib.sha256).hexdigest()
    return hmac.compare_digest(esperada, firma.removeprefix("sha256="))


def extraer_mensajes(payload: dict) -> list[Entrante]:
    """Saca los mensajes nuevos del webhook; ignora estados de entrega y repetidos."""
    entrantes = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            valor = change.get("value", {})
            nombres = {c.get("wa_id"): c.get("profile", {}).get("name", "") for c in valor.get("contacts", [])}
            for m in valor.get("messages", []):
                if not m.get("id") or not _primera_vez(m["id"]):
                    continue
                tipo = m.get("type", "")
                if tipo == "text":
                    texto = m.get("text", {}).get("body", "")
                elif tipo == "button":
                    texto = m.get("button", {}).get("text", "")
                elif tipo == "interactive":
                    i = m.get("interactive", {})
                    texto = (i.get("button_reply") or i.get("list_reply") or {}).get("title", "")
                else:
                    texto = ""
                entrantes.append(Entrante(m["id"], m["from"], nombres.get(m["from"], ""), tipo, texto))
    return entrantes


def _post(cuerpo: dict) -> None:
    url = f"https://graph.facebook.com/{config.WA_API_VERSION}/{config.WA_PHONE_NUMBER_ID}/messages"
    r = httpx.post(url, json=cuerpo, headers={"Authorization": f"Bearer {config.WA_TOKEN}"}, timeout=15)
    if r.is_error:
        log.error("WhatsApp respondió %s", r.status_code)  # sin el cuerpo: la respuesta de Meta repite el teléfono
    r.raise_for_status()


def marcar_leido(id_mensaje: str) -> None:
    try:
        _post({"messaging_product": "whatsapp", "status": "read", "message_id": id_mensaje})
    except httpx.HTTPError:
        pass  # no es crítico


def enviar_texto(telefono: str, texto: str) -> None:
    for i in range(0, len(texto), LARGO_MAXIMO):
        _post(
            {
                "messaging_product": "whatsapp",
                "to": telefono,
                "type": "text",
                "text": {"body": texto[i : i + LARGO_MAXIMO], "preview_url": True},
            }
        )
