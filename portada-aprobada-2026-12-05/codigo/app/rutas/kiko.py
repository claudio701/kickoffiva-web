"""Kiko: webhook de WhatsApp (Cloud API de Meta) y chat del sitio."""

from __future__ import annotations

import hashlib
import json
import logging
import re

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text

from kiko import agente, whatsapp
from kiko import config as kcfg

from ..cifrado import cifrador
from ..db import sesion as sesion_bd
from ..modelos import FeedbackChat, MensajeProcesado

from ..seguridad import LimiteMemoria, exigir_origen, ip_cliente

log = logging.getLogger("kickoffiva.kiko")
router = APIRouter()

SOLO_TEXTO = (
    "Por ahora solo puedo leer mensajes de texto 🙏 ¿Me lo escribes? "
    "Si prefieres hablar con una persona, dime y te paso con el equipo."
)
_limite_chat = LimiteMemoria(maximo=20, ventana_seg=300)


@router.get("/webhook/whatsapp")
def verificar_webhook(
    modo: str = Query("", alias="hub.mode"),
    token: str = Query("", alias="hub.verify_token"),
    reto: str = Query("", alias="hub.challenge"),
):
    if modo == "subscribe" and kcfg.WA_VERIFY_TOKEN and token == kcfg.WA_VERIFY_TOKEN:
        return PlainTextResponse(reto)
    raise HTTPException(403)


def atender_whatsapp(m: whatsapp.Entrante) -> None:
    whatsapp.marcar_leido(m.id)
    respuesta = SOLO_TEXTO if not m.texto.strip() else agente.responder("whatsapp", m.telefono, m.texto[:4000], m.nombre_perfil)
    try:
        whatsapp.enviar_texto(m.telefono, respuesta)
    except Exception:
        log.exception("No se pudo enviar la respuesta de WhatsApp")


@router.post("/webhook/whatsapp")
async def recibir_webhook(request: Request, tareas: BackgroundTasks):
    cuerpo = await request.body()
    if not whatsapp.firma_valida(cuerpo, request.headers.get("X-Hub-Signature-256")):
        raise HTTPException(401)
    # Respondemos 200 de inmediato y procesamos después, para que Meta no reintente.
    # En Cloud Run usar --no-cpu-throttling para que la tarea en segundo plano tenga CPU.
    for m in whatsapp.extraer_mensajes(json.loads(cuerpo)):
        tareas.add_task(atender_whatsapp, m)
    return {"ok": True}


class MensajeWeb(BaseModel):
    sesion: str = Field(pattern=r"^[A-Za-z0-9_-]{16,64}$")
    mensaje: str = Field(min_length=1, max_length=2000)


_MAX_RESPUESTAS_POR_SESION = 50  # respuestas de una sesión que admiten voto


def _uno_a_la_vez(s, clave: str) -> None:
    """Deja en fila, dentro de la transacción de `s`, a quienes trabajan sobre la misma sesión de chat (también
    entre procesos e instancias): el conteo y el alta que siguen no se intercalan con los de otra petición."""
    dialecto = s.get_bind().dialect.name
    if dialecto == "postgresql":
        llave = int.from_bytes(hashlib.sha256(f"kiko_feedback:{clave}".encode()).digest()[:8], "big", signed=True)
        # cada consulta ve lo que confirmó quien tenía el turno antes
        con = s.connection(execution_options={"isolation_level": "READ COMMITTED"})
        con.execute(text("SELECT pg_advisory_xact_lock(CAST(:llave AS BIGINT))"), {"llave": llave})
    elif dialecto == "sqlite":
        s.execute(text("BEGIN IMMEDIATE"))  # reserva la escritura antes de leer
    else:
        raise RuntimeError("Motor no compatible con la serialización de votos del chat")


def _huellas_respuestas(sesion: str) -> list[str]:
    """Huellas (HMAC) de la 1.ª, 2.ª… respuesta de una sesión. No guardan la sesión ni nada de la conversación."""
    c = cifrador()
    return [c.indice(f"{sesion}:{n}", "kiko_respuesta") for n in range(1, _MAX_RESPUESTAS_POR_SESION + 1)]


def _anotar_respuesta(sesion: str) -> None:
    """Deja constancia de que la sesión recibió una respuesta (solo una huella, en `mensajes_procesados`, que se
    limpia sola con `python -m app.admin limpiar`). Sin esa constancia no se acepta un voto: cada voto corresponde a
    una respuesta que el chat de verdad entregó."""
    try:
        huellas = _huellas_respuestas(sesion)
        with sesion_bd() as s:
            _uno_a_la_vez(s, huellas[0])
            usadas = set(s.scalars(select(MensajeProcesado.id_hash).where(MensajeProcesado.id_hash.in_(huellas))))
            libre = next((h for h in huellas if h not in usadas), None)
            if libre:
                s.add(MensajeProcesado(id_hash=libre))
    except Exception:  # la persona recibe su respuesta igual; solo no podrá votarla
        log.exception("No se pudo anotar la respuesta del chat")


