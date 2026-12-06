"""Verificación por SMS antes de guardar la clave del SII (decisión del dueño, 22-11-2026).

La única credencial con el SII es la clave tributaria del cliente, guardada cifrada (app/claves_sii.py: solo el
trabajo del SII puede abrirla). Antes de aceptarla, la persona demuestra que tiene en la mano el celular de su
cuenta con un código de 6 números por SMS. Además del código por correo que ya existe para entrar.

Flujo (rutas en app/rutas/miva.py):
0. GET /api/sii/verificacion-sms            solo lectura, para la pantalla (`estado`): si hoy hay por dónde mandar
                                             el código, si la cuenta ya tiene celular, si queda un código sin usar y
                                             cuánto le queda al paso de esta sesión. Sin el número ni el código.
1. POST /api/sii/verificacion-sms           con los canales propios (`simulado`, `whatsapp`) crea un código y lo
                                             envía al celular de la cuenta. Con Identity Platform no crea ni envía
                                             nada: reserva una solicitud atada a ESTA sesión y entrega el número a la
                                             pantalla /mi-iva/verificar-celular, donde el navegador pide el SMS a
                                             Google.
2. POST /api/sii/verificacion-sms/confirmar  si el código es correcto (con Identity Platform: si el token de Google
                                             es válido y calza con la solicitud), deja un «paso» atado a ESTA sesión
                                             por VIGENCIA_PASO minutos (uno solo por sesión: el anterior se cierra).
3. PUT /api/empresa/sii                      responde 403 si la sesión no tiene un paso vigente.

A qué número va: al celular ya verificado de la cuenta; si no tiene, al teléfono de contacto que anotó; solo si no
tiene ninguno, al que escribe ahora (y ese queda solo como contacto, no como forma de entrar). Así quien robe una sesión no puede
mandarse el código a su propio teléfono cuando la cuenta ya tiene uno.

Reutiliza el mecanismo de los códigos de acceso (app/miva/acceso_celular.py, tabla `codigos_acceso`): solo
huellas HMAC (ni el número ni el código quedan guardados), código de un solo uso que vence en 10 minutos, 5
intentos, 3 envíos por hora y uno por minuto, comparación en tiempo constante. La huella del número lleva la cuenta
y un contexto propio («sms_clave_sii»): un código de esta verificación no sirve para entrar, ni al revés.

Auditoría sin el número ni el código: solo el número interno de la cuenta y un estado. Registros: nunca el número
ni el código (tampoco el canal simulado).

Envío: interfaz `EnviadorSMS` (variable SMS_CANAL). Implementaciones:
- `simulado`: pruebas y desarrollo; guarda lo enviado solo en memoria del proceso.
- `ninguno` (por omisión en producción): la verificación queda cerrada y no se puede guardar la clave.
- `whatsapp`: RESPALDO recomendado. Usa la plantilla de autenticación de Meta que ya existe para entrar con el
  celular (WHATSAPP_PLANTILLA_CODIGO); necesita la plantilla aprobada.
- `identity_platform` (apagado hasta la decisión D1): Google genera y valida el código desde la pantalla de
  verificación, con reCAPTCHA. El servidor reserva una solicitud para esta cuenta y sesión, verifica el token con
  google-auth y exige el tenant exclusivo. Un trabajo separado barre cuentas temporales antiguas con accounts:delete.
  El tope de envíos solo frena la
  pantalla: los frenos contra el gasto en SMS están en Google. Pasos antes de activarlo: deploy/GOOGLE-CLOUD.md, 9.5.
En Chile no hay remitente con nombre: el SMS llega desde un número. El texto no lleva RUT ni nombre.
"""

from __future__ import annotations

import functools
import json
import logging
import os
import re
import secrets
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Protocol
from urllib.parse import quote, urlencode

from fastapi import HTTPException
from sqlalchemy import select, update

from .. import claves_sii, rut
from ..cifrado import cifrador
from ..config import config
from ..db import sesion
from ..modelos import Auditoria, CodigoAcceso, Usuario
from ..seguridad import detalle_auditoria
from . import acceso_celular as base

