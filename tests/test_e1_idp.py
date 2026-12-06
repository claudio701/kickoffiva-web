"""Lote L-IDP (integración Codex + Etapa 1, 28-11-2026): verificación del celular con Google (Identity Platform).

Arreglos B1-B5 del plan de integración (PLAN-INTEGRACION-CODEX-ETAPA1-2026-11-28.md, B.1, ítem 2):
- B1: el token de Firebase se verifica con google.oauth2.id_token.verify_firebase_token (firma RS256, vigencia y
  audiencia) y además se exige el emisor https://securetoken.google.com/<proyecto>. firebase-admin sale de
  requirements.txt; google-auth y requests quedan fijas en las versiones que ya están instaladas.
- B2: sin revisar revocación, que obligaba a dar a la web el permiso firebaseauth.users.get.
- B3: después de verificar el token, aunque después se rechace, se borra la cuenta que Google creó al mandar el SMS
  (accounts:delete con la cuenta de la web), fuera de la transacción, como mejor esfuerzo y sin anotar el uid.
- B4: GET /mi-iva/verificar-celular sin sesión vuelve a /mi-iva (303), no responde un 401 en JSON.
- B5: el docstring de app/miva/verificacion_sms.py describe los dos caminos del POST y deploy/GOOGLE-CLOUD.md (9.5)
  trae los pasos antes de activar, con la corrección del informe de Codex: el tope del servidor solo frena la
  pantalla, no los SMS que el navegador pide a Google.

Los tokens se firman aquí con una llave RSA de prueba creada en el momento (cryptography) y la descarga de
certificados de Google pasa por un transporte falso: ninguna prueba sale a la red. Identity Platform sigue apagado en
producción (SMS_CANAL=ninguno, decisión D1); estas pruebas lo encienden solo en memoria."""

import base64
import functools
import hashlib
import hmac
import inspect
import json
import re
import time
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from importlib import metadata
from pathlib import Path
from types import SimpleNamespace

import google.auth
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from google.auth import crypt
from google.auth import exceptions as errores_google
from google.auth import jwt as jwt_google

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import claves_sii
from app.db import sesion
from app.miva import cuentas, verificacion_sms
from app.modelos import Auditoria
from app.rutas import miva as rutas_miva
from app.seguridad import LimiteMemoria
from tests.ayuda_sms import CELULAR_PRUEBA
from tests.test_conexion_sii_lista import (
    OTRO_CELULAR, RUTA_IDENTITY, RUTA_SMS, _config, _confirmar_identity, _crear_cuenta, _pedir_identity,
)

RAIZ = Path(__file__).resolve().parent.parent
PROYECTO = "proyecto-prueba-idp"
KID = "llave-prueba-1"
URL_CERTIFICADOS = ("https://www.googleapis.com/robot/v1/metadata/x509/"
                    "securetoken@system.gserviceaccount.com")
URL_BORRAR = f"https://identitytoolkit.googleapis.com/v1/projects/{PROYECTO}/accounts:delete"
ALCANCE = "https://www.googleapis.com/auth/cloud-platform"
TOKEN_ACCESO = "token-de-acceso-de-prueba"


# ---------- llave local, tokens y transporte falso ----------

def _llave_y_certificado() -> tuple[bytes, str]:
    """Llave RSA 2048 y certificado autofirmado en PEM, como los que publica Google para securetoken."""
    llave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nombre = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "securetoken-prueba")])
    ahora = datetime.now(timezone.utc)
    certificado = (x509.CertificateBuilder().subject_name(nombre).issuer_name(nombre)
                   .public_key(llave.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(ahora - timedelta(days=1)).not_valid_after(ahora + timedelta(days=1))
                   .sign(llave, hashes.SHA256()))
    privada = llave.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption())
    return privada, certificado.public_bytes(serialization.Encoding.PEM).decode()


@pytest.fixture(scope="module")
def llaves():
    propia, certificado = _llave_y_certificado()
    ajena, _ = _llave_y_certificado()
    return SimpleNamespace(propia=propia, ajena=ajena, certificado=certificado)


def _firmar(llave_pem: bytes, datos: dict, kid: str | None = KID) -> str:
    firmante = crypt.RSASigner.from_string(llave_pem, key_id=kid)
    return jwt_google.encode(firmante, datos).decode()


def _segmento(valor) -> str:
    crudo = valor if isinstance(valor, bytes) else json.dumps(valor).encode()
    return base64.urlsafe_b64encode(crudo).rstrip(b"=").decode()


class _Respuesta:
    def __init__(self, status: int, datos: bytes = b""):
        self.status, self.data, self.headers = status, datos, {}


