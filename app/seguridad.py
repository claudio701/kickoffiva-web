"""Cabeceras de seguridad, IP real del cliente, control de origen, límites de tasa, filtro previo (mantención y
cargas apagadas), interruptor de las cargas manuales del cliente y validador del detalle de auditoría."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from functools import lru_cache

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware

from .config import GRUPOS_CARGA, config

GA = "https://www.googletagmanager.com https://*.google-analytics.com"

# Filtro de mantención (MANTENIMIENTO=1): mientras se cifra lo existente nadie escribe
MENSAJE_MANTENIMIENTO = "Estamos actualizando la seguridad de tus datos. Vuelve en unos minutos."
RUTAS_EN_MANTENIMIENTO = ("/api/", "/webhook/")
REINTENTO_MANTENIMIENTO_SEG = 600

# «El cliente no sube nada»: lo que ve el cliente cuando un grupo de carga está apagado (CARGAS_CLIENTE)
_EN_PAUSA = "Esta función está en pausa. Escríbenos por WhatsApp y te ayudamos."
MENSAJES_CARGA: dict[str, str] = {
    "rcv": "En KickoffIVA no tienes que subir archivos: traemos tus compras y ventas directo desde el SII. "
           "Conecta tu empresa en \"Conexión con el SII\" y aparecen solas.",
    "certificado": "Por seguridad no recibimos archivos. Escribe tus deudas (período, tipo y fecha de vencimiento) "
                   "o escríbenos por WhatsApp y te ayudamos.",
    "asientos": "Tu contabilidad se arma sola con lo que llega del SII. Si necesitas un ajuste, escríbenos por "
                "WhatsApp y lo hace tu contador de Kickoff.",
    "prescripcion": _EN_PAUSA,
    "remuneraciones": _EN_PAUSA,
}
assert set(MENSAJES_CARGA) == set(GRUPOS_CARGA)
# Cargas con archivo o asiento a mano: además de la dependencia exigir_carga, el filtro previo las rechaza por
# método y ruta antes de leer el cuerpo (una dependencia corre cuando el archivo ya se recibió).
RUTAS_DE_CARGA: dict[tuple[str, str], str] = {
    ("POST", "/api/rcv"): "rcv",
    ("POST", "/api/prescripcion/certificado"): "certificado",
    ("POST", "/api/contabilidad/asientos"): "asientos",
}
# Tope de eventos «carga_rechazada» por grupo, por minuto y por proceso. Cada rechazo responde 403 igual; el tope
# impide que una ruta sin sesión sirva para llenar la auditoría, que es una tabla que no se puede borrar.
AUDITORIA_CARGA_POR_MINUTO = 60


def politica_csp(nonce: str, *, dominio_identity: str = "") -> str:
    # Cloudflare inyecta su medición de visitas (sin cookies) delante del sitio
    cf = " https://static.cloudflareinsights.com"
    script = f"'self' 'nonce-{nonce}'{cf}" + (f" {GA}" if config.ga4_id else "")
    connect = "'self' https://cloudflareinsights.com" + (f" {GA}" if config.ga4_id else "")
    frames = []
    if dominio_identity:
        script += (" https://www.gstatic.com/firebasejs/ https://www.google.com/recaptcha/"
                   " https://www.gstatic.com/recaptcha/")
        connect += " https://identitytoolkit.googleapis.com https://securetoken.googleapis.com https://www.google.com/recaptcha/"
        frames = [f"frame-src https://www.google.com/recaptcha/ https://recaptcha.google.com/recaptcha/ https://{dominio_identity}"]
    return "; ".join([
        "default-src 'self'",
        f"script-src {script}",
        # Los atributos style="" del diseño requieren 'unsafe-inline' solo para estilos (no para scripts)
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src 'self' https://fonts.gstatic.com",
        "img-src 'self' data:" + (" https://*.google-analytics.com https://www.googletagmanager.com" if config.ga4_id else ""),
        f"connect-src {connect}",
        *frames,
        "frame-ancestors 'none'",
        "form-action 'self'",
        "base-uri 'self'",
        "object-src 'none'",
        "upgrade-insecure-requests",
    ])


class CabecerasSeguridad(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        request.state.nonce = secrets.token_urlsafe(16)
        respuesta = await call_next(request)
        h = respuesta.headers
        h.setdefault("Content-Security-Policy", politica_csp(request.state.nonce))
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(), interest-cohort=()")
        h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        h.setdefault("X-Frame-Options", "DENY")
        if config.produccion:
            h.setdefault("Strict-Transport-Security", "max-age=63072000; includeSubDomains; preload")
        return respuesta


class LimiteCuerpo:
    """Rechaza con 413 las solicitudes que declaran un cuerpo mayor al permitido, antes de leerlo.
    (Cloud Run corta además en 32 MB; las subidas de archivos se vuelven a medir al leerlas.)"""

    def __init__(self, app, maximo):
        """`maximo`: bytes, o una función sin argumentos que los devuelve (se consulta en cada solicitud)."""
        self.app, self._maximo = app, maximo

    @property
    def maximo(self) -> int:
        return self._maximo() if callable(self._maximo) else self._maximo

    async def __call__(self, scope, receive, send):
        maximo = self.maximo
        demasiado = JSONResponse({"error": "La solicitud es demasiado grande."}, status_code=413)
        if scope["type"] == "http" and maximo > 0:
            declarado = False
            for nombre, valor in scope.get("headers", []):
                if nombre == b"content-length":
                    declarado = True
                    try:
                        largo = int(valor)
                    except ValueError:
                        largo = -1
                    if largo < 0 or largo > maximo:
                        return await demasiado(scope, receive, send)
            if not declarado:
                # Sin Content-Length (cuerpo «por trozos»): se cuentan los bytes a medida que llegan
                recibido = 0

                async def contar():
                    nonlocal recibido
                    mensaje = await receive()
                    if mensaje["type"] == "http.request":
                        recibido += len(mensaje.get("body", b""))
                        if recibido > maximo:
                            # la ruta lo recibe al leer el cuerpo y responde 413 (FastAPI deja pasar HTTPException)
                            raise HTTPException(413, "La solicitud es demasiado grande.")
                    return mensaje

                return await self.app(scope, contar, send)
        await self.app(scope, receive, send)


def tope_cuerpo() -> int:
    """Tope por solicitud vigente: 256 KB con las subidas de archivos apagadas, 6 MB con alguna encendida."""
    return config.max_cuerpo_bytes


class FiltroPrevio:
    """Rechaza antes de leer el cuerpo y antes de llegar a ninguna ruta:
    - Mantención (MANTENIMIENTO=1): toda ruta /api/ y /webhook/ responde 503 con el mensaje y Retry-After; las
      páginas, los archivos estáticos y /salud siguen. Se usa mientras se cifra lo existente: desde que se publica
      con el filtro encendido nadie escribe.
    - Cargas apagadas (CARGAS_CLIENTE): las rutas de RUTAS_DE_CARGA cuyo grupo está apagado responden 403 con el
      mensaje del grupo y dejan el evento «carga_rechazada», sin recibir el archivo.
    Los interruptores se consultan en cada solicitud."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            camino = scope.get("path", "")
            if config.mantenimiento and camino.startswith(RUTAS_EN_MANTENIMIENTO):
                r = JSONResponse({"error": MENSAJE_MANTENIMIENTO}, status_code=503,
                                 headers={"Retry-After": str(REINTENTO_MANTENIMIENTO_SEG), "Cache-Control": "no-store"})
                return await r(scope, receive, send)
            grupo = RUTAS_DE_CARGA.get((scope.get("method", ""), camino.rstrip("/")))
            if grupo is not None and grupo not in config.cargas_cliente:
                await run_in_threadpool(_auditar_carga_rechazada, grupo)
                r = JSONResponse({"error": MENSAJES_CARGA[grupo]}, status_code=403)
                return await r(scope, receive, send)
        await self.app(scope, receive, send)


