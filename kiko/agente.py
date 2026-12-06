"""El agente Kiko: una conversación por persona y canal, con el loop de herramientas del SDK.

La conversación se guarda cifrada en la base de datos (tabla conversaciones), así sobrevive a reinicios y
funciona con varias instancias de Cloud Run. El usuario (teléfono o sesión web) solo se guarda como HMAC.

El historial va en un sobre atado al sello de su fila (app/sobre.py). Se escribe con update() condicionado a la
versión y al sello que se leyeron: si otra instancia respondió a la misma persona al mismo tiempo, o la fila se
borró y se volvió a crear, el update no calza y se reintenta una vez sobre lo que hay ahora en la base.

En los registros no queda nada de lo conversado: de un error se anota su clase y el camino de llamadas, nunca su
mensaje (los errores de validación repiten el texto que los causó).
"""

from __future__ import annotations

import json
import logging
import re
import threading
import traceback
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import anthropic
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from app import sobre
from app.cifrado import cifrador
from app.db import resumen_error, sesion
from app.modelos import Conversacion

from . import config, conocimiento, respaldo
from .herramientas import AVISO_CLAVE, OMITIDA, Contexto, clave_suelta, crear_herramientas, sin_claves

log = logging.getLogger("kiko.agente")


class _SinDetalleDeHerramienta(logging.Filter):
    """El ejecutor de herramientas del SDK anota con log.exception el error de una herramienta, y la traza trae el
    ValidationError de pydantic con los argumentos que mandó el modelo (nombre, RUT, teléfono, resumen). Queda el
    mensaje del SDK (solo el nombre de la herramienta) y la clase del error; nunca la traza."""

    def filter(self, r: logging.LogRecord) -> bool:
        if r.exc_info:
            error = r.exc_info[1]
            causa = getattr(error, "__cause__", None)
            clases = type(error).__name__ + (f" <- {type(causa).__name__}" if causa is not None else "")
            r.msg, r.args, r.exc_info, r.exc_text = f"{r.getMessage()} ({clases})", None, None, None
        return True


logging.getLogger("anthropic.lib.tools._beta_runner").addFilter(_SinDetalleDeHerramienta())


def _conexion_sii_lista() -> bool:
    from app.miva.verificacion_sms import conexion_sii_lista

    return conexion_sii_lista()


PROMPT_BASE = conocimiento.prompt_sistema()  # prompts/kiko_system.md con las cifras de kiko/conocimiento.py, al arrancar
# El prompt depende de si hoy se puede conectar una empresa con el SII (bloque «en preparación» de kiko_system.md). Se
# mira en cada turno, como la portada y el respaldo; cada una de las dos versiones se arma una sola vez y su texto no
# cambia, así sigue sirviendo la caché del prompt.
_PROMPTS: dict[bool, str] = {_conexion_sii_lista(): PROMPT_BASE}
MAX_MENSAJES_GUARDADOS = 60  # se recorta lo más antiguo para no crecer sin límite
REINTENTOS_GUARDAR = 5  # respuestas simultáneas a la misma persona que se alcanzan a guardar todas

NOTA_CANAL = {
    "whatsapp": (
        "Canal: WhatsApp. Formato de WhatsApp: *negrita* con un asterisco, sin títulos, tablas ni links en markdown "
        "(pega la URL completa). Ya tienes el teléfono de la persona, no se lo pidas."
    ),
    "web": (
        "Canal: chat del sitio kickoffiva.cl. Texto simple con saltos de línea; puedes usar **negrita** y pegar URLs "
        "completas. No tienes el teléfono ni el correo de la persona: pídelos solo cuando haga falta registrar o derivar."
    ),
}