log = logging.getLogger("kickoffiva.sms")
VIGENCIA_PASO = timedelta(minutes=10)  # cuánto dura la verificación para guardar la clave, en esa sesión
CTX_NUMERO, CTX_PASO = "sms_clave_sii", "paso_sms_clave_sii"
CTX_NUMERO_IDENTITY = "identity_numero_clave_sii"
CTX_SOLICITUD_IDENTITY = "identity_solicitud_clave_sii"
CTX_PRUEBA_IDENTITY = "identity_prueba_clave_sii"
CTX_CAMBIOS_CUENTA = "sms_cambios_cuenta"
_AVISO_TOPE = "Ya te enviamos varios códigos. Espera una hora e inténtalo de nuevo."
EMISOR_FIREBASE = "https://securetoken.google.com/"  # + id del proyecto: emisor de los tokens de Identity Platform
# Tope en segundos de la descarga de certificados y del POST de borrado (google-auth esperaría 120). No acota las
# credenciales: en Cloud Run, el refresh consulta el servidor de metadatos con el tope propio de google-auth, que pisa
# este (3 s por intento, hasta 5 intentos con espera exponencial: ~30 s en el peor caso). El barrido es independiente.
TIEMPO_GOOGLE = 8
ALCANCE_GOOGLE = "https://www.googleapis.com/auth/cloud-platform"
EDAD_MINIMA_IDENTITY = timedelta(days=1)  # mayor que la reserva, confirmación y sus reintentos
API_TENANT = "https://identitytoolkit.googleapis.com/v1/projects/{proyecto}/tenants/{tenant}/accounts"
CERROJO_IDENTITY = "identity_reservas_y_barrido"


def _solo_kind(cuerpo: dict, *otras: str) -> bool:
    """La respuesta trae solo las claves esperadas; «kind» (p. ej. identitytoolkit#DeleteAccountResponse), si viene,
    es un texto. Identity Toolkit lo agrega a sus respuestas y omite los campos vacíos."""
    return set(cuerpo) <= {"kind", *otras} and isinstance(cuerpo.get("kind", ""), str)


def _no_disponible() -> HTTPException:
    return HTTPException(503, "La verificación por SMS todavía no está disponible. Te avisaremos cuando puedas "
                              "conectar tu empresa.")


def _rechazo_identity() -> HTTPException:
    return HTTPException(401, "No pudimos confirmar el celular. Pide un código nuevo e inténtalo de nuevo.")


class EnviadorSMS(Protocol):
    def enviar(self, numero: str, codigo: str) -> None: ...


class EnviadorSimulado:
    """No envía nada. Lo «enviado» queda solo en memoria (para las pruebas); nunca en registros ni en la base."""

    def __init__(self):
        self.enviados: list[tuple[str, str]] = []

    def enviar(self, numero: str, codigo: str) -> None:
        if config.produccion:
            raise RuntimeError("SMS simulado en producción")
        self.enviados.append((numero, codigo))
        del self.enviados[:-50]


class SinProveedor:
    """Producción mientras no haya proveedor de SMS: no se puede verificar (y por lo tanto no se guarda la clave)."""

    def enviar(self, numero: str, codigo: str) -> None:
        raise ProveedorNoConfigurado()


class EnviadorWhatsApp:
    """Respaldo: el código por WhatsApp con la plantilla de autenticación de Meta (la misma del ingreso con el
    celular, app/miva/acceso_celular.py). No es un SMS, pero cambia de canal si falla la ruta SMS de un operador."""

    def enviar(self, numero: str, codigo: str) -> None:
        from kiko import whatsapp

        whatsapp._post({
            "messaging_product": "whatsapp", "to": numero, "type": "template",
            "template": {"name": config.wa_plantilla_codigo, "language": {"code": config.wa_plantilla_idioma},
                         "components": [
                             {"type": "body", "parameters": [{"type": "text", "text": codigo}]},
                             {"type": "button", "sub_type": "url", "index": "0", "parameters": [{"type": "text", "text": codigo}]},
                         ]}})