class SoloPorProxy:
    """Si PROXY_SECRETO está definido, solo atiende solicitudes que traen ese secreto en la cabecera
    X-Kio-Proxy (la pone el Worker de Cloudflare). Así nadie entra directo a la URL de Cloud Run saltándose
    Cloudflare ni inventa la cabecera de IP real. /salud queda abierta para las comprobaciones."""

    def __init__(self, app):
        import os
        self.app = app
        self.secreto = os.environ.get("PROXY_SECRETO", "").strip()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and self.secreto and scope.get("path") != "/salud":
            recibido = dict(scope.get("headers", [])).get(b"x-kio-proxy", b"").decode("latin-1")
            if not igual_seguro(recibido, self.secreto):
                r = JSONResponse({"error": "Acceso solo por www.kickoffiva.cl."}, status_code=403)
                return await r(scope, receive, send)
        await self.app(scope, receive, send)


def _ip_valida(valor: str) -> str | None:
    try:
        return str(ipaddress.ip_address(valor.strip()))
    except ValueError:
        return None


def ip_cliente(request: Request) -> str:
    """Cloud Run agrega la IP real al final de X-Forwarded-For; con balanceador delante hay un salto más.
    Los valores anteriores los puede inventar el cliente, por eso se cuentan los saltos desde el final.
    Con Cloudflare delante, la IP real viene en CF-Connecting-IP (IP_CLIENTE_CABECERA); en X-Forwarded-For
    solo se vería la IP del nodo de Cloudflare y todos los usuarios de ese nodo compartirían el límite."""
    if config.ip_cabecera:
        ip = _ip_valida(request.headers.get(config.ip_cabecera, ""))
        if ip:
            return ip
    xff = [x.strip() for x in request.headers.get("x-forwarded-for", "").split(",") if x.strip()]
    if len(xff) >= config.proxies_confiables:
        return xff[-config.proxies_confiables]
    return request.client.host if request.client else "sin-ip"