ERROR_TECNICO = (
    "Hola, soy Kiko, el asistente con IA de Kickoff. En un rato más te respondo aquí mismo tus dudas de IVA y multas. "
    "Mientras, escríbele al equipo de Kickoff por WhatsApp y te atienden al tiro: "
    f"https://wa.me/{config.WHATSAPP_HUMANO}"
)
RESPUESTA_RECHAZO = (
    "Eso no lo puedo responder por acá. Si es sobre tus impuestos o tu empresa, el equipo de Kickoff te ayuda: "
    f"https://wa.me/{config.WHATSAPP_HUMANO}"
)

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]

_cliente: anthropic.Anthropic | None = None
_locks: defaultdict[tuple[str, str], threading.Lock] = defaultdict(threading.Lock)
_lock_global = threading.Lock()


def _anthropic():
    """Cliente según KIKO_PROVEEDOR. En Google Cloud no hay API key: se usa la cuenta de servicio de Cloud Run."""
    global _cliente
    if _cliente is None:
        if config.PROVEEDOR == "google_cloud":
            _cliente = anthropic.AnthropicGoogleCloud()
        elif config.PROVEEDOR == "vertex":
            # Vertex AI no acepta el parámetro `fallbacks` del servidor: el SDK hace el respaldo del lado del cliente
            _cliente = anthropic.AnthropicVertex(
                project_id=config.VERTEX_PROYECTO, region=config.VERTEX_REGION,
                middleware=[anthropic.BetaRefusalFallbackMiddleware([{"model": "claude-opus-4-8"}])],
            )
        else:
            _cliente = anthropic.Anthropic()
    return _cliente


def _opciones_respaldo() -> dict:
    """Respaldo ante rechazos: en el servidor (Claude API y Google Cloud) o por middleware (Vertex)."""
    if config.PROVEEDOR == "vertex":
        return {}
    return {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}


def _lock(canal: str, usuario_hash: str) -> threading.Lock:
    with _lock_global:
        return _locks[(canal, usuario_hash)]


# ---------- persistencia ----------


def _bloque_a_dict(b) -> dict:
    """Convierte un bloque de la respuesta en el formato de entrada de la API (solo los campos necesarios)."""
    if isinstance(b, dict):
        return b
    t = getattr(b, "type", "")
    if t == "text":
        return {"type": "text", "text": b.text}
    if t == "tool_use":
        return {"type": "tool_use", "id": b.id, "name": b.name, "input": b.input}
    if t == "thinking":
        return {"type": "thinking", "thinking": b.thinking, "signature": b.signature}
    if t == "redacted_thinking":
        return {"type": "redacted_thinking", "data": b.data}
    return b.model_dump(mode="json", exclude_none=True)


def _serializable(mensaje: dict) -> dict:
    contenido = mensaje["content"]
    if isinstance(contenido, list):
        contenido = [_bloque_a_dict(b) for b in contenido]
    return {"role": mensaje["role"], "content": contenido}


def _recortar(mensajes: list[dict]) -> list[dict]:
    """Deja como máximo MAX_MENSAJES_GUARDADOS, empezando siempre en un mensaje de texto del usuario
    (no en un tool_result, que quedaría huérfano)."""
    if len(mensajes) <= MAX_MENSAJES_GUARDADOS:
        return mensajes
    corte = len(mensajes) - MAX_MENSAJES_GUARDADOS
    for i in range(corte, len(mensajes)):
        m = mensajes[i]
        if m["role"] == "user" and isinstance(m["content"], str):
            return mensajes[i:]
    return []


def _sin_mensaje(e: BaseException) -> str:
    """Para el registro: la clase del error (o el resumen sin valores, si es de la base de datos) y el camino de
    llamadas, sin su mensaje, que puede repetir lo que la persona escribió. Las líneas de código que muestra el
    camino no llevan datos."""
    return f"{resumen_error(e) or type(e).__name__}\n" + "".join(traceback.format_tb(e.__traceback__)).rstrip()


