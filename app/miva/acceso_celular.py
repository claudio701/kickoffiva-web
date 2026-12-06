"""Entrar a Mi IVA con el celular: un código de 6 números por WhatsApp, sin contraseña.

Flujo:
1. `pedir(telefono)`: crea un código, guarda solo su huella (HMAC) y lo envía por WhatsApp. Responde igual exista o
   no una cuenta con ese número (así no se puede averiguar quién es cliente).
2. `verificar(telefono, codigo)`: si el número tiene cuenta, devuelve su id (se abre la sesión). Si no, devuelve un
   «pase de registro» de un solo uso y 15 minutos para crear la cuenta con nombre y empresa.

Protecciones: el código vence en 10 minutos, admite 5 intentos, se usa una sola vez; máximo 3 envíos por número cada
hora y uno por minuto (además del límite por IP de la ruta). Comparaciones en tiempo constante.

Canal WhatsApp: plantilla de autenticación de Meta («copiar código»), que hay que crear y aprobar en el WhatsApp
Manager con el nombre de WHATSAPP_PLANTILLA_CODIGO (docs/SINCRONIZACION-SII.md).

El mismo mecanismo (crear_codigo, consumir, dar_pase, canjear_pase) lo usa el código por correo: acceso_correo.py.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import delete, select, text, update

from ..cifrado import cifrador
from ..config import config
from ..db import sesion
from ..modelos import Auditoria, CodigoAcceso, Usuario
from ..seguridad import detalle_auditoria
from .cuentas import tiene_password

log = logging.getLogger("kickoffiva.acceso")
VIGENCIA = timedelta(minutes=10)
VIGENCIA_REGISTRO = timedelta(minutes=15)
MAX_INTENTOS = 5
MAX_ENVIOS_HORA = 3
ESPERA_REENVIO = timedelta(seconds=60)
_simulados: dict[str, str] = {}  # solo canal «simulado» (desarrollo y pruebas): último código por número


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def _utc(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def normalizar(telefono: str) -> str:
    """Celular chileno en formato E.164 sin «+»: 56912345678. Acepta «+56 9 1234 5678», «9 1234 5678», etc."""
    t = re.sub(r"\D", "", telefono or "")
    if len(t) == 9 and t.startswith("9"):
        t = "56" + t
    if not re.fullmatch(r"569\d{8}", t):
        raise HTTPException(422, "Revisa tu celular: debe ser un número chileno, por ejemplo +56 9 1234 5678.")
    return t


def huella_telefono(t: str) -> str:
    return cifrador().indice(t, "telefono")


def _huella_codigo(t: str, codigo: str) -> str:
    return cifrador().indice(f"{t}:{codigo}", "codigo_acceso")


def _enviar(t: str, codigo: str) -> None:
    if config.codigo_canal == "simulado":
        if config.produccion:
            raise RuntimeError("Canal simulado en producción")
        _simulados[t] = codigo
        log.info("Código de acceso (simulado, solo desarrollo y pruebas): %s", codigo)  # sin el número
        return
    from kiko import whatsapp

    whatsapp._post({
        "messaging_product": "whatsapp", "to": t, "type": "template",
        "template": {"name": config.wa_plantilla_codigo, "language": {"code": config.wa_plantilla_idioma},
                     "components": [
                         {"type": "body", "parameters": [{"type": "text", "text": codigo}]},
                         {"type": "button", "sub_type": "url", "index": "0", "parameters": [{"type": "text", "text": codigo}]},
                     ]}})


def _bloquear_codigos_postgres(s, huella: str) -> None:
    # Clave estable entre procesos; hash() de Python no sirve para esto.
    llave = int.from_bytes(hashlib.sha256(f"otp:{huella}".encode()).digest()[:8], "big", signed=True)
    s.execute(text("SELECT pg_advisory_xact_lock(CAST(:llave AS BIGINT))"), {"llave": llave})


def bloquear_vinculo_telefono(s, huella: str) -> None:
    """Serializa el chequeo y la asignación de la huella de acceso en una transacción de escritura."""
    if s.get_bind().dialect.name == "postgresql":
        _bloquear_codigos_postgres(s, huella)


def _bloquear_codigos(s, huella: str) -> None:
    """Serializa una operación sobre códigos, incluso cuando no existe una fila para bloquear."""
    dialecto = s.get_bind().dialect.name
    if dialecto == "postgresql":
        # Cada consulta ve los commits de quienes nos precedieron al esperar el bloqueo.
        s.connection(execution_options={"isolation_level": "READ COMMITTED"})
        _bloquear_codigos_postgres(s, huella)
    elif dialecto == "sqlite":
        # SQLite reserva la escritura antes de leer; FOR UPDATE no ofrece esa garantía.
        s.execute(text("BEGIN IMMEDIATE"))
    else:
        raise RuntimeError("Motor no compatible con la serialización de códigos de acceso")


def crear_codigo(th: str, clave: str, ip_hash: str | None, aviso_tope: str, *, registro_hash: str | None = None) -> str:
    """Crea un código para `clave` (el celular o el correo, ya normalizado) y guarda solo su huella bajo `th`.
    Aplica los topes de envío (3 por hora, uno por minuto). Devuelve el código: lo envía quien llama, por su canal
    (WhatsApp aquí, correo en acceso_correo.py)."""
    with sesion() as s:
        _bloquear_codigos(s, th)
        momento = ahora()  # la espera por el bloqueo no debe envejecer el código ni el conteo
        recientes = list(s.scalars(select(CodigoAcceso.creado).where(
            CodigoAcceso.telefono_hash == th, CodigoAcceso.creado > momento - timedelta(hours=1))))
        if len(recientes) >= MAX_ENVIOS_HORA:
            raise HTTPException(429, aviso_tope)
        if recientes and momento - _utc(max(recientes)) < ESPERA_REENVIO:
            raise HTTPException(429, "Te acabamos de enviar un código. Espera un minuto para pedir otro.")
        codigo = f"{secrets.randbelow(10**6):06d}"
        # un código nuevo anula los anteriores: si no, al usar el último volvería a quedar vigente uno viejo
        s.execute(update(CodigoAcceso).where(CodigoAcceso.telefono_hash == th, CodigoAcceso.usado.is_(False))
                  .values(usado=True))
        s.add(CodigoAcceso(telefono_hash=th, codigo_hash=_huella_codigo(clave, codigo), registro_hash=registro_hash,
                           intentos=0, usado=False,
                           ip_hash=ip_hash, vence=momento + VIGENCIA, creado=momento))
    return codigo


def descartar_codigo(th: str, clave: str, codigo: str) -> None:
    """Borra un código que no se pudo enviar: nadie lo recibió, así que no cuenta para la espera de un minuto ni
    para el tope por hora (la persona puede reintentar de inmediato)."""
    with sesion() as s:
        s.execute(delete(CodigoAcceso).where(CodigoAcceso.telefono_hash == th,
                                             CodigoAcceso.codigo_hash == _huella_codigo(clave, codigo)))


def pedir(telefono: str, ip_hash: str | None = None) -> str:
    t = normalizar(telefono)
    th = huella_telefono(t)
    codigo = crear_codigo(th, t, ip_hash, "Ya te enviamos varios códigos. Espera una hora o entra con tu correo.")
    try:
        _enviar(t, codigo)
    except Exception as x:  # noqa: BLE001
        descartar_codigo(th, t, codigo)
        log.error("No se pudo enviar el código de acceso: %s", type(x).__name__)
        raise HTTPException(503, "No pudimos enviarte el código por WhatsApp. Intenta en unos minutos o entra con tu correo.") from None
    return t


def _consumir(s, telefono: str, codigo: str) -> tuple[str, CodigoAcceso]:
    """Revisa el código de un celular y lo marca usado. Devuelve (huella del número, código)."""
    t = normalizar(telefono)
    return consumir(s, huella_telefono(t), t, codigo)


def consumir(s, th: str, clave: str, codigo: str) -> tuple[str, CodigoAcceso]:
    """Revisa el código de `clave` (celular o correo, ya normalizado) y lo marca usado. Todo con UPDATE
    condicionales: dos peticiones simultáneas no pueden sumar más de MAX_INTENTOS ni usar dos veces el mismo
    código. Devuelve (huella, código)."""
    codigo = re.sub(r"\D", "", codigo or "")
    error = HTTPException(401, "El código no es correcto o ya venció. Revisa el último que te llegó o pide otro.")
    if len(codigo) != 6:
        raise error
    c = s.scalars(select(CodigoAcceso).where(CodigoAcceso.telefono_hash == th, CodigoAcceso.usado.is_(False))
                  .order_by(CodigoAcceso.creado.desc())).first()
    if c is None or _utc(c.vence) < ahora():
        raise error
    # el intento se cuenta antes de comparar, y solo si quedan intentos (atómico)
    r = s.execute(update(CodigoAcceso).where(CodigoAcceso.id == c.id, CodigoAcceso.usado.is_(False),
                                             CodigoAcceso.intentos < MAX_INTENTOS)
                  .values(intentos=CodigoAcceso.intentos + 1))
    if r.rowcount != 1:
        raise error
    if not hmac.compare_digest(c.codigo_hash, _huella_codigo(clave, codigo)):
        s.commit()  # el intento cuenta aunque falle
        raise error
    r = s.execute(update(CodigoAcceso).where(CodigoAcceso.id == c.id, CodigoAcceso.usado.is_(False))
                  .values(usado=True))
    if r.rowcount != 1:  # otra petición lo usó en el mismo instante
        raise error
    s.refresh(c)
    return th, c


def verificar_para_vincular(telefono: str, codigo: str) -> str:
    """Para una cuenta ya abierta que quiere entrar también con su celular: devuelve la huella del número recién
    verificado. Solo así se habilita un celular como forma de entrar (nunca con el número escrito al registrarse)."""
    with sesion() as s:
        th, _ = _consumir(s, telefono, codigo)
        return th


def celular_verificado(u: Usuario) -> bool:
    """¿El celular de esta cuenta se verificó con un código? Solo entonces sirve para entrar. Las cuentas creadas
    con el celular llevan `telefono_verificado`; las creadas antes de esa marca se reconocen porque nacieron sin
    contraseña y nunca verificaron un correo. Una cuenta con contraseña (o que después verificó su correo) solo
    anotó un teléfono de contacto: nadie demostró que fuera suyo."""
    if u.telefono_verificado:
        return True
    return not tiene_password(u) and not u.email_verificado


def verificar(telefono: str, codigo: str) -> tuple[int | None, str | None]:
    """(usuario_id, None) si el número verificado tiene cuenta; (None, pase_de_registro) si es nuevo.

    Si el número figura en una cuenta que solo lo anotó como contacto (registro con correo y contraseña de versiones
    anteriores), esa cuenta no se abre: quien acaba de demostrar que el número es suyo no demostró ser dueño de esa
    cuenta. Se le quita a esa cuenta el número como forma de entrar (sigue como dato de contacto) y la persona
    recibe un pase para crear la suya."""
    with sesion() as s:
        th, c = _consumir(s, telefono, codigo)
        u = s.scalar(select(Usuario).where(Usuario.telefono_hash == th).with_for_update())
        if u is not None and celular_verificado(u):
            return u.id, None
        if u is not None:
            u.telefono_hash = None
            s.add(Auditoria(evento="celular_sin_verificar_desvinculado", actor="titular_del_numero",
                            detalle=detalle_auditoria("celular_sin_verificar_desvinculado", usuario=u.id)))
        return None, dar_pase(c)


def dar_pase(c: CodigoAcceso, contexto: str = "registro_celular") -> str:
    """«Pase de registro» de un solo uso y 15 minutos, para crear la cuenta del celular o correo recién verificado.
    El contexto separa los pases: uno dado a un correo no sirve para registrar un celular, ni al revés."""
    pase = secrets.token_urlsafe(24)
    c.registro_hash = cifrador().indice(pase, contexto)
    c.vence = ahora() + VIGENCIA_REGISTRO
    return pase


def canjear_pase(pase: str, s, contexto: str = "registro_celular") -> str:
    """Devuelve la huella del número (o correo) verificado y quema el pase (un solo uso, atómico). Va dentro de la
    misma transacción que crea la cuenta: si la creación falla (correo repetido, etc.), el pase sigue sirviendo."""
    error = HTTPException(401, "Pasó demasiado tiempo. Pide un código nuevo para crear tu cuenta.")
    rh = cifrador().indice(pase or "", contexto)
    c = s.scalar(select(CodigoAcceso).where(CodigoAcceso.registro_hash == rh))
    if c is None or _utc(c.vence) < ahora():
        raise error
    r = s.execute(update(CodigoAcceso).where(CodigoAcceso.id == c.id, CodigoAcceso.registro_hash == rh)
                  .values(registro_hash=None))
    if r.rowcount != 1:
        raise error
    return c.telefono_hash


def limpiar_vencidos(s) -> int:
    """Borra códigos de hace más de un día (para `python -m app.admin limpiar`)."""
    r = s.execute(delete(CodigoAcceso).where(CodigoAcceso.creado < ahora() - timedelta(days=1)))
    return r.rowcount or 0


def ultimo_simulado(telefono: str) -> str | None:
    """Solo pruebas y desarrollo."""
    return _simulados.get(normalizar(telefono))