def exigir_origen(request: Request) -> None:
    """Las API que escriben solo aceptan llamadas desde el propio sitio (defensa contra CSRF)."""
    origen = request.headers.get("origin")
    permitidos = set(config.origenes) | {config.sitio}
    if not config.produccion:
        permitidos |= {"http://localhost:8080", "http://127.0.0.1:8080", "http://testserver"}
    if origen not in permitidos:
        raise HTTPException(403, "Origen no permitido.")


def igual_seguro(a: str, b: str) -> bool:
    return hmac.compare_digest(hashlib.sha256(a.encode()).digest(), hashlib.sha256(b.encode()).digest())


# ---------------------------------------------------------------- detalle de auditoría
# La auditoría queda en claro, no se puede borrar y entra en todo respaldo: su detalle solo admite una lista
# cerrada de claves, con números internos, conteos, booleanos y códigos cortos. Nada que describa a una persona o
# su actividad (período, categoría, causal, cantidad de documentos) se escribe ahí.
# Excepción acotada (lote 2A.3, menor 2 de la revisión): los eventos del trabajo del SII llevan la VÍA con que Kickoff
# entró a los datos tributarios de la empresa, como un código de tres valores (VIAS_SII), porque quién accedió y con
# qué credencial es justamente lo que la auditoría debe poder responder (mandato de Kickoff o clave del contribuyente).
# No lleva RUT, nombre ni cantidades; dice si quien entró fue Kickoff, la empresa o un tercero con su propia clave, y
# como toda la auditoría se conserva y entra en los respaldos. Lo mismo la vía de ingreso a la cuenta (VIAS_INGRESO).
_ENTERO = "entero"  # número interno o conteo: entero no negativo
_CODIGO = re.compile(r"[A-Za-z0-9_.-]{1,40}")  # estado de máquina, formato, grupo, id de llave, revisión
_URI = re.compile(r"[A-Za-z0-9_.:/-]{1,300}")  # destino de un respaldo (gs://depósito/archivo)
_PERIODO = re.compile(r"[0-9]{4}-[0-9]{2}")
_EVENTO = re.compile(r"[a-z0-9_]{1,40}")
CLAVES_AUDITORIA: dict[str, object] = {
    "empresa": _ENTERO, "empresas": _ENTERO, "usuario": _ENTERO, "causa": _ENTERO, "id": _ENTERO,
    "filas": _ENTERO, "trabajadores": _ENTERO, "lineas": _ENTERO, "util": _ENTERO, "no_util": _ENTERO,
    "estado": _CODIGO, "formato": _CODIGO, "grupo": _CODIGO, "llave": _CODIGO, "revision": _CODIGO,
    "encontrada": bool, "uri": _URI,
}
# Conteos propios de un evento (solo valen en ese evento)
_TABLAS = frozenset({
    "asientos", "auditoria", "causas_prescripcion", "codigos_acceso", "consentimientos", "contactos", "conversaciones",
    "cuentas", "diagnosticos_prescripcion", "documentos", "empresas", "feedback_chat", "firmas", "lineas_asiento",
    "llaves_testigo", "mensajes_procesados", "parametros_mensuales", "remu_empresas", "remuneraciones_mes", "sesiones",
    "sincronizaciones_sii", "trabajadores", "usuarios"})