def _fila(canal: str, usuario_hash: str):
    """Sello, versión, fecha y sobre de la conversación, sin crear la instancia del modelo. None si no existe."""
    with sesion() as s:
        return s.execute(select(Conversacion.sello, Conversacion.version, Conversacion.actualizada,
                                Conversacion.historial_cifrado)
                         .where(Conversacion.canal == canal, Conversacion.usuario_hash == usuario_hash)).first()


def _abrir(fila) -> list[dict]:
    """Mensajes del sobre de una fila leída con _fila. Lanza si el sobre no abre con el sello de esa fila."""
    mensajes = sobre.abrir_suelto(Conversacion, None, fila.sello, fila.historial_cifrado)["mensajes"]
    if not isinstance(mensajes, list):
        raise ValueError("El sobre de la conversación no trae una lista de mensajes.")
    return mensajes


def _vigentes(canal: str, fila) -> list[dict]:
    """Mensajes con los que sigue la conversación: ninguno si la sesión venció o si el sobre no abre."""
    actualizada = fila.actualizada if fila.actualizada.tzinfo else fila.actualizada.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) - actualizada > timedelta(hours=config.HORAS_SESION):
        return []
    try:
        return _abrir(fila)
    except Exception as e:
        # Sobre dañado, sellado para otra fila o con una llave que ya no está: la persona igual recibe respuesta y
        # el turno nuevo reemplaza ese sobre. Se anota solo la clase del error.
        log.error("La conversación guardada en %s no se pudo abrir (%s); se parte con el historial vacío",
                  canal, type(e).__name__)
        return []


def _cargar(canal: str, usuario_hash: str) -> tuple[list[dict], int | None, str | None]:
    """(mensajes, versión, sello) de la conversación guardada. Sin fila: ([], None, None). Si la sesión venció o
    el sobre no abre, el historial va vacío con la versión y el sello leídos, para que _guardar escriba sobre
    esa misma fila."""
    fila = _fila(canal, usuario_hash)
    if fila is None:
        return [], None, None
    return _vigentes(canal, fila), fila.version, fila.sello


def _actualizar(canal: str, usuario_hash: str, mensajes: list[dict], version: int, sello: str) -> bool:
    """Reemplaza el historial solo si la fila sigue con la versión y el sello leídos. El sobre se sella para ese
    sello; así nunca queda en una fila un sobre hecho para otra. Devuelve si calzó la fila."""
    datos = sobre.sellar_suelto(Conversacion, None, sello, {"mensajes": _recortar(mensajes)})
    with sesion() as s:
        r = s.execute(
            update(Conversacion)
            .where(Conversacion.canal == canal, Conversacion.usuario_hash == usuario_hash,
                   Conversacion.version == version, Conversacion.sello == sello)
            .values(historial_cifrado=datos, version=version + 1, actualizada=datetime.now(timezone.utc))
            .execution_options(synchronize_session=False)
        )
        return r.rowcount == 1


def _crear(canal: str, usuario_hash: str, mensajes: list[dict]) -> None:
    """Fila nueva con su propio sello. Lanza IntegrityError si ya existe una de ese canal y esa persona."""
    sello = sobre.nuevo_sello()
    datos = sobre.sellar_suelto(Conversacion, None, sello, {"mensajes": _recortar(mensajes)})
    with sesion() as s:
        s.add(Conversacion(canal=canal, usuario_hash=usuario_hash, sello=sello, version=0,
                           historial_cifrado=datos, actualizada=datetime.now(timezone.utc)))