class EnviadorIdentityPlatform:
    """Reserva la solicitud del navegador y comprueba la prueba de teléfono de Firebase."""

    def enviar(self, numero: str, codigo: str) -> None:
        # El SDK web solicita el mensaje a Google. Este canal no admite códigos generados en el servidor.
        raise ProveedorNoConfigurado()

    def preparar(self, usuario_id: int, token_sesion: str, escrito: str, ip_hash: str) -> str:
        if not config_publica_identity() or not claves_sii.sobre_disponible():
            raise _no_disponible()
        if not token_sesion:
            raise _rechazo_identity()
        with sesion() as s:
            u = s.get(Usuario, usuario_id)
            if u is None:
                raise _rechazo_identity()
            numero, _ = _numero_de(u, escrito)
        if not re.fullmatch(r"569[0-9]{8}", numero):
            raise HTTPException(422, "Revisa tu celular. Escribe un número chileno válido.")
        th = _huella_numero(usuario_id, numero, CTX_NUMERO_IDENTITY)
        # La fila representa una solicitud, con una huella en un contexto distinto al de los códigos locales.
        _crear_solicitud_identity(th, numero, ip_hash, _huella_solicitud_identity(token_sesion))
        return "+" + numero

    def confirmar(self, usuario_id: int, token_sesion: str, id_token: str, escrito: str) -> None:
        publica = config_publica_identity()
        if not publica or not claves_sii.sobre_disponible():
            raise _no_disponible()
        if not token_sesion:
            raise _rechazo_identity()
        proyecto, tenant = publica["projectId"], publica["tenantId"]
        solicitud = _huella_solicitud_identity(token_sesion)
        try:
            with sesion() as s:
                numero, c = _solicitud_identity(s, usuario_id, escrito, solicitud)
                solicitud_id = c.id
            # La comprobación de Google se hace fuera de la transacción de escritura.
            prueba = self._verificar(id_token, proyecto)
            metadatos = prueba.get("firebase")
            if not isinstance(metadatos, dict) or metadatos.get("tenant") != tenant:
                raise _rechazo_identity()
            # La cuenta queda para el barrido diferido: no interrumpir confirmaciones ni reintentos en curso.
            self._aceptar(prueba, proyecto, usuario_id, token_sesion, escrito, solicitud, numero, solicitud_id)
        except HTTPException as error:
            if error.status_code == 401:
                with sesion() as s:
                    _auditar_fallo(s, usuario_id)
            raise

    def _aceptar(self, prueba: dict, proyecto: str, usuario_id: int, token_sesion: str, escrito: str,
                 solicitud: str, numero: str, solicitud_id: int) -> None:
        """La prueba ya verificada tiene que calzar con la solicitud de esta sesión; si calza, deja el paso."""
        metadatos = prueba.get("firebase")
        uid, inicio = prueba.get("sub"), prueba.get("auth_time")
        if (not isinstance(metadatos, dict) or metadatos.get("sign_in_provider") != "phone"
                or metadatos.get("tenant") != config.identity_platform_tenant_id.strip()
                or prueba.get("phone_number") != "+" + numero
                or not isinstance(uid, str) or not uid or type(inicio) is not int):
            raise _rechazo_identity()
        huella_uso = cifrador().indice(f"{proyecto}:{uid}:{inicio}", CTX_PRUEBA_IDENTITY)
        with sesion() as s:
            bloquear_cambios_de_cuenta(s, usuario_id)
            # La misma prueba tampoco se puede usar para dos cuentas con el mismo teléfono.
            if s.get_bind().dialect.name == "postgresql":
                base._bloquear_codigos_postgres(s, huella_uso)
            actual, c = _solicitud_identity(s, usuario_id, escrito, solicitud)
            ahora = base.ahora()
            if (numero != actual or solicitud_id != c.id
                    or not int(base._utc(c.creado).timestamp()) <= inicio <= int(ahora.timestamp())
                    or s.scalar(select(CodigoAcceso.id).where(CodigoAcceso.telefono_hash == huella_uso).limit(1))
                    is not None):
                raise _rechazo_identity()
            consumida = s.execute(update(CodigoAcceso).where(CodigoAcceso.id == c.id,
                CodigoAcceso.registro_hash == solicitud, CodigoAcceso.usado.is_(False)).values(usado=True))
            if consumida.rowcount != 1:
                raise _rechazo_identity()
            # Borrar la cuenta también modifica primero los códigos y después el usuario.
            u = s.get(Usuario, usuario_id, with_for_update=True, populate_existing=True)
            if u is None:
                raise _rechazo_identity()
            actual, nuevo = _numero_de(u, escrito)
            if actual != numero:
                raise _rechazo_identity()
            s.add(CodigoAcceso(telefono_hash=huella_uso, codigo_hash=huella_uso, usado=True,
                               creado=ahora, vence=ahora + base.VIGENCIA))
            _registrar_paso(s, u, c, token_sesion, actual, nuevo)

    def _verificar(self, id_token: str, proyecto: str) -> dict:
        """Comprueba la prueba de teléfono con google-auth (decisión D2: sin firebase-admin).

        - Cabecera: solo RS256 y con `kid`, como los tokens de Identity Platform.
        - google.oauth2.id_token.verify_firebase_token: firma con los certificados públicos de securetoken, vigencia
          (iat y exp) y audiencia = proyecto.
        - Aquí mismo, además, el emisor https://securetoken.google.com/<proyecto> y la audiencia, para no depender de
          que la versión de google-auth los revise.
        No pregunta a Google si la sesión fue revocada: eso obligaba a dar a la web el permiso firebaseauth.users.get.
        La prueba sirve una sola vez, para una solicitud de esta sesión que vence en 10 minutos.
        Token que no sirve: 401. Sin certificados (red, Google caído o un 200 con un cuerpo que no es JSON): 503, y la
        pantalla conserva el token para reintentar. Ni el token ni el texto de los errores van al registro: pueden
        traer el token o el número."""
        try:
            from google.auth import exceptions as errores_google
            from google.auth import jwt as jwt_google
            from google.oauth2 import id_token as tokens_google
        except ImportError:
            log.error("google-auth no está disponible para verificar el celular")
            raise _no_disponible() from None
        try:
            cabecera = jwt_google.decode_header(id_token)
            kid = cabecera.get("kid")
            if cabecera.get("alg") != "RS256" or not isinstance(kid, str) or not kid:
                raise ValueError("cabecera de token no admitida")
            prueba = tokens_google.verify_firebase_token(id_token, _transporte_google(), audience=proyecto)
        except errores_google.TransportError:
            log.warning("Identity Platform: no se pudieron descargar los certificados de Google")
            raise _no_disponible() from None
        except (json.JSONDecodeError, UnicodeDecodeError):
            # Solo puede venir del cuerpo de la descarga de certificados (un 200 que no es JSON: portal cautivo, cuerpo
            # vacío o bytes que no son UTF-8). decode_header ya leyó el token entero antes de la descarga, y google-auth
            # envuelve los errores de los segmentos del token en MalformedError, que sigue siendo 401.
            log.warning("Identity Platform: no se pudieron leer los certificados de Google")
            raise _no_disponible() from None
        except (ValueError, errores_google.GoogleAuthError):
            raise _rechazo_identity() from None
        except Exception:  # noqa: BLE001 (sin el texto del error)
            log.warning("Identity Platform no pudo comprobar el token")
            raise _no_disponible() from None
        if (not isinstance(prueba, Mapping) or prueba.get("aud") != proyecto
                or prueba.get("iss") != EMISOR_FIREBASE + proyecto):
            raise _rechazo_identity()
        return dict(prueba)