@router.post("/api/chat", dependencies=[Depends(exigir_origen)])
def chat_web(datos: MensajeWeb, request: Request):
    _limite_chat.revisar(ip_cliente(request))
    respuesta = agente.responder("web", datos.sesion, datos.mensaje.strip())
    _anotar_respuesta(datos.sesion)
    return {"respuesta": respuesta}


_limite_feedback = LimiteMemoria(maximo=20, ventana_seg=300)
_MAX_VOTOS_POR_SESION = 50
# El motivo se elige de esta lista. No se acepta texto libre: por más que se limpie, puede traer nombres, direcciones
# o antecedentes de la persona. La clave elegida igual se guarda dentro del sobre cifrado de la fila
# (feedback_chat.motivo_cifrado): en la base no se lee ni siquiera qué motivo se eligió.
MOTIVOS = {
    "no_respondio": "No respondió mi pregunta",
    "no_entendi": "No entendí la respuesta",
    "incorrecta": "La información no es correcta",
    "muy_larga": "Muy larga o enredada",
    "otro": "Otro motivo",
}
_EMAIL = re.compile(r"\S+@\S+")
_NUMEROS = re.compile(r"\d[\d.\-\s]{4,}[\dkK]|\d{5,}")  # RUT, teléfonos, folios, tarjetas


def sanear_motivo(texto: str | None) -> str | None:
    """Motivo corto sin saltos de línea, correos ni números largos (RUT, teléfono): el feedback no guarda datos personales."""
    if not texto:
        return None
    t = "".join(ch if ch.isprintable() else " " for ch in texto)
    t = _NUMEROS.sub("[número]", _EMAIL.sub("[correo]", t))
    t = " ".join(t.split())[:120].strip()
    return t or None


class FeedbackWeb(BaseModel):
    sesion: str = Field(pattern=r"^[A-Za-z0-9_-]{16,64}$")
    util: bool
    motivo: str | None = Field(default=None, max_length=200)

    model_config = {"extra": "forbid"}


@router.post("/api/chat/feedback", dependencies=[Depends(exigir_origen)])
def feedback_web(datos: FeedbackWeb, request: Request):
    _limite_feedback.revisar(ip_cliente(request))
    if datos.motivo is not None and datos.motivo not in MOTIVOS:
        raise HTTPException(422, "Elige un motivo de la lista. Para cuidar tus datos no guardamos texto libre.")
    huella = cifrador().indice(datos.sesion, "kiko_feedback")[:12]
    respuestas_posibles = _huellas_respuestas(datos.sesion)
    with sesion_bd() as s:
        _uno_a_la_vez(s, respuestas_posibles[0])  # el conteo y el alta de esta sesión, de a una petición
        respuestas = s.scalar(select(func.count()).select_from(MensajeProcesado)
                              .where(MensajeProcesado.id_hash.in_(respuestas_posibles))) or 0
        if not respuestas:
            raise HTTPException(409, "Primero haz una consulta en el chat: el voto es sobre una respuesta.")
        previos = s.scalar(select(func.count()).select_from(FeedbackChat).where(FeedbackChat.respuesta_id.like(huella + "-%"))) or 0
        if previos >= _MAX_VOTOS_POR_SESION:
            raise HTTPException(429, "Ya recibimos tus comentarios. ¡Gracias!")
        if previos >= respuestas:  # un voto por respuesta entregada: no se puede votar dos veces la misma
            raise HTTPException(409, "Ya recibimos tu voto por esa respuesta. ¡Gracias!")
        # Se sella siempre, con motivo o sin él ({"motivo": null}): que la fila tenga sobre no dice si hubo motivo
        s.add(FeedbackChat(util=datos.util, motivo=datos.motivo, respuesta_id=f"{huella}-{previos + 1}"))
    return {"ok": True}


class Reinicio(BaseModel):
    sesion: str = ""


@router.post("/api/chat/reiniciar", dependencies=[Depends(exigir_origen)])
def reiniciar_web(datos: Reinicio):
    if re.fullmatch(r"[A-Za-z0-9_-]{16,64}", datos.sesion):
        agente.reiniciar("web", datos.sesion)
    return {"ok": True}