CONTEOS_AUDITORIA: dict[str, frozenset[str]] = {
    "limpiar": frozenset({"firmas_pendientes", "conversaciones", "mensajes_procesados", "sesiones", "codigos_acceso"}),
    "prescripcion_diario": frozenset({"abiertas", "por_revisar", "aprobadas_sin_presentar", "vencen_en_3_dias",
                                      "urgentes", "sernac_abiertos", "silencios_tgr"}),
    "cifrado_total": _TABLAS,  # conteos por tabla; vale también para los eventos «cifrado_total_<orden>»
    "borrar_firma": frozenset({"contactos"}),  # contactos de la casilla «revisar_caso» borrados junto con la firma
}
# Claves propias de un evento que no son conteos (solo valen en ese evento), con su forma
_HUELLA = re.compile(r"[0-9a-f]{64}")  # HMAC-SHA256 en hexadecimal: no lleva de vuelta al dato sin LLAVE_HMAC
# Vía con que el trabajo del SII entró a los datos de la empresa (app/miva/sincronizar_sii.via_de)
VIAS_SII = ("mandatario", "clave_propia", "clave_tercero")
_VIA_SII = re.compile("|".join(VIAS_SII))
# Vía de ingreso a la cuenta (lote 2B.3, menor 7: `cuentas.crear_sesion(usuario_id, via)` cubre los 6 sitios de
# app/rutas/miva.py): registro y entrada con contraseña, con código al celular y con código al correo.
VIAS_INGRESO = ("registro_clave", "clave", "registro_celular", "celular", "registro_correo", "correo")
_VIA_INGRESO = re.compile("|".join(VIAS_INGRESO))
# Qué se suprimió (lote 2C.1, app/supresiones.py): la cuenta entera, una empresa o los datos del SII de una empresa
TIPOS_SUPRESION = ("cuenta", "empresa", "datos_sii")
_TIPO_SUPRESION = re.compile("|".join(TIPOS_SUPRESION))

# Catálogo de los eventos de la Etapa 2 (lote 2A los define; 2B y 2C los usan). Nombres fijos: los lotes importan estas
# constantes en vez de escribir el texto. Cada uno admite las claves globales (empresa, usuario, filas, estado…) más
# las propias de CLAVES_POR_EVENTO.
EVENTO_INGRESO = "ingreso"  # 2B.3: usuario=<id>, via=<VIAS_INGRESO>
EVENTO_EMPRESA_BORRADA = "empresa_borrada"  # 2B.1: empresa=<id>, usuario=<id>, filas=<total borrado>
EVENTO_DATOS_SII_PURGADOS = "datos_sii_purgados"  # 2B.2: empresa=<id>, filas=<total borrado>
EVENTO_SII_DESCONECTADO = "sii_desconectado"  # 2B.2: empresa=<id>, quitado=clave|mandato, verificacion_retirada=bool
EVENTO_SUPRESION_REGISTRADA = "supresion_registrada"  # 2C.1: tipo=<TIPOS_SUPRESION>, huella=<HMAC>, sin datos
EVENTO_MANDATO_VENCIDO = "mandato_vencido"  # 2A.2: empresa=<id>; lo deja el trabajo del SII a los 12 meses
# 2A.1: empresa=<id de la otra cuenta>; otra cuenta con el mismo RUT se acreditó con su clave y esta pierde la marca
EVENTO_MANDATO_RETIRADO = "mandato_retirado_otra_cuenta"
EVENTOS_ETAPA_2 = (EVENTO_INGRESO, EVENTO_EMPRESA_BORRADA, EVENTO_DATOS_SII_PURGADOS, EVENTO_SII_DESCONECTADO,
                   EVENTO_SUPRESION_REGISTRADA, EVENTO_MANDATO_VENCIDO, EVENTO_MANDATO_RETIRADO)