class TransporteFalso:
    """Hace las veces de google.auth.transport.requests.Request: contesta la descarga de certificados de securetoken
    y el borrado de la cuenta en Identity Platform, y anota cada llamada. Cualquier otra dirección es un error."""

    def __init__(self, certificados: dict):
        self.certificados = certificados
        self.llamadas: list[SimpleNamespace] = []
        self.falla_certificados = None  # una excepción, o un código HTTP distinto de 200
        self.cuerpo_certificados = None  # bytes: un 200 con ese cuerpo en vez de los certificados
        self.respuesta_borrar = 200     # un código HTTP, o una excepción
        self.cuerpo_borrar = b"{}"

    def __call__(self, url, method="GET", body=None, headers=None, timeout=None, **_):
        self.llamadas.append(SimpleNamespace(url=url, metodo=method, cuerpo=body, cabeceras=dict(headers or {})))
        if url == URL_CERTIFICADOS and method == "GET":
            if isinstance(self.falla_certificados, Exception):
                raise self.falla_certificados
            if self.falla_certificados:
                return _Respuesta(self.falla_certificados, b"error")
            if self.cuerpo_certificados is not None:
                return _Respuesta(200, self.cuerpo_certificados)
            return _Respuesta(200, json.dumps(self.certificados).encode())
        if url == URL_BORRAR and method == "POST":
            if isinstance(self.respuesta_borrar, Exception):
                raise self.respuesta_borrar
            return _Respuesta(self.respuesta_borrar, self.cuerpo_borrar)
        raise AssertionError(f"llamada inesperada a {method} {url}")

    def urls(self, metodo: str | None = None) -> list[str]:
        return [l.url for l in self.llamadas if metodo is None or l.metodo == metodo]


class CredencialesFalsas:
    """Lo que entregaría google.auth.default en Cloud Run (la cuenta de la web)."""

    def __init__(self):
        self.token = None
        self.falla = None

    def refresh(self, pedido):
        if self.falla:
            raise self.falla
        self.token = TOKEN_ACCESO


@pytest.fixture()
def idp(monkeypatch, llaves):
    """Identity Platform encendido en memoria, con la configuración web completa, la llave local para la clave y un
    reloj fijo para las solicitudes. La verificación usa el código real de google-auth; solo cambia el transporte."""
    _config(monkeypatch, canal="identity_platform")
    monkeypatch.setattr(verificacion_sms, "config", replace(
        verificacion_sms.config, identity_platform_api_key="api-key-de-prueba",
        identity_platform_auth_domain="prueba.firebaseapp.com", identity_platform_project_id=PROYECTO,
        identity_platform_app_id="app-de-prueba", identity_platform_tenant_id="tenant-temporal"))
    monkeypatch.setattr(claves_sii, "config", replace(claves_sii.config, llaves_modo="local"))
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    monkeypatch.setattr(rutas_miva, "_limite_registro", LimiteMemoria(maximo=50, ventana_seg=3600))
    monkeypatch.delenv("FIREBASE_AUTH_EMULATOR_HOST", raising=False)
    reloj = SimpleNamespace(ahora=verificacion_sms.base.ahora())
    monkeypatch.setattr(verificacion_sms.base, "ahora", lambda: reloj.ahora)

    transporte = TransporteFalso({KID: llaves.certificado})
    monkeypatch.setattr(verificacion_sms, "_transporte_google", lambda: transporte, raising=False)
    credenciales, alcances = CredencialesFalsas(), []

    def default(scopes=None, **_):
        alcances.append(scopes)
        return credenciales, PROYECTO

    monkeypatch.setattr(google.auth, "default", default)

    uid = f"uid-prueba-{uuid.uuid4().hex}"
    telefono = "+" + verificacion_sms.base.normalizar(CELULAR_PRUEBA)

    def datos(**cambios) -> dict:
        ahora = int(time.time())
        base = {"iss": f"https://securetoken.google.com/{PROYECTO}", "aud": PROYECTO,
                "auth_time": int(reloj.ahora.timestamp()), "user_id": uid, "sub": uid, "iat": ahora,
                "exp": ahora + 3600, "phone_number": telefono,
                "firebase": {"identities": {"phone": [telefono]}, "sign_in_provider": "phone", "tenant": "tenant-temporal"}}
        return base | cambios

    def firmar(*, llave: bytes | None = None, kid: str | None = KID, **cambios) -> str:
        return _firmar(llave or llaves.propia, datos(**cambios), kid)

    return SimpleNamespace(reloj=reloj, transporte=transporte, credenciales=credenciales, alcances=alcances,
                           uid=uid, telefono=telefono, datos=datos, firmar=firmar, llaves=llaves)


def _vigente(cliente) -> bool:
    return cliente.get(RUTA_SMS).json()["vigente"]


# ---------- B1: firma RS256, vigencia, audiencia y emisor con google-auth ----------

def test_b1_token_valido_habilita_el_paso_de_esta_sesion(cliente, idp):
    _crear_cuenta(cliente)
    assert _pedir_identity(cliente).status_code == 200
    r = _confirmar_identity(cliente, token=idp.firmar())
    assert r.status_code == 200, r.text
    assert r.json() == {"verificado": True, "minutos": 10}
    assert _vigente(cliente) is True
    # La única descarga es la de los certificados públicos de securetoken.
    assert idp.transporte.urls("GET") == [URL_CERTIFICADOS]


