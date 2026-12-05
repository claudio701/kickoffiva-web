"""Entrar a Mi IVA con el correo: un código de 6 números que llega por correo, sin contraseña.

Es el mismo mecanismo del código por WhatsApp (acceso_celular.py) con otro canal de envío: no depende de Meta ni de
una plantilla aprobada, solo del correo que ya usa el sitio (Resend, app/correo.py).

Flujo:
1. `pedir(email)`: crea un código, guarda solo su huella (HMAC) y lo manda por correo. Responde igual exista o no
   una cuenta con ese correo (así no se puede averiguar quién es cliente).
2. `consumir(s, email, codigo)`: revisa el código y lo marca usado. La ruta (app/rutas/miva.py) abre la sesión si el
   correo tiene cuenta, o entrega un «pase de registro» para crearla con nombre y empresa.

Protecciones (las mismas del celular): vence en 10 minutos, 5 intentos, un solo uso; máximo 3 envíos por correo cada
hora y uno por minuto, además del límite por IP de la ruta. En la tabla `codigos_acceso` la columna `telefono_hash`
guarda aquí la huella del correo (la misma de `usuarios.email_hash`): no hace falta una migración.
"""

from __future__ import annotations

import logging
import re

from fastapi import HTTPException

from .. import correo
from ..cifrado import cifrador
from ..config import config
from . import acceso_celular as base

log = logging.getLogger("kickoffiva.acceso")
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")
CTX_PASE = "registro_correo"
_simulados: dict[str, str] = {}  # solo desarrollo y pruebas sin RESEND_API_KEY: último código por correo

ASUNTO = "{codigo} es tu código para entrar a KickoffIVA"
TEXTO = """Hola:

Tu código para entrar a KickoffIVA es:

    {codigo}

Escríbelo en la página donde lo pediste. Dura 10 minutos y sirve una sola vez.

Si no lo pediste tú, no hagas nada: sin este código nadie puede entrar a tu cuenta.
Nunca te vamos a pedir este código por teléfono, por WhatsApp ni por correo.

KickoffIVA · Consultora Kickoff
Este correo se envía solo y no recibe respuestas. Si necesitas ayuda, escríbenos por WhatsApp al {whatsapp}.
"""


def normalizar(email: str) -> str:
    """El correo en minúsculas y sin espacios alrededor, igual que al crear una cuenta con contraseña."""
    e = (email or "").strip().lower()
    if len(e) > 160 or not EMAIL_RE.match(e):
        raise HTTPException(422, "Revisa tu correo: debe ser como nombre@gmail.com.")
    return e


def huella(e: str) -> str:
    """La misma huella con que se busca la cuenta (usuarios.email_hash)."""
    return cifrador().indice(e, "email")


def _whatsapp_humano() -> str:
    n = config.whatsapp_humano  # 56990014371 -> +56 9 9001 4371
    return f"+{n[:2]} {n[2]} {n[3:7]} {n[7:]}" if re.fullmatch(r"569\d{8}", n) else "+" + n


def _enviar(e: str, codigo: str) -> None:
    if not config.resend_api_key and not config.produccion:
        _simulados[e] = codigo  # sin Resend (desarrollo, pruebas) no sale ningún correo: app/correo.py lo deja en el log
    correo.enviar(e, ASUNTO.format(codigo=codigo), TEXTO.format(codigo=codigo, whatsapp=_whatsapp_humano()),
                  remitente=config.remitente_acceso)


def pedir(email: str, ip_hash: str | None = None) -> str:
    e = normalizar(email)
    eh = huella(e)
    codigo = base.crear_codigo(eh, e, ip_hash,
                               "Ya te enviamos varios códigos. Revisa tu correo (también el spam) o espera una hora para pedir otro.")
    try:
        _enviar(e, codigo)
    except Exception as x:  # noqa: BLE001
        base.descartar_codigo(eh, e, codigo)
        log.error("No se pudo enviar el código por correo: %s", type(x).__name__)
        raise HTTPException(503, "No pudimos enviarte el correo con el código. Inténtalo en unos minutos.") from None
    return e


def consumir(s, email: str, codigo: str):
    """Revisa el código y lo marca usado. Devuelve (huella del correo, fila del código)."""
    e = normalizar(email)
    return base.consumir(s, huella(e), e, codigo)


def dar_pase(c) -> str:
    return base.dar_pase(c, CTX_PASE)


def canjear_pase(pase: str, s) -> str:
    """Devuelve la huella del correo verificado y quema el pase (dentro de la transacción que crea la cuenta)."""
    return base.canjear_pase(pase, s, CTX_PASE)


def ultimo_simulado(email: str) -> str | None:
    """Solo pruebas y desarrollo."""
    return _simulados.get(normalizar(email))