def _guardar(canal: str, usuario_hash: str, previos: list[dict], turno: list[dict], version: int | None,
             sello: str | None) -> None:
    """Guarda `previos + turno`, donde `previos`, `version` y `sello` son lo que entregó _cargar y `turno` son los
    mensajes de esta respuesta.

    Si la fila ya no está como se leyó (otra instancia respondió a la misma persona, o la fila se borró y se volvió
    a crear), se recargan el sello, la versión y el historial, y se reintenta (hasta REINTENTOS_GUARDAR veces): el turno se agrega al
    historial que hay ahora, sellado con el sello de ahora y con la misma condición de versión y sello. Así dos
    respuestas simultáneas quedan las dos guardadas, y un sobre nunca se escribe con el sello de otra fila.
    Si la fila se borró entre leer y guardar (la persona reinició el chat, o venció), el turno no se guarda: no se
    revive una conversación borrada."""
    if version is None:
        try:
            _crear(canal, usuario_hash, previos + turno)
            return
        except IntegrityError:
            fila = _fila(canal, usuario_hash)
            if fila is None:
                raise  # no fue porque otra instancia creó la fila al mismo tiempo: es otro error de la base
    else:
        if _actualizar(canal, usuario_hash, previos + turno, version, sello):
            return
        fila = _fila(canal, usuario_hash)
        if fila is None:
            log.warning("La conversación de %s se borró mientras se respondía; el turno no se guarda", canal)
            return
    for _ in range(REINTENTOS_GUARDAR):  # cada vuelta que no calza es porque otra respuesta SÍ se guardó
        if _actualizar(canal, usuario_hash, _vigentes(canal, fila) + turno, fila.version, fila.sello):
            return
        fila = _fila(canal, usuario_hash)
        if fila is None:
            log.warning("La conversación de %s se borró mientras se respondía; el turno no se guarda", canal)
            return
    log.warning("La conversación de %s cambió %d veces mientras se guardaba; el turno no se guarda", canal,
                REINTENTOS_GUARDAR + 1)


# ---------- agente ----------


def _prompt_base() -> str:
    """El prompt del sistema según la conexión con el SII de este momento."""
    lista = _conexion_sii_lista()
    if lista not in _PROMPTS:
        _PROMPTS[lista] = conocimiento.prompt_sistema()
    return _PROMPTS[lista]


def _sistema(ctx: Contexto, hubo_clave: bool = False) -> list[dict]:
    ahora = datetime.now(ZoneInfo("America/Santiago"))
    hoy = f"{DIAS[ahora.weekday()]} {ahora:%d-%m-%Y}"
    extra = f"{NOTA_CANAL[ctx.canal]}\nHoy es {hoy} (hora de Chile)."
    if hubo_clave:
        extra += f"\n{AVISO_CLAVE}"
    if ctx.nombre_perfil:
        extra += f"\nNombre de perfil de la persona: {ctx.nombre_perfil} (puede no ser su nombre real)."
    return [
        {"type": "text", "text": _prompt_base(), "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": extra},
    ]


def _texto(mensaje) -> str:
    return "\n\n".join(b.text for b in mensaje.content if b.type == "text").strip()


def _tipo_error_api(e: anthropic.APIStatusError) -> str:
    """Tipo del error que informa la API (rate_limit_error, overloaded_error…) o, si no viene, la clase. Nunca
    el mensaje: puede citar parte de lo enviado."""
    cuerpo = getattr(e, "body", None)
    error = cuerpo.get("error") if isinstance(cuerpo, dict) else None
    tipo = error.get("type") if isinstance(error, dict) else None
    return tipo if isinstance(tipo, str) and re.fullmatch(r"[a-z_]{1,40}", tipo) else type(e).__name__


def _respaldo(canal: str, texto: str) -> str:
    """El proveedor de IA falló: responde con la base de conocimiento local (sin IA) en vez de solo «error».
    El turno no se guarda en la conversación, para que la IA retome limpio cuando vuelva."""
    try:
        r = respaldo.responder(texto)
        log.info("Respondido con el respaldo local en %s", canal)
        return r
    except Exception as e:
        log.error("Falló el respaldo local: %s", _sin_mensaje(e))
        return ERROR_TECNICO


def usuario_hash(canal: str, usuario: str) -> str:
    return cifrador().indice(usuario, f"kiko.{canal}")