def _token_hs256(idp) -> str:
    """Confusión de algoritmo: HS256 firmado con el certificado público como si fuera un secreto."""
    cabecera, cuerpo = _segmento({"alg": "HS256", "typ": "JWT", "kid": KID}), _segmento(idp.datos())
    firma = hmac.new(idp.llaves.certificado.encode(), f"{cabecera}.{cuerpo}".encode(), hashlib.sha256).digest()
    return f"{cabecera}.{cuerpo}.{_segmento(firma)}"


def _token_sin_firma(idp) -> str:
    return f"{_segmento({'alg': 'none', 'typ': 'JWT', 'kid': KID})}.{_segmento(idp.datos())}."


@pytest.mark.parametrize("caso", [
    "audiencia", "emisor", "vencido", "emitido_en_el_futuro", "firma_ajena", "kid_desconocido", "sin_kid",
    "proveedor", "telefono", "tenant", "sin_sub", "hs256", "sin_firma", "basura",
])
def test_b1_token_que_no_corresponde_responde_401(cliente, idp, caso):
    _crear_cuenta(cliente)
    assert _pedir_identity(cliente).status_code == 200
    ahora = int(time.time())
    token = {
        "audiencia": lambda: idp.firmar(aud="otro-proyecto", iss="https://securetoken.google.com/otro-proyecto"),
        "emisor": lambda: idp.firmar(iss="https://securetoken.google.com/otro-proyecto"),
        "vencido": lambda: idp.firmar(iat=ahora - 7200, exp=ahora - 3600),
        "emitido_en_el_futuro": lambda: idp.firmar(iat=ahora + 600, exp=ahora + 4200),
        "firma_ajena": lambda: idp.firmar(llave=idp.llaves.ajena),
        "kid_desconocido": lambda: idp.firmar(kid="otra-llave"),
        "sin_kid": lambda: idp.firmar(kid=None),
        "proveedor": lambda: idp.firmar(firebase={"sign_in_provider": "password"}),
        "telefono": lambda: idp.firmar(phone_number="+" + verificacion_sms.base.normalizar(OTRO_CELULAR)),
        "tenant": lambda: idp.firmar(firebase={"sign_in_provider": "phone", "tenant": "otro-tenant"}),
        "sin_sub": lambda: idp.firmar(sub=""),
        "hs256": lambda: _token_hs256(idp),
        "sin_firma": lambda: _token_sin_firma(idp),
        "basura": lambda: "esto-no-es-un-token",
    }[caso]()
    r = _confirmar_identity(cliente, token=token)
    assert r.status_code == 401, r.text
    assert _vigente(cliente) is False
    # La solicitud sigue sin usar: un token bueno después sí sirve (el rechazo no la consumió).
    assert _confirmar_identity(cliente, token=idp.firmar()).status_code == 200


@pytest.mark.parametrize("campo, valor", [
    ("iss", "https://securetoken.google.com/otro-proyecto"),
    ("iss", "https://accounts.google.com"),
    ("aud", "otro-proyecto"),
])
def test_b1_exige_emisor_y_audiencia_aunque_google_auth_no_los_revise(cliente, idp, monkeypatch, campo, valor):
    """Nuestro control no depende de la versión de google-auth: si una versión dejara pasar el emisor o la audiencia,
    el servidor igual rechaza el token."""
    from google.oauth2 import id_token

    datos = idp.datos(**{campo: valor})
    monkeypatch.setattr(id_token, "verify_firebase_token", lambda token, pedido, audience=None, **_: dict(datos))
    _crear_cuenta(cliente)
    assert _pedir_identity(cliente).status_code == 200
    assert _confirmar_identity(cliente, token=idp.firmar()).status_code == 401
    assert _vigente(cliente) is False


@pytest.mark.parametrize("falla", ["red", "http_500"])
def test_b1_sin_certificados_responde_503_sin_detalles(cliente, idp, caplog, falla):
    caplog.set_level("DEBUG")
    _crear_cuenta(cliente)
    assert _pedir_identity(cliente).status_code == 200
    detalle = "detalle-de-red-sintetico"
    idp.transporte.falla_certificados = errores_google.TransportError(detalle) if falla == "red" else 500
    token = idp.firmar()
    r = _confirmar_identity(cliente, token=token)
    assert r.status_code == 503, r.text
    for privado in (detalle, token, idp.uid, idp.telefono):
        assert privado not in r.text and privado not in caplog.text
    assert _vigente(cliente) is False


def _fallidos() -> int:
    with sesion() as s:
        return s.scalar(select(func.count()).select_from(Auditoria).where(Auditoria.evento == "sms_clave_sii_fallido"))