class ProveedorNoConfigurado(Exception):
    pass


def _transporte_google():
    """Transporte HTTP de google-auth (requests) con tope de TIEMPO_GOOGLE segundos por llamada. Las pruebas lo
    reemplazan por uno falso, sin red (tests/test_e1_idp.py)."""
    from google.auth.transport.requests import Request

    return functools.partial(Request(), timeout=TIEMPO_GOOGLE)


class ResultadoIdentityDesconocido(RuntimeError):
    """El listado o una respuesta de borrado no permiten determinar el resultado."""


def _crear_solicitud_identity(th: str, numero: str, ip_hash: str, registro_hash: str) -> None:
    """Reserva bajo el mismo cerrojo transaccional que el barrido, también entre procesos."""
    with sesion() as s:
        base._bloquear_codigos(s, CERROJO_IDENTITY)
        if s.get_bind().dialect.name == "postgresql":
            base._bloquear_codigos_postgres(s, th)
        momento = base.ahora()
        recientes = list(s.scalars(select(CodigoAcceso.creado).where(
            CodigoAcceso.telefono_hash == th, CodigoAcceso.creado > momento - timedelta(hours=1))))
        if len(recientes) >= base.MAX_ENVIOS_HORA:
            raise HTTPException(429, _AVISO_TOPE)
        if recientes and momento - base._utc(max(recientes)) < base.ESPERA_REENVIO:
            raise HTTPException(429, "Te acabamos de enviar un código. Espera un minuto para pedir otro.")
        codigo = f"{secrets.randbelow(10**6):06d}"
        s.execute(update(CodigoAcceso).where(CodigoAcceso.telefono_hash == th, CodigoAcceso.usado.is_(False))
                  .values(usado=True))
        s.add(CodigoAcceso(telefono_hash=th, codigo_hash=base._huella_codigo(numero, codigo),
                           registro_hash=registro_hash, intentos=0, usado=False, ip_hash=ip_hash,
                           vence=momento + base.VIGENCIA, creado=momento))


def _barrer_identity(pagina, borrar, edad: timedelta, ahora: datetime) -> int:
    """Lee todas las páginas antes de borrar; solo cuentas de teléfono antiguas del ámbito exclusivo."""
    if not isinstance(edad, timedelta) or edad < EDAD_MINIMA_IDENTITY:
        raise ValueError("Edad inferior a la mínima para el barrido.")
    limite = base._utc(ahora) - edad
    candidatas, vistos, tokens = [], set(), set()
    token = None
    while True:
        try:
            cuerpo = pagina(token)
            # Google omite «users» cuando no hay cuentas (JSON de proto3: los campos vacíos no se envían) y agrega
            # «kind». Cualquier otra forma sigue siendo un resultado desconocido.
            if not isinstance(cuerpo, dict) or not _solo_kind(cuerpo, "users", "nextPageToken"):
                raise ValueError()
            usuarios = cuerpo.get("users", [])
            if not isinstance(usuarios, list):
                raise ValueError()
            if any(not isinstance(u, dict) for u in usuarios):
                raise ValueError()
            for u in usuarios:
                uid, creado, ultimo = u.get("localId"), u.get("createdAt"), u.get("lastLoginAt")
                if (not isinstance(uid, str) or not uid or uid in vistos
                        or not re.fullmatch(r"[0-9]+", str(creado or ""))
                        or not re.fullmatch(r"[0-9]+", str(ultimo or ""))):
                    raise ValueError()
                vistos.add(uid)
                fecha = datetime.fromtimestamp(int(creado) / 1000, timezone.utc)
                ultimo_ingreso = datetime.fromtimestamp(int(ultimo) / 1000, timezone.utc)
                proveedores = u.get("providerUserInfo", [])
                if not isinstance(proveedores, list) or any(not isinstance(p, dict) for p in proveedores):
                    raise ValueError()
                # Una cuenta vinculada a otros métodos no se presume temporal, aunque esté en el tenant.
                if (fecha <= limite and ultimo_ingreso <= limite and u.get("phoneNumber") and not u.get("email")
                        and not u.get("passwordHash")
                        and all(p.get("providerId") == "phone" for p in proveedores)):
                    candidatas.append(uid)
            token = cuerpo.get("nextPageToken")
            if token is None:
                break
            if not isinstance(token, str) or not token or token in tokens or len(tokens) >= 1000:
                raise ValueError()
            tokens.add(token)
        except Exception:  # noqa: BLE001 - antes de cualquier borrado, nunca expone el contenido
            raise ResultadoIdentityDesconocido("No se pudo completar la lectura de Identity.") from None
    for uid in candidatas:
        try:
            if borrar(uid) is not True:
                raise ValueError()
        except Exception:  # noqa: BLE001
            raise ResultadoIdentityDesconocido("No se pudo confirmar el borrado en Identity.") from None
    return len(candidatas)