def responder(canal: str, usuario: str, texto: str, nombre_perfil: str = "") -> str:
    """Procesa un mensaje entrante y devuelve la respuesta de Kiko."""
    # Una clave escrita por error en el chat no sale hacia el proveedor de IA ni queda en la conversación guardada
    texto, hubo_clave = sin_claves(texto)
    if not config.IA_ACTIVA:
        # IA apagada (KIKO_IA_ACTIVA=false o sin credenciales): directo al respaldo local, sin tocar la API ni la conversación
        return _respaldo(canal, texto)
    ctx = Contexto(canal=canal, usuario=usuario, nombre_perfil=nombre_perfil)
    uh = usuario_hash(canal, usuario)
    with _lock(canal, uh):  # un turno a la vez por persona en esta instancia
        try:
            previos, version, sello = _cargar(canal, uh)
        except Exception as e:
            log.error("No se pudo leer la conversación; se parte de cero: %s", _sin_mensaje(e))
            previos, version, sello = [], None, None
        anterior = next((m["content"] for m in reversed(previos)
                         if m.get("role") == "user" and isinstance(m.get("content"), str)), "")
        if not hubo_clave and clave_suelta(anterior, texto):  # «te paso mi clave:» y en el mensaje siguiente, la clave
            texto, hubo_clave = OMITIDA, True
        historial = previos + [{"role": "user", "content": texto}]
        try:
            runner = _anthropic().beta.messages.tool_runner(
                model=config.MODELO,
                max_tokens=16000,
                max_iterations=8,
                system=_sistema(ctx, hubo_clave),
                tools=crear_herramientas(ctx),
                messages=list(historial),
                output_config={"effort": config.ESFUERZO},
                **_opciones_respaldo(),
            )
            ultimo = None
            for mensaje in runner:
                ultimo = mensaje
                historial.append({"role": "assistant", "content": mensaje.content})
                respuesta_herramientas = runner.generate_tool_call_response()
                if respuesta_herramientas is not None:
                    historial.append(respuesta_herramientas)
        except anthropic.RateLimitError:
            log.warning("Rate limit en %s", canal)
            return _respaldo(canal, texto)
        except anthropic.APIStatusError as e:
            log.error("Error de la API (%s): %s", e.status_code, _tipo_error_api(e))
            return _respaldo(canal, texto)
        except anthropic.APIConnectionError as e:
            log.error("Sin conexión con la API: %s", type(e).__name__)
            return _respaldo(canal, texto)
        except Exception as e:
            # Credenciales ausentes, error en una herramienta, etc.: la persona igual recibe respuesta
            log.error("Error inesperado atendiendo %s: %s", canal, _sin_mensaje(e))
            return _respaldo(canal, texto)

        if ultimo is None:
            return _respaldo(canal, texto)
        if ultimo.stop_reason == "refusal":
            # No guardamos el turno rechazado para que no contamine la conversación
            return RESPUESTA_RECHAZO
        try:
            _guardar(canal, uh, previos, [_serializable(m) for m in historial[len(previos):]], version, sello)
        except Exception as e:
            log.error("No se pudo guardar la conversación: %s", _sin_mensaje(e))
        return _texto(ultimo) or ERROR_TECNICO


def reiniciar(canal: str, usuario: str) -> None:
    with sesion() as s:
        s.execute(delete(Conversacion).where(Conversacion.canal == canal,
                                             Conversacion.usuario_hash == usuario_hash(canal, usuario)))


def exportar_historial(canal: str, usuario: str) -> str:
    """Para atender solicitudes de acceso (Ley 21.719): todo lo que hay guardado de esa persona en ese canal,
    aunque la sesión de chat ya haya vencido. Si el sobre no abre, lanza el error en vez de responder «nada»."""
    fila = _fila(canal, usuario_hash(canal, usuario))
    return json.dumps([] if fila is None else _abrir(fila), ensure_ascii=False, indent=2)
