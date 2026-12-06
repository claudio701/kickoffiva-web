"""Contraseñas y sesiones de Mi IVA.

La contraseña (PBKDF2) vive dentro del sobre cifrado de la cuenta (`u.password_hash`): no hay columna que copiar.
De cada sesión se guarda solo una huella con llave (HMAC) de su token: quien pueda escribir en la tabla `sesiones`
sin tener la llave de huellas no puede fabricar una sesión, y el SHA-256 de un token ya no abre nada."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request
from sqlalchemy import delete, select

from ..cifrado import cifrador
from ..db import sesion
from ..modelos import SesionUsuario, Usuario

ITERACIONES = 600_000  # PBKDF2-SHA256, recomendación OWASP 2023+
DURACION_SESION = timedelta(days=30)
COOKIE = "kio_sesion"
MAX_INTENTOS = 5
BLOQUEO = timedelta(minutes=15)
SIN_PASSWORD = "!"  # valor de `password_hash` en las cuentas que entran solo con código (no es un PBKDF2 válido)


def hash_password(password: str) -> str:
    sal = secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac("sha256", password.encode(), sal, ITERACIONES)
    return f"pbkdf2_sha256${ITERACIONES}${base64.b64encode(sal).decode()}${base64.b64encode(h).decode()}"


def tiene_password(u: Usuario) -> bool:
    """¿La cuenta tiene contraseña? Se lee del sobre de la cuenta; sin valor cuenta como «no tiene»."""
    return not (u.password_hash or SIN_PASSWORD).startswith(SIN_PASSWORD)


def verificar_password(password: str, guardado: str) -> bool:
    if not isinstance(guardado, str):
        return False
    try:
        algoritmo, iteraciones, sal, h = guardado.split("$")
    except ValueError:
        return False
    if algoritmo != "pbkdf2_sha256":
        return False
    calculado = hashlib.pbkdf2_hmac("sha256", password.encode(), base64.b64decode(sal), int(iteraciones))
    return hmac.compare_digest(calculado, base64.b64decode(h))


# hash ficticio para que un correo inexistente tarde lo mismo que uno existente
_HASH_FICTICIO = hash_password(secrets.token_urlsafe(16))


def verificar_ficticio(password: str) -> None:
    verificar_password(password, _HASH_FICTICIO)


def huella_sesion(token: str) -> str:
    """Lo único que se guarda de una sesión: HMAC del token con la llave de huellas (contexto «sesion»). No se
    acepta la forma antigua (SHA-256 sin llave): las sesiones anteriores al cambio dejan de servir."""
    return cifrador().indice(token, "sesion")


class CredencialRevocada(Exception):
    """La contraseña que se acaba de comprobar ya no es la de la cuenta (la revocó otra petición)."""


def crear_sesion(usuario_id: int, via: str | None = None, *, password_hash: str | None = None) -> str:
    """Abre una sesión. `via` (seguridad.VIAS_INGRESO: registro_clave, clave, registro_celular, celular,
    registro_correo, correo) deja el evento de ingreso en la auditoría, en la misma transacción que la sesión (lote
    2B.3, menor 7: los 6 sitios de app/rutas/miva.py pasan por aquí). Sin `via` (pruebas, herramientas) no se audita.

    `password_hash` (Codex E2-2B, hallazgo 4): el ingreso con contraseña pasa el que comprobó. En la misma transacción
    que crea la sesión se bloquea la cuenta y se exige que siga siendo ese; si la primera verificación del correo lo
    revocó entretanto (y cerró las sesiones), CredencialRevocada y no se abre nada."""
    from ..modelos import Auditoria
    from ..seguridad import EVENTO_INGRESO, VIAS_INGRESO, detalle_auditoria

    if via is not None and via not in VIAS_INGRESO:
        raise ValueError("Vía de ingreso desconocida.")
    token = secrets.token_urlsafe(32)
    ahora = datetime.now(timezone.utc)
    with sesion() as s:
        if password_hash is not None:
            from .sincronizar_sii import reservar_escritura

            reservar_escritura(s)  # SQLite: una escritura a la vez; PostgreSQL: el FOR UPDATE de abajo
            u = s.scalar(select(Usuario).where(Usuario.id == usuario_id).with_for_update()
                         .execution_options(populate_existing=True))
            if u is None or not hmac.compare_digest(u.password_hash or "", password_hash):
                raise CredencialRevocada()
        s.add(SesionUsuario(token_hash=huella_sesion(token), usuario_id=usuario_id,
                            creada=ahora, vence=ahora + DURACION_SESION))
        if via is not None:
            s.add(Auditoria(evento=EVENTO_INGRESO, actor="titular",
                            detalle=detalle_auditoria(EVENTO_INGRESO, usuario=usuario_id, via=via)))
    return token


def cerrar_sesion(token: str) -> None:
    with sesion() as s:
        s.execute(delete(SesionUsuario).where(SesionUsuario.token_hash == huella_sesion(token)))


def cerrar_todas(usuario_id: int) -> None:
    with sesion() as s:
        s.execute(delete(SesionUsuario).where(SesionUsuario.usuario_id == usuario_id))


def token_de(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    return request.cookies.get(COOKIE)


def usuario_actual(request: Request) -> Usuario:
    """Dependencia de FastAPI: 401 si no hay sesión válida."""
    token = token_de(request)
    if not token:
        raise HTTPException(401, "Inicia sesión para continuar.")
    with sesion() as s:
        fila = s.scalar(select(SesionUsuario).where(SesionUsuario.token_hash == huella_sesion(token)))
        vence = None if fila is None else (fila.vence if fila.vence.tzinfo else fila.vence.replace(tzinfo=timezone.utc))
        if fila is None or vence < datetime.now(timezone.utc):
            raise HTTPException(401, "Sesión expirada. Vuelve a ingresar.")
        u = s.get(Usuario, fila.usuario_id)
        if u is None:
            raise HTTPException(401, "Sesión expirada. Vuelve a ingresar.")
        s.expunge(u)
        return u
