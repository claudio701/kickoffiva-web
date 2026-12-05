"""Conector con el SII: baja un libro del Registro de Compras y Ventas (RCV) de un período.

Contrato: `descargar(credencial, rut_empresa, periodo, libro)` devuelve el CSV de sii.cl («Descargar detalles», con
«;», que lee app/miva/rcv.py); VACIO_CONFIRMADO si el proveedor confirmó `data: []` en todos los tipos; o None,
«sin respuesta», no se sabe si hay documentos y no se borra nada (final del archivo). Los errores, con las excepciones
de abajo, para que la sincronización sepa qué decirle a la persona. Ningún mensaje de error ni texto de este módulo
lleva datos del contribuyente (RUT, clave, nombres, folios, montos): solo frases fijas, código HTTP o clase del error.

Conectores disponibles (variable SII_CONECTOR):
  api       API de un proveedor del RCV por HTTPS (SII_API_URL, SII_API_URL_RESUMEN y SII_API_TOKEN; sin el resumen
            no parte: sin él no entran boletas, importaciones ni el factor). Ver ConectorApi.
  simulado  respuestas de prueba (desarrollo y pruebas). Lee SII_SIMULADO_DIR/{rut}_{AAAA-MM}_{libro}.csv. Con
            ENTORNO=produccion solo parte con SII_SIMULADO_PERMITIDO=1.
  ninguno  (por defecto) no se conecta: la empresa queda «pendiente» con el mensaje `sin_conector` («estamos
            activando la lectura automática… no tienes que hacer nada»). No hay subida: la persona no sube archivos

No hay scraping propio de sii.cl, a propósito: el SII no publica una API del RCV, sus servicios internos piden
reCAPTCHA (no se elude) y sus términos de uso restringen los mecanismos automáticos. El proveedor y la vía se
validan con un caso real autorizado y con lo que explique Nolbert (docs/SINCRONIZACION-SII.md).
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import logging
import os
import re
import string
import threading
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import Future
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal, localcontext
from math import isfinite
from pathlib import Path
from typing import Literal, Protocol
from urllib.parse import quote

# Mismo registrador que el trabajo del SII. Todo lo que se anota aquí son frases fijas: nunca un RUT, un folio, un
# monto, una dirección ni el texto que mandó el proveedor.
log = logging.getLogger("kickoffiva.sii")

# HTTPX registra la URL completa y HTTPCore incluye cabeceras en sus trazas de depuración. Se omiten los dos
# registros durante la consulta del SII, también cuando el conector se usa fuera del comando del Job.
_consulta_sii_en_vuelo: ContextVar[bool] = ContextVar("consulta_sii_en_vuelo", default=False)


def _permitir_traza_http(_registro: logging.LogRecord) -> bool:
    return not _consulta_sii_en_vuelo.get()


# Los filtros de logging se aplican en el registrador que emitió el mensaje. HTTPCore usa estos registradores hoja.
for _cliente_http, _transporte_http in (("httpx", "httpcore"), ("httpx2", "httpcore2")):
    logging.getLogger(_cliente_http).addFilter(_permitir_traza_http)
    for _parte_http in ("connection", "http11", "http2", "proxy", "socks"):
        logging.getLogger(f"{_transporte_http}.{_parte_http}").addFilter(_permitir_traza_http)


class ErrorSII(Exception):
    """Falla al hablar con el SII."""


class ClaveInvalida(ErrorSII):
    """El SII rechazó el RUT o la clave con que se entró."""


class SinPermiso(ErrorSII):
    """Se entró bien, pero esa persona no tiene acceso al RCV de la empresa (mandato no aceptado, vencido o
    revocado; o no es usuario autorizado de la empresa)."""


class SiiNoDisponible(ErrorSII):
    """El SII no respondió o respondió algo inesperado. Se reintenta en la próxima pasada."""


class ProveedorSinCupo(SiiNoDisponible):
    """El proveedor rechazó la consulta con un 402 (créditos insuficientes o IP en uso por otra conexión) o un 429
    (demasiadas consultas), o el freno propio dejó de pedir después de varios seguidos. Es un «SII no disponible»
    (la persona ve lo mismo), pero reintentar pronto empeora las cosas: el proveedor bloquea la conexión 24 horas
    tras diez 402/429 seguidos. Por eso la sincronización deja esa empresa en espera hasta la pasada diaria."""


class ProveedorSinCupoParcial(ProveedorSinCupo):
    """Un 402/429 (o el freno) que llega junto con lo que ya se alcanzó a leer (`parcial`). Lo usa el F29: si el
    listado o el detalle reciben el rechazo, los estados del mes ya llegaron y se entregan igual, pero la
    sincronización tiene que enterarse para no pedir las demás lecturas extra (sincronizar_sii._Extras)."""

    def __init__(self, motivo: str, parcial):
        super().__init__(motivo)  # str(error) sigue siendo la frase fija: motivo_registrable la acepta
        self.parcial = parcial


class ConectorNoConfigurado(ErrorSII):
    """No hay conector real configurado (SII_CONECTOR=ninguno)."""


@dataclass(frozen=True)
class Credencial:
    via: str  # mandatario | clave
    # RUT normalizado de quien entra al SII (el mandatario o el contribuyente) y su clave: ninguno de los dos se
    # imprime ni se registra (`repr` y `str` muestran solo la vía)
    rut_usuario: str = field(repr=False)
    clave: str = field(repr=False)
    version_secreto: str | None = field(default=None, repr=False)

    def __str__(self) -> str:
        return f"Credencial({self.via}, ***)"


LIBROS = ("compras", "ventas")


# El ProveedorSinCupo del freno propio (`_esperar_turno`): no envió nada. `_reparar_sesion` lo distingue de un 402/429.
_MOTIVO_FRENO = "freno: demasiados 402/429 seguidos del proveedor"

# Frases de SiiNoDisponible que arma este módulo, sin datos. Solo estas (más «HTTP n» con su motivo fijo y el nombre de
# un error de red de httpx) pasan al registro de la sincronización; cualquier otro texto se anota con el nombre de su
# clase. Si agregas un `raise SiiNoDisponible("…")`, agrega aquí su frase: una prueba lo revisa.
_MOTIVOS_FIJOS = frozenset({
    "respuesta RCV sin lista de documentos válida", "respuesta RCV con un campo numérico inválido",
    "respuesta no JSON", "respuesta JSON sin objeto", "la consulta no pasó por el proxy propio",
    _MOTIVO_FRENO, "cabecera RCV inválida",
    "resumen RCV con tipo duplicado o indicador de detalle inválido",
    "resumen RCV con montos pero sin cantidad de documentos", "RCV sobre 1.000 documentos: falta la consulta asíncrona",
    "detalle RCV no coincide con la cantidad del resumen", "detalle RCV de un tipo distinto del solicitado",
    "detalle RCV no coincide con los montos del resumen", "detalle RCV con IVA de uso común incompatible",
    "detalle RCV con un estado del SII que no es 0",
    "solicitud asíncrona RCV sin referencia válida", "consulta asíncrona RCV sigue pendiente",
    "consulta asíncrona RCV no completada", "consulta asíncrona RCV con error del adaptador",
    "resumen RCV con un estado del SII que no es 0"})
_MOTIVO_HTTP = re.compile(r"HTTP [0-9]{3}(: (créditos insuficientes|IP en uso por otra conexión|sesión del SII caída"
                          r"|token o conexión del proveedor))?")


def _es_error_de_red(nombre: str) -> bool:
    """«ReadTimeout», «ConnectError»…: el nombre de una clase de error de httpx, que es lo único que se anota de un corte."""
    if not nombre.isidentifier():
        return False
    import httpx

    clase = getattr(httpx, nombre, None)
    return isinstance(clase, type) and issubclass(clase, httpx.HTTPError)


def motivo_registrable(error: BaseException) -> str:
    """Lo que se puede anotar en el registro sobre un error del SII: su frase, si es una de las fijas que arma este
    módulo («HTTP 402: créditos insuficientes», «HTTP 401: sesión del SII caída», «ReadTimeout»…); si no, solo el
    nombre de su clase. Nunca un texto ajeno: podría traer un RUT, una clave, un token, un nombre o la respuesta."""
    texto = str(error)
    if texto in _MOTIVOS_FIJOS or _MOTIVO_HTTP.fullmatch(texto) or _es_error_de_red(texto):
        return texto
    return type(error).__name__


def _con_auth_cache_0(url: str) -> str:
    """La misma dirección con `auth_cache=0` (parámetro documentado por el proveedor: fuerza un ingreso nuevo al SII).
    Si la dirección ya traía `auth_cache`, se reemplaza."""
    base = re.sub(r"([?&])auth_cache=[^&]*(&|$)", r"\1", url).rstrip("?&")
    return base + ("&" if "?" in base else "?") + "auth_cache=0"


def _lectura_401_403(r) -> str:
    """Qué significa un 401 o un 403 del proveedor: «clave», «sesion», «proveedor» o «permiso». Solo mira trozos fijos
    del texto y la cabecera documentada; no copia nada."""
    texto = r.text.lower()
    # La clave manda: si el texto habla de la clave no se reintenta (el SII puede bloquearla por intentos).
    # «contrase» calza con «contraseña» también cuando el JSON llega con la eñe escapada.
    if "#612" in texto or "contrase" in texto or "clave" in texto or "password" in texto:
        return "clave"
    # «Credenciales» también es la clave: la tabla de códigos del proveedor llama así al caso de la clave mala
    # («credenciales del SII incorrectas»). Va antes que las señales de sesión o de conexión, para que un rechazo de
    # la clave nunca se reintente. La única excepción es el texto documentado del token («Las credenciales de
    # autenticación no se proveyeron»), solo en el 401.
    if "credencial" in texto and not (r.status_code == 401 and "no se proveyeron" in texto):
        return "clave"
    if r.status_code == 401:
        # API Gateway (documentación pública releída el 24-11-2026): el 401 cubre también problemas que no son de la
        # persona. Ninguno debe salir como clave mala ni como falta de permiso.
        cabeceras = getattr(r, "headers", None) or {}
        if str(cabeceras.get("X-Auth-Session-Problem", "")) == "1" or "volver a autenticar" in texto:
            return "sesion"
        if "token de conexi" in texto or ("conexi" in texto and "inactiv" in texto) or "no se proveyeron" in texto:
            return "proveedor"
    return "permiso"


def _filas_rcv(cuerpo: dict) -> list[dict]:
    """Solo `data: []` acredita ausencia; un contrato desconocido no es un libro vacío."""
    datos = cuerpo.get("data")
    if isinstance(datos, dict) and isinstance(datos.get("data"), list):
        datos = datos["data"]  # detalle con «tipo=rcv» de API Gateway: data.respEstado + data.data[] (22-11-2026)
    return _validar_filas_rcv(datos)


def _validar_filas_rcv(datos) -> list[dict]:
    if not isinstance(datos, list) or any(not isinstance(f, dict) for f in datos):
        raise SiiNoDisponible("respuesta RCV sin lista de documentos válida")
    return datos


def _entero_rcv(valor, minimo: int | None = None) -> int:
    # No truncar cantidades fraccionarias ni aceptar booleanos como cantidades/tipos.
    if isinstance(valor, str) and re.fullmatch(r"-?[0-9]+", valor.strip()):
        valor = int(valor.strip())
    if type(valor) is not int or (minimo is not None and valor < minimo):
        raise SiiNoDisponible("respuesta RCV con un campo numérico inválido")
    return valor


def _montos_rcv(fila: dict, prefijo: str) -> dict:
    """Los montos del contrato deben estar presentes: no inventar ceros ante una fila incompleta."""
    montos = {prefijo + campo: _entero_rcv(fila.get(prefijo + campo))
              for campo in ("MntExe", "MntNeto", "MntIVA", "MntTotal")}
    uso = prefijo + "IVAUsoComun"
    if uso in fila:
        montos[uso] = _entero_rcv(fila[uso] if fila[uso] is not None else 0)
    if prefijo == "rsmn" and "rsmnMntIVANoRec" in fila:
        valor = fila["rsmnMntIVANoRec"]
        montos["rsmnMntIVANoRec"] = _entero_rcv(0 if valor is None else valor)
    return {**fila, **montos}


def _estado_sii_bien(estado) -> bool:
    """El `respEstado` del SII dice que la consulta salió bien: no vino (las formas que el conector ya entendía) o trae
    codRespuesta 0. Cualquier otra cosa (otro código, sin código, un booleano, otra forma) no."""
    if estado is None:
        return True
    codigo = estado.get("codRespuesta") if isinstance(estado, dict) else None
    return (type(codigo) is int and codigo == 0) or codigo == "0"


def _codigo_sii_registrable(estado) -> str:
    """El codRespuesta del SII para el registro: solo si es un entero chico; nunca el mensaje que lo acompaña."""
    codigo = estado.get("codRespuesta") if isinstance(estado, dict) else None
    return str(codigo) if type(codigo) is int and 0 <= codigo < 1000 else "sin código numérico"


def _vista_con_estado_sii_malo(res: dict, que: str, consecuencia: str) -> bool:
    """True si el resumen `res` (el de `ConectorApi.resumen`, con el estado en la raíz) trae un estado del SII que no es
    0, y lo anota: `que` y `consecuencia` son frases fijas y del estado va solo el código numérico, nunca el mensaje.
    Lo usan las lecturas de la base 2.0 (revisión de Opus del lote 1B, hallazgo 1)."""
    estado = res.get("respEstado")
    if _estado_sii_bien(estado):
        return False
    log.warning("RCV: %s llegó con un estado del SII que no es 0 (%s): %s", que, _codigo_sii_registrable(estado),
                consecuencia)
    return True


# Montos de una fila del resumen. Un resumen confirma un libro vacío (VACIO_CONFIRMADO) solo si ninguna fila trae
# documentos ni alguno de estos montos, y el estado del SII, si viene, es 0 (`_estado_sii_bien`).
_MONTOS_RESUMEN = ("rsmnMntExe", "rsmnMntNeto", "rsmnMntIVA", "rsmnMntTotal", "rsmnIVAUsoComun", "rsmnMntIVANoRec")


def _signo_rcv(tipo) -> int:
    """-1 para las notas de crédito (rcv.TIPOS_RESTA) y 1 para el resto, también para un tipo que no se entiende (el
    detalle del SII lo trae en null). Es la misma regla con que rcv.leer da signo a cada línea del libro."""
    from . import rcv  # tardío: este módulo no carga nada de app al importarse

    try:
        return -1 if int(tipo) in rcv.TIPOS_RESTA else 1
    except (TypeError, ValueError):
        return 1


# Tipo «rcv_csv» del detalle de API Gateway. Su documentación lo titula «por defecto»: es lo que puede llegar si
# SII_API_URL no lleva «?formato=json&tipo=rcv». Viene como lista directa, con otros nombres, los valores como texto y
# el RUT con su dígito. Aquí se le agregan los nombres det* que usa el resto del programa. Las equivalencias se
# deducen de los dos ejemplos públicos del mismo recurso (el proveedor no publica la tabla): PENDIENTE DE CONFIRMAR
# con una respuesta real. `tipo_transaccion` no se copia: en esta forma es un texto («Del Giro»), no el código.
_RCV_CSV_A_DET = {"dte": "detTipoDoc", "folio": "detNroDoc", "razon_social": "detRznSoc", "fecha": "detFchDoc",
                  "exento": "detMntExe", "neto": "detMntNeto", "iva": "detMntIVA", "total": "detMntTotal",
                  "iva_uso_comun": "detIVAUsoComun", "fecha_recepcion": "detFecRecepcion",
                  "fecha_acuse": "detFecAcuse"}


def _es_rcv_csv(fila: dict) -> bool:
    return "detNroDoc" not in fila and "dte" in fila and "folio" in fila


def _fila_det(fila: dict) -> dict:
    """Una fila «rcv_csv» con los nombres det* agregados. «""» y null son «sin dato»: no se inventa un cero (si
    falta un monto principal, el libro completo se rechaza más adelante, igual que con la forma det*)."""
    nueva = dict(fila)
    for origen, destino in _RCV_CSV_A_DET.items():
        if fila.get(origen) not in (None, ""):
            nueva[destino] = fila[origen]
    numero, _, dv = str(fila.get("rut") or "").partition("-")
    if numero and dv:
        nueva["detRutDoc"], nueva["detDvDoc"] = numero, dv
    return nueva


def _rut_normal(numero, dv=None) -> str | None:
    """«76.086.428-5», («76086428», «5») o (76086428, «5») -> «76086428-5». None si no tiene forma de RUT."""
    if isinstance(numero, float) and numero.is_integer():
        numero = int(numero)
    if numero is None or isinstance(numero, (bool, float, dict, list)):
        return None
    t = re.sub(r"[.\s]", "", str(numero))
    if "-" in t:
        t, final = t.rsplit("-", 1)
        dv = final if dv is None else dv
    d = "" if dv is None or isinstance(dv, (bool, float, dict, list)) else str(dv).strip().upper()
    if not re.fullmatch(r"[0-9]{1,9}", t) or not re.fullmatch(r"[0-9K]", d):
        return None
    return f"{int(t)}-{d}"


def _es_rut_de(numero, dv, rut_empresa: str) -> bool:
    """True si (numero, dv) es el RUT de la empresa. Sin dígito verificador se comparan solo los números (76086428 con
    76086428-5). Algo que no se entiende como RUT da False: ante la duda, los datos no son de la empresa."""
    propio = _rut_normal(rut_empresa)
    if propio is None:
        return False
    normal = _rut_normal(numero, dv)
    if normal is not None:
        return normal == propio
    if dv is None and numero is not None and not isinstance(numero, (bool, float, dict, list)):
        cuerpo = re.sub(r"[.\s]", "", str(numero))
        return bool(re.fullmatch(r"[0-9]{1,9}", cuerpo)) and int(cuerpo) == int(propio.split("-")[0])
    return False


def _entra_la_empresa(cred: "Credencial", rut_empresa: str) -> bool:
    """True si se entra al SII con el RUT de la empresa. MiSII y obtener_estados del F29 no llevan el RUT de la
    empresa en la dirección: entregan los datos de QUIEN ENTRA. Una persona autorizada que entra con su propio RUT
    recibiría los suyos, no los de la empresa."""
    propio = _rut_normal(rut_empresa)
    return propio is not None and _rut_normal(cred.rut_usuario) == propio


# Un folio del F29 viaja en la dirección de la consulta siguiente: solo letras, números y guion.
_FOLIO_F29 = re.compile(r"[0-9A-Za-z-]{1,30}")


class _ExtraF29NoLeido(Exception):
    """El listado o el detalle de un F29 no se pudo leer. Lleva solo el nombre de la consulta y la frase fija del error
    que arma este módulo (p. ej. «HTTP 404», «ReadTimeout», «SinPermiso»): nunca datos ni el texto del proveedor."""

    def __init__(self, consulta: str, motivo: str, sin_cupo: bool = False):
        super().__init__(consulta, motivo)
        # sin_cupo: la falla fue un 402/429 del proveedor o su freno (ProveedorSinCupo)
        self.consulta, self.motivo, self.sin_cupo = consulta, motivo, sin_cupo


# Avisos del F29 cuando el listado o el detalle responden, pero sin lo que se buscaba. Frases fijas, sin datos. En
# esos meses el folio y el historial ya guardados se conservan (marca `extras_sin_leer`).
_AVISOS_F29 = {
    "listado_sin_folio": "F29: el listado no trajo el folio de un mes declarado; se conserva el folio guardado. Si "
                         "pasa en todos los meses, prueba SII_API_URL_F29_LISTADO con {anio}-{mes} en vez de {periodo}",
    "listado_forma": "F29: el listado respondió con una forma que no se reconoce; se conserva lo guardado de esos meses",
    "listado_otro_rut": "F29: el listado trae declaraciones de otro RUT; no se toma su folio ni se pide su detalle",
    "detalle_forma": "F29: el detalle de una declaración respondió con una forma que no se reconoce; se conserva el "
                     "historial guardado",
}


class ConectorSII(Protocol):
    def descargar(self, credencial: Credencial, rut_empresa: str, periodo: str, libro: str) -> bytes | _Vacio | None: ...


class ConectorSII20(ConectorSII, Protocol):
    """Lecturas opcionales de la base de datos 2.0. Todas son SOLO de lectura: ningún conector rectifica, paga
    giros, acepta ni reclama documentos (no existe ese método y una prueba lo comprueba). Cada una devuelve None si
    el conector no la ofrece (la sincronización entonces no toca lo guardado) y los datos con los nombres del SII
    tal como llegan; los limpia y valida app/miva/registros_sii.py. Los errores, con las excepciones de arriba."""

    def detalle_rcv(self, credencial: Credencial, rut_empresa: str, periodo: str, libro: str,
                    estado: str = "REGISTRO") -> list[dict] | None: ...  # estado: REGISTRO|PENDIENTE|NO_INCLUIR|RECLAMADO
    def resumen_rcv(self, credencial: Credencial, rut_empresa: str, periodo: str) -> dict | None: ...
    def observados_rcv(self, credencial: Credencial, rut_empresa: str, periodo: str) -> list[dict] | None: ...
    def f29(self, credencial: Credencial, rut_empresa: str, periodos: list[str]) -> list[dict] | None: ...
    def giros(self, credencial: Credencial, rut_empresa: str) -> list[dict] | None: ...
    def anotaciones(self, credencial: Credencial, rut_empresa: str) -> list[dict] | None: ...
    def cumplimiento(self, credencial: Credencial, rut_empresa: str) -> list[dict] | None: ...
    def contribuyente(self, credencial: Credencial, rut_empresa: str) -> dict | None: ...
    def empresas_autorizadas(self, credencial: Credencial, rut_empresa: str) -> list[dict] | None: ...


LECTURAS_2_0 = ("detalle_rcv", "resumen_rcv", "observados_rcv", "f29", "giros", "anotaciones", "cumplimiento",
                "contribuyente", "empresas_autorizadas")


class ConectorNinguno:
    def descargar(self, credencial, rut_empresa, periodo, libro):
        raise ConectorNoConfigurado("La descarga automática desde el SII aún no está habilitada.")


class ConectorSimulado:
    """Respuestas de prueba. `respuestas[(rut_empresa, periodo, libro)]` = bytes del CSV (o None si no hay
    documentos); `errores[rut_usuario]` = excepción que se lanza para esa persona (clave mala, sin permiso…).
    Sin respuesta en memoria, busca el archivo en `directorio`. Guarda cada llamada en `llamadas`."""

    def __init__(self, respuestas: dict | None = None, errores: dict | None = None, directorio: str | Path | None = None):
        self.respuestas = respuestas or {}
        self.errores = errores or {}
        self.avisos: dict = {}  # (rut_empresa, periodo) -> {"pendientes": {...}, "observados": {...}}
        self.directorio = Path(directorio) if directorio else None
        self.llamadas: list[tuple[str, str, str, str]] = []

    def descargar(self, credencial, rut_empresa, periodo, libro):
        self.llamadas.append((credencial.via, rut_empresa, periodo, libro))
        error = self.errores.get(credencial.rut_usuario) or self.errores.get((credencial.rut_usuario, rut_empresa))
        if error is not None:
            raise error
        clave = (rut_empresa, periodo, libro)
        if clave in self.respuestas:
            return self.respuestas[clave]
        if self.directorio:
            archivo = self.directorio / f"{re.sub(r'[^0-9Kk-]', '', rut_empresa)}_{periodo}_{libro}.csv"
            if archivo.is_file():
                return archivo.read_bytes()
        return None

    def alertas(self, credencial, rut_empresa, periodo):
        return self.avisos.get((rut_empresa, periodo))

    def situacion(self, credencial, rut_empresa):
        """`situaciones[rut_empresa]` = {"f29": [{"periodo", "estado"}], "dj": [{"nombre", "anio", "estado"}]}."""
        return getattr(self, "situaciones", {}).get(rut_empresa)

    # ---- base de datos 2.0 (solo lectura). Por omisión inventa datos coherentes (app/miva/sii_simulado_2_0.py);
    # `registros_2_0[(método, rut_empresa, *argumentos)]` reemplaza la respuesta (None = «el proveedor no lo
    # ofrece»); con `datos_2_0=False` todos responden None, como un proveedor que solo entrega el RCV.

    datos_2_0 = True

    def _r20(self, metodo: str, credencial, rut_empresa: str, *extra, generar):
        self.__dict__.setdefault("llamadas_2_0", []).append((metodo, credencial.via, rut_empresa, *extra))
        error = self.errores.get(credencial.rut_usuario) or self.errores.get((credencial.rut_usuario, rut_empresa))
        if error is not None:
            raise error
        propias = self.__dict__.get("registros_2_0") or {}
        clave = (metodo, rut_empresa, *extra)
        if clave in propias:
            return propias[clave]
        return generar() if self.datos_2_0 else None

    def _csv_de(self, rut_empresa, periodo, libro):
        clave = (rut_empresa, periodo, libro)
        if clave in self.respuestas:
            return self.respuestas[clave]
        if self.directorio:
            archivo = self.directorio / f"{re.sub(r'[^0-9Kk-]', '', rut_empresa)}_{periodo}_{libro}.csv"
            if archivo.is_file():
                return archivo.read_bytes()
        return None

    def detalle_rcv(self, credencial, rut_empresa, periodo, libro, estado="REGISTRO"):
        from . import rcv, sii_simulado_2_0 as sim

        def generar():
            if estado == "REGISTRO":
                contenido = self._csv_de(rut_empresa, periodo, libro)
                if not contenido:
                    return []
                try:
                    _, lineas = rcv.leer(contenido)
                except rcv.RCVInvalido:
                    return None
                return sim.detalle_desde_lineas(rut_empresa, periodo, libro, lineas)
            return sim.detalle_fuera_del_registro(rut_empresa, periodo, estado) if libro == "compras" else []

        return self._r20("detalle_rcv", credencial, rut_empresa, periodo, libro, estado, generar=generar)

    def resumen_rcv(self, credencial, rut_empresa, periodo):
        from . import sii_simulado_2_0 as sim

        def generar():
            detalles = {}
            for libro, estados in (("compras", sim.ESTADOS_DETALLE), ("ventas", ("REGISTRO",))):
                for estado in estados:
                    docs = self.detalle_rcv(credencial, rut_empresa, periodo, libro, estado)
                    if docs:
                        detalles[(libro, estado)] = docs
            return sim.resumen_desde_detalles(detalles) if detalles else None

        return self._r20("resumen_rcv", credencial, rut_empresa, periodo, generar=generar)

    def observados_rcv(self, credencial, rut_empresa, periodo):
        def generar():
            docs = self.detalle_rcv(credencial, rut_empresa, periodo, "compras", "REGISTRO") or []
            return docs[-1:] if len(docs) > 1 else []  # a lo más una compra observada

        return self._r20("observados_rcv", credencial, rut_empresa, periodo, generar=generar)

    def f29(self, credencial, rut_empresa, periodos):
        from . import sii_simulado_2_0 as sim

        return self._r20("f29", credencial, rut_empresa, generar=lambda: sim.f29(rut_empresa, list(periodos)))

    def giros(self, credencial, rut_empresa):
        from . import sii_simulado_2_0 as sim

        return self._r20("giros", credencial, rut_empresa, generar=lambda: sim.giros(rut_empresa))

    def anotaciones(self, credencial, rut_empresa):
        from . import sii_simulado_2_0 as sim

        return self._r20("anotaciones", credencial, rut_empresa, generar=lambda: sim.anotaciones(rut_empresa))

    def cumplimiento(self, credencial, rut_empresa):
        from . import sii_simulado_2_0 as sim

        return self._r20("cumplimiento", credencial, rut_empresa, generar=lambda: sim.cumplimiento(rut_empresa))

    def contribuyente(self, credencial, rut_empresa):
        from . import sii_simulado_2_0 as sim

        return self._r20("contribuyente", credencial, rut_empresa, generar=lambda: sim.contribuyente(rut_empresa))

    def empresas_autorizadas(self, credencial, rut_empresa):
        from . import sii_simulado_2_0 as sim

        return self._r20("empresas_autorizadas", credencial, rut_empresa,
                         generar=lambda: sim.empresas_autorizadas(rut_empresa))


ConsultaAsincronaRCV = Callable[..., dict]


class _ConsultaAsincronaRechazada(RuntimeError):
    """`consultar` del flujo asíncrono no envió nada: lo que pidió el adaptador no cumple el contrato (sin https, otro
    origen que SII_API_URL, un marcador desconocido o más que un nombre entre llaves, la referencia pegada en la
    plantilla o una referencia que no es válida). Es un error de programación del adaptador, no del SII: sale como
    RuntimeError tal cual, aunque el adaptador lo tape o lo envuelva en otra excepción. Solo frases fijas, sin la
    dirección."""


def _origen(url: str) -> tuple[str, str, int] | None:
    """(esquema, host, puerto) de una dirección, como la lee httpx (el host en minúsculas y el puerto por omisión del
    esquema escrito). None si no se entiende o si trae usuario o clave antes del host."""
    try:
        import httpx

        u = httpx.URL(url)
        if u.userinfo or not u.host:
            return None
        return u.scheme, u.host, u.port if u.port is not None else {"https": 443, "http": 80}.get(u.scheme, 0)
    except Exception:  # noqa: BLE001 - una dirección que no se entiende no tiene origen
        return None


# Marcadores que el conector llena en una plantilla (`_pedir`). El flujo asíncrono suma {referencia}.
_MARCADORES = frozenset({"libro", "rut", "periodo", "tipo", "estado"})


def _solo_marcadores(plantilla: str, admitidos: frozenset | set) -> bool:
    """True si las llaves de la plantilla son solo marcadores admitidos, escritos con su nombre y nada más: sin
    atributos ni índices ({rut.x}, {rut[0]}), sin conversión ni formato ({rut!r}, {rut:>9}), sin posicionales ({},
    {0}) y sin llaves sueltas. Así `.format` no puede leer otra cosa que los valores que le da el conector."""
    try:
        campos = list(string.Formatter().parse(plantilla))
    except ValueError:  # una llave sin cerrar o sin abrir
        return False
    return all(nombre is None or (nombre in admitidos and not formato and conversion is None)
               for _, nombre, formato, conversion in campos)


def _referencia_valida(referencia) -> bool:
    """Una referencia opaca del flujo asíncrono (la que entrega `solicitar` y cualquiera que el adaptador pase a
    `consultar(referencia=...)`): texto imprimible, de 1 a 512 caracteres y que no sea «.» ni «..» (quote() no los
    cambia y, como tramo de la ruta, la acortarían)."""
    return (isinstance(referencia, str) and bool(referencia.strip()) and len(referencia) <= 512
            and referencia.isprintable() and referencia not in (".", ".."))


class FlujoAsincronoRCV(Protocol):
    """Adapta las tres operaciones del flujo asíncrono (contrato por confirmar).

    Ningún proveedor confirmó todavía este flujo: método, si la referencia va en la dirección o en el cuerpo, si cobra
    cada consulta de estado y cuánto dura una solicitud (PLAN-INTEGRACION, B.4). Está apagado: obtener() no entrega
    adaptador y, sin él, más de 1.000 documentos de un tipo lanza RcvSobreLimite.

    Cada operación usa `consultar` para sus llamadas al proveedor. Recibe una plantilla HTTPS y
    aplica los mismos límites, autenticación y errores que el resto del RCV. El adaptador traduce
    la respuesta a una referencia opaca, un estado local o una lista de detalles.
    `pausas_estado` fija cuándo volver a consultar si sigue pendiente: una espera por consulta
    adicional, después de la primera consulta inmediata.

    Contrato 0.5 (28-11-2026; arreglos A1-A5 del lote 1B):
    - `consultar` acepta solo el origen de SII_API_URL (esquema, host y puerto) y, en la plantilla, solo los marcadores
      `{libro}`, `{rut}`, `{periodo}`, `{tipo}`, `{estado}` y `{referencia}`. Lo que no cumple sale como RuntimeError
      antes de enviar, aunque el adaptador lo tape, y después `consultar` no envía nada más en ese flujo.
    - La referencia que entrega `solicitar` entra a una plantilla solo por el marcador `{referencia}`. El adaptador
      nunca la pega en la plantilla: llama `consultar(plantilla, referencia=...)` y el conector la pone en el mismo
      `.format` que `{rut}`, `{periodo}` o `{tipo}`, escapada con `urllib.parse.quote(referencia, safe="")`, que no
      deja «/», «?», «#», «%» ni llaves sueltas. Toda referencia que recibe `consultar`, sea o no la de `solicitar`,
      tiene que ser texto imprimible de 1 a 512 caracteres y no ser «.» ni «..».
    - El `consultar` que recibe `solicitar` no repara la sesión: la solicitud no es idempotente y no se repite con
      auth_cache=0. Los de `estado` y `detalle` sí.
    - Una excepción del adaptador que no sea ErrorSII sale como SiiNoDisponible con la frase fija «consulta asíncrona
      RCV con error del adaptador» (está en _MOTIVOS_FIJOS).
    - `pausas_estado`: a lo más 10 pausas que sumen 600 s o menos (ValueError al crear el conector).
    - Cada `descargar` tiene ConectorApi.MAX_ASINCRONO_SEGUNDOS (900 s) en total para los flujos de todos sus tipos,
      medidos con el reloj del conector desde que empieza, con las consultas incluidas: una pausa que llegaría al tope
      o una consulta del flujo cuando ya se cumplió no se hacen y sale RcvAsincronoPendiente.
    - Si después de todas las pausas sigue «pendiente», sale RcvAsincronoPendiente (subclase de RcvSobreLimite).
    """

    @property
    def pausas_estado(self) -> tuple[float, ...]: ...

    def solicitar(self, consultar: ConsultaAsincronaRCV) -> str: ...

    def estado(self, referencia: str, consultar: ConsultaAsincronaRCV) -> Literal["pendiente", "listo", "fallido"]: ...

    def detalle(self, referencia: str, consultar: ConsultaAsincronaRCV) -> list[dict]: ...


class ConectorApi:
    """Descarga por la API de un proveedor del RCV (p. ej. ApiGateway.cl), nunca por scraping propio.

    Lo verificado en la página pública del proveedor (08-11-2026): POST a
    `https://app.apigateway.cl/api/v2/sii/rcv/compras/detalle/{rut}/{AAAAMM}/{tipo DTE}/REGISTRO`, encabezado
    `Authorization: Token …` y cuerpo `{"auth": {"pass": {"rut": …, "clave": …}}}`; responde `data` con documentos
    `detTipoDoc, detRutDoc, detDvDoc, detRznSoc, detNroDoc, detFchDoc, detMntExe, detMntNeto, detMntIVA, detMntTotal`.
    La ruta de ventas, los códigos de error y si admite Mandatario Digital NO están publicados: se confirman con el
    contrato del proveedor antes de activarlo (docs/SINCRONIZACION-SII.md). Por eso la URL es configurable.

    Seguridad: solo HTTPS con verificación de certificado; la clave va en el cuerpo (nunca en la URL ni en logs);
    el token del proveedor vive en Secret Manager y solo lo recibe el Job.

    Ajustes del 22-11-2026 según la documentación pública de API Gateway (sus fuentes y los supuestos sin confirmar
    están en VERSION-3/DEMO-PROVEEDOR-SII.md, fuera de codigo; el proveedor NO está contratado ni elegido: esto es
    preparación, todo lo que sigue se confirma con el contrato):
    - Todo es POST con `Authorization: Token <token>` y la clave en el cuerpo (ya era así).
    - Detalle de compras: `.../compras/detalle/{rut}/{periodo}/{tipo}/{estado}?formato=json&tipo=rcv` (período AAAAMM
      sin guion); llega como `data.data[]` y `_filas_rcv` lo desenvuelve. Los parámetros `formato` y `tipo` viajan solo
      si están escritos en SII_API_URL (el programa no los agrega). Sin `tipo=rcv` puede llegar la forma «rcv_csv»
      (otros nombres, todos los tipos del mes en cada respuesta): `descargar` también la entiende para armar el libro
      del Registro, pero deja un aviso y no entrega ese detalle a la base 2.0 (trae menos campos). Las vistas
      PENDIENTE, NO_INCLUIR y RECLAMADO necesitan `tipo=rcv`: es la única forma documentada para ellas.
    - Ventas NO lleva estado en la ruta: con `ventas_sin_estado` se quita «/{estado}» (o un «/REGISTRO» escrito a mano
      al final de la ruta) al pedir ventas. Desde el 24-11-2026 `obtener()` lo activa por omisión, porque es la forma
      documentada; SII_API_VENTAS_SIN_ESTADO=0 vuelve a la anterior. El constructor sigue partiendo en False.
    - Errores 401 (releídos el 24-11-2026): con «#612», «contraseña», «clave», «password» o «credenciales» = clave
      inválida (no se reintenta; se mira antes que todo lo demás). La única excepción es el texto del token «Las
      credenciales de autenticación no se proveyeron». El mismo 401 cubre además cosas que no son de la persona: sesión
      del SII caída (cabecera `X-Auth-Session-Problem: 1` o «volver a autenticar») y token inválido, conexión inactiva
      o su dueño inactivo.
      Esos salen como «SII no disponible» con su motivo en frase fija: la empresa queda en error y se reintenta en la
      próxima pasada que la incluya (la de 15 minutos si tenía un pedido pendiente; si no, la diaria), sin culpar a su
      clave ni mostrar el mensaje del Mandatario Digital. Las señales de sesión y de token se miran solo en el 401: un
      401 sin señal conocida, o un 403 que no hable de la clave, sigue como «sin permiso». 409 = SII caído (se
      reintenta en la próxima pasada que la incluya).
    - Sesión del SII caída: el proveedor documenta que se repara pidiendo ESA consulta con `auth_cache=0` (fuerza un
      ingreso nuevo al SII). Se repite UNA sola vez, solo esa consulta y solo ante esa señal. Con varios hilos, una
      sola consulta a la vez fuerza el ingreso de una persona; las demás esperan su resultado (`_reparar_sesion`). Si
      la reparación queda sin confirmar, conserva su diagnóstico y no se fuerza otro ingreso con esa persona en lo
      que queda del proceso (cada `auth_cache=0` puede iniciar sesión y muchos seguidos arriesgan un bloqueo). Un 402
      o un 429 en el `auth_cache=0` no gasta la reparación de la persona para una consulta que salga después, pero
      las que esperaban ese intento no fuerzan otro.
    - 402 = créditos insuficientes o IP en uso por otra conexión (el motivo va en frase fija; el texto del proveedor
      trae el saldo y la IP, y no se copia). Freno: 10 respuestas 402/429 seguidas bloquean la conexión 24 h (los 401
      no cuentan); este conector deja de pedir tras FRENO_402_429 seguidas (SII_FRENO_402_429, de 1 a 8, 8 por
      omisión; se lee al crear el conector) por el resto del proceso, y reserva cupo para las respuestas en vuelo.
      Aun así no garantiza quedar bajo 10: una respuesta buena que llega tarde deja la cuenta en cero aunque el
      proveedor ya haya atendido rechazos después de ella, y dos procesos sobre la misma conexión suman los suyos (por
      eso la receta es 4 y 4 en los dos Jobs, lote 1D.5). Un 402, un 429 y el freno salen como ProveedorSinCupo:
      la sincronización deja esa empresa en espera hasta la pasada diaria, sin reintentos cada 15 minutos (el freno
      vive en memoria y parte de cero en cada ejecución); si llega en una lectura extra (base 2.0, avisos, situación),
      las lecturas extra que faltan de esa empresa no se piden. Ritmo: a lo más RITMO_POR_MINUTO consultas por minuto
      (SII_RITMO_POR_MINUTO, de 1 a 60, 50 por omisión; se lee al crear el conector).
    - Resumen (getResumen): se pide UNA vez por (quien entra, empresa, período, libro, estado) en la vida del conector,
      que es una ejecución del Job; `descargar`, `detalle_rcv`, `resumen_rcv` y `alertas` lo comparten. Los errores
      no se guardan.
    - Timeout de 90 s (el F29 tarda 15-20 s; una consulta normal 4-8 s).
    - Más de 1.000 documentos de un tipo en el mes: sin adaptador se lanza RcvSobreLimite, y hoy es siempre así,
      porque obtener() no entrega uno. El flujo asíncrono (FlujoAsincronoRCV, `flujo_asincrono`) queda listo y
      apagado hasta la prueba real: su contrato HTTP sigue por confirmar con el proveedor.
    - Proxy propio con IP pública y fija (obligatorio para el proveedor desde agosto de 2025; Squid en el puerto 3128
      es el ejemplo de su tutorial, no una exigencia): se registra en el panel del proveedor, no lo usa este programa.
      Con SII_API_EXIGIR_PROXY=1 se exige la cabecera `X-Source-Proxy: 1` en cada respuesta 200 (prueba de que la
      consulta pasó por él; el proveedor manda `0` cuando no). Se revisa después del código HTTP, para que un 400, 404
      o 409 conserve su diagnóstico «HTTP n». Sin proxy, su ayuda dice que las consultas tienden a demorar y fallar:
      aquí se vería como un corte a los 90 s o un «HTTP 400», no como un 402. La máquina del proxy está PENDIENTE.
    - Carpeta tributaria: para pedirla, el certificado digital lo exige el proveedor, no el SII. Fuera de alcance
      (decisión: solo la clave del contribuyente).
    """

    FRENO_402_429 = 8  # el proveedor bloquea 24 h a las 10 seguidas
    # Por omisión. Cada conector toma el suyo de SII_RITMO_POR_MINUTO al crearse (o del argumento `ritmo`); el
    # proveedor admite 60 por minuto por conexión
    RITMO_POR_MINUTO = 50
    MAX_DOCUMENTOS_SINCRONO = 1000
    # Flujo asíncrono (arreglo A3 y su revisión del 28-11-2026). El bloqueo de la empresa (sincronizar_sii.BLOQUEO, 30
    # minutos) se renueva recién después de cada `descargar`, y un libro puede traer varios tipos sobre 1.000, cada uno
    # con su flujo. Por eso hay dos topes:
    # - por adaptador, al crear el conector: a lo más MAX_PAUSAS_ESTADO pausas (cada una es una consulta de estado más)
    #   que sumen MAX_PAUSAS_ESTADO_SEGUNDOS;
    # - por `descargar`, MAX_ASINCRONO_SEGUNDOS para los flujos de todos sus tipos, medidos con el reloj del conector
    #   desde que empieza y con las consultas incluidas: antes de una pausa que llegaría al tope, o de una consulta del
    #   flujo cuando ya se cumplió, sale RcvAsincronoPendiente.
    # Es la mitad del bloqueo. No garantiza por sí solo quedar bajo él: después del tope todavía pueden terminar la
    # consulta que estaba en curso y las de los tipos de 1.000 o menos que falten (cada una corta a los 90 s).
    MAX_PAUSAS_ESTADO_SEGUNDOS = 600
    MAX_PAUSAS_ESTADO = 10
    MAX_ASINCRONO_SEGUNDOS = 900
    # Resúmenes en memoria a la vez. Con 4 hilos y 12 meses cada empresa usa hasta 60: sobra. Si se pasa, sale el que
    # lleva más tiempo sin usarse y, si se vuelve a necesitar, se pide de nuevo (cuesta una consulta, nada más).
    MAX_RESUMENES_EN_MEMORIA = 1024

    # Sin resumen configurado se piden estos tipos uno por uno (no incluye boletas: van solo como total del mes)
    TIPOS = {"compras": (33, 34, 46, 56, 61), "ventas": (33, 34, 56, 61)}  # facturas, notas y factura de compra

    # Base de datos 2.0: una URL (variable de entorno) por lectura. PENDIENTE DE CONFIRMAR CON EL PROVEEDOR: si la
    # ofrece, su dirección y la forma de su respuesta. No hay ninguna dirección por omisión (no se inventan
    # endpoints): sin variable, la lectura responde None y la sincronización no toca lo guardado.
    # Según la documentación pública de API Gateway (sin confirmar con contrato): f29 = .../sii/f29/obtener_estados
    # (no trae folio), f29_listado = .../sii/f29/declaraciones/listado/{periodo} (de ahí sale el folio),
    # f29_detalle = .../sii/f29/detalles_declaracion/{folio}, alertas_misii = .../sii/misii/contribuyente/alertas
    # (trae las anotaciones vigentes), contribuyente = .../sii/misii/contribuyente/datos. Giros, cumplimiento y
    # empresas autorizadas no aparecen en esa documentación: quedan sin URL.
    URLS_2_0 = {"f29": "SII_API_URL_F29", "f29_listado": "SII_API_URL_F29_LISTADO",
                "f29_detalle": "SII_API_URL_F29_DETALLE",
                "alertas_misii": "SII_API_URL_ALERTAS_MISII", "giros": "SII_API_URL_GIROS",
                "cumplimiento": "SII_API_URL_CUMPLIMIENTO", "contribuyente": "SII_API_URL_CONTRIBUYENTE",
                "empresas_autorizadas": "SII_API_URL_AUTORIZADAS"}

    def __init__(self, url: str, token: str, cliente=None, tipos: dict | None = None, url_resumen: str = "",
                 url_observados: str = "", url_situacion: str = "", urls_2_0: dict | None = None,
                 exigir_proxy: bool = False, ventas_sin_estado: bool = False, reloj=None, dormir=None,
                 flujo_asincrono: FlujoAsincronoRCV | None = None, ritmo: int | None = None,
                 freno: int | None = None):
        if not url.startswith("https://"):
            raise RuntimeError("SII_API_URL debe usar https://")
        self._origen_autorizado = _origen(url)
        if not self._origen_autorizado or "{" in self._origen_autorizado[1]:
            raise RuntimeError("SII_API_URL requiere un origen fijo y válido")
        if ritmo is None:
            ritmo = ritmo_por_minuto()  # SII_RITMO_POR_MINUTO: con un valor que no se entiende, el conector no parte
        elif type(ritmo) is not int or not 1 <= ritmo <= RITMO_POR_MINUTO_MAXIMO:
            raise RuntimeError("El ritmo del conector admite un entero de 1 a 60.")
        self.RITMO_POR_MINUTO = ritmo
        if freno is None:
            freno = freno_402_429()  # SII_FRENO_402_429: con un valor que no se entiende, el conector no parte
        elif type(freno) is not int or not 1 <= freno <= FRENO_402_429_MAXIMO:
            raise RuntimeError("El freno del conector admite un entero de 1 a 8.")
        # Contrato 0.5 y arreglo C1: el freno de este conector, como el ritmo, en el atributo de instancia (el de la
        # clase queda como el por omisión). Es el que usa `_esperar_turno`. Con dos Jobs sobre la misma conexión, la
        # receta es 4 y 4: suman 8, bajo los 10 rechazos seguidos que la bloquean 24 horas (lote 1D.5).
        self.FRENO_402_429 = freno
        urls_2_0 = {k: v for k, v in (urls_2_0 or {}).items() if v}
        if set(urls_2_0) - set(self.URLS_2_0):
            raise RuntimeError("Lectura 2.0 desconocida en urls_2_0")
        for nombre, u in (("SII_API_URL_RESUMEN", url_resumen), ("SII_API_URL_OBSERVADOS", url_observados),
                          ("SII_API_URL_SITUACION", url_situacion),
                          *((self.URLS_2_0[k], v) for k, v in urls_2_0.items())):
            if u and not u.startswith("https://"):
                raise RuntimeError(f"{nombre} debe usar https://")
            if u and _origen(u) != self._origen_autorizado:
                raise RuntimeError(f"{nombre} debe usar el origen de SII_API_URL")
        if not token:
            raise RuntimeError("Falta SII_API_TOKEN")
        import httpx

        self.url, self.token, self.tipos = url, token, tipos or self.TIPOS
        self.url_resumen, self.url_observados, self.url_situacion = url_resumen, url_observados, url_situacion
        self.urls_2_0 = urls_2_0
        self.cliente = cliente or httpx.Client(timeout=90, verify=True, follow_redirects=False)
        import time

        self.exigir_proxy, self.ventas_sin_estado = exigir_proxy, ventas_sin_estado
        self._flujo_asincrono = flujo_asincrono
        self._pausas_estado = tuple(flujo_asincrono.pausas_estado) if flujo_asincrono is not None else ()
        if any(not isfinite(pausa) or pausa < 0 for pausa in self._pausas_estado):
            raise ValueError("El flujo asíncrono RCV requiere pausas finitas y no negativas")
        # Arreglo A3, el tope por adaptador: el bloqueo de la empresa se renueva recién después de descargar y, si se
        # venciera, otra ejecución podría tomar la misma empresa a medio bajar. El tope por `descargar`
        # (MAX_ASINCRONO_SEGUNDOS) lo aplica `_detalle_asincrono`.
        if (sum(self._pausas_estado) > self.MAX_PAUSAS_ESTADO_SEGUNDOS
                or len(self._pausas_estado) > self.MAX_PAUSAS_ESTADO):
            raise ValueError("El flujo asíncrono RCV admite a lo más 10 pausas que sumen 600 s o menos")
        # `reloj` y `dormir` (por omisión time.monotonic y time.sleep; las pruebas pasan los suyos) tienen que avanzar
        # juntos: si después de dormir el reloj no se movió, `_esperar_turno` lanza RuntimeError («reloj y dormir no
        # avanzan») en vez de quedar girando para siempre (arreglo C4).
        self._reloj, self._dormir = reloj or time.monotonic, dormir or time.sleep
        self._marcas: list[float] = []  # momentos de las últimas consultas (ritmo por minuto)
        self._seguidos_402_429 = 0
        self._en_vuelo = 0
        # Sesión del SII caída (ver `_reparar_sesion`), todo por RUT de ingreso y solo en memoria: con quiénes un
        # `auth_cache=0` ya falló en este proceso (con ellas no se fuerza otro ingreso), cuántos ingresos nuevos que
        # sirvieron lleva cada persona, cuántos `auth_cache=0` suyos salieron y terminaron (sirvieran o no) y un
        # candado por persona (uno solo a la vez fuerza su ingreso)
        self._sesion_sin_arreglo: set[tuple] = set()
        self._sesion_generacion: dict[tuple, int] = {}
        self._sesion_intentos: dict[tuple, int] = {}
        self._sesion_candados: dict[str, threading.Lock] = {}
        # Detalle del Registro que ya bajó `descargar`: `detalle_rcv(..., "REGISTRO")` lo entrega sin volver a
        # pedirlo al proveedor (se entrega una sola vez y se suelta). Vive solo en memoria del proceso.
        self._ultimo_detalle: dict = {}
        # Resúmenes ya pedidos en esta ejecución (ver `resumen`). La llave lleva a quien entra, pero no su clave: solo
        # un HMAC con esta sal al azar, que no sale del proceso.
        self._resumenes: OrderedDict = OrderedDict()
        self._resumenes_en_curso: dict[tuple, Future] = {}
        self._sal_resumen = os.urandom(32)
        self._candado = threading.Lock()
        self._turnos = threading.Condition(self._candado)

    def _enviar(self, url: str, cred: Credencial, limite: float | None = None):
        """Una consulta al proveedor, con el freno y el ritmo. Un 402 o un 429 suma al freno y sale como
        ProveedorSinCupo; cualquier otra respuesta deja el freno en cero y se devuelve tal cual."""
        import httpx

        if _origen(url) != self._origen_autorizado:
            raise RuntimeError("La lectura autenticada requiere el origen de SII_API_URL")
        marca = self._esperar_turno(limite)
        envio = False
        codigo = None
        marca_traza = _consulta_sii_en_vuelo.set(True)
        try:
            if cred.via == "mandatario":
                from .sincronizar_sii import _CORTE

                _CORTE.exigir_vigente(huella_credencial(cred))
            if limite is not None and self._reloj() >= limite:
                raise RcvAsincronoPendiente()
            envio = True
            r = self.cliente.post(url, headers={"Authorization": f"Token {self.token}"},
                                  json={"auth": {"pass": {"rut": cred.rut_usuario, "clave": cred.clave}}})
            codigo = r.status_code
        except httpx.HTTPError as e:
            raise SiiNoDisponible(type(e).__name__) from None  # sin detalles: podrían traer la solicitud
        finally:
            _consulta_sii_en_vuelo.reset(marca_traza)
            with self._turnos:
                self._en_vuelo -= 1
                if not envio and marca is not None and marca in self._marcas:
                    self._marcas.remove(marca)
                if codigo in (402, 429):
                    self._seguidos_402_429 += 1
                elif codigo is not None:
                    self._seguidos_402_429 = 0
                self._turnos.notify_all()
        if codigo in (402, 429):
            motivo = ""
            if codigo == 402:
                # El 402 del proveedor es «créditos insuficientes» o «IP en uso por otra conexión». Solo la frase
                # fija: su texto trae el saldo y la IP, y no se copia. Se buscan trozos sin tildes: calzan aunque el
                # JSON llegue con las tildes escapadas.
                texto = r.text.lower()
                motivo = (": créditos insuficientes" if "insuficientes" in texto
                          else ": IP en uso por otra conexión" if "en uso por otra conexi" in texto else "")
            log.warning("Proveedor del SII: HTTP %s%s", codigo, motivo)
            raise ProveedorSinCupo(f"HTTP {codigo}{motivo}")
        return r

    def _pedir(self, cred: Credencial, rut_empresa: str, periodo: str, libro: str, tipo: int = 0,
               plantilla: str | None = None, estado: str = "REGISTRO", completo: bool = False,
               mismo_origen: bool = False, referencia: str | None = None, reparar: bool = True,
               limite: float | None = None):
        """Una consulta con su lectura de errores. Solo para el flujo asíncrono (arreglos A1, A2 y A5):
        - `mismo_origen`: la dirección ya armada tiene que tener el origen de SII_API_URL (esquema, host y puerto); si
          no, _ConsultaAsincronaRechazada antes de enviar;
        - `referencia`: llena el marcador {referencia} en el mismo `.format`, escapada con quote(referencia, safe=""),
          que no deja «/», «?», «#», «%» ni llaves sueltas;
        - `reparar=False`: una consulta que no se puede repetir (la solicitud asíncrona). Ante la sesión caída no pasa
          por `_reparar_sesion` (ni con auth_cache=0 ni sin él): sale «HTTP 401: sesión del SII caída»."""
        plantilla = plantilla or self.url
        if libro == "ventas" and self.ventas_sin_estado:
            # Ventas no lleva estado en la ruta: se quita la llave «/{estado}» y también un «/REGISTRO» escrito a mano
            # al final de la ruta (antes de «?» o del final).
            plantilla = re.sub(r"/REGISTRO(?=\?|$)", "", plantilla.replace("/{estado}", ""))
        marcadores = {"libro": libro, "rut": rut_empresa, "periodo": periodo.replace("-", ""), "tipo": tipo,
                      "estado": estado}
        if referencia is not None:
            marcadores["referencia"] = quote(referencia, safe="")
        url = plantilla.format(**marcadores)
        if mismo_origen and (_origen(url) or "sin origen") != _origen(self.url):
            raise _ConsultaAsincronaRechazada("La consulta asíncrona RCV solo puede ir al mismo origen que SII_API_URL "
                                              "(esquema, host y puerto)")
        identidad = self._identidad_credencial(cred)
        with self._candado:  # ingresos nuevos y auth_cache=0 que llevaba esta persona cuando salió la consulta
            generacion = self._sesion_generacion.get(identidad, 0)
            intentos = self._sesion_intentos.get(identidad, 0)
        r = self._enviar(url, cred, limite)
        if reparar and r.status_code == 401 and _lectura_401_403(r) == "sesion":
            r = self._reparar_sesion(url, cred, generacion, intentos, r, limite)
        if r.status_code in (401, 403):
            lectura = _lectura_401_403(r)
            if lectura == "clave":
                raise ClaveInvalida()
            if lectura == "sesion":
                if reparar:
                    log.warning("Proveedor del SII: HTTP 401, sesión del SII caída; con esta persona ya se forzó un "
                                "ingreso nuevo (auth_cache=0) en este proceso y esta consulta no se repite más")
                else:
                    log.warning("Proveedor del SII: HTTP 401, sesión del SII caída; la solicitud asíncrona RCV no se "
                                "repite (cada una puede abrir un trámite nuevo)")
                raise SiiNoDisponible("HTTP 401: sesión del SII caída")
            if lectura == "proveedor":
                log.error("Proveedor del SII: HTTP 401, token o conexión del proveedor (no es la clave de la persona)")
                raise SiiNoDisponible("HTTP 401: token o conexión del proveedor")
            raise SinPermiso()
        # Un 404 puede ser una ruta cambiada o una consulta fallida. El contrato no lo
        # define como ausencia: nunca debe permitir construir un libro con los otros tipos.
        if r.status_code != 200:
            raise SiiNoDisponible(f"HTTP {r.status_code}")
        # Después del código HTTP: con el proxy exigido, un 400, 404 o 409 conserva su diagnóstico «HTTP n».
        if self.exigir_proxy and str((getattr(r, "headers", None) or {}).get("X-Source-Proxy", "")) != "1":
            raise SiiNoDisponible("la consulta no pasó por el proxy propio")
        try:
            import httpx

            if plantilla == self.url_resumen and isinstance(r, httpx.Response):
                cuerpo = r.json(parse_float=Decimal)
            else:
                cuerpo = r.json()
        except ValueError:
            raise SiiNoDisponible("respuesta no JSON") from None
        if not isinstance(cuerpo, dict):
            raise SiiNoDisponible("respuesta JSON sin objeto")
        return cuerpo if completo else _filas_rcv(cuerpo)

    @contextmanager
    def _candado_con_plazo(self, candado, limite):
        restante = None if limite is None else limite - self._reloj()
        if restante is not None and (restante <= 0 or not candado.acquire(timeout=restante)):
            raise RcvAsincronoPendiente()
        if restante is None:
            candado.acquire()
        try:
            yield
        finally:
            candado.release()

    def _reparar_sesion(self, url: str, cred: Credencial, generacion: int, intentos: int, r, limite=None):
        """Sesión del SII caída (401 con la señal documentada). El proveedor documenta el remedio: pedir ESA consulta
        con `auth_cache=0`, que fuerza un ingreso nuevo al SII. Cada ingreso nuevo es un login al SII y muchos seguidos
        arriesgan un bloqueo; por eso:
        - Cada consulta se repite UNA sola vez, y nada más.
        - Una sola consulta a la vez fuerza el ingreso de una persona (candado por persona). La sincronización comparte
          este conector entre varios hilos y el Mandatario Digital es la misma persona para todas las empresas: si su
          sesión cae, los demás hilos esperan aquí el resultado en vez de forzar cada uno su propio ingreso.
        - Si mientras esta consulta viajaba otra ya forzó un ingreso nuevo que sirvió (`generacion` cambió), esta se
          repite una vez SIN `auth_cache=0`: la sesión ya es nueva.
        - Si mientras esta consulta viajaba terminó otro `auth_cache=0` de la persona que no se confirmó ni la dejó sin
          reparaciones (un 402 o un 429; `intentos` cambió), esta no fuerza otro: sale con su 401, «sesión del SII
          caída». Si no, cada hilo que esperaba ese intento forzaría el suyo justo después de que el proveedor dijo
          «demasiadas consultas» (revisión de Opus del lote 1B, hallazgo 2).
        - Si un `auth_cache=0` no sirvió, con esa persona no se fuerza otro en lo que queda del proceso: sus consultas
          siguientes se envían una vez y, si vuelven con la sesión caída, salen como «SII no disponible» sin repetirse.
        - Confirman el ingreso nuevo un 200 y un 403 de permiso (entró, pero sin acceso a esa empresa). Un 402 o un 429
          no lo intentó: sale ProveedorSinCupo y la persona conserva su reparación para una consulta que salga después
          (arreglo C2). Cualquier otra cosa, o ninguna respuesta, deja a la persona sin más reparaciones.
        Devuelve la respuesta que hay que leer: la de la repetición o, si no se repitió, `r`."""
        identidad = self._identidad_credencial(cred)
        with self._candado:
            candado_persona = self._sesion_candados.setdefault(cred.rut_usuario, threading.Lock())
        with self._candado_con_plazo(candado_persona, limite):
            with self._candado:
                sin_arreglo = identidad in self._sesion_sin_arreglo
                ya_reparada = self._sesion_generacion.get(identidad, 0) != generacion
                ya_intentada = self._sesion_intentos.get(identidad, 0) != intentos
            if sin_arreglo:
                return r
            if ya_reparada:
                log.warning("Proveedor del SII: HTTP 401, sesión del SII caída; otra consulta ya forzó un ingreso "
                            "nuevo: esta se repite una vez sin auth_cache=0")
                return self._enviar(url, cred, limite)
            if ya_intentada:
                log.warning("Proveedor del SII: HTTP 401, sesión del SII caída; mientras esta consulta viajaba otra "
                            "forzó un ingreso nuevo que el proveedor no atendió (402/429): esta no fuerza otro")
                return r
            log.warning("Proveedor del SII: HTTP 401, sesión del SII caída; se repite la consulta una vez con "
                        "auth_cache=0")
            try:
                r = self._enviar(_con_auth_cache_0(url), cred, limite)
            except RcvAsincronoPendiente:
                raise  # no llegó a intentar el reingreso
            except ProveedorSinCupo as error:
                # Arreglo C2: un 402 o un 429 es una respuesta que dice que el proveedor no atendió la consulta (no
                # llegó a intentar el ingreso). Cuenta para el freno y la persona conserva su reparación, pero las
                # consultas que esperaban este intento no fuerzan otro (`intentos`). El freno propio no envió nada: no
                # es un intento.
                if str(error) != _MOTIVO_FRENO:
                    with self._candado:
                        self._sesion_intentos[identidad] = self._sesion_intentos.get(identidad, 0) + 1
                raise
            except SiiNoDisponible:
                # Sin respuesta no sabemos si el proveedor llegó a intentar el ingreso.
                with self._candado:
                    self._sesion_intentos[identidad] = self._sesion_intentos.get(identidad, 0) + 1
                    self._sesion_sin_arreglo.add(identidad)
                raise
            with self._candado:
                self._sesion_intentos[identidad] = self._sesion_intentos.get(identidad, 0) + 1
                # Arreglo C2: un 403 de permiso también confirma el ingreso nuevo (entró, pero esa persona no tiene
                # acceso a ESA empresa): las consultas de otras empresas que esperaban se repiten una vez sin
                # auth_cache=0, en vez de salir como «sesión caída».
                if r.status_code == 200 or (r.status_code == 403 and _lectura_401_403(r) == "permiso"):
                    self._sesion_generacion[identidad] = self._sesion_generacion.get(identidad, 0) + 1
                else:
                    self._sesion_sin_arreglo.add(identidad)
            return r

    def _esperar_turno(self, limite: float | None = None) -> None:
        """Reserva turno de ritmo y cupo para el posible rechazo de la consulta que va a salir. Si `dormir` vuelve y
        el reloj no se movió, y ya se pidió esperar 1 s o más en total sin que avanzara, lanza RuntimeError («reloj y
        dormir no avanzan») en vez de quedar girando (arreglo C4). El segundo de margen evita confundir un reloj de
        poca resolución con uno detenido."""
        sin_avance = 0.0  # segundos pedidos a `dormir` desde la última vez que el reloj se movió
        while True:
            with self._turnos:
                ahora = self._reloj()
                restante = None if limite is None else limite - ahora
                if restante is not None and restante <= 0:
                    raise RcvAsincronoPendiente()
                if self._seguidos_402_429 >= self.FRENO_402_429:
                    raise ProveedorSinCupo(_MOTIVO_FRENO)
                if self._seguidos_402_429 + self._en_vuelo >= self.FRENO_402_429:
                    if not self._turnos.wait(timeout=restante):
                        raise RcvAsincronoPendiente()
                    continue
                self._marcas = [m for m in self._marcas if ahora - m < 60]
                if len(self._marcas) < self.RITMO_POR_MINUTO:
                    self._marcas.append(ahora)
                    self._en_vuelo += 1
                    return ahora
                espera = 60 - (ahora - self._marcas[0])
                if restante is not None and espera >= restante:
                    raise RcvAsincronoPendiente()
            self._dormir(espera)
            if self._reloj() > ahora:
                sin_avance = 0.0
            else:
                sin_avance += espera
                if sin_avance >= 1:
                    raise RuntimeError("Ritmo del conector del SII: reloj y dormir no avanzan (se pidió esperar y el "
                                       "reloj no se movió)")

    def resumen(self, cred: Credencial, rut_empresa: str, periodo: str, libro: str, estado: str = "REGISTRO") -> dict | None:
        """Resumen del SII por tipo de documento (getResumen). Campos verificados en un caso real (08-11-2026, mirando
        sii.cl, no al proveedor): data[] con rsmnTipoDocInteger, rsmnLink (true = tiene detalle por documento),
        rsmnTotDoc, rsmnMntExe, rsmnMntNeto, rsmnMntIVA, rsmnIVAUsoComun, rsmnMntIVANoRec, rsmnMntTotal; y
        dataCabecera.dcvFctProp (factor de proporcionalidad, ej. " 1,0000"). None si no hay URL de resumen configurada.

        El proveedor documenta el resumen envuelto (`data.respEstado` + `data.data[]`) y su ejemplo NO trae el factor en
        ningún nivel (relectura del 24-11-2026). La cabecera se busca en la raíz y, si no está, dentro de `data`; el
        resultado la entrega siempre en la raíz (`dataCabecera`, o None). Si el factor no llega, el IVA de uso común no
        se suma al crédito.

        `rsmnLink`: el ejemplo público del resumen de VENTAS no lo trae (el de compras sí). Si NINGUNA fila lo trae, se
        supone: boletas y comprobantes de pago (los tipos de NOMBRES_TOTALES) van como total del mes y los demás tipos
        se piden con su detalle; queda un aviso en el registro. Si unas filas lo traen y otras no, o trae algo que no
        es verdadero/falso, el resumen se rechaza como siempre. Si la suposición no calza (un tipo sin detalle por
        documento), la cantidad del detalle no coincide y el libro se rechaza: nunca se arma a medias.
        PENDIENTE DE CONFIRMAR con una respuesta real del resumen de ventas.

        Se pide una sola vez por (quien entra, empresa, período, libro, estado) mientras viva el conector (una
        ejecución del Job): antes una sincronización de un mes pedía 10 u 11 resúmenes y bastan 5. Solo se guarda una
        respuesta válida (un error se vuelve a pedir la próxima vez) y se entrega una copia. Quien entra va en la llave:
        dos cuentas pueden registrar el mismo RUT de empresa, y una no recibe lo que bajó la otra sin que el proveedor
        acepte su propio ingreso."""
        if not self.url_resumen:
            return None
        llave = self._llave_resumen(cred, rut_empresa, periodo, libro, estado)
        with self._candado:
            guardado = self._resumenes.get(llave)
            if guardado is not None:
                self._resumenes.move_to_end(llave)
                return copy.deepcopy(guardado)
            pendiente = self._resumenes_en_curso.get(llave)
            primero = pendiente is None
            if primero:
                pendiente = self._resumenes_en_curso[llave] = Future()
        if not primero:
            return copy.deepcopy(pendiente.result())
        try:
            resultado = self._resumen_del_proveedor(cred, rut_empresa, periodo, libro, estado)
            with self._candado:
                if _estado_sii_bien(resultado.get("respEstado")):
                    self._resumenes[llave] = resultado
                    while len(self._resumenes) > self.MAX_RESUMENES_EN_MEMORIA:
                        self._resumenes.popitem(last=False)
            pendiente.set_result(resultado)
            return copy.deepcopy(resultado)
        except BaseException as error:
            pendiente.set_exception(error)
            raise
        finally:
            with self._candado:
                del self._resumenes_en_curso[llave]

    def _identidad_credencial(self, cred: Credencial) -> tuple:
        firma = hmac.new(self._sal_resumen, cred.clave.encode("utf-8", "surrogatepass"), hashlib.sha256).digest()
        return cred.via, cred.rut_usuario, firma

    def _llave_resumen(self, cred: Credencial, rut_empresa: str, periodo: str, libro: str, estado: str) -> tuple:
        return (*self._identidad_credencial(cred), rut_empresa, periodo, libro, estado)

    def _resumen_del_proveedor(self, cred: Credencial, rut_empresa: str, periodo: str, libro: str,
                               estado: str) -> dict:
        cuerpo = self._pedir(cred, rut_empresa, periodo, libro, plantilla=self.url_resumen, estado=estado, completo=True)
        filas = _filas_rcv(cuerpo)
        cabecera = cuerpo.get("dataCabecera")
        if cabecera is None and isinstance(cuerpo.get("data"), dict):
            cabecera = cuerpo["data"].get("dataCabecera")  # respuesta envuelta: data.respEstado + data.data[]
        if cabecera is not None and not isinstance(cabecera, dict):
            raise SiiNoDisponible("cabecera RCV inválida")
        # Estado de la consulta según el SII (`respEstado.codRespuesta`, 0 = bien): en la raíz o, envuelto como lo
        # entrega API Gateway, dentro de `data`. El resultado lo deja en la raíz; `descargar` lo mira antes de confirmar
        # un libro vacío.
        niveles = [cuerpo]
        if isinstance(cuerpo.get("data"), dict):
            niveles.append(cuerpo["data"])
        estados = [nivel["respEstado"] for nivel in niveles if "respEstado" in nivel]
        estado_sii = next((estado if estado is not None else {} for estado in estados
                           if estado is None or not _estado_sii_bien(estado)), estados[0] if estados else None)
        sin_link = bool(filas) and all("rsmnLink" not in f for f in filas)
        tipos, normalizadas = set(), []
        for f in filas:
            tipo = _entero_rcv(f.get("rsmnTipoDocInteger"), minimo=1)
            cantidad = _entero_rcv(f.get("rsmnTotDoc"), minimo=0)
            if sin_link:
                f = {**f, "rsmnLink": tipo not in NOMBRES_TOTALES}
            if type(f.get("rsmnLink")) is not bool or tipo in tipos:
                raise SiiNoDisponible("resumen RCV con tipo duplicado o indicador de detalle inválido")
            f = _montos_rcv(f, "rsmn")
            if f["rsmnLink"] and cantidad == 0 and any(f[k] for k in (
                    "rsmnMntExe", "rsmnMntNeto", "rsmnMntIVA", "rsmnMntTotal", "rsmnIVAUsoComun") if k in f):
                raise SiiNoDisponible("resumen RCV con montos pero sin cantidad de documentos")
            tipos.add(tipo)
            normalizadas.append({**f, "rsmnTipoDocInteger": tipo, "rsmnTotDoc": cantidad})
        if sin_link:
            log.warning("RCV: el resumen llegó sin «rsmnLink» en ninguna fila: boletas y comprobantes de pago van como "
                        "total del mes y los demás tipos se piden con su detalle")
        return {**cuerpo, "data": normalizadas, "dataCabecera": cabecera,
                **({"respEstado": estado_sii} if estado_sii is not None else {})}

    def _detalle_asincrono(self, cred: Credencial, rut_empresa: str, periodo: str, libro: str, tipo: int,
                           limite: float) -> list[dict]:
        """Más de 1.000 documentos de un tipo: las tres operaciones del adaptador (solicitar, estado, detalle).

        `limite` es el momento, en el reloj del conector, en que se acaba el tiempo de todo el `descargar` para sus
        flujos asíncronos (MAX_ASINCRONO_SEGUNDOS desde que empezó). Llega como argumento y no como atributo porque
        varios hilos comparten el conector. Una pausa que llegaría a él, o una consulta cuando ya pasó, no se hacen:
        sale RcvAsincronoPendiente.

        Lo que el adaptador puede enviar pasa por `consultar` (arreglos A1 y A2 del 28-11-2026):
        - solo https y solo el origen de SII_API_URL (esquema, host y puerto);
        - en la plantilla, solo los marcadores {libro}, {rut}, {periodo}, {tipo}, {estado} y, con una referencia,
          {referencia}, que el conector escapa con quote(referencia, safe=""). La referencia que entregó `solicitar` no
          se puede pegar en la plantilla si quote() la cambiaría: «{rut}», «/», «?» o «..» cambiarían la dirección;
        - lo que no cumple sale como RuntimeError antes de enviar, aunque el adaptador lo tape o lo envuelva, y después
          `consultar` no envía nada más en ese flujo.
        Un error propio del adaptador que no sea ErrorSII (un KeyError por un campo que no vino, por ejemplo) sale como
        SiiNoDisponible con la frase fija «consulta asíncrona RCV con error del adaptador», sin el error original."""
        flujo = self._flujo_asincrono
        if flujo is None:
            raise RcvSobreLimite()
        rechazos: list[_ConsultaAsincronaRechazada] = []  # lo que `consultar` se negó a enviar en este flujo
        conocida: list[str] = []  # la referencia que entregó `solicitar`, cuando ya la hay

        def rechazar(motivo: str):
            rechazos.append(_ConsultaAsincronaRechazada(motivo))
            raise rechazos[-1]

        def consultar(plantilla: str, referencia: str | None = None, *, reparar: bool = True) -> dict:
            if rechazos:  # el adaptador ya intentó algo fuera del contrato: no se envía nada más
                raise rechazos[0]
            if not isinstance(plantilla, str) or not plantilla.startswith("https://"):
                rechazar("La consulta asíncrona RCV debe usar https://")
            if referencia is not None and not _referencia_valida(referencia):
                # Revisión de Opus del lote 1B (hallazgo 4): la misma revisión que la referencia de `solicitar`. El
                # adaptador puede pasar otra (un id que vino en la respuesta de estado, por ejemplo) y «..» cambiaría
                # la ruta aunque vaya escapada.
                rechazar("La consulta asíncrona RCV recibe una referencia válida: texto imprimible de 1 a 512 "
                         "caracteres que no sea «.» ni «..»")
            if conocida and conocida[0] in plantilla and quote(conocida[0], safe="") != conocida[0]:
                rechazar("La referencia asíncrona RCV entra solo por el marcador {referencia}")
            if not _solo_marcadores(plantilla, _MARCADORES | ({"referencia"} if referencia is not None else set())):
                rechazar("La consulta asíncrona RCV solo admite los marcadores {libro}, {rut}, {periodo}, {tipo}, "
                         "{estado} y {referencia}, sin nada más entre las llaves")
            if self._reloj() >= limite:  # se acabó el tiempo del `descargar` para sus flujos (revisión de A3)
                raise RcvAsincronoPendiente()
            try:
                return self._pedir(cred, rut_empresa, periodo, libro, tipo, plantilla=plantilla, completo=True,
                                   mismo_origen=True, referencia=referencia, reparar=reparar, limite=limite)
            except _ConsultaAsincronaRechazada as error:
                rechazos.append(error)
                raise

        def consultar_sin_reparar(plantilla: str, referencia: str | None = None) -> dict:
            """Para `solicitar` (arreglo A5): la solicitud no es idempotente, así que no se repite ante la sesión caída
            (ni con auth_cache=0 ni sin él). Las consultas de estado y de detalle sí usan la reparación de siempre."""
            return consultar(plantilla, referencia, reparar=False)

        def operar(fase: str, operacion, *argumentos):
            try:
                resultado = operacion(*argumentos)
            except Exception as error:  # noqa: BLE001 - el adaptador puede fallar con cualquier cosa
                if rechazos:  # un rechazo de `consultar` manda, venga como venga
                    raise rechazos[0] from None
                if isinstance(error, ErrorSII):
                    raise
                # Solo la fase y la clase: el mensaje del error podría traer lo que respondió el proveedor
                log.warning("RCV asíncrono: el adaptador falló en %s (%s)", fase, type(error).__name__)
                raise SiiNoDisponible("consulta asíncrona RCV con error del adaptador") from None
            if rechazos:  # el adaptador tapó un rechazo de `consultar`
                raise rechazos[0]
            return resultado

        referencia = operar("solicitar", flujo.solicitar, consultar_sin_reparar)
        if not _referencia_valida(referencia):
            raise SiiNoDisponible("solicitud asíncrona RCV sin referencia válida")
        conocida.append(referencia)
        estado = operar("estado", flujo.estado, referencia, consultar)
        for pausa in self._pausas_estado:
            if estado != "pendiente":
                break
            if self._reloj() + pausa >= limite:
                # Revisión de A3: la pausa llegaría al tope del `descargar` y después no saldría la consulta de estado.
                raise RcvAsincronoPendiente()
            self._dormir(pausa)
            estado = operar("estado", flujo.estado, referencia, consultar)
        if estado == "pendiente":
            # Arreglo A4: hereda de RcvSobreLimite, así que la sincronización la saca de la cola de 15 minutos (1A.4).
            # Guardar la referencia para retomarla queda para después de la prueba real: el próximo intento pide otra.
            raise RcvAsincronoPendiente()
        if estado != "listo":
            raise SiiNoDisponible("consulta asíncrona RCV no completada")
        return _validar_filas_rcv(operar("detalle", flujo.detalle, referencia, consultar))

    def descargar(self, credencial, rut_empresa, periodo, libro):
        # Revisión de A3: el tiempo de los flujos asíncronos de este `descargar` se cuenta desde aquí, con el reloj del
        # conector (también el del resumen y de cada consulta), y vale para todos sus tipos sobre 1.000 juntos.
        limite_asincrono = self._reloj() + self.MAX_ASINCRONO_SEGUNDOS
        res = self.resumen(credencial, rut_empresa, periodo, libro)
        if res is None:
            con_detalle, totales, factor = dict.fromkeys(self.tipos[libro]), [], None
            vacio = True  # sin resumen, el libro está vacío solo si cada tipo pedido responde `data: []`
        else:
            filas = res["data"]
            con_detalle = {f["rsmnTipoDocInteger"]: f["rsmnTotDoc"]
                           for f in filas if f["rsmnLink"] and f["rsmnTotDoc"]}
            # Boletas y similares: el SII las muestra como «Total Oper. del mes Boleta Electr. (39) RESUMEN», a veces
            # con cantidad 0 (visto en un caso real): cuentan si traen documentos o montos.
            totales = [f for f in filas if not f.get("rsmnLink") and (f.get("rsmnTotDoc") or any(
                f.get(k) for k in ("rsmnMntExe", "rsmnMntNeto", "rsmnMntIVA", "rsmnMntTotal")))]
            factor = factor_proporcionalidad((res.get("dataCabecera") or {}).get("dcvFctProp"))
            vacio = not any(f["rsmnTotDoc"] or any(f.get(k) for k in _MONTOS_RESUMEN) for f in filas)
            if vacio and not _estado_sii_bien(res.get("respEstado")):
                # Revisión de 1B.2: un `data: []` con un estado del SII que no es 0 no acredita que no haya documentos.
                # Solo el código numérico va al registro (nunca el mensaje del SII). PENDIENTE DE CONFIRMAR con la
                # prueba real: qué código trae un mes sin documentos.
                log.warning("RCV: el resumen llegó sin documentos, pero el estado del SII no es 0 (%s): no se confirma "
                            "el libro vacío y no se borra nada", _codigo_sii_registrable(res.get("respEstado")))
                vacio = False
            elif not _estado_sii_bien(res.get("respEstado")):
                # Revisión de Codex de lo integrado, hallazgo 2: con documentos tampoco. El SII dice que la consulta no
                # salió bien y el resumen puede venir incompleto; su detalle cuadraría con esa cantidad parcial y el
                # libro armado reemplazaría al guardado (carga.cargar borra lo que no vino). Si la prueba real muestra
                # un código distinto de 0 que garantice el libro completo, se admite ese código aquí.
                log.warning("RCV: el resumen llegó con documentos y un estado del SII que no es 0 (%s): no se arma el "
                            "libro y no se toca lo guardado", _codigo_sii_registrable(res.get("respEstado")))
                raise SiiNoDisponible("resumen RCV con un estado del SII que no es 0")
        por_tipo = {f["rsmnTipoDocInteger"]: f for f in res["data"]} if res is not None else {}
        if self._flujo_asincrono is None and any(
                n is not None and n > self.MAX_DOCUMENTOS_SINCRONO for n in con_detalle.values()):
            raise RcvSobreLimite()
        docs, forma_csv = [], False
        for tipo, esperados in con_detalle.items():
            if esperados is not None and esperados > self.MAX_DOCUMENTOS_SINCRONO:
                detalle = self._detalle_asincrono(credencial, rut_empresa, periodo, libro, tipo, limite_asincrono)
            else:
                cuerpo = self._pedir(credencial, rut_empresa, periodo, libro, tipo, completo=True)
                for nivel in (cuerpo, cuerpo.get("data")):
                    if (isinstance(nivel, dict) and "respEstado" in nivel
                            and (nivel["respEstado"] is None or not _estado_sii_bien(nivel["respEstado"]))):
                        raise SiiNoDisponible("detalle RCV con un estado del SII que no es 0")
                detalle = _filas_rcv(cuerpo)
            vacio = vacio and not detalle  # antes de filtrar la forma «rcv_csv», que trae los otros tipos del mes
            if any(_es_rcv_csv(d) for d in detalle):
                # Forma «rcv_csv»: trae todos los tipos del mes aunque se pida uno. Se deja solo el tipo pedido y se
                # le agregan los nombres det*; un tipo ilegible rechaza el libro completo.
                forma_csv = True
                detalle = [_fila_det(d) if _es_rcv_csv(d) else d for d in detalle
                           if not _es_rcv_csv(d) or _entero_rcv(d.get("dte"), minimo=1) == tipo]
            if esperados is not None and len(detalle) != esperados:
                raise SiiNoDisponible("detalle RCV no coincide con la cantidad del resumen")
            inicio = len(docs)
            # Verificado con un caso real (08-11-2026): en el detalle del SII `detTipoDoc` viene en null; el tipo
            # es el que se consultó. Se completa aquí para que el parser no descarte las filas.
            for d in detalle:
                tipo_doc = tipo if d.get("detTipoDoc") is None else _entero_rcv(d["detTipoDoc"], minimo=1)
                if tipo_doc != tipo:
                    raise SiiNoDisponible("detalle RCV de un tipo distinto del solicitado")
                _entero_rcv(d.get("detNroDoc"), minimo=1)
                montos = _montos_rcv(d, "det")
                if (libro == "compras" and tipo_doc == 33 and "iva_uso_comun" in d
                        and montos.get("detIVAUsoComun", 0) > 0
                        and montos["detMntIVA"] + montos["detIVAUsoComun"] >
                        montos["detMntTotal"] - montos["detMntNeto"] - montos["detMntExe"]):
                    raise SiiNoDisponible("detalle RCV con IVA de uso común incompatible")
                docs.append({**montos, "detTipoDoc": tipo_doc})
            resumen = por_tipo.get(tipo)
            if resumen is not None:
                filas_tipo = docs[inicio:]
                campos = ["MntExe", "MntNeto", "MntIVA", "MntTotal"]
                if ("rsmnIVAUsoComun" in resumen
                        and all("detIVAUsoComun" in d and d["detIVAUsoComun"] is not None for d in filas_tipo)):
                    campos.append("IVAUsoComun")
                sin_anulados = [d for d in filas_tipo if str(d.get("detAnulado", "")).strip().upper() != "A"]
                def coincide(filas):
                    return all(sum(abs(d["det" + campo]) for d in filas) == abs(resumen["rsmn" + campo])
                               for campo in campos)
                if not (coincide(filas_tipo) or coincide(sin_anulados)):
                    raise SiiNoDisponible("detalle RCV no coincide con los montos del resumen")
        # La llave lleva a quien entra, como la del resumen: dos cuentas pueden registrar el mismo RUT de empresa y
        # sus corridas comparten este conector (revisión de Codex de lo integrado, hallazgo 17).
        llave = self._llave_resumen(credencial, rut_empresa, periodo, libro, "REGISTRO")
        with self._candado:
            if forma_csv:
                # La forma «rcv_csv» trae menos campos 2.0: si se entregara, los que ya están guardados (evento del
                # receptor, tipo de transacción, referencias) quedarían en blanco. El libro igual se carga.
                self._ultimo_detalle.pop(llave, None)
            else:
                self._ultimo_detalle[llave] = docs
        if forma_csv:
            log.warning("RCV: el detalle llegó con la forma «rcv_csv». El libro se carga igual, pero los campos 2.0 del "
                        "Registro no se tocan: revisa que SII_API_URL lleve «?formato=json&tipo=rcv»")
        if libro == "compras" and factor is None and (any(d.get("detIVAUsoComun") for d in docs)
                                                      or any(f.get("rsmnIVAUsoComun") for f in totales)):
            log.warning("RCV de compras con IVA de uso común y sin factor de proporcionalidad: el uso común no se "
                        "suma al crédito")
        # Solo se entrega un CSV cuando todas las consultas y filas del libro son válidas.
        if docs or totales:
            return a_csv(docs, libro, totales, factor)
        # Sin documentos: VACIO_CONFIRMADO solo si el proveedor respondió bien y confirmó la ausencia (el resumen sin
        # documentos ni montos o, sin resumen, `data: []` en cada tipo). Si no (p. ej. la forma «rcv_csv» trajo solo
        # documentos de otros tipos, o el resumen trae un monto sin documentos), None: no se sabe y no se borra nada.
        return VACIO_CONFIRMADO if vacio else None

    # ---- base de datos 2.0 (solo lectura). Mapeo PREPARADO y PENDIENTE DE CONFIRMAR CON EL PROVEEDOR.

    def detalle_rcv(self, cred: Credencial, rut_empresa: str, periodo: str, libro: str, estado: str = "REGISTRO"):
        """REGISTRO: el detalle que ya bajó `descargar` (los mismos campos det* del SII). Otras vistas (PENDIENTE,
        NO_INCLUIR, RECLAMADO): solo si SII_API_URL lleva «{estado}» y hay resumen configurado; si no, None.
        Pendiente de confirmar: que el proveedor acepte esos estados en la ruta y entregue los campos 2.0.
        Si el detalle llegó con la forma «rcv_csv» (SII_API_URL sin `tipo=rcv`), responde None: no se toca lo guardado.

        Si el resumen de la vista llega con un estado del SII que no es 0 (`respEstado.codRespuesta`), responde None y
        no pide el detalle: una respuesta incierta no se entrega como si fuera la vista (la regla de 1B.2, revisión de
        Opus del lote 1B). registros_sii.guardar_fuera_del_registro ya no borra lo que no vino, pero tampoco debe
        recibir datos de una lectura fallida. Basta el estado, venga el resumen vacío o con filas (igual que en
        `descargar` desde la revisión de Codex, hallazgo 2)."""
        if estado == "REGISTRO":
            llave = self._llave_resumen(cred, rut_empresa, periodo, libro, "REGISTRO")
            with self._candado:
                return self._ultimo_detalle.pop(llave, None)
        if "{estado}" not in self.url or not self.url_resumen:
            return None
        res = self.resumen(cred, rut_empresa, periodo, libro, estado=estado) or {}
        if _vista_con_estado_sii_malo(res, "el resumen de una vista fuera del Registro", "no se toca lo guardado"):
            return None
        docs = []
        for f in res.get("data") or []:
            if not (f["rsmnLink"] and f["rsmnTotDoc"]):
                continue
            tipo = f["rsmnTipoDocInteger"]
            detalle = self._pedir(cred, rut_empresa, periodo, libro, tipo, estado=estado)
            if any(_es_rcv_csv(d) for d in detalle):
                # El proveedor documenta que «rcv_csv» en JSON solo sirve para REGISTRO. Si igual llega aquí, no se
                # entrega: con esos nombres la base 2.0 saltaría todas las filas y borraría lo guardado de la vista.
                log.warning("RCV: una vista fuera del Registro llegó con la forma «rcv_csv»; no se toca lo guardado: "
                            "revisa que SII_API_URL lleve «?formato=json&tipo=rcv»")
                return None
            # Revisión de Codex de lo integrado, hallazgo 4. Lo que se entrega actualiza la vista guardada (sin borrar
            # lo que no vino): un detalle que no cuadra con la cantidad del resumen (un `data: []` con el SII fallando,
            # una página corta) es una lectura incierta y no se entrega. Y el tipo es el que se
            # consultó, como en `descargar`: el SII trae `detTipoDoc` en null y sin tipo la base 2.0 saltaba las filas.
            if len(detalle) != f["rsmnTotDoc"]:
                log.warning("RCV: el detalle de una vista fuera del Registro no coincide con la cantidad del resumen; "
                            "no se toca lo guardado")
                return None
            for d in detalle:
                tipo_doc = tipo if d.get("detTipoDoc") is None else _entero_rcv(d["detTipoDoc"], minimo=1)
                if tipo_doc != tipo:
                    log.warning("RCV: el detalle de una vista fuera del Registro trae un tipo distinto del pedido; no "
                                "se toca lo guardado")
                    return None
                docs.append({**d, "detTipoDoc": tipo_doc})
        return docs

    def resumen_rcv(self, cred: Credencial, rut_empresa: str, periodo: str):
        """getResumen de las vistas de compras (4) y de ventas, con el factor de proporcionalidad. None sin
        SII_API_URL_RESUMEN.

        También None si el resumen de alguna vista llega con un estado del SII que no es 0: esa lectura es incierta
        y con None se conserva el resumen guardado del período tal como estaba (revisión de Opus del lote 1B,
        hallazgo 1). registros_sii.guardar_resumen ya no deja en cero una vista que no llegó, pero tampoco mezcla
        vistas de una lectura fallida."""
        if not self.url_resumen:
            return None
        salida: dict = {"compras": {}, "ventas": {}}
        for libro, estados in (("compras", ("REGISTRO", "PENDIENTE", "NO_INCLUIR", "RECLAMADO")), ("ventas", ("REGISTRO",))):
            for estado in estados:
                res = self.resumen(cred, rut_empresa, periodo, libro, estado=estado) or {}
                if _vista_con_estado_sii_malo(res, "el resumen de una vista del RCV",
                                              "no se toca el resumen guardado del período"):
                    return None
                if libro == "compras" and estado == "REGISTRO":
                    salida["dcvFctProp"] = (res.get("dataCabecera") or {}).get("dcvFctProp")
                salida[libro][estado] = res.get("data") or []
        return salida

    def observados_rcv(self, cred: Credencial, rut_empresa: str, periodo: str):
        """getDetallesObs. None sin SII_API_URL_OBSERVADOS."""
        if not self.url_observados:
            return None
        cuerpo = self._pedir(cred, rut_empresa, periodo, "compras", plantilla=self.url_observados, completo=True)
        for nivel in (cuerpo, cuerpo.get("data")):
            if (isinstance(nivel, dict) and "respEstado" in nivel
                    and (nivel["respEstado"] is None or not _estado_sii_bien(nivel["respEstado"]))):
                return None
        return _filas_rcv(cuerpo)

    def _lectura_2_0(self, nombre: str, cred: Credencial, rut_empresa: str, periodo: str = ""):
        """Lecturas sin contrato publicado: se espera `{"data": ...}`. None si no hay URL configurada."""
        plantilla = self.urls_2_0.get(nombre)
        if not plantilla:
            return None
        cuerpo = self._pedir(cred, rut_empresa, periodo, "compras", plantilla=plantilla, completo=True)
        return cuerpo.get("data")

    def f29(self, cred: Credencial, rut_empresa: str, periodos: list[str]):
        """obtener_estados: data[] con periodo (número AAAAMM), declarado y estado (texto del SII: «Declaración sin
        observaciones.», «Periodo sin declaración.»). Según la documentación pública releída el 24-11-2026 esa consulta
        NO trae folio: sale de `f29/declaraciones/listado/{periodo}` (data[] con periodo, folio, rut, fecha, estado).

        - De quién son: obtener_estados no lleva el RUT de la empresa (ni en la dirección ni en el cuerpo): entrega los
          F29 de QUIEN ENTRA. Por eso solo se pide cuando quien entra es la propia empresa (`_entra_la_empresa`). Con el
          Mandatario Digital serían los de Kickoff, y con una persona autorizada que entra con su propio RUT serían los
          suyos: en los dos casos no se pide nada y se responde None (no se toca lo guardado), venga la forma que venga.
        - Si la fila ya trae `folio` (la forma que el conector entendía), se usa ese y no se pide el listado.
        - Si no lo trae, el mes no viene marcado `declarado: false` y hay SII_API_URL_F29_LISTADO, se pide el listado
          del mes; el folio se toma solo si hay uno solo (con varias declaraciones en el mes no se adivina cuál vale).
          Si una declaración del mes trae un `rut` que no es el de la empresa, no se toma su folio.
        - Con folio y SII_API_URL_F29_DETALLE se pide el detalle (folio, periodo, fecha_hora, estado, historial[] con
          fecha y descripción): el historial queda como `eventos` y su estado como `estado_detalle`. El estado del
          detalle documentado es «Vigente», que no es uno de los 5 de la Consulta Integral: por eso NO reemplaza al de
          obtener_estados (registros_sii.normalizar_f29 lo usa solo si el del mes no se reconoce).
        - Si el listado o el detalle fallan («SII no disponible» o «sin permiso», p. ej. un 403), se deja de pedirlos
          en esta pasada y se entregan igual los estados: un extra no hace perder lo que ya llegó. El registro dice
          cuál falló y con qué frase fija («F29: falló el listado (HTTP 404)…»). Una clave rechazada sí corta todo.
          Con un 402/429 del proveedor o su freno (ProveedorSinCupo), los estados se entregan dentro de un
          ProveedorSinCupoParcial (en `parcial`): la sincronización los guarda igual y no pide las demás lecturas
          extra de la empresa (sincronizar_sii._Extras).
        - Si responden pero sin lo que se buscaba (el listado sin el folio de un mes declarado, con otra forma o con
          otro RUT; el detalle con otra forma), queda un aviso de frase fija y ese mes no pisa lo guardado.
        - Los meses que quedaron sin leer salen marcados `extras_sin_leer`, para que al guardar no se borren el folio
          ni el historial que ya estaban guardados (registros_sii.guardar_f29).

        PENDIENTE DE CONFIRMAR con una respuesta real: los nombres (salen de ejemplos de un esquema abierto), si el
        listado quiere el período con guion (su ejemplo es «2025-01»; aquí viaja AAAAMM), cómo se distingue la
        declaración vigente cuando hay varias y qué `rut` trae el listado (el del contribuyente, se supone). Las
        observaciones del F29 no aparecen en la documentación revisada."""
        if cred.via != "clave" or not self.urls_2_0.get("f29"):
            return None
        if not _entra_la_empresa(cred, rut_empresa):
            log.info("F29: se entró al SII con un RUT distinto al de la empresa y obtener_estados entrega los de quien "
                     "entra: no se pide")
            return None
        filas = self._lectura_2_0("f29", cred, rut_empresa)
        if not isinstance(filas, list):
            return None
        pedidos = {p.replace("-", "") for p in periodos}
        elegidas = [dict(f) for f in filas
                    if isinstance(f, dict) and str(f.get("periodo") or "").replace("-", "") in pedidos]
        salida, extras, avisos, sin_cupo = [], True, [], None
        for x in elegidas:
            aviso = "sin_leer"
            if extras:
                try:
                    aviso = self._folio_y_detalle_f29(cred, rut_empresa, x)
                except _ExtraF29NoLeido as falla:
                    extras = False
                    if falla.sin_cupo:
                        sin_cupo = falla.motivo
                    log.warning("F29: falló el %s (%s); se entregan solo los estados", falla.consulta, falla.motivo)
            if aviso:
                x["extras_sin_leer"] = True  # el folio o el historial no se alcanzaron a leer: no es que no existan
                if aviso in _AVISOS_F29 and aviso not in avisos:
                    avisos.append(aviso)
            salida.append(x)
        for aviso in avisos:
            log.warning(_AVISOS_F29[aviso])
        if sin_cupo is not None:
            # los estados van igual, pero la sincronización tiene que saber del 402/429 para cortar los demás extras
            raise ProveedorSinCupoParcial(sin_cupo, salida)
        return salida

    def _extra_f29(self, consulta: str, cred: Credencial, rut_empresa: str, periodo: str, plantilla: str):
        """El `data` del listado o del detalle de un F29. Una falla (SII no disponible o sin permiso) sale como
        _ExtraF29NoLeido con el nombre de la consulta, su frase fija y si fue un 402/429 o el freno; una clave
        rechazada sale tal cual."""
        try:
            return self._pedir(cred, rut_empresa, periodo, "compras", completo=True, plantilla=plantilla).get("data")
        except (SiiNoDisponible, SinPermiso) as error:
            raise _ExtraF29NoLeido(consulta, motivo_registrable(error), isinstance(error, ProveedorSinCupo)) from None

    def _folio_y_detalle_f29(self, cred: Credencial, rut_empresa: str, x: dict) -> str | None:
        """Completa la fila `x` de un mes: el folio (desde el listado, si la fila no lo trae) y el detalle. Devuelve
        None si quedó completa (o no había nada que buscar) y, si no, la clave del aviso de _AVISOS_F29.
        En la dirección del listado, `{periodo}` viaja como AAAAMM. Si el proveedor lo quiere con guion (su ejemplo es
        «2025-01»), basta escribir la variable con `{anio}-{mes}` en vez de `{periodo}`: no hay que tocar el programa."""
        folio = x.get("folio")
        if not folio and x.get("declarado") is not False and self.urls_2_0.get("f29_listado"):
            p = str(x.get("periodo") or "").replace("-", "")
            plantilla = self.urls_2_0["f29_listado"].replace("{anio}", p[:4]).replace("{mes}", p[4:6])
            lista = self._extra_f29("listado", cred, rut_empresa, p, plantilla)
            if not isinstance(lista, list):
                return "listado_forma"
            del_mes = [d for d in lista if isinstance(d, dict) and d.get("folio")
                       and str(d.get("periodo") or "").replace("-", "") == p]
            if any(d.get("rut") is not None and not _es_rut_de(d["rut"], None, rut_empresa) for d in del_mes):
                return "listado_otro_rut"
            folios = {str(d["folio"]) for d in del_mes}
            if not folios:
                return "listado_sin_folio"
            if len(folios) > 1:
                return None  # varias declaraciones en el mes: no se adivina cuál vale (el folio queda en blanco)
            folio = x["folio"] = folios.pop()
        if not folio or not self.urls_2_0.get("f29_detalle") or not _FOLIO_F29.fullmatch(str(folio)):
            return None
        det = self._extra_f29("detalle", cred, rut_empresa, "",
                              self.urls_2_0["f29_detalle"].replace("{folio}", str(folio)))
        if not isinstance(det, dict):
            return "detalle_forma"
        x["eventos"] = det.get("historial") or []
        x["estado_detalle"] = det.get("estado")
        return None

    def giros(self, cred: Credencial, rut_empresa: str):
        return self._lectura_2_0("giros", cred, rut_empresa)

    def anotaciones(self, cred: Credencial, rut_empresa: str):
        """Vienen dentro de las alertas de MiSII (`data.anotaciones`, vigentes y con la acción requerida). Campos de la
        documentación pública (releída el 24-11-2026; salen de un ejemplo, sin respuesta real vista): `codigo`,
        `cantidad`, `fecha_activacion`, `descripcion` y `accion`. Se siguen aceptando los nombres anteriores
        (`anotacion`, `descripcion_anotacion`, `nombre`, `fecha`, `efectos`, `accion_requerida`). Con la forma
        documentada, el nombre de la anotación queda con su código tal como llega (ej. «50»).

        - La consulta entrega las alertas de QUIEN ENTRA a MiSII (la dirección no lleva el RUT de la empresa). Por eso
          solo se pide cuando quien entra es la propia empresa (`_entra_la_empresa`). Con el Mandatario Digital serían
          las de Kickoff, y con una persona autorizada que entra con su propio RUT serían las suyas: en los dos casos no
          se pide nada y se responde None (no se toca lo guardado), venga la forma que venga.
        - Si llegan anotaciones y ninguna trae un nombre que se reconozca, la forma es otra: None y un aviso, para no
          borrar las que ya están guardadas."""
        if cred.via != "clave" or not self.urls_2_0.get("alertas_misii"):
            return None
        if not _entra_la_empresa(cred, rut_empresa):
            log.info("Anotaciones: se entró al SII con un RUT distinto al de la empresa y MiSII entrega las de quien "
                     "entra: no se piden")
            return None
        data = self._lectura_2_0("alertas_misii", cred, rut_empresa)
        if not isinstance(data, dict) or not isinstance(data.get("anotaciones"), list):
            return None
        salida = []
        for a in data["anotaciones"]:
            if isinstance(a, dict):
                salida.append({"anotacion": (a.get("anotacion") or a.get("descripcion_anotacion") or a.get("nombre")
                                             or a.get("codigo")),
                               "cantidad": a.get("cantidad"),
                               "fecha_activacion": a.get("fecha_activacion") or a.get("fecha"),
                               "descripcion": a.get("descripcion") or a.get("efectos"),
                               "accion_requerida": a.get("accion_requerida") or a.get("accion")})
        if data["anotaciones"] and not any(s["anotacion"] for s in salida):
            log.warning("Anotaciones del SII con una forma que no se reconoce: no se toca lo guardado")
            return None
        return salida

    def cumplimiento(self, cred: Credencial, rut_empresa: str):
        return self._lectura_2_0("cumplimiento", cred, rut_empresa)

    def contribuyente(self, cred: Credencial, rut_empresa: str):
        """misii/contribuyente/datos. Forma de la documentación pública (releída el 24-11-2026; sale de un ejemplo
        generado, sin respuesta real vista): `data.datos` con `contribuyente` (rut, dv, razonSocial, fechaConstitucion,
        fechaInicioActividades), `direcciones[]` (codigo, tipoDomicilioDescripcion, calle, numero, bloque,
        departamento, villaPoblacion, comunaDescripcion, ciudad) y `atributos[]` (descAtrCodigo, fechaInicio); y, al
        lado de `datos`, `data.actividades_economicas[]` (codigo, descripcion, categoriaTributaria, afectoIva,
        fechaInicio). Otros bloques no se guardan (representantes, socios, timbrajes).

        Cada bloque se busca primero donde el conector ya lo buscaba (`data.<bloque>`, nombres con guion bajo) y, si no
        está, en `data.datos.<bloque>`; los nombres documentados se aceptan después de los anteriores.

        De quién son los datos: la consulta entrega los de QUIEN ENTRA a MiSII (la dirección no lleva el RUT de la
        empresa). Por eso: con el Mandatario Digital no se pide (None); si se entra con un RUT distinto al de la empresa
        (una persona autorizada con su propia clave) tampoco se pide (None); y si la respuesta trae un `rut` del
        contribuyente (con su `dv` aparte, pegado o sin él) que no es el de la empresa, o que no se entiende, se
        responde None y no se guarda nada.

        PENDIENTE DE CONFIRMAR con una respuesta real: el régimen y la categoría tributaria de cabecera (no aparecen),
        la fecha «desde» de cada dirección (`fechaModiRegistro` es fecha de modificación: no se usa), si los atributos
        con `fechaTermino` o `eliminado` se descartan, y qué significa `data.datos.codigoError`."""
        if cred.via != "clave" or not self.urls_2_0.get("contribuyente"):
            return None
        if not _entra_la_empresa(cred, rut_empresa):
            log.info("Datos del contribuyente: se entró al SII con un RUT distinto al de la empresa y MiSII entrega los "
                     "de quien entra: no se piden")
            return None
        data = self._lectura_2_0("contribuyente", cred, rut_empresa)
        if not isinstance(data, dict):
            return None
        datos = data.get("datos") if isinstance(data.get("datos"), dict) else {}
        bloque = lambda k: data[k] if data.get(k) is not None else datos.get(k)  # noqa: E731
        c = bloque("contribuyente") if isinstance(bloque("contribuyente"), dict) else {}
        if c.get("rut") is not None and not _es_rut_de(c["rut"], c.get("dv"), rut_empresa):
            log.warning("Datos del contribuyente: la respuesta no es del RUT de la empresa; no se guarda nada")
            return None
        lista = lambda k: [x for x in bloque(k) if isinstance(x, dict)] if isinstance(bloque(k), list) else []  # noqa: E731
        afecta = lambda a: a.get("afecta_iva") if a.get("afecta_iva") is not None else a.get("afectoIva")  # noqa: E731

        def direccion(d: dict):
            partes = [str(d[k]).strip() for k in ("calle", "numero", "bloque", "departamento", "villaPoblacion",
                                                  "comunaDescripcion", "ciudad")
                      if isinstance(d.get(k), (str, int)) and not isinstance(d.get(k), bool) and str(d[k]).strip()]
            return d.get("direccion") or " ".join(partes) or None

        return {"razon_social": c.get("razon_social") or c.get("razonSocial"), "regimen": c.get("regimen"),
                "categoria_tributaria": c.get("categoria_tributaria"),
                "fecha_constitucion": c.get("fecha_constitucion") or c.get("fechaConstitucion"),
                "inicio_actividades": (c.get("inicio_actividades") or c.get("fecha_inicio_actividades")
                                       or c.get("fechaInicioActividades")),
                "actividades": [{"codigo": a.get("codigo"), "descripcion": a.get("descripcion") or a.get("glosa"),
                                 "categoria": a.get("categoria") or a.get("categoriaTributaria"),
                                 "afecta_iva": afecta(a),
                                 "desde": a.get("desde") or a.get("fecha") or a.get("fechaInicio")}
                                for a in lista("actividades_economicas")],
                "sucursales": [{"codigo": d.get("codigo"), "tipo": d.get("tipo") or d.get("tipoDomicilioDescripcion"),
                                "direccion": direccion(d), "desde": d.get("desde") or d.get("fecha")}
                               for d in lista("direcciones")],
                "caracteristicas": [{"descripcion": a.get("descripcion") or a.get("glosa") or a.get("descAtrCodigo"),
                                     "desde": a.get("desde") or a.get("fecha") or a.get("fechaInicio")}
                                    for a in lista("atributos")]}

    def empresas_autorizadas(self, cred: Credencial, rut_empresa: str):
        """Las empresas en que QUIEN ENTRA es usuario autorizado del SII (la consulta no lleva el RUT de la empresa).
        Solo se pide si quien entra es la propia empresa (`_entra_la_empresa`): con la clave de un tercero (p. ej. su
        contador) serían las empresas de ese tercero y con el Mandatario Digital, las de todos los clientes de Kickoff.
        En esos casos no se pide nada y se responde None (no se toca lo guardado). La sincronización también lo revisa
        antes de pedirla: defensa doble (lote 1A.7)."""
        if not self.urls_2_0.get("empresas_autorizadas"):
            return None
        if not _entra_la_empresa(cred, rut_empresa):
            log.info("Empresas autorizadas: se entró al SII con un RUT distinto al de la empresa y la consulta entrega "
                     "las de quien entra: no se piden")
            return None
        return self._lectura_2_0("empresas_autorizadas", cred, rut_empresa)

    def alertas(self, cred: Credencial, rut_empresa: str, periodo: str) -> dict | None:
        """Compras pendientes de acuse (entran solas al registro a los 8 días) y facturas observadas (proveedores con
        problemas ante el SII). None si el proveedor no tiene esas consultas configuradas. El IVA de las notas de
        crédito (rcv.TIPOS_RESTA) resta, como en el libro: una factura y su nota de crédito por lo mismo dan 0. Los
        documentos se cuentan todos.

        Si el resumen de las pendientes llega con un estado del SII que no es 0, no se informan pendientes: no se sabe
        cuántas hay, y «0» diría que no hay ninguna (revisión de Opus del lote 1B, hallazgo 1)."""
        observados = self.observados_rcv(cred, rut_empresa, periodo)
        return self.alertas_con_observados(cred, rut_empresa, periodo, observados)

    def alertas_con_observados(self, cred, rut_empresa, periodo, observados):
        if not self.url_resumen and not self.url_observados:
            return None
        r: dict = {}
        if self.url_resumen:
            res = self.resumen(cred, rut_empresa, periodo, "compras", estado="PENDIENTE") or {}
            if not _vista_con_estado_sii_malo(res, "el resumen de las compras pendientes",
                                              "las alertas no informan pendientes"):
                filas = res.get("data") or []
                r["pendientes"] = {"documentos": sum(int(f.get("rsmnTotDoc") or 0) for f in filas),
                                   "iva": sum(_signo_rcv(f.get("rsmnTipoDocInteger"))
                                              * abs(int(f.get("rsmnMntIVA") or 0)) for f in filas)}
        if observados is not None:
            aviso = {"documentos": len(observados)}
            try:
                aviso["iva"] = sum(_signo_rcv(_entero_rcv(d.get("detTipoDoc"), minimo=1))
                                  * abs(_entero_rcv(d.get("detMntIVA"))) for d in observados)
            except SiiNoDisponible:
                pass  # se conoce el número de documentos, pero no su IVA neto
            r["observados"] = aviso
        return r


    def situacion(self, cred: Credencial, rut_empresa: str) -> dict | None:
        """Estado de los F29 y de las declaraciones juradas (lo que Cenit llama «Resumen tributario»). None si el
        proveedor no lo ofrece todavía (SII_API_URL_SITUACION vacía): la pantalla esconde la sección.

        El contrato con el proveedor NO está confirmado (docs/SINCRONIZACION-SII.md): se espera una respuesta
        `data` con `f29: [{periodo: "AAAA-MM", estado}]` y `dj: [{nombre, anio, estado}]`. `normalizar_situacion`
        acepta variantes razonables y descarta cualquier otra cosa, para que un cambio del proveedor nunca muestre
        datos equivocados: ante la duda, no se muestra nada."""
        if not self.url_situacion:
            return None
        cuerpo = self._pedir(cred, rut_empresa, "", "compras", plantilla=self.url_situacion, completo=True)
        return normalizar_situacion((cuerpo or {}).get("data") or cuerpo)


ESTADOS_F29 = {"declarado": "declarado", "pagado": "declarado", "vigente": "declarado", "vencido": "vencido",
               "no_declarado": "vencido", "objetado": "objetado", "observado": "objetado", "pendiente": "pendiente",
               "en_plazo": "pendiente", "no_requerido": "no_requerido", "sin_movimiento": "no_requerido"}
ESTADOS_DJ = {"declarada": "declarada", "declarado": "declarada", "no_declarada": "no_declarada",
              "no_declarado": "no_declarada", "observada": "observada", "observado": "observada", "vencida": "no_declarada"}


def normalizar_situacion(d) -> dict | None:
    """Deja solo lo conocido: períodos y estados de los F29 y las DJ, y los avisos del SII como texto plano y corto
    (sin HTML), con su monto solo si viene como número. Los avisos traen textos y montos del SII: por eso la
    situación se guarda dentro del sobre cifrado del estado. None si no hay nada que mostrar."""
    import re

    if not isinstance(d, dict):
        return None
    f29, dj = [], []
    for x in d.get("f29") or []:
        if not isinstance(x, dict):
            continue
        p = str(x.get("periodo") or "").strip()
        m = re.fullmatch(r"(\d{4})-?(\d{2})", p)
        estado = ESTADOS_F29.get(str(x.get("estado") or "").strip().lower().replace(" ", "_"))
        if m and estado and 1 <= int(m.group(2)) <= 12:
            f29.append({"periodo": f"{m.group(1)}-{m.group(2)}", "estado": estado})
    for x in d.get("dj") or []:
        if not isinstance(x, dict):
            continue
        nombre = re.sub(r"[^\w\s.-]", "", str(x.get("nombre") or "")).strip()[:40]
        estado = ESTADOS_DJ.get(str(x.get("estado") or "").strip().lower().replace(" ", "_"))
        anio = str(x.get("anio") or "").strip()
        if nombre and estado and re.fullmatch(r"\d{4}", anio):
            dj.append({"nombre": nombre, "anio": anio, "estado": estado})
    # Avisos del SII: multas y giros, anotaciones, notificaciones, infracciones. Texto plano y corto, sin HTML;
    # el monto solo si viene como número.
    avisos = []
    for x in d.get("avisos") or d.get("alertas") or []:
        if not isinstance(x, dict):
            continue
        tipo = TIPOS_AVISO.get(str(x.get("tipo") or "").strip().lower().replace(" ", "_"))
        texto = re.sub(r"<[^>]*>", "", str(x.get("detalle") or x.get("texto") or x.get("glosa") or "")).strip()
        texto = re.sub(r"\s+", " ", texto)[:200]
        fecha = str(x.get("fecha") or "").strip()[:10]
        if not tipo or not texto:
            continue
        aviso = {"tipo": tipo, "texto": texto}
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4}", fecha):
            aviso["fecha"] = fecha
        monto = x.get("monto")
        if isinstance(monto, (int, float)) and monto > 0:
            aviso["monto"] = int(monto)
        avisos.append(aviso)
    if not f29 and not dj and not avisos:
        return None
    f29.sort(key=lambda x: x["periodo"], reverse=True)
    return {"f29": f29[:60], "dj": dj[:40], "avisos": avisos[:30]}


TIPOS_AVISO = {"multa": "multa", "giro": "multa", "giros": "multa", "infraccion": "infraccion", "infracción": "infraccion",
               "anotacion": "anotacion", "anotación": "anotacion", "notificacion": "notificacion",
               "notificación": "notificacion", "citacion": "notificacion", "citación": "notificacion",
               "mensaje": "notificacion", "alerta": "notificacion", "bloqueo": "anotacion"}


def factor_proporcionalidad(valor) -> Decimal | None:
    """El factor de proporcionalidad del IVA de uso común (dcvFctProp), de 0 a 1:
    - un número (int o float, no un booleano) se usa tal cual (0.6);
    - un texto con coma, como lo muestra sii.cl (« 1,0000», «0,6000»): los puntos son de miles y la coma es decimal;
    - un texto sin coma («0.6000», «1»): se lee como Decimal, con el punto decimal.
    None si no viene, no se entiende o queda fuera de [0, 1]: entonces el IVA de uso común no se suma (mejor un
    crédito de menos que uno de más). Antes «0.6000» y 0.6 se leían como 6000 y 6, se descartaban y el uso común se
    perdía sin aviso (auditoría del 26-11-2026)."""
    if isinstance(valor, bool):
        return None
    if isinstance(valor, (int, float, Decimal)):
        d = Decimal(str(valor))
        return d if d.is_finite() and 0 <= d <= 1 else None
    if not isinstance(valor, str):
        return None
    texto = valor.strip()
    if "," in texto:
        texto = texto.replace(".", "").replace(",", ".")
    if re.fullmatch(r"[0-9]+(\.[0-9]+)?", texto) is None:
        return None
    d = Decimal(texto)
    return d if 0 <= d <= 1 else None


NOMBRES_TOTALES = {35: "Boletas del mes", 38: "Boletas exentas del mes", 39: "Boletas electrónicas del mes",
                   41: "Boletas exentas electrónicas del mes", 48: "Pagos electrónicos (tarjetas) del mes"}
FOLIO_TOTAL = "TOTAL MES"


def _uso_comun_por_linea(usos: list[tuple[int, int]], factor, llaves: list[str] | None = None) -> list[int]:
    """Lo que suma al crédito cada línea de compras por IVA de uso común, sin signo (como va en el CSV: el signo lo
    pone rcv.leer según el tipo). `usos`: (signo, monto de uso común) de cada línea, en el orden del CSV. `llaves`: una
    identidad estable de cada línea (tipo, folio y RUT), para los empates.

    - El total del mes se calcula UNA vez: (Σ signo × |uso común|) × factor, con Decimal y ROUND_HALF_UP (la mitad se
      aleja del cero: 2,5 da 3; un mes que neto resta, −2,5 da −3).
    - Ese total se reparte entre las líneas por el mayor resto: cada una recibe la parte entera hacia abajo de su uso
      común × factor y las unidades que faltan para llegar al total van a las de mayor fracción. Si empatan, a la de
      menor llave (y, a igual llave, a la que va primero): así el peso no cambia de documento si el proveedor entrega
      los mismos documentos en otro orden (revisión de Codex de lo integrado, hallazgo 22). La suma de las líneas da el
      total del mes y cada una queda a menos de un peso de su parte exacta.

    Por qué repartir y no agregar una línea de ajuste (lote 1B.4, decidido por Opus): esa línea sería un documento que
    no existe en el SII. Cambiaría la cantidad de líneas del CSV, contaría como un documento más en el libro de compras
    y en el cierre, entraría a los asientos y necesitaría un texto nuevo a la vista de la persona. Repartir da el mismo
    total sin nada de eso. Frente a lo de antes (redondeo documento por documento, con la mitad al par) el crédito de un
    mes con uso común puede moverse unos pesos: la primera pasada después del cambio vuelve a cargar esos libros
    (riesgo 10 del plan)."""
    f = Decimal(str(factor))
    with localcontext() as contexto:
        # Suficientes cifras para el producto y la suma del mes, incluso al borde de medio peso.
        contexto.prec = max(contexto.prec, len(f.as_tuple().digits) + len(str(sum(abs(m) for _, m in usos))) + 2)
        exactos = [Decimal(signo * abs(monto)) * f for signo, monto in usos]
        total = sum(exactos, Decimal(0)).quantize(Decimal(1), rounding=ROUND_HALF_UP)
        partes = [e.to_integral_value(rounding=ROUND_FLOOR) for e in exactos]
        faltan = int(total - sum(partes, Decimal(0)))  # entre 0 y las líneas con fracción: nunca hace falta restar
        llaves = llaves or [""] * len(exactos)
        for k in sorted(range(len(exactos)), key=lambda k: (partes[k] - exactos[k], llaves[k], k))[:faltan]:
            partes[k] += 1
        return [abs(int(p)) for p in partes]


def a_csv(docs: list[dict], libro: str, totales: list[dict] | None = None, factor: Decimal | float | None = None) -> bytes:
    """Convierte los documentos JSON (nombres de campo del RCV del SII) al CSV de «Descargar detalles», para que
    pasen por el mismo parser que la subida manual.

    - Compras: el crédito de cada línea es su IVA recuperable más su parte del IVA de uso común del mes × factor de
      proporcionalidad, redondeado una sola vez para el mes (`_uso_comun_por_linea`). Si el factor no se conoce, el
      uso común no se suma.
    - `totales`: filas del resumen sin detalle por documento (boletas, comprobantes de pago electrónico): entran
      como una línea «TOTAL MES» por tipo, para que el débito del mes salga completo."""
    import csv
    import io

    totales = totales or []
    usos = None
    if libro == "compras" and factor is not None:
        usos = _uso_comun_por_linea(
            [(_signo_rcv(d.get("detTipoDoc")), int(d.get("detIVAUsoComun") or 0)) for d in docs]
            + [(_signo_rcv(f.get("rsmnTipoDocInteger")), int(f.get("rsmnIVAUsoComun") or 0)) for f in totales], factor,
            [f"{d.get('detTipoDoc')}|{d.get('detNroDoc')}|{d.get('detRutDoc')}-{d.get('detDvDoc')}" for d in docs]
            + [f"{f.get('rsmnTipoDocInteger')}|{FOLIO_TOTAL}" for f in totales])
    salida = io.StringIO()
    w = csv.writer(salida, delimiter=";")
    contraparte = "RUT Proveedor" if libro == "compras" else "Rut cliente"
    iva = "Monto IVA Recuperable" if libro == "compras" else "Monto IVA"
    w.writerow(["Nro", "Tipo Doc", contraparte, "Razon Social", "Folio", "Fecha Docto", "Monto Exento", "Monto Neto",
                iva, "Monto total"])
    i = 0
    for i, d in enumerate(docs, 1):
        rut = f"{d.get('detRutDoc', '')}-{d.get('detDvDoc', '')}".strip("-")
        credito = int(d.get("detMntIVA") or 0)
        if usos is not None:
            credito = abs(credito) + usos[i - 1]  # sin signo, como rcv.leer lee los montos
        w.writerow([i, d.get("detTipoDoc", ""), rut, d.get("detRznSoc", ""), d.get("detNroDoc", ""),
                    d.get("detFchDoc", ""), d.get("detMntExe") or 0, d.get("detMntNeto") or 0, credito,
                    d.get("detMntTotal") or 0])
    for j, f in enumerate(totales, i + 1):
        tipo = int(f.get("rsmnTipoDocInteger") or 0)
        credito = int(f.get("rsmnMntIVA") or 0)
        if usos is not None:
            credito = abs(credito) + usos[j - 1]
        w.writerow([j, tipo, "", NOMBRES_TOTALES.get(tipo, f"Total del mes (tipo {tipo})"), FOLIO_TOTAL, "",
                    f.get("rsmnMntExe") or 0, f.get("rsmnMntNeto") or 0, credito, f.get("rsmnMntTotal") or 0])
    return salida.getvalue().encode("utf-8")


def obtener() -> ConectorSII:
    """El conector de SII_CONECTOR. Lo llama el trabajo al partir: una configuración que no sirve lo detiene ahí.
    - api exige SII_API_URL_RESUMEN: sin el resumen no se piden boletas ni importaciones (DIN), no llega el factor de
      proporcionalidad y un detalle repetido no se puede detectar; la empresa quedaba «ok» con el libro incompleto.
    - simulado entrega respuestas de prueba: con ENTORNO=produccion solo parte con SII_SIMULADO_PERMITIDO=1 (el
      servicio kickoffiva-v3 la lleva en su archivo de variables)."""
    tipo = os.environ.get("SII_CONECTOR", "ninguno").strip().lower()
    if tipo == "simulado":
        permitido = simulado_permitido()  # un valor que no es 0 ni 1 no deja partir, en cualquier entorno
        from .. import config as configuracion  # tardío: este módulo no lee la configuración al importarse

        if configuracion.config.produccion and not permitido:
            raise RuntimeError("SII_CONECTOR=simulado con ENTORNO=produccion exige SII_SIMULADO_PERMITIDO=1: son "
                               "respuestas de prueba, no del SII.")
        return ConectorSimulado(directorio=os.environ.get("SII_SIMULADO_DIR") or None)
    if tipo == "api":
        if not os.environ.get("SII_API_URL_RESUMEN", "").strip():
            raise RuntimeError("SII_CONECTOR=api exige SII_API_URL_RESUMEN: sin el resumen no entran las boletas, las "
                               "importaciones ni el factor de proporcionalidad.")
        return ConectorApi(os.environ.get("SII_API_URL", "").strip(), os.environ.get("SII_API_TOKEN", "").strip(),
                           url_resumen=os.environ.get("SII_API_URL_RESUMEN", "").strip(),
                           url_observados=os.environ.get("SII_API_URL_OBSERVADOS", "").strip(),
                           url_situacion=os.environ.get("SII_API_URL_SITUACION", "").strip(),
                           urls_2_0={k: os.environ.get(v, "").strip() for k, v in ConectorApi.URLS_2_0.items()},
                           exigir_proxy=os.environ.get("SII_API_EXIGIR_PROXY", "0").strip() == "1",
                           # Por omisión sí (la documentación del proveedor no lleva estado en las rutas de ventas).
                           # Solo SII_API_VENTAS_SIN_ESTADO=0 vuelve a la forma anterior (ventas con «/{estado}»).
                           ventas_sin_estado=os.environ.get("SII_API_VENTAS_SIN_ESTADO", "1").strip() != "0")
    if tipo in ("", "ninguno"):
        return ConectorNinguno()
    raise RuntimeError(f"SII_CONECTOR desconocido: {tipo!r} (usa api, simulado o ninguno)")


# ---------------------------------------------------------------- nombres compartidos de la Etapa 1 (tarea 0.4)
# Van al final a propósito: así no se corren los números de línea de este archivo que cita el plan
# (PLAN-BASE-SII-2026-11-26.md). Aquí solo se declaran; los usan el conector (lote 1B) y la sincronización (lote 1A).


class _Vacio:
    """Tipo del centinela VACIO_CONFIRMADO. Hay uno solo: crear otro, copiarlo o serializarlo devuelve el mismo, así
    que se pregunta siempre con `is VACIO_CONFIRMADO`."""

    __slots__ = ()
    _unico: _Vacio | None = None

    def __new__(cls):
        if cls._unico is None:
            cls._unico = super().__new__(cls)
        return cls._unico

    def __bool__(self) -> bool:
        # Falso a propósito: el código que todavía pregunta `if not contenido` (sincronizar_sii._bajar) lo trata igual
        # que a None, o sea, no borra nada. Solo quien compara con `is VACIO_CONFIRMADO` puede vaciar un libro.
        return False

    def __repr__(self) -> str:
        return "VACIO_CONFIRMADO"

    def __reduce__(self) -> str:
        return "VACIO_CONFIRMADO"  # copy y pickle entregan el mismo objeto de este módulo


# Lo que devuelve `descargar()` cuando el proveedor respondió bien y confirmó que el libro de ese período no tiene
# documentos: `data: []` en todos los tipos que se consultaron (lote 1B.2). Solo con él la sincronización puede dejar
# el libro guardado en cero (lote 1A.5, con su regla «todo vacío no borra»). None sigue significando «sin respuesta»:
# no se sabe si hay documentos (el simulado sin archivo, un conector que no lo distingue) y no se borra nada.
VACIO_CONFIRMADO = _Vacio()


class RcvSobreLimite(SiiNoDisponible):
    """Un tipo de documento trae más de 1.000 en el mes (ConectorApi.MAX_DOCUMENTOS_SINCRONO) y el conector
    no tiene un adaptador asíncrono. Hereda de SiiNoDisponible, así que donde todavía
    no se captura aparte se ve igual que hoy («SII no disponible»); pero reintentar no sirve, y la sincronización lo
    captura ANTES que SiiNoDisponible (lote 1A.4). Sin argumento, `str(error)` es MOTIVO, una frase de _MOTIVOS_FIJOS:
    motivo_registrable la deja pasar al registro."""

    MOTIVO = "RCV sobre 1.000 documentos: falta la consulta asíncrona"

    def __init__(self, motivo: str = MOTIVO):
        super().__init__(motivo)


class RcvAsincronoPendiente(RcvSobreLimite):
    """Contrato 0.5: el flujo asíncrono RCV sigue «pendiente» después de todas sus pausas (lo lanza el lote 1B,
    arreglo A4, en lugar del SiiNoDisponible de `_detalle_asincrono`). Hereda de RcvSobreLimite: la sincronización,
    que captura solo RcvSobreLimite (lote 1A.4), lo saca igual de la cola de 15 minutos. Sin argumento, `str(error)`
    es MOTIVO, una frase de _MOTIVOS_FIJOS. Guardar la referencia para retomarla queda para después de la prueba real."""

    MOTIVO = "consulta asíncrona RCV sigue pendiente"

    def __init__(self, motivo: str = MOTIVO):
        super().__init__(motivo)


# Evento de auditoría del corte del mandatario (lote 1A.3): el SII rechazó la clave del Mandatario Digital de Kickoff
# (ClaveInvalida por la vía «mandatario»). El detalle lleva SOLO {DETALLE_HUELLA_CREDENCIAL: huella_credencial(cred)}:
# ni RUT, ni clave, ni empresa. Cada proceso de la sincronización lee los cortes vigentes la primera vez que va a usar la
# credencial (sincronizar_sii.marcas_vigentes, no en comprobar_arranque): si su huella coincide con un corte que no se
# levantó, la vía del mandatario no se usa. Cambiar la clave en Secret Manager cambia la huella y la marca deja de
# coincidir; si no, se levanta con `python -m app.admin levantar-mandatario ID` (agrega sii_mandatario_levantado y
# levanta juntos todos los cortes vigentes de la misma credencial). detalle_auditoria (app/seguridad.py,
# CLAVES_POR_EVENTO) admite esa clave, con 64 caracteres hexadecimales, solo en este evento (contrato 0.5).
EVENTO_MANDATARIO_BLOQUEADO = "sii_mandatario_bloqueado"
DETALLE_HUELLA_CREDENCIAL = "credencial"
CONTEXTO_HUELLA_CREDENCIAL = "sii_credencial"


def huella_credencial(cred: Credencial) -> str:
    """Huella HMAC-SHA256 con LLAVE_HMAC (la de todas las huellas, `cifrador().indice`) de la vía, el RUT y la clave
    de quien entra: 64 caracteres hexadecimales. Sin la llave no lleva de vuelta al RUT ni a la clave, y como incluye
    la clave no se puede adivinar probando RUT. Es la misma mientras no cambie ninguno de los tres; si se rota
    LLAVE_HMAC, cambia y la marca deja de coincidir. Lanza ValueError, sin el valor, si la vía o el RUT traen «|»: la
    clave va al final y puede traer cualquier carácter."""
    if cred.via == "mandatario" and cred.version_secreto is not None:
        from .secreto_mandatario import huella_version
        return huella_version(cred.rut_usuario, cred.version_secreto)
    if "|" in cred.via or "|" in cred.rut_usuario:
        raise ValueError("Credencial inválida para la huella: la vía y el RUT no llevan «|».")
    from ..cifrado import cifrador  # import tardío: este módulo no carga llaves al importarse

    return cifrador().indice(f"{cred.via}|{cred.rut_usuario}|{cred.clave}", CONTEXTO_HUELLA_CREDENCIAL)


# Variables del entorno del Job. Se leen al llamar, como las demás SII_* de obtener(); no viven en app/config.py.
RITMO_POR_MINUTO_POR_OMISION = 50  # SII_RITMO_POR_MINUTO sin valor: lo mismo que ConectorApi.RITMO_POR_MINUTO hoy
RITMO_POR_MINUTO_MAXIMO = 60  # el proveedor admite 60 por minuto por conexión


def ritmo_por_minuto() -> int:
    """SII_RITMO_POR_MINUTO: tope de consultas por minuto de este proceso al proveedor (lote 1B.7). Sin valor, 50.
    Solo admite un entero de 1 a 60; otro valor lanza RuntimeError (el proceso no parte con un ritmo que no se
    entiende). Con dos Jobs a la vez sobre la misma conexión, la suma no debe pasar de 60 (lote 1D.5)."""
    texto = os.environ.get("SII_RITMO_POR_MINUTO", "").strip()
    if not texto:
        return RITMO_POR_MINUTO_POR_OMISION
    if re.fullmatch(r"[0-9]{1,3}", texto) is None or not 1 <= int(texto) <= RITMO_POR_MINUTO_MAXIMO:
        raise RuntimeError("Configuración inválida: SII_RITMO_POR_MINUTO admite un entero de 1 a 60.")
    return int(texto)


FRENO_402_429_POR_OMISION = 8  # SII_FRENO_402_429 sin valor: lo mismo que ConectorApi.FRENO_402_429 hoy
FRENO_402_429_MAXIMO = 8  # el proveedor bloquea la conexión 24 h a las 10 respuestas 402/429 seguidas


def freno_402_429() -> int:
    """SII_FRENO_402_429 (contrato 0.5): cuántas respuestas 402/429 seguidas acepta este proceso antes de dejar de
    pedir al proveedor. Sin valor, 8. Solo admite un entero de 1 a 8; otro valor lanza RuntimeError (el proceso no
    parte con un freno que no se entiende). Con dos Jobs a la vez sobre la misma conexión, la receta es 4 y 4
    (lote 1D.5). ConectorApi(..., freno=None) lo lee al crearse y lo deja en su FRENO_402_429, que es el que usa
    (arreglo C1)."""
    texto = os.environ.get("SII_FRENO_402_429", "").strip()
    if not texto:
        return FRENO_402_429_POR_OMISION
    if re.fullmatch(r"[0-9]{1,2}", texto) is None or not 1 <= int(texto) <= FRENO_402_429_MAXIMO:
        raise RuntimeError("Configuración inválida: SII_FRENO_402_429 admite un entero de 1 a 8.")
    return int(texto)


def simulado_permitido() -> bool:
    """SII_SIMULADO_PERMITIDO: «1» deja usar SII_CONECTOR=simulado con ENTORNO=produccion (lote 1B.1; kickoffiva-v3
    la lleva en su archivo de variables). Sin valor o «0», no. Como los interruptores de app/config.py
    (INTERRUPTORES), cualquier otro valor lanza RuntimeError en vez de leerse como «no»."""
    texto = os.environ.get("SII_SIMULADO_PERMITIDO", "").strip()
    if texto not in ("", "0", "1"):
        raise RuntimeError("Configuración inválida: SII_SIMULADO_PERMITIDO solo admite 0 o 1.")
    return texto == "1"