CLAVES_POR_EVENTO: dict[str, dict[str, object]] = {
    # corte del Mandatario Digital (conector_sii.EVENTO_MANDATARIO_BLOQUEADO, lote 1A.3, contrato 0.5): solo la huella
    # de la credencial (conector_sii.huella_credencial), sin RUT, clave ni empresa
    "sii_mandatario_bloqueado": {"credencial": _HUELLA},
    # resultado de cada pasada del trabajo del SII (sincronizar_sii.EVENTO, EVENTO_REEMPLAZADA, EVENTO_ESPERA)
    "sii_sincronizacion": {"via": _VIA_SII},
    "sii_sincronizacion_reemplazada": {"via": _VIA_SII},
    "sii_sincronizacion_espera": {"via": _VIA_SII},
    # cada intento de acceso al SII con una credencial (Codex E2, hallazgo 13): empresa, vía y resultado (código);
    # la ejecución va en el actor (supresiones.actor_ejecucion)
    "sii_acceso": {"via": _VIA_SII},
    EVENTO_INGRESO: {"via": _VIA_INGRESO},
    EVENTO_SII_DESCONECTADO: {"quitado": re.compile("clave|mandato"), "verificacion_retirada": bool},
    EVENTO_SUPRESION_REGISTRADA: {"tipo": _TIPO_SUPRESION, "huella": _HUELLA},
}


def detalle_auditoria(evento: str, **claves) -> dict:
    """Validador único del detalle de un evento de auditoría. Uso:

        s.add(Auditoria(evento="clave_sii_guardada", actor="titular", detalle=detalle_auditoria("clave_sii_guardada", empresa=e.id)))

    Devuelve el diccionario si todas las claves están en la lista cerrada (CLAVES_AUDITORIA, más los conteos del
    propio evento en CONTEOS_AUDITORIA, las claves del propio evento en CLAVES_POR_EVENTO y «periodos» solo en
    «parametros_remu») y cada valor tiene la forma de su clave. Cualquier otra clave o forma lanza ValueError; el
    mensaje nombra la clave, nunca el valor."""
    if not isinstance(evento, str) or _EVENTO.fullmatch(evento) is None:
        raise ValueError("Evento de auditoría inválido: hasta 40 letras minúsculas, números o «_».")
    conteos = CONTEOS_AUDITORIA.get("cifrado_total" if evento.startswith("cifrado_total_") else evento, frozenset())
    propias = CLAVES_POR_EVENTO.get(evento, {})
    for clave, valor in claves.items():
        if clave in conteos:
            forma = _ENTERO
        elif clave in propias:
            forma = propias[clave]
        elif clave == "periodos" and evento == "parametros_remu":
            if not (isinstance(valor, (list, tuple)) and all(isinstance(x, str) and _PERIODO.fullmatch(x) for x in valor)):
                raise ValueError("Detalle de auditoría inválido: «periodos» es una lista de períodos AAAA-MM.")
            continue
        elif clave in CLAVES_AUDITORIA:
            forma = CLAVES_AUDITORIA[clave]
        else:
            raise ValueError(f"Detalle de auditoría: la clave «{clave}» no está admitida en el evento «{evento}».")
        if forma is _ENTERO:
            vale = isinstance(valor, int) and not isinstance(valor, bool) and valor >= 0
        elif forma is bool:
            vale = isinstance(valor, bool)
        elif clave == "revision" and valor is None:  # base sin migraciones aplicadas
            vale = True
        else:
            vale = isinstance(valor, str) and forma.fullmatch(valor) is not None
        if not vale:
            raise ValueError(f"Detalle de auditoría inválido: «{clave}» no tiene la forma admitida.")
    return dict(claves)