def limpiar_cuentas_identity(edad: timedelta = timedelta(days=2)) -> int:
    """Barrido explícito; el tenant configurado debe ser exclusivo del flujo temporal."""
    proyecto, tenant = config.identity_platform_project_id.strip(), config.identity_platform_tenant_id.strip()
    if (not proyecto or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,62}", tenant)
            or edad < EDAD_MINIMA_IDENTITY):
        raise ValueError("Falta el proyecto, el tenant exclusivo o una edad suficiente.")
    import google.auth

    pedido = _transporte_google()
    credenciales, _ = google.auth.default(scopes=[ALCANCE_GOOGLE])
    credenciales.refresh(pedido)
    raiz = API_TENANT.format(proyecto=quote(proyecto, safe=""), tenant=quote(tenant, safe=""))
    cabeceras = {"Authorization": f"Bearer {credenciales.token}", "Content-Type": "application/json"}

    def leer_json(respuesta):
        try:
            cuerpo = json.loads(respuesta.data)
            if not isinstance(cuerpo, dict):
                raise ValueError()
            return cuerpo
        except (ValueError, TypeError, UnicodeDecodeError):
            raise ResultadoIdentityDesconocido("Respuesta ilegible de Identity.") from None

    def pagina(token):
        parametros = {"maxResults": 1000}
        if token is not None:
            parametros["nextPageToken"] = token
        r = pedido(raiz + ":batchGet?" + urlencode(parametros), method="GET", headers=cabeceras)
        if r.status != 200:
            raise ResultadoIdentityDesconocido("No se pudo listar Identity.")
        return leer_json(r)

    def borrar(uid):
        r = pedido(raiz + ":delete", method="POST", body=json.dumps({"localId": uid}).encode(), headers=cabeceras)
        cuerpo = leer_json(r)
        if r.status == 200:
            return _solo_kind(cuerpo)
        return r.status == 400 and isinstance(cuerpo.get("error"), dict) and cuerpo["error"].get("message") == "USER_NOT_FOUND"

    with sesion() as s:
        base._bloquear_codigos(s, CERROJO_IDENTITY)
        # Sin identificar teléfonos, conservamos toda cuenta mientras exista cualquier reserva vigente.
        # El cerrojo también impide crear otra hasta terminar la lectura y los borrados.
        activa = s.scalar(select(CodigoAcceso.id).where(
            CodigoAcceso.registro_hash.is_not(None), CodigoAcceso.usado.is_(False),
            CodigoAcceso.vence > base.ahora()).limit(1))
        if activa is not None:
            raise ResultadoIdentityDesconocido("Hay una reserva de verificación vigente.")
        return _barrer_identity(pagina, borrar, edad, base.ahora())


_simulado = EnviadorSimulado()


def enviador() -> EnviadorSMS:
    canal = (config.sms_canal or "").strip().lower()
    if canal == "simulado":
        return _simulado
    if canal in ("", "ninguno"):
        return SinProveedor()
    if canal == "whatsapp":
        return EnviadorWhatsApp()
    if canal == "identity_platform":
        return EnviadorIdentityPlatform()
    raise RuntimeError("SMS_CANAL desconocido (simulado, ninguno, whatsapp o identity_platform)")


def usa_identity_platform() -> bool:
    return (config.sms_canal or "").strip().lower() == "identity_platform"


