"""Petición «No más abusos»: firmar es voluntario. Se firma en /firma y se confirma por correo.

    POST /api/firmas            registra una firma pendiente y envía el correo de confirmación
    POST /api/firmas/confirmar  confirma con el token del correo (la página /firma/confirmar muestra el botón)

Reabierta el 24-11-2026 por decisión de Claudio («dejarlo como voluntario»): la causa existe para quien quiera
sumarse; la página se enlaza desde el menú y el pie, nunca desde el titular de la portada ni como condición de nada.

Todo lo que la persona escribe (nombre, RUT, correo, región y sus preferencias) va dentro del sobre cifrado de su
fila (app/sobre.py). En claro quedan solo huellas con llave (RUT, IP, token) y fechas.

Reglas del recorrido (revisión del 24-11-2026 y su segunda vuelta del 25-11-2026):

- La respuesta a POST /api/firmas es siempre la misma («Te enviamos un correo…»), se haya enviado un correo o no:
  no dice si ese RUT ya firmó. Y tarda lo mismo: toda respuesta 201 o 503 sale recién cumplido PISO_RESPUESTA_SEG
  (1,5 segundos desde que llegó la solicitud), así el tiempo tampoco dice si se llamó al proveedor de correo. Los
  422 (datos mal escritos) y los 429 (demasiadas solicitudes) no esperan: dependen de lo que se envió o de la
  conexión, nunca del RUT.
- Un RUT que ya tiene una firma guardada:
    · confirmada: el aviso «Tu firma ya estaba registrada» sale solo si el correo escrito es el mismo que guardó
      quien firmó. Con otro correo no se envía nada y nada cambia: ningún correo le dice a otra dirección que ese
      RUT firmó.
    · pendiente y con su enlace vigente (72 horas): solo el mismo correo recibe un enlace nuevo. Con otro correo no
      se envía nada y nada cambia: nadie le anula el enlace ni le pisa los datos a quien firmó. Costo conocido:
      quien escribió mal su correo no puede corregirlo hasta que venza su enlace; el equipo puede liberar ese RUT
      con `python -m app.admin borrar-firma`.
    · pendiente y vencida: cualquiera puede volver a firmar con ese RUT.
  En los tres casos, durante los 10 minutos que siguen al último movimiento de esa firma no se envía nada.
  Lo que esto NO tapa (riesgo conocido y aceptado): quien escribe el RUT de otra persona con su propio correo nota
  que no le llega el correo de confirmación cuando ese RUT ya tiene firma (confirmada o pendiente vigente). Y si el
  RUT no tenía firma, la prueba deja una pendiente con ese RUT y el correo de quien probó: por 72 horas, el dueño
  del RUT no puede firmar. Cerrarlo pide verificar la identidad de quien firma o admitir varias firmas pendientes
  por RUT (una columna nueva): fuera de esta revisión.
- Si el correo no sale por una falla del proveedor (no recibe envíos, llegó a su límite, no hay conexión, falta la
  llave o cualquier otro error) se responde 503. Una firma nueva se borra (nadie recibió su enlace). En un reenvío la
  fila no se toca: se escribe solo después de que el correo salió, así que el enlace anterior sigue sirviendo y se
  puede reintentar sin esperar los 10 minutos. Además, durante PAUSA_SI_FALLA_SEG (60 segundos) toda firma que pase
  la validación responde 503 sin guardar ni enviar nada, exista o no el RUT: mientras el correo falla, o si alguien
  lo hace fallar a propósito, la respuesta no sirve para averiguar si un RUT ya tenía firma.
  Si el proveedor rechaza solo ese mensaje (Resend 400 o 422, por ejemplo una dirección que no acepta), no hay pausa
  (con ella, cualquiera dejaría la petición en 503 con una solicitud por minuto) y la respuesta es la de siempre
  («Te enviamos un correo…», 201), con la firma nueva borrada igual: un 503 aquí, que con un RUT con firma no
  aparece (no se intenta enviar), serviría para sondear qué RUT ya firmó usando una dirección que el proveedor
  rechaza. `_correo_normalizado` deja pasar solo direcciones de forma conservadora (dominio en ASCII, pasado a
  punycode si trae ñ o tildes), así que ese rechazo casi no debería pasar; si pasa, quien firmó no recibe el correo,
  igual que con una dirección bien formada pero equivocada.
- Los consentimientos se anotan al CONFIRMAR, que es cuando la firma cuenta: con la huella del RUT de la fila, lo
  que quedó marcado en el sobre y la huella de IP de quien confirma. Una firma que nadie confirma no deja ninguna
  fila en `consentimientos` (esa tabla solo admite agregar).
  Al firmar, el sobre guarda la versión y la huella de los cuatro textos que se mostraron (`textos`). Si al
  confirmar alguno ya cambió en app/consentimientos.py, no se confirma («invalida»: la página le pide volver a
  firmar, y le llega un enlace nuevo con el texto nuevo). Así nunca queda anotado un texto que la persona no vio.
  Una firma guardada sin esas versiones (de antes del 25-11-2026) tampoco se confirma: se vuelve a firmar.
- Las dos casillas opcionales:
    · «revisar_caso» (quiero que Kickoff revise gratis mi situación): al confirmar se crea el contacto para el
      equipo, igual que la revisión gratis (app/rutas/revision.py, kiko/registro.py), con el origen «firma». Queda en
      la misma transacción que la confirmación: o quedan las dos cosas o ninguna. `python -m app.admin borrar-firma`
      borra ese contacto junto con la firma.
    · «noticias»: SOLO QUEDA GUARDADA (en el sobre y, al confirmar, como consentimiento). Hoy ningún programa envía
      noticias de la campaña ni arma una lista con esa casilla: para escribirles hay que abrir las firmas
      confirmadas que la marcaron.
- Los correos saludan sin nombre («Hola:»): así nadie usa el formulario para mandarle texto propio a un tercero con
  el remitente de KickoffIVA. Y hay un tope de correos por casilla de destino (3 por hora, en la memoria de cada
  proceso, contado por una huella con llave): pasado el tope no se guarda ni se envía nada y la respuesta es la de
  siempre. La casilla se cuenta sin la «+etiqueta» y, en Gmail, sin puntos (ana+1@gmail.com, a.na@gmail.com y
  ana@googlemail.com llegan al mismo buzón y comparten el tope); el correo sale a la dirección tal como se escribió
  (en minúsculas y con el dominio en ASCII).
- Los dos límites por conexión cuentan por dirección IPv4 o, en IPv6, por su prefijo /64 (una sola conexión de
  hogar o de servidor tiene un /64 entero).

El número de firmas no se publica (ni en las páginas ni por la API).
El listado para presentar la petición NO se descarga por web: se genera con `python -m app.admin exportar-firmas`
desde un Cloud Run Job con acceso a la base (queda en la tabla auditoria). Lleva nombre, región y día de
confirmación; nunca el RUT ni el correo.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import logging
import re
import secrets
import threading
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from .. import consentimientos, correo, rut, sobre
from ..cifrado import cifrador
from ..config import config
from ..db import sesion
from ..modelos import Contacto, Firma
from ..seguridad import LimiteMemoria, exigir_origen, igual_seguro, ip_cliente

log = logging.getLogger("kickoffiva.firmas")
router = APIRouter()

REGIONES = [
    "Arica y Parinacota", "Tarapacá", "Antofagasta", "Atacama", "Coquimbo", "Valparaíso",
    "Metropolitana de Santiago", "Libertador General Bernardo O'Higgins", "Maule", "Ñuble", "Biobío",
    "La Araucanía", "Los Ríos", "Los Lagos", "Aysén del General Carlos Ibáñez del Campo",
    "Magallanes y de la Antártica Chilena",
]
VERSION_PETICION = "2026-11"
MAX_POR_IP_HORA = 30  # alto a propósito: CGNAT móvil en Chile comparte IP
MAX_POR_DESTINATARIO_HORA = 3  # correos de la petición hacia una misma casilla
REENVIO_MIN = timedelta(minutes=10)
VIGENCIA_TOKEN = timedelta(hours=72)
# Toda respuesta 201 o 503 de POST /api/firmas sale recién pasado este tiempo desde que llegó la solicitud: llamar al
# proveedor de correo toma cientos de milisegundos y no llamarlo, decenas. Sin este piso, el tiempo de respuesta
# diría si salió un correo (y con eso, si el RUT ya tenía firma).
PISO_RESPUESTA_SEG = 1.5
PAUSA_SI_FALLA_SEG = 60  # tras una falla del proveedor de correo, todo responde 503 durante este tiempo
# Los cuatro textos del formulario de /firma (claves de consentimientos.TEXTOS), en el orden en que se anotan
TEXTOS_FIRMA = ("adhesion_peticion", "privacidad", "revisar_caso", "noticias")
NOMBRE_RE = re.compile(r"^[^\W\d_]+(?:[' .-][^\W\d_]+)*[.]?$", re.UNICODE)
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")
# Forma conservadora, que un proveedor de correo acepta sin duda: parte local con letras, números y . _ % + ' -, y
# dominio en ASCII (un dominio con ñ o tildes se pasa antes a punycode), con etiquetas de 1 a 63 caracteres. Igual,
# si el proveedor rechaza una dirección (400/422), la respuesta es la de siempre (ver `_firmar`).
_LOCAL_RE = re.compile(r"[a-z0-9_%+'-]+(?:\.[a-z0-9_%+'-]+)*")
_ETIQUETA_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_FINAL_RE = re.compile(r"[a-z]{2,63}|xn--[a-z0-9-]{1,59}")
CTX_TOKEN = "firmas.token"  # el token de confirmación se guarda como huella con llave, nunca tal cual
CTX_IP = "ip.firmas"        # huella de IP propia de esta tabla: no calza con la de ninguna otra
CTX_DESTINATARIO = "firmas.destinatario"  # huella del correo de destino: solo en memoria, para el tope de envíos
ORIGEN = "firma"            # de la lista cerrada consentimientos.ORIGENES: consentimientos y contacto de esta página
# Lo que lee el equipo en el contacto que nace de la casilla «revisar_caso» (la persona no escribió un relato)
RESUMEN_REVISION = "Pidió la revisión gratis al firmar la petición «No más abusos». Contactar por correo."
TZ = ZoneInfo("America/Santiago")
_limite = LimiteMemoria(maximo=10, ventana_seg=600)
_limite_destinatario = LimiteMemoria(maximo=MAX_POR_DESTINATARIO_HORA, ventana_seg=3600)

RESPUESTA_PENDIENTE = "Te enviamos un correo para confirmar tu firma. Revisa tu bandeja (y spam)."
RESPUESTA_NO_SALIO = "No pudimos enviarte el correo. Intenta de nuevo en unos minutos."
_GMAIL = frozenset({"gmail.com", "googlemail.com"})  # Gmail no distingue los puntos de la parte local
# Lo que responde el proveedor cuando rechaza ese mensaje en particular (no a todos): ver _falla_del_proveedor
_RECHAZO_DEL_MENSAJE = re.compile(r"Resend (400|422)\b")


class _Pausa:
    """Pausa de las firmas cuando el proveedor de correo está fallando. Vive en la memoria de cada proceso."""

    def __init__(self, segundos: int):
        self.segundos, self.hasta = segundos, 0.0
        self._lock = threading.Lock()

    def activa(self) -> bool:
        return time.monotonic() < self.hasta

    def iniciar(self) -> None:
        with self._lock:
            self.hasta = time.monotonic() + self.segundos


_pausa_correo = _Pausa(PAUSA_SI_FALLA_SEG)


class FirmaEntrada(BaseModel):
    nombre: str = Field(max_length=200)
    rut: str = Field(max_length=20)
    region: str = Field(max_length=60)
    email: str = Field(max_length=200)
    adhesion: bool = False
    privacidad: bool = False
    revisar_caso: bool = False
    noticias: bool = False
    ref: str = Field(default="", max_length=200)
    # Trampa para bots: un campo que la persona no ve y que debe venir vacío. Su nombre no puede parecerse a un dato
    # que los navegadores rellenan solos (antes se llamaba «empresa_web»: Chrome trata como «empresa» los campos con
    # esa palabra, aunque lleven autocomplete="off", y a quien tuviera su empresa guardada le descartaba la firma).
    comentario: str = Field(default="", max_length=200)


def hoy_chile() -> date:
    return datetime.now(TZ).date()


def huella_token(token: str) -> str:
    return cifrador().indice(token, CTX_TOKEN)


def red_de_ip(ip: str) -> str:
    """Lo que cuentan los límites por conexión. IPv4: la dirección, igual que siempre. IPv6: el prefijo /64, porque
    una misma conexión tiene 2^64 direcciones y podría mandar cada solicitud desde una distinta. Una IPv4 escrita
    como IPv6 (::ffff:a.b.c.d) cuenta como esa IPv4. Lo que no es una dirección («sin-ip») queda tal cual."""
    try:
        direccion = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if direccion.version == 4:
        return ip
    if direccion.ipv4_mapped is not None:
        return str(direccion.ipv4_mapped)
    return str(ipaddress.IPv6Address((int(direccion) >> 64) << 64))  # los primeros 64 bits; el resto, en cero


def _error(mensaje: str, status: int) -> JSONResponse:
    return JSONResponse({"error": mensaje}, status_code=status)


def _pendiente() -> JSONResponse:
    return JSONResponse({"ok": True, "pendiente": True, "mensaje": RESPUESTA_PENDIENTE}, status_code=201)


def _correo_normalizado(email: str) -> str | None:
    """`email` ya viene sin espacios alrededor y en minúsculas. Devuelve la dirección tal como se guarda, se compara,
    se cuenta para el tope y se envía (con el dominio en ASCII: ana@ñuñoa.example pasa a ana@xn--uoa-6mab.example), o
    None si no tiene la forma que un proveedor de correo acepta."""
    if len(email) > 160 or not EMAIL_RE.match(email):
        return None
    local, _, dominio = email.rpartition("@")
    if len(local) > 64 or not _LOCAL_RE.fullmatch(local):
        return None
    if not dominio.isascii():
        try:
            dominio = dominio.encode("idna").decode("ascii")  # etiquetas vacías o de más de 63: UnicodeError
        except UnicodeError:
            return None
    etiquetas = dominio.split(".")
    if (len(dominio) > 253 or len(etiquetas) < 2 or not all(_ETIQUETA_RE.fullmatch(x) for x in etiquetas)
            or not _FINAL_RE.fullmatch(etiquetas[-1])):
        return None
    return f"{local}@{dominio}"


def _mismo_correo(guardado, escrito: str) -> bool:
    """¿El correo recién escrito es el que guardó quien firmó? Se comparan normalizados (sin espacios alrededor, en
    minúsculas y con el dominio en ASCII: una firma guardada antes con el dominio en Unicode sigue contando como el
    mismo correo) y en tiempo constante."""
    if not isinstance(guardado, str):
        return False

    def normal(x: str) -> str:
        x = x.strip().lower()
        return _correo_normalizado(x) or x

    return igual_seguro(normal(guardado), normal(escrito))


def _buzon(email: str) -> str:
    """La casilla a la que de verdad llega un correo, solo para contar el tope por destinatario (nunca para enviar ni
    para guardar). Sin lo que va desde «+» hasta la «@» y, en Gmail, sin puntos y con un solo dominio: así
    ana+1@gmail.com, a.na@gmail.com y ana@googlemail.com cuentan como la misma casilla. `email` ya viene validado y
    en minúsculas."""
    local, _, dominio = email.rpartition("@")
    local = local.split("+", 1)[0]
    if dominio in _GMAIL:
        local, dominio = local.replace(".", ""), "gmail.com"
    return f"{local}@{dominio}"


def _textos_vigentes() -> dict[str, list[str]]:
    """Versión y huella (SHA-256 del texto exacto, la misma que anota la tabla de consentimientos) de los cuatro
    textos del formulario, tal como están ahora en app/consentimientos.py. Se guardan en el sobre al firmar y se
    comparan al confirmar."""
    return {tipo: [consentimientos.TEXTOS[tipo][0], hashlib.sha256(consentimientos.texto(tipo).encode("utf-8")).hexdigest()]
            for tipo in TEXTOS_FIRMA}


def _falla_del_proveedor(e: Exception) -> bool:
    """¿La falla al enviar le pasaría a cualquier envío? Sí, salvo que el proveedor haya rechazado ese mensaje en
    particular (Resend 400 o 422: por ejemplo, una dirección que no acepta). Proveedor caído o en su límite de envíos,
    sin conexión, sin llave o un error inesperado: sí."""
    return not (isinstance(e, correo.CorreoNoEnviado) and _RECHAZO_DEL_MENSAJE.match(str(e)) is not None)


def _validar(d: FirmaEntrada) -> tuple[str, str, str] | JSONResponse:
    nombre = re.sub(r"\s+", " ", d.nombre).strip()
    email = _correo_normalizado(d.email.strip().lower())
    if len(nombre.split(" ")) < 2 or len(nombre) > 120 or not NOMBRE_RE.match(nombre):
        return _error("Escribe tu nombre y apellido (solo letras).", 422)
    if not rut.valido(d.rut):
        return _error("Revisa tu RUT: el dígito verificador no coincide.", 422)
    if d.region not in REGIONES:
        return _error("Elige tu región.", 422)
    if email is None:
        return _error("Revisa tu correo.", 422)
    if not (d.adhesion and d.privacidad):
        return _error("Para firmar debes aceptar la adhesión y la política de privacidad.", 422)
    return nombre, rut.normalizar(d.rut), email


# Los dos correos saludan sin nombre: el nombre lo escribe quien llena el formulario y el correo puede ir a parar a
# otra persona, así que en el texto no va nada que haya escrito el remitente.
def _correo_confirmacion(email: str, token: str) -> None:
    link = f"{config.sitio}/firma/confirmar?t={token}"
    correo.enviar(
        email,
        "Confirma tu firma: No más abusos",
        "Hola:\n\nGracias por firmar la petición «No más abusos». Para que tu firma cuente, "
        f"confírmala aquí (el enlace vence en 72 horas):\n\n{link}\n\n"
        "Si no firmaste, ignora este correo y no quedará registrada.\n\n"
        f"¿Y tu situación con el SII? Te la revisamos gratis, firmes o no: {config.sitio}/revision-gratis\n\n"
        "KickoffIVA · Consultora Kickoff · www.kickoffiva.cl",
    )


def _correo_ya_firmado(email: str) -> None:
    """Solo se llama con la dirección que guardó quien firmó (ver `firmar`): a nadie más se le dice que ese RUT firmó."""
    correo.enviar(
        email,
        "Tu firma ya estaba registrada",
        "Hola:\n\nAlguien (probablemente tú) intentó firmar de nuevo la petición «No más abusos» "
        "con tu RUT. Tu firma ya estaba confirmada y cuenta una sola vez. No tienes que hacer nada.\n\n"
        f"Si quieres, compártela con otras pymes: {config.sitio}/firma\n\nKickoffIVA · Consultora Kickoff",
    )


def _cupo_destinatario(huella: str) -> bool:
    """Anota un envío hacia esa dirección (por su huella) y dice si cabe en el tope por hora."""
    try:
        _limite_destinatario.revisar(huella)
    except HTTPException:
        return False
    return True


def _devolver_cupo(huella: str) -> None:
    """El correo no salió: ese intento no cuenta para el tope (la persona puede reintentar de inmediato)."""
    limite = _limite_destinatario
    with limite._lock:
        marcas = limite._marcas.get(huella)
        if marcas:
            marcas.pop()


def _guardar_reenvio(fila_id: int, sello: str, version: int, token_previo: str | None, contenido: dict,
                     token_hash: str, ip_hash: str, ahora: datetime) -> None:
    """El correo con el enlace nuevo ya salió: recién ahora la firma pendiente pasa a tener ese enlace (y lo recién
    escrito). Una sola instrucción, que solo calza si la fila sigue como se leyó: pendiente, con la misma versión y
    el mismo token. Si entretanto se confirmó o la cambió otra solicitud, no se pisa nada."""
    mismo_token = Firma.token_hash.is_(None) if token_previo is None else Firma.token_hash == token_previo
    with sesion() as s:
        s.execute(
            update(Firma)
            .where(Firma.id == fila_id, Firma.sello == sello, Firma.version == version, Firma.confirmada.is_(None),
                   mismo_token)
            .values(datos_cifrados=sobre.sellar_suelto(Firma, None, sello, contenido), version=version + 1,
                    token_hash=token_hash, ip_hash=ip_hash, creada=ahora)
            .execution_options(synchronize_session=False)
        )


@router.post("/api/firmas", dependencies=[Depends(exigir_origen)])
async def firmar(d: FirmaEntrada, request: Request):
    """El trabajo lo hace `_firmar` (en un hilo aparte, como cualquier ruta sin `async`). Aquí solo se cumple el piso
    de tiempo de las respuestas 201 y 503, esperando sin ocupar un hilo."""
    inicio = time.monotonic()
    respuesta = await run_in_threadpool(_firmar, d, request)
    if respuesta.status_code in (201, 503):
        falta = PISO_RESPUESTA_SEG - (time.monotonic() - inicio)
        if falta > 0:
            await asyncio.sleep(falta)
    return respuesta


def _firmar(d: FirmaEntrada, request: Request) -> JSONResponse:
    if d.comentario:
        return _pendiente()  # campo trampa lleno: misma respuesta de siempre, sin guardar ni enviar nada
    validado = _validar(d)
    if isinstance(validado, JSONResponse):
        return validado
    nombre, rut_n, email = validado

    c = cifrador()
    conexion = red_de_ip(ip_cliente(request))
    _limite.revisar(c.indice(conexion, "ip"))  # solo en memoria: no llega a la base
    if _pausa_correo.activa():
        # el correo está fallando: lo mismo para todos, sin mirar el RUT, sin guardar y sin intentar enviar
        return _error(RESPUESTA_NO_SALIO, 503)
    ip_hash = c.indice(conexion, CTX_IP)
    rut_hash = c.indice(rut_n, "rut")
    destinatario = c.indice(_buzon(email), CTX_DESTINATARIO)  # solo en memoria: no llega a la base
    ahora = datetime.now(timezone.utc)
    token = secrets.token_hex(24)
    token_hash = huella_token(token)
    # el contenido completo del sobre (también lo que en el modelo se lee como campo: región, preferencias, origen) y
    # la versión de los textos que se le mostraron, para comparar al confirmar
    contenido = {"nombre": nombre, "rut": rut_n, "email": email, "region": d.region,
                 "ref": (d.ref or "")[:40] or None, "revisar_caso": d.revisar_caso, "noticias": d.noticias,
                 "textos": _textos_vigentes()}
    previa = None  # (id, sello, versión, token) de la firma que ya existía, tal como se leyó

    with sesion() as s:
        recientes = s.scalar(select(func.count()).select_from(Firma)
                             .where(Firma.ip_hash == ip_hash, Firma.creada > ahora - timedelta(hours=1))) or 0
        if recientes >= MAX_POR_IP_HORA:
            return _error("Demasiadas firmas desde esta conexión. Intenta en una hora.", 429)
        existente = s.scalar(select(Firma).where(Firma.rut_hash == rut_hash))
        if existente is None:
            accion = "nueva"
        else:
            # Desde aquí, todo lo que no envía correo responde lo mismo que una firma nueva y no cambia nada: la
            # respuesta no revela si el RUT ya existe
            creada = existente.creada if existente.creada.tzinfo else existente.creada.replace(tzinfo=timezone.utc)
            if ahora - creada < REENVIO_MIN:
                return _pendiente()
            mismo = _mismo_correo(existente.abrir().get("email"), email)
            if existente.confirmada is not None:
                if not mismo:
                    return _pendiente()  # a otra dirección no se le dice que ese RUT ya firmó
                accion = "ya_firmado"
            elif mismo:
                accion = "reenviar"
                contenido["ref"] = existente.ref  # conserva de dónde llegó la primera vez
            elif ahora - creada < VIGENCIA_TOKEN:
                return _pendiente()  # el enlace de quien firmó sigue vigente: otra dirección no lo anula
            else:
                accion = "reenviar"  # la pendiente venció: es una firma nueva sobre la misma fila
            previa = (existente.id, existente.sello, existente.version, existente.token_hash)
        if not _cupo_destinatario(destinatario):
            return _pendiente()  # tope de correos hacia esa dirección: ni se guarda ni se envía
        if accion == "nueva":
            nueva = Firma(rut_hash=rut_hash, version_peticion=VERSION_PETICION, token_hash=token_hash,
                          ip_hash=ip_hash, creada=ahora)
            nueva.sellar(contenido)
            s.add(nueva)
            try:
                s.flush()
            except IntegrityError:
                s.rollback()  # dos envíos simultáneos del mismo RUT: el segundo no inserta
                _devolver_cupo(destinatario)
                return _pendiente()

    try:
        if accion == "ya_firmado":
            _correo_ya_firmado(email)
        else:
            _correo_confirmacion(email, token)
    except Exception as e:  # noqa: BLE001 - cualquier falla al enviar se trata igual, no solo CorreoNoEnviado
        # sin datos de la persona ni el motivo del proveedor (que repite lo enviado): a lo más, la clase del error
        if isinstance(e, correo.CorreoNoEnviado):
            log.error("No se pudo enviar el correo de la firma")
        else:
            log.error("No se pudo enviar el correo de la firma (%s)", type(e).__name__)
        del_proveedor = _falla_del_proveedor(e)
        if del_proveedor:
            _pausa_correo.iniciar()
        _devolver_cupo(destinatario)
        if accion == "nueva":
            # nadie tiene este token: se borra la firma pendiente para que pueda reintentar de inmediato
            with sesion() as s:
                f = s.scalar(select(Firma).where(Firma.rut_hash == rut_hash, Firma.token_hash == token_hash,
                                                 Firma.confirmada.is_(None)))
                if f:
                    s.delete(f)
        # reenvío o aviso: la fila no se ha tocado, así que el enlace anterior sigue sirviendo
        if not del_proveedor:
            # el proveedor rechazó esa dirección (400/422): la respuesta de siempre, igual que con un RUT que ya tiene
            # firma (donde no se intenta enviar). Con un 503 aquí, esa dirección serviría para sondear RUT.
            return _pendiente()
        return _error(RESPUESTA_NO_SALIO, 503)

    if accion == "reenviar":
        _guardar_reenvio(*previa, contenido, token_hash, ip_hash, ahora)
    elif accion == "ya_firmado":
        with sesion() as s:  # solo para espaciar los avisos
            s.execute(update(Firma).where(Firma.id == previa[0]).values(creada=ahora)
                      .execution_options(synchronize_session=False))
    return _pendiente()


def _contacto_de_revision(s, datos: dict) -> str:
    """El contacto que nace de la casilla «revisar_caso», en la sesión de la confirmación. Mismo formato que deja
    kiko/registro.py (`guardar`) para la revisión gratis: código LEA-…, tipo «lead», canal «web» y todo lo de la
    persona dentro del sobre. Devuelve el código, para avisar al equipo cuando la transacción ya quedó guardada."""
    id_ = f"LEA-{uuid.uuid4().hex[:8]}"
    contacto = Contacto(id=id_, tipo="lead", canal="web")
    contacto.sellar({
        "canal": "web", "usuario": datos["email"], "nombre": datos["nombre"], "rut": datos["rut"],
        "correo": datos["email"], "telefono": "", "interes": "revision_tributaria", "resumen": RESUMEN_REVISION,
        "mandato_digital": False, "origen": ORIGEN,
    })
    s.add(contacto)
    return id_


def confirmar_token(token: str, ip: str | None = None) -> bool:
    """Confirma la firma pendiente de ese token, una sola vez. En la misma transacción quedan los cuatro
    consentimientos (huella del RUT de la fila, lo marcado en el sobre y, si se pasa `ip`, su huella) y, si la
    persona marcó «revisar_caso», el contacto para el equipo. Si alguno de los cuatro textos cambió desde que firmó
    (o la firma no guardó sus versiones), no confirma ni toca nada: tiene que volver a firmar con el texto nuevo.
    Devuelve si confirmó."""
    if not re.fullmatch(r"[0-9a-f]{48}", token or ""):
        return False
    ahora = datetime.now(timezone.utc)
    pendiente = (Firma.token_hash == huella_token(token), Firma.confirmada.is_(None),
                 Firma.creada > ahora - VIGENCIA_TOKEN)
    contacto_id = None
    with sesion() as s:
        firma = s.scalar(select(Firma).where(*pendiente))
        if firma is None:
            return False
        datos = firma.abrir()
        if datos.get("textos") != _textos_vigentes():
            return False  # se anotaría un texto que la persona no vio
        # La marca de confirmada va con una instrucción condicionada: si dos solicitudes traen el mismo token, solo
        # una calza, y solo esa anota los consentimientos y crea el contacto
        r = s.execute(update(Firma).where(Firma.id == firma.id, *pendiente)
                      .values(confirmada=ahora, confirmada_dia=hoy_chile(), token_hash=None)
                      .execution_options(synchronize_session=False))
        if r.rowcount != 1:
            return False
        ip_hash = consentimientos.huella_ip(ip) if ip else None
        for tipo in TEXTOS_FIRMA:
            # las dos primeras son obligatorias para firmar; las otras dos, lo que quedó marcado en el sobre
            otorgado = tipo in ("adhesion_peticion", "privacidad") or datos.get(tipo) is True
            consentimientos.registrar(s, firma.rut_hash, tipo, otorgado, ORIGEN, ip_hash)
        if datos.get("revisar_caso") is True:
            contacto_id = _contacto_de_revision(s, datos)
    if contacto_id is not None:
        _avisar_contacto(contacto_id)
    return True


def _avisar_contacto(contacto_id: str) -> None:
    """El mismo aviso al equipo que da la revisión gratis (solo el código, el tipo y el canal). La firma y el contacto
    ya quedaron guardados: si el aviso falla, no se pierde nada y la persona igual ve su firma confirmada."""
    from kiko import registro  # el mismo registro de contactos que usa la revisión gratis

    try:
        registro._notificar(contacto_id, "lead", "web")
    except Exception as e:  # noqa: BLE001
        log.error("No se pudo avisar el contacto de una firma confirmada (%s)", type(e).__name__)


@router.post("/api/firmas/confirmar", dependencies=[Depends(exigir_origen)])
def confirmar(request: Request, t: str = Form("")):
    # Se confirma con POST (botón en la página) y no al abrir el enlace: los antivirus de correo
    # abren los enlaces solos y confirmarían firmas que la persona nunca vio.
    estado = "confirmada" if confirmar_token(t, ip_cliente(request)) else "invalida"
    r = RedirectResponse(f"/firma?estado={estado}#firma-form", status_code=303)
    # La página que sigue no recibe como procedencia la dirección del enlace (que trae el token): ni su analítica ni
    # los registros la ven
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["Cache-Control"] = "no-store"
    return r