@pytest.mark.parametrize("cuerpo", [b"<html>portal cautivo</html>", b"", b"\xff\xfe no es utf-8"])
def test_b1_certificados_ilegibles_responden_503_y_el_token_sigue_sirviendo(cliente, idp, caplog, cuerpo):
    """R3: un 200 con un cuerpo que no es JSON (portal cautivo, cuerpo vacío o bytes que no son UTF-8) es una falla
    de la descarga, no del token. Antes json.loads lanzaba ValueError y respondía 401: anotaba un intento fallido y la
    pantalla botaba un token que seguía sirviendo (y la persona pagaba otro SMS)."""
    caplog.set_level("DEBUG")
    _crear_cuenta(cliente)
    assert _pedir_identity(cliente).status_code == 200
    antes = _fallidos()
    idp.transporte.cuerpo_certificados = cuerpo
    token = idp.firmar()
    r = _confirmar_identity(cliente, token=token)
    assert r.status_code == 503, r.text
    assert _fallidos() == antes and _vigente(cliente) is False
    assert "no se pudieron leer los certificados" in caplog.text
    for privado in (token, idp.uid, idp.telefono):
        assert privado not in r.text and privado not in caplog.text
    assert [l.url for l in idp.transporte.llamadas] == [URL_CERTIFICADOS]  # sin token verificado no se borra nada
    # «Espera e inténtalo de nuevo»: cuando Google vuelve a responder bien, el mismo token sirve.
    idp.transporte.cuerpo_certificados = None
    assert _confirmar_identity(cliente, token=token).status_code == 200
    assert _vigente(cliente) is True


_CABECERA_RS256 = _segmento({"alg": "RS256", "kid": KID})


@pytest.mark.parametrize("token", [
    "a.b.c", "....", "x",
    _CABECERA_RS256 + "." + _segmento(b"no-es-json") + ".c2ln",
    _CABECERA_RS256 + "." + _segmento(bytes([0xFF, 0xFE])) + ".c2ln",
    _CABECERA_RS256 + ".e30.!!!",
])
def test_b1_tokens_mal_formados_siguen_en_401(cliente, idp, token):
    """El 503 de arriba es solo para el cuerpo de los certificados. Un token cuyo contenido no es JSON ni UTF-8 sigue
    siendo un token malo: decode_header ya lee los tres segmentos antes de la descarga y google-auth envuelve esos
    errores en MalformedError."""
    _crear_cuenta(cliente)
    assert _pedir_identity(cliente).status_code == 200
    assert _confirmar_identity(cliente, token=token).status_code == 401


def test_b1_con_la_variable_del_emulador_no_se_verifica_nada(cliente, idp, monkeypatch):
    """Con FIREBASE_AUTH_EMULATOR_HOST la configuración pública queda vacía: ni la pantalla ni la API aceptan nada."""
    _crear_cuenta(cliente)
    assert _pedir_identity(cliente).status_code == 200
    monkeypatch.setenv("FIREBASE_AUTH_EMULATOR_HOST", "localhost:9099")
    assert _confirmar_identity(cliente, token=idp.firmar()).status_code == 503
    assert _pedir_identity(cliente).status_code == 503
    assert idp.transporte.llamadas == []


# ---------- B1 y B2: dependencias ----------

def _requisitos() -> dict[str, str]:
    lineas = [l.split("#")[0].strip() for l in (RAIZ / "requirements.txt").read_text(encoding="utf-8").splitlines()]
    return {re.split(r"[\[=<>~!]", l)[0].strip().lower(): l for l in lineas if l}


def test_b1_requirements_sin_firebase_admin_y_con_google_auth_y_requests_fijas():
    requisitos = _requisitos()
    assert "firebase-admin" not in requisitos
    # Fijas en las versiones que ya están en .venv: no entra ningún paquete nuevo (decisión D2).
    assert requisitos["google-auth"] == f"google-auth=={metadata.version('google-auth')}" == "google-auth==2.63.1"
    assert requisitos["requests"] == f"requests=={metadata.version('requests')}" == "requests==2.34.2"


def test_b2_la_aplicacion_no_usa_firebase_admin_ni_revisa_revocacion():
    for archivo in (RAIZ / "app").rglob("*.py"):
        texto = archivo.read_text(encoding="utf-8")
        assert "firebase_admin" not in texto and "check_revoked" not in texto, archivo


# ---------- B3: borrar la cuenta que Google creó al mandar el SMS ----------

def _borrados(idp) -> list:
    return [l for l in idp.transporte.llamadas if l.url == URL_BORRAR]


def test_b3_confirmacion_no_borra_la_cuenta_durante_la_ventana(cliente, idp):
    _crear_cuenta(cliente)
    assert _pedir_identity(cliente).status_code == 200
    assert _confirmar_identity(cliente, token=idp.firmar()).status_code == 200
    assert _borrados(idp) == [] and idp.alcances == []
    assert idp.transporte.urls() == [URL_CERTIFICADOS]