def config_publica_identity() -> dict[str, str] | None:
    """Configuración web de Firebase. El host se usa también en la política de la página de verificación."""
    if not usa_identity_platform() or os.environ.get("FIREBASE_AUTH_EMULATOR_HOST"):
        return None
    publica = {
        "apiKey": config.identity_platform_api_key.strip(),
        "authDomain": config.identity_platform_auth_domain.strip().lower(),
        "projectId": config.identity_platform_project_id.strip(),
        "appId": config.identity_platform_app_id.strip(),
        "tenantId": config.identity_platform_tenant_id.strip(),
    }
    if (all(publica.values()) and re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z0-9-]+", publica["authDomain"])
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,62}", publica["tenantId"])):
        return publica
    return None


def canal_para_pantalla() -> str:
    """Por dónde llega hoy el código, para que la pantalla lo diga bien: «sms», «whatsapp», o «» si hoy no hay por
    dónde mandarlo (sin proveedor, proveedor sin configurar, canal desconocido o simulado en producción). Con
    «» la pantalla muestra «En preparación» en vez de un botón que termina en error."""
    canal = (config.sms_canal or "").strip().lower()
    if canal == "whatsapp":
        return "whatsapp"
    if canal == "simulado" and not config.produccion:
        return "sms"
    if config_publica_identity():
        return "sms"
    return ""


def medio() -> str:
    """Por dónde llega el código, dicho para la persona en los avisos del servidor: «WhatsApp» o «mensaje de texto
    (SMS)», nunca «SMS» a secas. Misma regla que la pantalla (medioSms en static/js/mi-iva.js)."""
    return "WhatsApp" if canal_para_pantalla() == "whatsapp" else "mensaje de texto (SMS)"


# ---------- ¿se puede conectar hoy una empresa con el SII? (una sola regla para Mi IVA, la portada y el asistente)
# Se leen en cada llamada, con la configuración de ese momento: el día que se cargue SII_MANDATARIO_RUT, o que se
# enciendan el canal del código y la llave KMS, los textos «en preparación» vuelven solos a los de siempre.

def rut_mandatario() -> str | None:
    """El RUT del mandatario (SII_MANDATARIO_RUT) con puntos y guion, o None si falta o no es un RUT válido. Es el
    que muestra la tarjeta del Mandatario Digital (app/rutas/miva.py, _estado_sii)."""
    r = config.sii_mandatario_rut
    return rut.formatear(r) if rut.valido(r) else None


def mandatario_listo() -> bool:
    """¿Se puede autorizar hoy a Kickoff como Mandatario Digital? Solo si hay un RUT de mandatario válido."""
    return rut_mandatario() is not None


def clave_lista() -> bool:
    """¿Se puede guardar hoy la clave del SII? Hace falta por dónde mandar el código y la llave para cifrar la clave
    (sin ella el paso del código termina en el 503 de /api/sii/llave-publica). Es `disponible` de `estado`."""
    return bool(canal_para_pantalla()) and claves_sii.sobre_disponible()


def conexion_sii_lista() -> bool:
    """¿Funciona hoy al menos una de las dos vías para conectar la empresa con el SII?"""
    return mandatario_listo() or clave_lista()


def ultimo_simulado(numero: str | None = None) -> str | None:
    """Solo pruebas: el último código «enviado» por el canal simulado (al número dado, o a cualquiera)."""
    for n, codigo in reversed(_simulado.enviados):
        if numero is None or n == base.normalizar(numero):
            return codigo
    return None


def _huella_numero(usuario_id: int, numero: str, contexto: str = CTX_NUMERO) -> str:
    return cifrador().indice(f"{usuario_id}:{numero}", contexto)


def _huella_sesion(token_sesion: str, contexto: str) -> str:
    from .cuentas import huella_sesion

    return cifrador().indice(huella_sesion(token_sesion), contexto)


def _huella_paso(token_sesion: str) -> str:
    return _huella_sesion(token_sesion, CTX_PASO)


def _huella_solicitud_identity(token_sesion: str) -> str:
    return _huella_sesion(token_sesion, CTX_SOLICITUD_IDENTITY)


def _numero_de(u: Usuario, escrito: str) -> tuple[str, bool]:
    """(número normalizado, ¿es uno nuevo que la cuenta no tenía?)."""
    propio = (u.abrir().get("telefono") or "").strip()
    if propio:
        try:
            return base.normalizar(propio), False
        except HTTPException:
            pass  # el teléfono anotado no es un celular chileno válido: se usa el que escribe ahora
    if not (escrito or "").strip():
        raise HTTPException(422, f"Escribe tu celular para recibir el código por {medio()}.")
    return base.normalizar(escrito), True


def tiene_celular(u: Usuario) -> bool:
    """¿La cuenta tiene anotado un celular chileno válido? Es la misma regla con que `_numero_de` decide a qué número
    va el código: la pantalla pregunta esto (GET /api/sii/verificacion-sms) en vez de repetir la regla por su lado."""
    try:
        return not _numero_de(u, "")[1]
    except HTTPException:
        return False