class _CupoAuditoria:
    """Cuenta por grupo en una ventana deslizante de un minuto (por proceso)."""

    def __init__(self, maximo: int, ventana_seg: int = 60):
        self.maximo, self.ventana = maximo, ventana_seg
        self._marcas: defaultdict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def permite(self, clave: str) -> bool:
        ahora = time.monotonic()
        with self._lock:
            marcas = self._marcas[clave]
            while marcas and ahora - marcas[0] > self.ventana:
                marcas.popleft()
            if len(marcas) >= self.maximo:
                return False
            marcas.append(ahora)
            return True

    def reiniciar(self) -> None:
        with self._lock:
            self._marcas.clear()


_cupo_carga_rechazada = _CupoAuditoria(AUDITORIA_CARGA_POR_MINUTO)


def _auditar_carga_rechazada(grupo: str) -> None:
    """Evento de auditoría «carga_rechazada» con solo el grupo. Si la base falla, el rechazo se responde igual."""
    if not _cupo_carga_rechazada.permite(grupo):
        return
    try:
        from .db import sesion
        from .modelos import Auditoria

        with sesion() as s:
            s.add(Auditoria(evento="carga_rechazada", actor="web", detalle=detalle_auditoria("carga_rechazada", grupo=grupo)))
    except Exception as e:  # el 403 no depende de la auditoría
        logging.getLogger("kickoffiva").warning("carga_rechazada sin auditoría (grupo %s): %s", grupo, type(e).__name__)


def cargas_encendidas() -> frozenset[str]:
    """Grupos de carga encendidos en este momento: el mismo interruptor que consultan el filtro previo y
    exigir_carga. La pantalla lo usa para no ofrecer el control de un grupo apagado (app/rutas/paginas.py)."""
    return config.cargas_cliente


@lru_cache(maxsize=None)
def exigir_carga(grupo: str):
    """Dependencia de FastAPI para las rutas de carga manual del cliente:

        @router.post("/api/rcv", dependencies=[Depends(exigir_origen), Depends(exigir_carga("rcv"))])

    Con el grupo encendido en CARGAS_CLIENTE no hace nada. Apagado, responde 403 con el mensaje del grupo
    (MENSAJES_CARGA) y deja el evento de auditoría «carga_rechazada» con solo el grupo. El interruptor se consulta
    en cada solicitud. Un grupo que no existe falla al definir la ruta, no al atenderla."""
    if grupo not in MENSAJES_CARGA:
        raise ValueError(f"Grupo de carga desconocido: {grupo!r}. Válidos: {', '.join(GRUPOS_CARGA)}.")

    def _exigir() -> None:
        if grupo in config.cargas_cliente:
            return
        _auditar_carga_rechazada(grupo)
        raise HTTPException(403, MENSAJES_CARGA[grupo])

    _exigir.__name__ = f"exigir_carga_{grupo}"
    return _exigir


class LimiteMemoria:
    """Límite por instancia (ventana deslizante). El límite global de verdad lo pone Cloud Armor."""

    def __init__(self, maximo: int, ventana_seg: int):
        self.maximo, self.ventana = maximo, ventana_seg
        self._marcas: defaultdict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def revisar(self, clave: str) -> None:
        ahora = time.monotonic()
        with self._lock:
            marcas = self._marcas[clave]
            while marcas and ahora - marcas[0] > self.ventana:
                marcas.popleft()
            if len(marcas) >= self.maximo:
                raise HTTPException(429, "Demasiadas solicitudes seguidas. Espera unos minutos.")
            marcas.append(ahora)
            if len(self._marcas) > 50_000:  # evita crecer sin límite
                self._marcas.clear()