def test_b3_reintento_despues_de_fallo_conserva_la_cuenta(cliente, idp, monkeypatch):
    _crear_cuenta(cliente)
    assert _pedir_identity(cliente).status_code == 200
    aceptar, fallas = verificacion_sms.EnviadorIdentityPlatform._aceptar, [RuntimeError("base caída")]
    def falla_una_vez(self, *a, **k):
        if fallas:
            raise fallas.pop()
        return aceptar(self, *a, **k)
    monkeypatch.setattr(verificacion_sms.EnviadorIdentityPlatform, "_aceptar", falla_una_vez)
    token = idp.firmar()
    with TestClient(cliente.app, raise_server_exceptions=False, headers=dict(cliente.headers),
                    cookies=dict(cliente.cookies)) as c:
        cuerpo = {"idToken": token, "telefono": CELULAR_PRUEBA}
        assert c.post(RUTA_SMS + "/confirmar", json=cuerpo).status_code == 500
        assert c.post(RUTA_SMS + "/confirmar", json=cuerpo).status_code == 200
    assert not _borrados(idp) and _vigente(cliente) is True


@pytest.mark.parametrize("motivo", ["telefono", "proveedor", "reuso"])
def test_b3_rechazo_no_borra_cuentas(cliente, idp, motivo):
    _crear_cuenta(cliente)
    assert _pedir_identity(cliente).status_code == 200
    if motivo == "reuso":
        token = idp.firmar()
        assert _confirmar_identity(cliente, token=token).status_code == 200
        idp.reloj.ahora += timedelta(seconds=61)
        assert _pedir_identity(cliente).status_code == 200
    elif motivo == "telefono":
        token = idp.firmar(phone_number="+" + verificacion_sms.base.normalizar(OTRO_CELULAR))
    else:
        token = idp.firmar(firebase={"sign_in_provider": "password", "tenant": "tenant-temporal"})
    assert _confirmar_identity(cliente, token=token).status_code == 401
    assert not _borrados(idp)


@pytest.mark.parametrize("caso", ["firma_ajena", "vencido", "sin_certificados"])
def test_b3_sin_token_valido_no_se_borra_nada(cliente, idp, caso):
    _crear_cuenta(cliente)
    assert _pedir_identity(cliente).status_code == 200
    ahora = int(time.time())
    if caso == "sin_certificados":
        idp.transporte.falla_certificados = 503
        token = idp.firmar()
    else:
        token = idp.firmar(llave=idp.llaves.ajena) if caso == "firma_ajena" else idp.firmar(iat=ahora - 7200,
                                                                                           exp=ahora - 3600)
    assert _confirmar_identity(cliente, token=token).status_code in (401, 503)
    assert _borrados(idp) == [] and idp.alcances == []


def test_b3_el_transporte_real_usa_tope_de_8_segundos(monkeypatch):
    """Sin red: requests.Session.request reemplazado. Cada llamada de google-auth lleva el tope de TIEMPO_GOOGLE."""
    import requests

    vistos = []

    def falso(self, method, url, data=None, headers=None, timeout=None, **_):
        vistos.append((method, url, timeout))
        r = requests.Response()
        r.status_code, r._content = 200, b"{}"
        return r

    monkeypatch.setattr(requests.Session, "request", falso)
    pedido = verificacion_sms._transporte_google()
    assert pedido(URL_CERTIFICADOS, method="GET").status == 200
    assert pedido(URL_BORRAR, method="POST", body=b"{}", headers={}).status == 200
    assert vistos == [("GET", URL_CERTIFICADOS, 8), ("POST", URL_BORRAR, 8)]
    assert verificacion_sms.TIEMPO_GOOGLE == 8


def _comentario_de_tiempo_google() -> str:
    """Las líneas de comentario pegadas encima de `TIEMPO_GOOGLE = …` y la línea misma."""
    lineas = inspect.getsource(verificacion_sms).splitlines()
    i = next(n for n, l in enumerate(lineas) if l.startswith("TIEMPO_GOOGLE ="))
    inicio = i
    while inicio > 0 and lineas[inicio - 1].startswith("#"):
        inicio -= 1
    return " ".join(" ".join(lineas[inicio:i + 1]).replace("#", " ").split())


def test_b3_tiempo_google_no_acota_el_refresh_y_el_comentario_lo_dice(monkeypatch):
    """R3: en Cloud Run, compute_engine.Credentials.refresh llama al servidor de metadatos con su propio timeout, que
    pisa el de functools.partial, y reintenta con espera exponencial. El comentario de TIEMPO_GOOGLE da esas cifras
    (las que mide esta prueba en la versión instalada de google-auth) y no dice que acota las credenciales."""
    from google.auth import _exponential_backoff
    from google.auth.compute_engine import credentials as credenciales_gce

    topes, esperas = [], []
    monkeypatch.setattr(_exponential_backoff.time, "sleep", esperas.append)  # sin esperar de verdad

    def metadatos_caidos(url=None, method="GET", headers=None, timeout=None, **_):
        topes.append(timeout)
        raise errores_google.TransportError("servidor de metadatos sin respuesta")

    pedido = functools.partial(metadatos_caidos, timeout=verificacion_sms.TIEMPO_GOOGLE)
    with pytest.raises(errores_google.RefreshError):
        credenciales_gce.Credentials(scopes=[ALCANCE]).refresh(pedido)
    tope, intentos = topes[0], len(topes)
    assert set(topes) == {tope} and tope != verificacion_sms.TIEMPO_GOOGLE  # el tope de 8 s no llega
    peor = sum(topes) + sum(esperas)
    assert 25 <= peor <= 35, peor
    comentario = _comentario_de_tiempo_google()
    assert "certificados, credenciales y borrado" not in comentario
    for frase in ("metadatos", f"{tope} s por intento", f"{intentos} intentos", "~30 s"):
        assert frase in comentario, (frase, comentario)