def _solicitud_identity(s, usuario_id: int, escrito: str, solicitud: str):
    u = s.get(Usuario, usuario_id)
    if u is None:
        raise _rechazo_identity()
    numero, _ = _numero_de(u, escrito)
    c = s.scalar(select(CodigoAcceso).where(
        CodigoAcceso.registro_hash == solicitud, CodigoAcceso.usado.is_(False),
        CodigoAcceso.telefono_hash == _huella_numero(usuario_id, numero, CTX_NUMERO_IDENTITY)
    ).order_by(CodigoAcceso.creado.desc()).limit(1))
    if c is None or base._utc(c.vence) < base.ahora():
        raise _rechazo_identity()
    return numero, c


def codigo_pendiente(usuario_id: int, escrito: str = "") -> bool:
    """¿Queda un código ya enviado que todavía sirve (sin usar, sin vencer y con intentos)? Misma regla que
    `acceso_celular.consumir`. La pantalla lo usa para no pedir otro SMS a ciegas: cuando el servidor no manda uno
    nuevo (429) o rechaza el que se escribió (401), con este dato sabe si la persona puede escribir el último que le
    llegó o si tiene que pedir otro."""
    if usa_identity_platform():
        # El navegador conserva su ConfirmationResult en memoria. El servidor no guarda ese código.
        return False
    with sesion() as s:
        u = s.get(Usuario, usuario_id)
        try:
            numero, _ = _numero_de(u, escrito)
        except HTTPException:
            return False  # cuenta sin celular y sin número escrito: no hay a quién se le haya enviado nada
        c = s.scalars(select(CodigoAcceso).where(CodigoAcceso.telefono_hash == _huella_numero(usuario_id, numero),
                                                 CodigoAcceso.usado.is_(False))
                      .order_by(CodigoAcceso.creado.desc())).first()
        return c is not None and base._utc(c.vence) >= base.ahora() and c.intentos < base.MAX_INTENTOS


def estado(usuario_id: int, token_sesion: str | None) -> dict:
    """Lo que la pantalla necesita saber antes de pedir nada. Solo lectura: no envía ni cambia nada, y no trae el
    número ni el código.
    - disponible / canal: si hoy hay por dónde mandar el código y por dónde llega (para el texto).
    - tieneCelular: si el código va al celular de la cuenta (no se pregunta el número) o hay que escribir uno.
    - hayCodigo: si queda un código enviado al celular de la cuenta que todavía sirve.
    - vigente / segundos: si esta sesión ya confirmó su celular y cuánto le queda a esa confirmación."""
    canal = canal_para_pantalla()
    with sesion() as s:
        tiene = tiene_celular(s.get(Usuario, usuario_id))
        segundos = segundos_del_paso(s, token_sesion)
    # Sin llave para cifrar la clave (KMS_LLAVE_SII_RSA en producción), el paso del SMS no lleva a ninguna parte: la
    # pantalla muestra «En preparación» en vez de un botón que termina en el 503 de /api/sii/llave-publica.
    datos = {"disponible": clave_lista(), "canal": canal or "sms", "tieneCelular": tiene,
             "hayCodigo": tiene and codigo_pendiente(usuario_id), "vigente": segundos > 0, "segundos": segundos}
    if datos["disponible"] and usa_identity_platform():
        datos["identityPlatform"] = True
    return datos


def pedir(usuario_id: int, escrito: str = "", ip_hash: str | None = None) -> None:
    if not claves_sii.sobre_disponible() or usa_identity_platform():
        raise _no_disponible()
    with sesion() as s:
        u = s.get(Usuario, usuario_id)
        numero, _ = _numero_de(u, escrito)
    th = _huella_numero(usuario_id, numero)
    codigo = base.crear_codigo(th, numero, ip_hash, _AVISO_TOPE)
    try:
        enviador().enviar(numero, codigo)  # texto del mensaje: lo arma cada canal; sin RUT ni nombre
    except ProveedorNoConfigurado:
        base.descartar_codigo(th, numero, codigo)
        raise _no_disponible() from None
    except Exception as x:  # noqa: BLE001
        base.descartar_codigo(th, numero, codigo)
        log.error("No se pudo enviar el SMS de verificación: %s", type(x).__name__)  # sin número ni código
        raise HTTPException(503, f"No pudimos enviarte el código por {medio()}. Intenta en unos minutos.") from None
    with sesion() as s:
        s.add(Auditoria(evento="sms_clave_sii_enviado", actor="titular",
                        detalle=detalle_auditoria("sms_clave_sii_enviado", usuario=usuario_id)))