# ---------- B4: la pantalla sin sesión vuelve a Mi IVA ----------

@pytest.mark.parametrize("credencial", ["ninguna", "cookie_inventada", "bearer_inventado", "sesion_cerrada"])
def test_b4_pantalla_sin_sesion_valida_vuelve_a_mi_iva(cliente, idp, credencial):
    from fastapi.testclient import TestClient

    cabeceras, cookies = {}, {}
    if credencial == "cookie_inventada":
        cookies[cuentas.COOKIE] = "sesion-inventada"
    elif credencial == "bearer_inventado":
        cabeceras["Authorization"] = "Bearer sesion-inventada"
    elif credencial == "sesion_cerrada":
        uid = _crear_cuenta(cliente)
        token = cuentas.crear_sesion(uid)
        cuentas.cerrar_sesion(token)
        cabeceras["Authorization"] = "Bearer " + token
    with TestClient(cliente.app, headers=cabeceras, cookies=cookies) as otro:
        r = otro.get(RUTA_IDENTITY, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/mi-iva"
    assert "application/json" not in r.headers.get("content-type", "")


def test_b4_con_sesion_la_pantalla_sigue_igual(cliente, idp):
    _crear_cuenta(cliente)
    r = cliente.get(RUTA_IDENTITY, follow_redirects=False)
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    assert "mi-iva-identity.js" in r.text


@pytest.mark.parametrize("canal", ["ninguno", "simulado"])
def test_b4_apagado_vuelve_a_mi_iva_con_o_sin_sesion(cliente, monkeypatch, canal):
    from fastapi.testclient import TestClient

    _config(monkeypatch, canal=canal)
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    monkeypatch.setattr(rutas_miva, "_limite_registro", LimiteMemoria(maximo=50, ventana_seg=3600))
    with TestClient(cliente.app) as anonimo:
        r = anonimo.get(RUTA_IDENTITY, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/mi-iva"
    _crear_cuenta(cliente)
    r = cliente.get(RUTA_IDENTITY, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/mi-iva"

# ---------- B5: docstring y pasos antes de activar ----------

def test_b5_docstring_describe_los_dos_caminos_del_post_y_google_auth():
    doc = verificacion_sms.__doc__
    flujo = doc[doc.index("Flujo"):doc.index("A qué número va")]
    paso1 = next(l for l in flujo.splitlines() if l.startswith("1. POST /api/sii/verificacion-sms "))
    assert "crea un código y lo envía por SMS al celular de la cuenta." not in paso1
    assert "Identity Platform" in flujo and "reserva" in flujo and "el navegador" in flujo
    assert "firebase-admin" not in doc and "google-auth" in doc and "accounts:delete" in doc


def _seccion_identity() -> str:
    texto = (RAIZ / "deploy" / "GOOGLE-CLOUD.md").read_text(encoding="utf-8")
    inicio = texto.index("### 9.5 ")
    return texto[inicio:texto.index("\n## ", inicio)]


@pytest.mark.parametrize("frase", [
    "SMS_CANAL=ninguno", "D1",
    "+56", "kickoffiva.cl", "localhost", "referente", "Identity Toolkit API", "reCAPTCHA", "presupuesto",
    "firebaseauth.users.delete", "firebaseauth.users.get", "kickoffivaBorrarCuentaSms", "número propio",
    "templates/privacidad.html", "FIREBASE_AUTH_EMULATOR_HOST",
    "SMS_CANAL=identity_platform", "IDENTITY_PLATFORM_API_KEY", "IDENTITY_PLATFORM_AUTH_DOMAIN",
    "IDENTITY_PLATFORM_PROJECT_ID", "IDENTITY_PLATFORM_APP_ID", "Vuelta atrás",
])
def test_b5_google_cloud_trae_los_pasos_antes_de_activar_identity(frase):
    assert frase in _seccion_identity()


def test_b5_google_cloud_corrige_el_informe_de_codex_sobre_el_tope():
    """El tope del servidor (3 solicitudes por hora y una por minuto) solo frena la pantalla: el SMS lo pide el
    navegador directo a Google con la configuración pública de la página. Los frenos de costo están en Google."""
    seccion = " ".join(_seccion_identity().split())
    assert "el tope del servidor no frena los SMS" in seccion
    assert "signInWithPhoneNumber" in seccion


def _paso(numero: int) -> str:
    seccion = _seccion_identity()
    inicio = seccion.index(f"\n{numero}. **")
    fin = seccion.find(f"\n{numero + 1}. **", inicio)
    return " ".join(seccion[inicio:fin if fin > 0 else None].split())


def test_b5_la_api_key_y_los_dominios_admiten_cada_origen_de_produccion():
    """R3: producción atiende con y sin www (ORIGENES de deploy/env-produccion.yaml y del Worker; el Worker solo
    redirige de http a https). Si el referente de la API key dejara fuera uno, quien entre por ese dominio vería «No
    pudimos enviarte el código» el día que se encienda."""
    env = (RAIZ / "deploy" / "env-produccion.yaml").read_text(encoding="utf-8")
    origenes = [o.strip() for o in re.search(r"^ORIGENES:\s*(.+)$", env, re.M).group(1).split(",")]
    assert "https://kickoffiva.cl" in origenes and "https://www.kickoffiva.cl" in origenes
    paso3, paso4 = _paso(3), _paso(4)
    for origen in origenes:
        assert f"`{origen}/*`" in paso4, origen
        assert f"`{origen.removeprefix('https://')}`" in paso3, origen


def test_b5_el_rol_para_borrar_va_en_el_proyecto_de_identity_platform():
    """R3: accounts:delete va a projects/{IDENTITY_PLATFORM_PROJECT_ID}. Si el rol se diera en otro proyecto, todo
    borrado daría 403. La guía dice que tienen que ser el mismo proyecto, o dónde va el rol si no lo son."""
    paso7, paso8 = _paso(7), _paso(8)
    for texto in (paso7, paso8):
        assert "IDENTITY_PLATFORM_PROJECT_ID" in texto and "mismo proyecto" in texto
    assert "403" in paso8


def test_b5_la_guia_enlaza_la_seccion_y_la_decision():
    texto = (RAIZ / "deploy" / "GOOGLE-CLOUD.md").read_text(encoding="utf-8")
    anexo = texto[texto.index("## Anexo A."):texto.index("## Anexo B.")]
    assert "Identity Platform" in anexo and "9.5" in anexo
    variables = texto[texto.index("### 2.5 Variables"):texto.index("### 2.6 ")]
    assert "identity_platform" in variables and "9.5" in variables
    cuentas_servicio = texto[texto.index("### 2.1 Cuentas"):texto.index("### 2.2 ")]
    assert "firebaseauth.users.delete" in cuentas_servicio

# ---------- Sondas de la revisión del 28-11 (test_revisor_identity_probe.py), ahora con tokens firmados ----------

@pytest.mark.parametrize("canal, publica, llave", [
    ("ninguno", False, True),            # producción hoy
    ("identity_platform", False, True),  # canal elegido sin los 4 valores públicos
    ("identity_platform", True, False),  # con los 4 valores, pero sin llave KMS para la clave
])
def test_sonda_produccion_sin_pantalla(cliente, monkeypatch, canal, publica, llave):
    from fastapi.testclient import TestClient

    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    monkeypatch.setattr(rutas_miva, "_limite_registro", LimiteMemoria(maximo=50, ventana_seg=3600))
    _crear_cuenta(cliente, CELULAR_PRUEBA)
    _config(monkeypatch, canal=canal, entorno="produccion", llave=llave)
    if publica:
        monkeypatch.setattr(verificacion_sms, "config", replace(
            verificacion_sms.config, identity_platform_api_key="k", identity_platform_auth_domain="x.firebaseapp.com",
            identity_platform_project_id="p", identity_platform_app_id="a"))
    r = cliente.get(RUTA_IDENTITY, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/mi-iva"
    estado = cliente.get(RUTA_SMS).json()
    assert "identityPlatform" not in estado and estado["disponible"] is False
    assert cliente.post(RUTA_SMS, json={"identityPlatform": True, "telefono": ""}).status_code == 503
    m = cliente.get("/mi-iva")
    csp = m.headers["Content-Security-Policy"]
    assert "firebasejs" not in csp and "recaptcha" not in csp and "mi-iva-identity" not in m.text
    with TestClient(cliente.app) as anonimo:
        assert anonimo.get(RUTA_IDENTITY, follow_redirects=False).status_code == 303  # B4


def test_sonda_csp_de_la_pantalla(cliente, idp):
    _crear_cuenta(cliente, CELULAR_PRUEBA)
    csp = cliente.get(RUTA_IDENTITY).headers["Content-Security-Policy"]
    assert "unsafe-eval" not in csp
    script = next(p for p in csp.split("; ") if p.startswith("script-src"))
    assert "'unsafe-inline'" not in script and "strict-dynamic" not in script


def _avanzar(idp, segundos: int = 61) -> None:
    idp.reloj.ahora += timedelta(seconds=segundos)


def test_sonda_la_ultima_solicitud_de_la_cuenta_anula_la_de_otra_sesion(cliente, idp):
    from tests.test_conexion_sii_lista import _otro_cliente

    uid = _crear_cuenta(cliente)
    with _otro_cliente(cliente, uid) as b:
        assert _pedir_identity(b).status_code == 200
        _avanzar(idp)
        assert _pedir_identity(cliente).status_code == 200  # deja sin efecto la solicitud de B
        token = idp.firmar(auth_time=int(idp.reloj.ahora.timestamp()))
        assert _confirmar_identity(cliente, token=token).status_code == 200
        assert _confirmar_identity(b, token=token).status_code == 401
        assert _vigente(b) is False


def test_sonda_una_sesion_robada_que_pide_despues_anula_la_solicitud_del_titular(cliente, idp):
    from tests.test_conexion_sii_lista import _otro_cliente

    uid = _crear_cuenta(cliente)
    assert _pedir_identity(cliente).status_code == 200
    with _otro_cliente(cliente, uid) as b:
        _avanzar(idp)
        assert _pedir_identity(b).status_code == 200
        token = idp.firmar(auth_time=int(idp.reloj.ahora.timestamp()))
        assert _confirmar_identity(cliente, token=token).status_code == 401


def _carrera(clientes, monkeypatch, token: str) -> list[int]:
    """Las dos confirmaciones pasan la verificación antes de que una termine de escribir."""
    import threading

    original = verificacion_sms.EnviadorIdentityPlatform._verificar

    def lento(self, id_token, proyecto):
        prueba = original(self, id_token, proyecto)
        time.sleep(0.4)
        return prueba

    monkeypatch.setattr(verificacion_sms.EnviadorIdentityPlatform, "_verificar", lento)
    resultados, barrera = [], threading.Barrier(len(clientes))

    def uno(c):
        barrera.wait()
        resultados.append(_confirmar_identity(c, token=token).status_code)

    hilos = [threading.Thread(target=uno, args=(c,)) for c in clientes]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join(30)
    return sorted(resultados)


def test_sonda_concurrencia_misma_sesion_mismo_token(cliente, idp, monkeypatch):
    from fastapi.testclient import TestClient

    uid = _crear_cuenta(cliente)
    cabeceras = {"Origin": "http://testserver", "Authorization": "Bearer " + cuentas.crear_sesion(uid)}
    with TestClient(cliente.app, headers=cabeceras) as c1, TestClient(cliente.app, headers=cabeceras) as c2:
        assert _pedir_identity(c1).status_code == 200
        assert _carrera([c1, c2], monkeypatch, idp.firmar()) == [200, 401]


def test_sonda_concurrencia_dos_cuentas_mismo_telefono_mismo_token(cliente, idp, monkeypatch):
    from tests.test_conexion_sii_lista import _otro_cliente

    _crear_cuenta(cliente)
    with _otro_cliente(cliente) as otra:
        _crear_cuenta(otra)
        assert _pedir_identity(cliente).status_code == 200 and _pedir_identity(otra).status_code == 200
        assert _carrera([cliente, otra], monkeypatch, idp.firmar()) == [200, 401]


@pytest.mark.parametrize("cuerpo", [{"idToken": ""}, {"idToken": "x", "codigo": "123456"}, {"codigo": "123456"}, {}])
def test_sonda_cuerpos_mal_formados_no_llegan_a_google(cliente, idp, cuerpo):
    _crear_cuenta(cliente)
    assert _pedir_identity(cliente).status_code == 200
    assert cliente.post(RUTA_SMS + "/confirmar", json=cuerpo).status_code == 422
    assert idp.transporte.llamadas == []


def test_sonda_el_canal_simulado_sigue_igual(cliente, monkeypatch):
    _config(monkeypatch, canal="simulado")
    monkeypatch.setattr(claves_sii, "config", replace(claves_sii.config, llaves_modo="local"))
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    monkeypatch.setattr(rutas_miva, "_limite_registro", LimiteMemoria(maximo=50, ventana_seg=3600))
    _crear_cuenta(cliente, CELULAR_PRUEBA)
    estado = cliente.get(RUTA_SMS).json()
    assert "identityPlatform" not in estado and estado["disponible"] is True
    assert cliente.post(RUTA_SMS, json={}).status_code == 200
    r = cliente.post(RUTA_SMS + "/confirmar", json={"codigo": verificacion_sms.ultimo_simulado()})
    assert r.status_code == 200 and _vigente(cliente) is True
    assert cliente.get(RUTA_IDENTITY, follow_redirects=False).status_code == 303


def test_sonda_el_tope_del_servidor_no_cierra_la_pantalla(cliente, idp):
    """Lo que documenta deploy/GOOGLE-CLOUD.md, 9.5: después del 429 la página sigue entregando la configuración
    pública y el SMS lo pide el navegador directo a Google. Por eso los frenos de costo van en Google."""
    import html

    _crear_cuenta(cliente)
    assert _pedir_identity(cliente).status_code == 200
    assert _pedir_identity(cliente).status_code == 429
    pagina = cliente.get(RUTA_IDENTITY)
    crudo = re.search(r"data-firebase='([^']+)'", pagina.text).group(1)
    assert pagina.status_code == 200 and json.loads(html.unescape(crudo))["apiKey"] == "api-key-de-prueba"
    js = (RAIZ / "static" / "js" / "mi-iva-identity.js").read_text(encoding="utf-8")
    assert "signInWithPhoneNumber(auth, datos.telefono, verificador)" in js