def confirmar(usuario_id: int, token_sesion: str, codigo: str, escrito: str = "") -> None:
    """Código correcto: deja el paso de esta sesión. Si el número era nuevo para la cuenta, queda como su celular
    contacto (dentro del sobre de la cuenta). No queda como forma de entrar: no se pone la huella de ingreso."""
    if usa_identity_platform():
        raise _rechazo_identity()
    with sesion() as s:
        bloquear_cambios_de_cuenta(s, usuario_id)
        u = s.get(Usuario, usuario_id)
        if u is None:
            raise HTTPException(401, "Sesión expirada. Vuelve a ingresar.")
        numero, nuevo = _numero_de(u, escrito)
        th = _huella_numero(usuario_id, numero)
        try:
            _, c = base.consumir(s, th, numero, codigo)
        except HTTPException:
            _auditar_fallo(s, usuario_id)
            s.commit()
            raise
        _registrar_paso(s, u, c, token_sesion, numero, nuevo)


def _auditar_fallo(s, usuario_id: int) -> None:
    s.add(Auditoria(evento="sms_clave_sii_fallido", actor="titular",
                    detalle=detalle_auditoria("sms_clave_sii_fallido", usuario=usuario_id)))


def _registrar_paso(s, u: Usuario, c: CodigoAcceso, token_sesion: str, numero: str, nuevo: bool) -> None:
    # Un solo paso vigente por sesión. Las confirmaciones locales y las de Identity Platform usan el mismo paso.
    cerrar_paso(s, token_sesion)
    c.registro_hash, c.vence = _huella_paso(token_sesion), base.ahora() + VIGENCIA_PASO
    # El número queda solo como dato de contacto dentro del sobre. Este paso NO pone la huella de ingreso
    # (`telefono_hash`) ni la marca `telefono_verificado` (que junto con la huella habilitaría el celular para entrar):
    # confirmar el SMS de la clave del SII no convierte el celular en una forma de entrar a la cuenta. Entrar con
    # celular se habilita solo por su propio flujo (registro con celular, acceso_celular.verificar_para_vincular).
    if nuevo:
        datos = u.abrir()
        if datos.get("telefono") != "+" + numero:
            u.sellar(datos | {"telefono": "+" + numero})
    s.add(Auditoria(evento="sms_clave_sii_verificado", actor="titular",
                    detalle=detalle_auditoria("sms_clave_sii_verificado", usuario=u.id)))


def _vencimientos_del_paso(s, token_sesion: str | None) -> list:
    """Hasta cuándo vale cada confirmación guardada con la huella de esta sesión. Son TODAS las filas: la columna
    `registro_hash` no es única y una sesión puede haber confirmado más de una vez (filas anteriores a que
    `confirmar` cerrara el paso anterior, o dos confirmaciones a la vez)."""
    if not token_sesion:
        return []
    return [base._utc(v) for v in s.scalars(select(CodigoAcceso.vence)
                                            .where(CodigoAcceso.registro_hash == _huella_paso(token_sesion)))]


def paso_vigente(s, token_sesion: str | None) -> bool:
    """¿Esta sesión verificó su celular por SMS hace menos de VIGENCIA_PASO? Se usa dentro de la transacción que
    guarda la clave. Basta una confirmación vigente entre todas las de la sesión. (Antes se miraba una sola fila,
    la primera que entregara la base, sin orden ni fecha: con una confirmación vencida y otra nueva en la misma
    sesión podía salir la vencida, y la persona quedaba sin poder guardar su clave justo después de confirmar.)"""
    momento = base.ahora()
    return any(v >= momento for v in _vencimientos_del_paso(s, token_sesion))


def segundos_del_paso(s, token_sesion: str | None) -> int:
    """Segundos que le quedan a la confirmación de esta sesión (0 si no hay o ya venció). Para la pantalla: así no
    pide otro código después de recargar la página si el anterior todavía sirve."""
    vencen = _vencimientos_del_paso(s, token_sesion)
    return max(0, int((max(vencen) - base.ahora()).total_seconds())) if vencen else 0


def borrar_de_cuenta(s, u: Usuario) -> None:
    """Al eliminar la cuenta: borra sus códigos SMS y pasos (van con la huella de la cuenta y su celular)."""
    from sqlalchemy import delete

    telefono = (u.abrir().get("telefono") or "").strip()
    try:
        numero = base.normalizar(telefono) if telefono else None
    except HTTPException:
        numero = None
    if numero:
        s.execute(delete(CodigoAcceso).where(CodigoAcceso.telefono_hash.in_(
            _huella_numero(u.id, numero, contexto) for contexto in (CTX_NUMERO, CTX_NUMERO_IDENTITY))))


def bloquear_cambios_de_cuenta(s, usuario_id: int) -> None:
    """Serializa confirmaciones y borrado de la cuenta antes de tocar sus filas de códigos."""
    base._bloquear_codigos(s, cifrador().indice(str(usuario_id), CTX_CAMBIOS_CUENTA))


def cerrar_paso(s, token_sesion: str) -> None:
    """Quita el paso (por ejemplo al cerrar sesión). No es obligatorio: vence solo."""
    s.execute(update(CodigoAcceso).where(CodigoAcceso.registro_hash == _huella_paso(token_sesion))
              .values(registro_hash=None))
