"""API de Mi IVA. Misma forma que la API publicada en api.kickoffiva.cl (docs/API-MI-IVA-EN-VIVO.md), con
sesión en cookie HttpOnly (el token no queda al alcance de JavaScript) y control de origen en cada escritura."""

from __future__ import annotations

import hmac
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from .. import claves_sii, clasificador, consentimientos, contabilidad, rut
from ..cifrado import cifrador
from ..claves_sii import cifrar as cifrar_sii
from ..config import config
from ..db import sesion
from ..miva import acceso_celular, acceso_correo, borrado, carga, cierre, cuentas, disparar, rcv, verificacion_sms
from ..miva import sincronizar_sii as sync_sii
from ..modelos import Auditoria, Documento, Empresa, SesionUsuario, Usuario
from ..seguridad import LimiteMemoria, detalle_auditoria, exigir_carga, exigir_origen, ip_cliente

router = APIRouter()
_limite_login = LimiteMemoria(maximo=10, ventana_seg=600)
_limite_registro = LimiteMemoria(maximo=5, ventana_seg=3600)
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")
# Huellas de IP con contexto por tabla: la misma IP no enlaza una fila de códigos con una de consentimientos.
CTX_IP_CODIGOS, CTX_IP_CONSENTIMIENTOS = "ip.codigos", "ip.consentimientos"
MAX_RCV = 5 * 1024 * 1024
Escritura = [Depends(exigir_origen)]


def _usuario_json(u: Usuario) -> dict:
    d = u.abrir()
    return {"id": u.id, "nombre": d["nombre"], "email": d.get("email") or "", "telefono": d.get("telefono") or None,
            "conPassword": cuentas.tiene_password(u)}


def _con_cookie(datos: dict, token: str, status: int = 200) -> JSONResponse:
    r = JSONResponse(datos, status_code=status)
    r.set_cookie(cuentas.COOKIE, token, max_age=int(cuentas.DURACION_SESION.total_seconds()), httponly=True,
                 secure=config.produccion, samesite="strict", path="/")
    return r


# ---------------------------------------------------------------- cuentas

class Consentimiento(BaseModel):
    terminos: bool = False
    whatsapp: bool = False


REGIMENES = {"no_se", "propyme_general", "propyme_transparente", "semi_integrado", "renta_presunta"}


class NuevaEmpresa(BaseModel):
    nombre: str = Field(min_length=1, max_length=150)
    rut: str = Field(max_length=20)
    giro: str = Field(default="", max_length=150)
    regimen: str = Field(default="no_se", max_length=30)
    comuna: str = Field(default="", max_length=60)


class Registro(BaseModel):
    nombre: str = Field(min_length=1, max_length=120)
    email: str = Field(max_length=160)
    password: str = Field(max_length=200)
    telefono: str = Field(default="", max_length=20)
    consentimiento: Consentimiento = Consentimiento()
    # El formulario la exige; en la API es opcional para no romper la versión publicada
    empresa: NuevaEmpresa | None = None


def _limpio(t: str) -> str:
    return re.sub(r"\s+", " ", t).strip()


def _telefono_opcional(valor: str) -> str:
    if not valor.strip():
        return ""
    telefono = re.sub(r"[^0-9+]", "", valor)
    if not re.fullmatch(r"[0-9+\s().-]+", valor) or not re.fullmatch(r"(\+?56)?9[0-9]{8}", telefono):
        raise HTTPException(422, "Revisa tu WhatsApp: debe ser un celular chileno (ej: +56 9 1234 5678).")
    return telefono


def _es_correo_duplicado(error: IntegrityError) -> bool:
    """Reconoce solo la unicidad de usuarios.email_hash, no otras restricciones."""
    original = error.orig
    if isinstance(original, sqlite3.IntegrityError):
        return (getattr(original, "sqlite_errorcode", None) == sqlite3.SQLITE_CONSTRAINT_UNIQUE
                and str(original) == "UNIQUE constraint failed: usuarios.email_hash")
    # PostgreSQL: pg8000 (Cloud SQL) entrega los campos del servidor en args[0].
    campos = original.args[0] if original.args else None
    if isinstance(campos, dict):
        return (campos.get("C") == "23505" and campos.get("t") == "usuarios"
                and campos.get("n") == "usuarios_email_hash_key")
    # psycopg/psycopg2 (PostgreSQL local o Auth Proxy).
    diagnostico = getattr(original, "diag", None)
    return ((getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)) == "23505"
            and getattr(diagnostico, "table_name", None) == "usuarios"
            and getattr(diagnostico, "constraint_name", None) == "usuarios_email_hash_key")


@contextmanager
def _sesion_registro(mensaje_duplicado: str):
    try:
        with sesion() as s:
            yield s
    except IntegrityError as error:
        # sesion() ya revirtió TODO, incluido el canje OTP. No consultar una sesión fallida
        # ni convertir en duplicado errores de teléfono, empresa, FK o campos obligatorios.
        if _es_correo_duplicado(error):
            raise HTTPException(409, mensaje_duplicado) from error
        raise


def _validar_empresa(d: NuevaEmpresa) -> str:
    if not _limpio(d.nombre):
        raise HTTPException(422, "Escribe el nombre o razón social de la empresa.")
    if not rut.valido(d.rut):
        raise HTTPException(422, "Revisa el RUT de la empresa.")
    if d.regimen not in REGIMENES:
        raise HTTPException(422, "Elige un régimen tributario de la lista.")
    if not re.search(r"[A-Za-zÁÉÍÓÚÑÜáéíóúñü]", d.nombre):
        raise HTTPException(422, "Escribe el nombre o razón social de la empresa.")
    if _limpio(d.comuna) and (re.search(r"\d", d.comuna) or len(_limpio(d.comuna)) < 3):
        raise HTTPException(422, "Revisa la comuna.")
    return rut.normalizar(d.rut)


def _crear_empresa(s, usuario: Usuario, d: NuevaEmpresa, r: str) -> Empresa:
    c = cifrador()
    if s.scalar(select(Empresa.id).where(Empresa.usuario_id == usuario.id, Empresa.rut_hash == c.indice(r, "rut_empresa"))):
        raise HTTPException(409, "Ya registraste esa empresa.")
    if len(list(s.scalars(select(Empresa.id).where(Empresa.usuario_id == usuario.id)))) >= 20:
        raise HTTPException(422, "Máximo 20 empresas por cuenta.")
    datos = {"nombre": _limpio(d.nombre), "rut": r, "giro": _limpio(d.giro), "regimen": d.regimen,
             "comuna": _limpio(d.comuna)}
    e = Empresa(usuario_id=usuario.id, rut_hash=c.indice(r, "rut_empresa"))
    e.sellar(datos)
    s.add(e)
    s.flush()
    usuario.empresa_activa_id = e.id
    return e


@router.post("/api/auth/register", dependencies=Escritura)
def registrar(d: Registro, request: Request):
    ip = ip_cliente(request)
    _limite_registro.revisar(ip)
    email, nombre = d.email.strip().lower(), re.sub(r"\s+", " ", d.nombre).strip()
    telefono = _telefono_opcional(d.telefono)
    if not EMAIL_RE.match(email):
        raise HTTPException(422, "Correo inválido.")
    if len(nombre) < 2 or re.search(r"\d", nombre) or not re.search(r"[A-Za-zÁÉÍÓÚÑÜáéíóúñü]", nombre):
        raise HTTPException(422, "Escribe tu nombre (solo letras).")
    if len(d.password) < 8:
        raise HTTPException(422, "La contraseña debe tener mínimo 8 caracteres.")
    if not d.consentimiento.terminos:
        raise HTTPException(422, "Debes aceptar los Términos y la Política de Privacidad.")
    rut_empresa = _validar_empresa(d.empresa) if d.empresa else None  # antes de crear nada
    c = cifrador()
    email_hash = c.indice(email, "email")
    with _sesion_registro("Ya existe una cuenta con ese correo. Inicia sesión.") as s:
        if s.scalar(select(Usuario.id).where(Usuario.email_hash == email_hash)):
            raise HTTPException(409, "Ya existe una cuenta con ese correo. Inicia sesión.")
        # todo lo de la cuenta, también la contraseña, va dentro de su sobre (sellar reemplaza el contenido completo)
        u = Usuario(email_hash=email_hash)
        u.sellar({"nombre": nombre, "email": email, "telefono": telefono,
                  "password_hash": cuentas.hash_password(d.password)})
        s.add(u)
        s.flush()  # la cuenta existe antes de sellar su empresa (es la dueña de ese sobre)
        # el teléfono queda solo como dato de contacto: para entrar con el celular hay que verificarlo con su código
        ip_hash = c.indice(ip, CTX_IP_CONSENTIMIENTOS)
        consentimientos.registrar(s, email_hash, "terminos_miva", True, "registro", ip_hash)
        if telefono:
            consentimientos.registrar(s, email_hash, "whatsapp_miva", d.consentimiento.whatsapp, "registro", ip_hash)
        # cuenta y empresa en la misma transacción: o quedan las dos, o ninguna
        empresa = _empresa_json(_crear_empresa(s, u, d.empresa, rut_empresa), u.empresa_activa_id) if d.empresa else None
        usuario = _usuario_json(u)
        uid = u.id
    return _con_cookie({"user": usuario, "empresa": empresa}, cuentas.crear_sesion(uid, "registro_clave"), 201)


class Login(BaseModel):
    email: str = Field(max_length=160)
    password: str = Field(max_length=200)


@router.post("/api/auth/login", dependencies=Escritura)
def login(d: Login, request: Request):
    _limite_login.revisar(ip_cliente(request))
    error = HTTPException(401, "Correo o contraseña incorrectos.")
    email_hash = cifrador().indice(d.email.strip().lower(), "email")
    ahora = datetime.now(timezone.utc)
    with sesion() as s:
        u = s.scalar(select(Usuario).where(Usuario.email_hash == email_hash))
        if u is None:
            cuentas.verificar_ficticio(d.password)
            raise error
        bloqueo = u.bloqueado_hasta and (u.bloqueado_hasta if u.bloqueado_hasta.tzinfo else u.bloqueado_hasta.replace(tzinfo=timezone.utc))
        if bloqueo and bloqueo > ahora:
            raise HTTPException(429, "Demasiados intentos. Espera 15 minutos o recupera tu contraseña.")
        if not cuentas.verificar_password(d.password, u.password_hash):
            u.intentos_fallidos += 1
            if u.intentos_fallidos >= cuentas.MAX_INTENTOS:
                u.bloqueado_hasta, u.intentos_fallidos = ahora + cuentas.BLOQUEO, 0
            s.commit()
            raise error
        u.intentos_fallidos, u.bloqueado_hasta = 0, None
        usuario, uid, comprobada = _usuario_json(u), u.id, u.password_hash
        # entrar con correo y contraseña no convierte el teléfono de contacto en una forma de entrar: nadie
        # demostró que ese número sea suyo (ver acceso_celular.verificar)
    try:
        token = cuentas.crear_sesion(uid, "clave", password_hash=comprobada)
    except cuentas.CredencialRevocada:
        raise error from None  # la contraseña se revocó entre la comprobación y la sesión (Codex E2-2B, hallazgo 4)
    return _con_cookie({"user": usuario}, token)


@router.post("/api/auth/salir", dependencies=Escritura)
def salir(request: Request):
    token = cuentas.token_de(request)
    if token:
        cuentas.cerrar_sesion(token)
    return _sin_cookie(JSONResponse({"ok": True}))


def _sin_cookie(r: JSONResponse) -> JSONResponse:
    r.delete_cookie(cuentas.COOKIE, path="/", httponly=True, secure=config.produccion, samesite="strict")
    return r


@router.get("/api/auth/yo")
def yo(u: Usuario = Depends(cuentas.usuario_actual)):
    return {"user": _usuario_json(u)}


# ---------------------------------------------------------------- entrar con el celular (código por WhatsApp)

_limite_codigo = LimiteMemoria(maximo=6, ventana_seg=3600)


def _exigir_acceso_celular() -> None:
    """Con ACCESO_CELULAR apagado (sin plantilla de WhatsApp aprobada) no se piden ni se aceptan códigos."""
    if not config.acceso_celular:
        raise HTTPException(503, "El ingreso con el celular todavía no está disponible. Entra con tu correo y contraseña.")

_limite_verificar = LimiteMemoria(maximo=20, ventana_seg=600)


class PedirCodigo(BaseModel):
    telefono: str = Field(max_length=20)


@router.post("/api/auth/codigo", dependencies=Escritura)
def pedir_codigo(d: PedirCodigo, request: Request):
    """Envía un código de 6 números por WhatsApp. Responde lo mismo exista o no la cuenta."""
    _exigir_acceso_celular()
    ip = ip_cliente(request)
    _limite_codigo.revisar(ip)
    t = acceso_celular.pedir(d.telefono, cifrador().indice(ip, CTX_IP_CODIGOS))
    return {"enviado": True, "canal": "whatsapp", "terminacion": t[-4:]}


class VerificarCodigo(BaseModel):
    telefono: str = Field(max_length=20)
    codigo: str = Field(max_length=10)


@router.post("/api/auth/codigo/verificar", dependencies=Escritura)
def verificar_codigo(d: VerificarCodigo, request: Request):
    """Código correcto: si el celular tiene cuenta, abre la sesión; si es nuevo, entrega un pase para crearla."""
    _exigir_acceso_celular()
    _limite_verificar.revisar(ip_cliente(request))
    uid, pase = acceso_celular.verificar(d.telefono, d.codigo)
    if uid is None:
        return {"nuevo": True, "pase": pase}
    with sesion() as s:
        u = s.get(Usuario, uid)
        u.intentos_fallidos, u.bloqueado_hasta = 0, None
        usuario = _usuario_json(u)
    return _con_cookie({"user": usuario}, cuentas.crear_sesion(uid, "celular"))


class RegistroCelular(BaseModel):
    pase: str = Field(max_length=100)
    telefono: str = Field(max_length=20)
    nombre: str = Field(min_length=1, max_length=120)
    email: str = Field(default="", max_length=160)
    consentimiento: Consentimiento = Consentimiento()
    empresa: NuevaEmpresa


@router.post("/api/auth/registro-celular", dependencies=Escritura)
def registro_celular(d: RegistroCelular, request: Request):
    """Crea la cuenta de un celular ya verificado, con su empresa. Sin contraseña: entra siempre con código."""
    _exigir_acceso_celular()
    ip = ip_cliente(request)
    _limite_registro.revisar(ip)
    nombre, email = re.sub(r"\s+", " ", d.nombre).strip(), d.email.strip().lower()
    if len(nombre) < 2 or re.search(r"\d", nombre) or not re.search(r"[A-Za-zÁÉÍÓÚÑÜáéíóúñü]", nombre):
        raise HTTPException(422, "Escribe tu nombre (solo letras).")
    if email and not EMAIL_RE.match(email):
        raise HTTPException(422, "Revisa tu correo, o déjalo en blanco.")
    if not d.consentimiento.terminos:
        raise HTTPException(422, "Debes aceptar los Términos y la Política de Privacidad.")
    rut_empresa = _validar_empresa(d.empresa)
    telefono = acceso_celular.normalizar(d.telefono)
    c = cifrador()
    with _sesion_registro("Ese correo ya tiene una cuenta. Entra con tu correo y contraseña.") as s:
        huella_telefono = acceso_celular.huella_telefono(telefono)
        acceso_celular.bloquear_vinculo_telefono(s, huella_telefono)
        # el pase se quema en esta misma transacción: si la cuenta no se crea (409, etc.), se deshace y sigue sirviendo
        th = acceso_celular.canjear_pase(d.pase, s)
        if not hmac.compare_digest(th, huella_telefono):
            s.commit()  # con otro número el pase se quema igual: así no se puede probar número por número
            raise HTTPException(401, "Ese no es el celular que verificaste. Pide un código nuevo.")
        if s.scalar(select(Usuario.id).where(Usuario.telefono_hash == th)):
            raise HTTPException(409, "Ese celular ya tiene una cuenta. Pide un código para entrar.")
        email_hash = c.indice(email, "email") if email else None
        if email_hash and s.scalar(select(Usuario.id).where(Usuario.email_hash == email_hash)):
            raise HTTPException(409, "Ese correo ya tiene una cuenta. Entra con tu correo y contraseña.")
        u = Usuario(email_hash=email_hash, telefono_hash=th)
        u.sellar({"nombre": nombre, "email": email, "telefono": "+" + telefono, "telefono_verificado": True,
                  "password_hash": cuentas.SIN_PASSWORD})
        s.add(u)
        s.flush()
        ip_hash = c.indice(ip, CTX_IP_CONSENTIMIENTOS)
        consentimientos.registrar(s, th, "terminos_miva", True, "registro_celular", ip_hash)
        consentimientos.registrar(s, th, "whatsapp_miva", d.consentimiento.whatsapp, "registro_celular", ip_hash)
        empresa = _empresa_json(_crear_empresa(s, u, d.empresa, rut_empresa), u.empresa_activa_id)
        usuario, uid = _usuario_json(u), u.id
    return _con_cookie({"user": usuario, "empresa": empresa}, cuentas.crear_sesion(uid, "registro_celular"), 201)


# ---------------------------------------------------------------- entrar con el correo (código por correo)

def _exigir_acceso_correo() -> None:
    """Con ACCESO_CORREO apagado no se piden ni se aceptan códigos por correo."""
    if not config.acceso_correo:
        raise HTTPException(503, "El ingreso con un código al correo todavía no está disponible. Entra con tu correo y contraseña.")


class PedirCodigoCorreo(BaseModel):
    email: str = Field(max_length=160)


@router.post("/api/auth/codigo-correo", dependencies=Escritura)
def pedir_codigo_correo(d: PedirCodigoCorreo, request: Request):
    """Envía un código de 6 números al correo. Responde lo mismo exista o no la cuenta."""
    _exigir_acceso_correo()
    ip = ip_cliente(request)
    _limite_codigo.revisar(ip)
    acceso_correo.pedir(d.email, cifrador().indice(ip, CTX_IP_CODIGOS))
    return {"enviado": True, "canal": "correo"}


class VerificarCodigoCorreo(BaseModel):
    email: str = Field(max_length=160)
    codigo: str = Field(max_length=10)


@router.post("/api/auth/codigo-correo/verificar", dependencies=Escritura)
def verificar_codigo_correo(d: VerificarCodigoCorreo, request: Request):
    """Código correcto: si el correo tiene cuenta, abre la sesión; si es nuevo, entrega un pase para crearla."""
    _exigir_acceso_correo()
    _limite_verificar.revisar(ip_cliente(request))
    with sesion() as s:
        eh, fila = acceso_correo.consumir(s, d.email, d.codigo)
        u = s.scalar(select(Usuario).where(Usuario.email_hash == eh))
        if u is None:
            return {"nuevo": True, "pase": acceso_correo.dar_pase(fila)}
        if not u.email_verificado:
            if u.telefono_hash and not cuentas.tiene_password(u):
                # Cuenta creada con el celular (ese sí verificado): el correo que anotó es solo de contacto y nadie
                # demostró que fuera suyo, así que no sirve para entrar a esa cuenta.
                s.commit()  # el código se gasta igual: sirve una sola vez
                raise HTTPException(409, "Ese correo está en una cuenta que entra con el celular. Entra con tu celular.")
            # Primera vez que alguien demuestra que este correo es suyo. Quien creó la cuenta con contraseña nunca lo
            # demostró: desde ahora manda el correo. La contraseña deja de servir y se cierran las sesiones abiertas
            # (si otra persona había creado la cuenta con un correo ajeno, queda fuera).
            u.password_hash = cuentas.SIN_PASSWORD
            s.execute(delete(SesionUsuario).where(SesionUsuario.usuario_id == u.id))
            u.email_verificado = True
            s.add(Auditoria(evento="correo_verificado", actor="titular",
                            detalle=detalle_auditoria("correo_verificado", usuario=u.id)))
        u.intentos_fallidos, u.bloqueado_hasta = 0, None
        usuario, uid = _usuario_json(u), u.id
    return _con_cookie({"user": usuario}, cuentas.crear_sesion(uid, "correo"))


class RegistroCorreo(BaseModel):
    pase: str = Field(max_length=100)
    email: str = Field(max_length=160)
    nombre: str = Field(min_length=1, max_length=120)
    telefono: str = Field(default="", max_length=20)  # WhatsApp de contacto, opcional (no sirve para entrar)
    consentimiento: Consentimiento = Consentimiento()
    empresa: NuevaEmpresa


@router.post("/api/auth/registro-correo", dependencies=Escritura)
def registro_correo(d: RegistroCorreo, request: Request):
    """Crea la cuenta de un correo ya verificado, con su empresa. Sin contraseña: entra siempre con código."""
    _exigir_acceso_correo()
    ip = ip_cliente(request)
    _limite_registro.revisar(ip)
    nombre, telefono = re.sub(r"\s+", " ", d.nombre).strip(), _telefono_opcional(d.telefono)
    if len(nombre) < 2 or re.search(r"\d", nombre) or not re.search(r"[A-Za-zÁÉÍÓÚÑÜáéíóúñü]", nombre):
        raise HTTPException(422, "Escribe tu nombre (solo letras).")
    if not d.consentimiento.terminos:
        raise HTTPException(422, "Debes aceptar los Términos y la Política de Privacidad.")
    rut_empresa = _validar_empresa(d.empresa)
    email = acceso_correo.normalizar(d.email)
    c = cifrador()
    with _sesion_registro("Ese correo ya tiene una cuenta. Pide un código para entrar.") as s:
        # el pase se quema en esta misma transacción: si la cuenta no se crea (409, etc.), se deshace y sigue sirviendo
        eh = acceso_correo.canjear_pase(d.pase, s)
        if not hmac.compare_digest(eh, acceso_correo.huella(email)):
            s.commit()  # con otro correo el pase se quema igual: así no se puede probar correo por correo
            raise HTTPException(401, "Ese no es el correo que verificaste. Pide un código nuevo.")
        if s.scalar(select(Usuario.id).where(Usuario.email_hash == eh)):
            raise HTTPException(409, "Ese correo ya tiene una cuenta. Pide un código para entrar.")
        # el teléfono queda solo como dato de contacto: para entrar con el celular hay que verificarlo con su código
        u = Usuario(email_hash=eh)
        u.sellar({"nombre": nombre, "email": email, "telefono": telefono, "email_verificado": True,
                  "password_hash": cuentas.SIN_PASSWORD})
        s.add(u)
        s.flush()
        ip_hash = c.indice(ip, CTX_IP_CONSENTIMIENTOS)
        consentimientos.registrar(s, eh, "terminos_miva", True, "registro_correo", ip_hash)
        if telefono:
            consentimientos.registrar(s, eh, "whatsapp_miva", d.consentimiento.whatsapp, "registro_correo", ip_hash)
        empresa = _empresa_json(_crear_empresa(s, u, d.empresa, rut_empresa), u.empresa_activa_id)
        usuario, uid = _usuario_json(u), u.id
    return _con_cookie({"user": usuario, "empresa": empresa}, cuentas.crear_sesion(uid, "registro_correo"), 201)


class Borrado(BaseModel):
    password: str = Field(default="", max_length=200)
    confirmar: str = Field(default="", max_length=20)  # cuentas sin contraseña (entran con el celular): «ELIMINAR»


@router.post("/api/cuenta/eliminar", dependencies=Escritura)
def eliminar_cuenta(d: Borrado, u: Usuario = Depends(cuentas.usuario_actual)):
    """Derecho de supresión: borra la cuenta, sus empresas, claves, documentos, trabajadores y liquidaciones."""
    if not cuentas.tiene_password(u):
        if d.confirmar.strip().upper() != "ELIMINAR":
            raise HTTPException(401, "Escribe ELIMINAR para confirmar.")
    elif not cuentas.verificar_password(d.password, u.password_hash):
        raise HTTPException(401, "Contraseña incorrecta.")
    with sesion() as s:
        # Módulo único de borrado (app/miva/borrado.py): registra la supresión antes del primer DELETE, deja sin
        # efecto una pasada del SII en vuelo y deriva las tablas de Base.metadata (lote 2B.1, 2B.4 y 2B.6).
        try:
            borrado.borrar_cuenta(s, u.id)
        except ValueError as x:  # la cuenta ya no existe (se borró en otra pestaña)
            raise HTTPException(401, "Sesión expirada. Vuelve a ingresar.") from x
    return _sin_cookie(JSONResponse({"ok": True}))


# ---------------------------------------------------------------- empresas

def _empresa_json(e: Empresa, activa_id: int | None) -> dict:
    d = e.abrir()
    return {"id": e.id, "nombre": d["nombre"], "rut": rut.formatear(d["rut"]), "giro": d.get("giro") or "",
            "regimen": d.get("regimen") or "no_se", "comuna": d.get("comuna") or "", "tasaPpm": float(e.tasa_ppm or 0),
            "siiConectado": e.sii_clave_cifrada is not None, "activa": e.id == activa_id}


def _empresa_activa(s, u: Usuario) -> Empresa:
    e = s.get(Empresa, u.empresa_activa_id) if u.empresa_activa_id else None
    if e is None or e.usuario_id != u.id:
        raise HTTPException(404, "Primero registra tu empresa.")
    e.abrir()  # usuario_id está en claro: el sobre (dueño «u<id>») confirma que la empresa es de esta cuenta
    return e


@router.get("/api/empresas")
def empresas(u: Usuario = Depends(cuentas.usuario_actual)):
    with sesion() as s:
        return {"empresas": [_empresa_json(e, u.empresa_activa_id)
                             for e in s.scalars(select(Empresa).where(Empresa.usuario_id == u.id).order_by(Empresa.id))]}


@router.post("/api/empresas", dependencies=Escritura)
def crear_empresa(d: NuevaEmpresa, u: Usuario = Depends(cuentas.usuario_actual)):
    r = _validar_empresa(d)
    with sesion() as s:
        e = _crear_empresa(s, s.get(Usuario, u.id), d, r)
        return JSONResponse(_empresa_json(e, e.id), status_code=201)


@router.post("/api/empresas/{empresa_id}/activar", dependencies=Escritura)
def activar(empresa_id: int, u: Usuario = Depends(cuentas.usuario_actual)):
    with sesion() as s:
        e = s.get(Empresa, empresa_id)
        if e is None or e.usuario_id != u.id:
            raise HTTPException(404, "Empresa no encontrada.")
        s.get(Usuario, u.id).empresa_activa_id = e.id
        return _empresa_json(e, e.id)


@router.delete("/api/empresas/{empresa_id}", dependencies=Escritura)
def borrar_empresa(empresa_id: int, u: Usuario = Depends(cuentas.usuario_actual)):
    """Borra una empresa de la cuenta y todo lo de ella (lote 2B.1). La cuenta y sus otras empresas quedan."""
    with sesion() as s:
        e = s.get(Empresa, empresa_id)
        if e is None or e.usuario_id != u.id:
            raise HTTPException(404, "Empresa no encontrada.")
        e.abrir()  # el sobre (dueño «u<id>») confirma que es de esta cuenta
        borrado.borrar_empresa(s, empresa_id)
        activa = s.get(Usuario, u.id).empresa_activa_id
    return {"ok": True, "empresaActiva": activa}


@router.get("/api/empresa")
def empresa(u: Usuario = Depends(cuentas.usuario_actual)):
    with sesion() as s:
        return _empresa_json(_empresa_activa(s, u), u.empresa_activa_id)


class CambioEmpresa(BaseModel):
    tasaPpm: float = Field(ge=0, le=20)


@router.put("/api/empresa", dependencies=Escritura)
def cambiar_empresa(d: CambioEmpresa, u: Usuario = Depends(cuentas.usuario_actual)):
    with sesion() as s:
        e = _empresa_activa(s, u)
        e.tasa_ppm = round(d.tasaPpm, 3)
        return _empresa_json(e, e.id)


class ClaveSii(BaseModel):
    # Forma normal: el navegador cifra {empresa, rut, clave} con la llave pública y manda solo el sobre.
    version: str = Field(default="", max_length=20)
    cifrado: str = Field(default="", max_length=1000)
    # Forma antigua (clave en claro): solo si SII_CLAVE_EN_CLARO=1 (desarrollo y API antigua); apagada en producción
    rutSii: str = Field(default="", max_length=20)
    claveSii: str = Field(default="", max_length=100)
    # Empresa para la que se cifró el sobre (va también dentro): si en otra pestaña se cambió de empresa, se rechaza
    empresa: int | None = None


@router.get("/api/sii/llave-publica")
def llave_publica_sii(empresa: int | None = None, u: Usuario = Depends(cuentas.usuario_actual)):
    """Llave pública para que el navegador cifre la clave del SII. Kickoff no puede abrir lo que se cifre con ella:
    la llave privada vive en KMS y solo la usa el Job que se conecta al SII."""
    if not claves_sii.sobre_disponible():
        raise HTTPException(503, "Por ahora conéctate con el Mandatario Digital (la opción recomendada).")
    with sesion() as s:
        empresa_id = _empresa_activa(s, u).id
    if empresa is not None and empresa != empresa_id:
        raise HTTPException(409, "Cambiaste de empresa en otra pestaña. Recarga esta página y vuelve a escribir tu clave.")
    return {**claves_sii.llave_publica(), "empresa": empresa_id}


_limite_sms = LimiteMemoria(maximo=6, ventana_seg=3600)
_limite_sms_verificar = LimiteMemoria(maximo=10, ventana_seg=600)


class PedirSms(BaseModel):
    telefono: str = Field(default="", max_length=20)  # solo si la cuenta no tiene celular anotado
    identityPlatform: bool = False


class ConfirmarSms(BaseModel):
    codigo: str | None = Field(default=None, max_length=10)
    telefono: str = Field(default="", max_length=20)
    idToken: str | None = Field(default=None, max_length=16384)


def _rechazo_sms(x: HTTPException, u: Usuario, telefono: str) -> JSONResponse:
    """El mismo estado y el mismo «error» de siempre, más un dato para la pantalla: `hayCodigo`, si queda un código
    ya enviado que todavía sirve. Así la pantalla no adivina por el texto ni pide otro SMS a ciegas: cuando no se
    envió uno nuevo (429: recién se mandó uno, tope de la hora o límite de la cuenta) o el que se escribió no sirvió
    (401), sabe si la persona puede escribir el último que le llegó o si tiene que pedir otro. Sin el número ni el
    código."""
    return JSONResponse({"error": x.detail, "hayCodigo": verificacion_sms.codigo_pendiente(u.id, telefono)},
                        status_code=x.status_code)


@router.get("/api/sii/verificacion-sms")
def estado_sms_clave_sii(request: Request, u: Usuario = Depends(cuentas.usuario_actual)):
    """Solo lectura, para la pantalla de Mi IVA (verificacion_sms.estado): si hoy hay por dónde mandar el código, si
    la cuenta ya tiene celular, si queda un código sin usar y cuánto le queda a la confirmación de esta sesión. No
    envía nada y no trae el número ni el código."""
    return JSONResponse(verificacion_sms.estado(u.id, cuentas.token_de(request)), headers={"Cache-Control": "no-store"})


@router.post("/api/sii/verificacion-sms", dependencies=Escritura)
def pedir_sms_clave_sii(d: PedirSms, request: Request, u: Usuario = Depends(cuentas.usuario_actual)):
    """Envía el código o prepara su envío en la pantalla de Identity Platform."""
    identity = verificacion_sms.usa_identity_platform()
    if identity and not d.identityPlatform and verificacion_sms.clave_lista():
        return {"identityPlatform": True}  # Mi IVA navega a la página de verificación si no conocía aún el canal
    if d.identityPlatform and not identity:
        raise HTTPException(503, "La verificación por SMS cambió. Vuelve a Mi IVA e inténtalo desde allí.")
    ip = ip_cliente(request)
    try:
        _limite_sms.revisar(f"u{u.id}")  # por cuenta: la ruta exige sesión
        ip_hash = cifrador().indice(ip, CTX_IP_CODIGOS)
        if identity:
            telefono = verificacion_sms.EnviadorIdentityPlatform().preparar(
                u.id, cuentas.token_de(request), d.telefono, ip_hash)
            # Solo la página autenticada que solicita el mensaje necesita el destino en claro.
            return JSONResponse({"identityPlatform": True, "canal": "sms", "telefono": telefono},
                                headers={"Cache-Control": "no-store"})
        verificacion_sms.pedir(u.id, d.telefono, ip_hash)
    except HTTPException as x:
        if x.status_code != 429:
            raise
        return _rechazo_sms(x, u, d.telefono)  # no se envió otro código
    return {"enviado": True, "canal": verificacion_sms.canal_para_pantalla() or "sms"}


@router.post("/api/sii/verificacion-sms/confirmar", dependencies=Escritura)
def confirmar_sms_clave_sii(d: ConfirmarSms, request: Request, u: Usuario = Depends(cuentas.usuario_actual)):
    try:
        _limite_sms_verificar.revisar(f"u{u.id}")
        token_sesion = cuentas.token_de(request)
        if verificacion_sms.usa_identity_platform():
            if not d.idToken or d.codigo is not None:
                raise HTTPException(422, "Completa la verificación en la pantalla de Mi IVA.")
            verificacion_sms.EnviadorIdentityPlatform().confirmar(u.id, token_sesion, d.idToken, d.telefono)
        else:
            if d.codigo is None or d.idToken is not None:
                raise HTTPException(422, "Escribe el código que te enviamos.")
            verificacion_sms.confirmar(u.id, token_sesion, d.codigo, d.telefono)
    except HTTPException as x:
        if x.status_code not in (401, 429):
            raise
        return _rechazo_sms(x, u, d.telefono)  # código equivocado, vencido o con los intentos agotados
    return {"verificado": True, "minutos": int(verificacion_sms.VIGENCIA_PASO.total_seconds() // 60)}


@router.put("/api/empresa/sii", dependencies=Escritura)
def guardar_clave(d: ClaveSii, request: Request, u: Usuario = Depends(cuentas.usuario_actual)):
    if d.cifrado:
        try:
            sobre = claves_sii.validar_sobre(d.version, d.cifrado)
        except claves_sii.SobreInvalido as x:
            raise HTTPException(422, str(x)) from x
        rut_cifrado = None  # el RUT va dentro del sobre; la web nunca lo ve
    elif d.claveSii and config.sii_clave_en_claro:
        if not rut.valido(d.rutSii):
            raise HTTPException(422, "Revisa el RUT con que entras al SII.")
        sobre, rut_cifrado = None, rut.normalizar(d.rutSii)
    else:
        raise HTTPException(422, "No pudimos recibir tu clave cifrada. Recarga la página e inténtalo de nuevo.")
    with sesion() as s:
        # Decisión del 22-11-2026: sin el código por SMS verificado en esta sesión (hace menos de 10 minutos) no se
        # guarda la clave del SII
        if not verificacion_sms.paso_vigente(s, cuentas.token_de(request)):
            raise HTTPException(403, "Antes de guardar tu clave del SII, confirma el código que te enviamos por "
                                     f"{verificacion_sms.medio()}.")
        e = _empresa_activa(s, u)
        if (sobre or d.empresa is not None) and d.empresa != e.id:
            # en claro (solo desarrollo y API antigua) también se compara si viene (Codex E2-2B, hallazgo 5)
            raise HTTPException(409, "Cambiaste de empresa en otra pestaña. Recarga esta página y vuelve a escribir tu clave.")
        # La fila de estado se toma para escribir aunque aquí solo cambian columnas en claro (igual en borrar la
        # clave, avisar o quitar el mandato y «Actualizar ahora»): así la ruta y el Job que guarda su resultado
        # pasan de a uno por la fila, y el resultado de un Job antiguo no borra el pedido recién hecho (defecto 8
        # del 18-11). Las lecturas (GET /api/sii/estado) van sin bloqueo. Se toma ANTES de cambiar la empresa, en el
        # mismo orden que «Eliminar mi cuenta» (fila de estado y después empresa): en el orden inverso las dos
        # peticiones a la vez se trababan en PostgreSQL (revisión de Codex de lo integrado, hallazgo 18).
        est = sync_sii.estado_de(s, e.id, para_escribir=True)
        if sobre:
            e.sii_rut_cifrado, e.sii_clave_cifrada = None, sobre
        else:
            e.sii_rut_cifrado = cifrar_sii(rut_cifrado, e.id, "rut")
            e.sii_clave_cifrada = cifrar_sii(d.claveSii, e.id, "clave")
        e.sii_actualizada = datetime.now(timezone.utc)
        # clave nueva: se vuelve a intentar aunque la anterior haya sido rechazada. La solicitud lleva fecha nueva:
        # si un Job está trabajando con la clave anterior, su resultado no borra este pedido (sincronizar_sii._guardar)
        est.estado, est.mensaje_codigo, est.solicitada = "pendiente", "pendiente", datetime.now(timezone.utc)
        # y es una conexión nueva: el tope de reintentos de la cola (MAX_INTENTOS_COLA) cuenta desde cero, también
        # después de errores pasajeros con la anterior (revisión de Codex de lo integrado, hallazgo 16)
        est.intentos_fallidos = 0
        s.add(Auditoria(evento="clave_sii_guardada", actor="titular",
                        detalle=detalle_auditoria("clave_sii_guardada", empresa=e.id)))
        empresa_id = e.id
    disparar.sincronizar_ya(empresa_id)  # los datos aparecen en un par de minutos, sin esperar la pasada
    return {"ok": True, "siiConectado": True}


def _empresa_pedida(s, u: Usuario, empresa: int | None) -> Empresa:
    """La empresa activa, siempre que la pantalla diga para cuál pidió la acción (`empresa`): si falta o en otra
    pestaña se cambió de empresa, 409 (menor 3 de la revisión, como en guardar_clave). Codex E2-2B, hallazgo 5: sin
    el número, una pestaña antigua desconectaba o descargaba la empresa que otra pestaña dejó activa."""
    e = _empresa_activa(s, u)
    if empresa is None or empresa != e.id:
        raise HTTPException(409, "Cambiaste de empresa en otra pestaña. Recarga esta página.")
    return e


@router.delete("/api/empresa/sii", dependencies=Escritura)
def borrar_clave(empresa: int | None = None, u: Usuario = Depends(cuentas.usuario_actual)):
    """Quita la clave guardada (lote 2B.2: deja sin efecto una pasada en vuelo y retira la verificación que dio esa
    clave; ver borrado.desconectar_sii). Los datos ya bajados quedan: se borran con «Borrar mis datos del SII»."""
    with sesion() as s:
        e = _empresa_pedida(s, u, empresa)
        _, retirada = borrado.desconectar_sii(s, e, "clave")
    return {"ok": True, "siiConectado": False, "verificacionRetirada": retirada}


def _resumen_situacion(s: dict | None) -> dict:
    """Lo justo para la pantalla: cuántos meses están al día o por corregir, y la lista corta de problemas."""
    if not s:
        return {"disponible": False}
    f29, dj, avisos = s.get("f29") or [], s.get("dj") or [], s.get("avisos") or []
    vencidos = [x["periodo"] for x in f29 if x["estado"] == "vencido"]
    objetados = [x["periodo"] for x in f29 if x["estado"] == "objetado"]
    dj_mal = [x for x in dj if x["estado"] in ("no_declarada", "observada")]
    al_dia = sum(1 for x in f29 if x["estado"] in ("declarado", "no_requerido"))
    return {"disponible": True, "actualizada": s.get("actualizada"), "meses": len(f29), "alDia": al_dia,
            "vencidos": sorted(vencidos, reverse=True)[:12], "objetados": sorted(objetados, reverse=True)[:12],
            "dj": dj_mal[:12], "avisos": avisos[:20],
            "problemas": len(vencidos) + len(objetados) + len(dj_mal) + len(avisos)}


def _estado_sii(e: Empresa, est) -> dict:
    via = "mandatario" if est.mandatario_avisado else ("clave" if e.sii_clave_cifrada else None)
    if est.estado == "ok" and est.via in ("mandatario", "clave") and (est.via != "clave" or e.sii_clave_cifrada):
        via = est.via  # la que de verdad funcionó (p. ej., el mandato no se aceptó pero la clave sí)
    accion = {"clave_invalida": "reingresar_clave", "sin_permiso": "revisar_mandato"}.get(est.estado)
    iso = lambda d: d.replace(tzinfo=d.tzinfo or timezone.utc).isoformat() if d else None  # noqa: E731
    # El texto para la persona sale del catálogo (en la base queda solo la clave). Lo demás viene del sobre de la
    # fila de estado: se abre una vez, como copia que solo se muestra (nada de lo leído aquí se guarda).
    datos = est.abrir()
    return {"conectado": via is not None, "via": via, "estado": est.estado, "mensaje": sync_sii.MENSAJES.get(est.mensaje_codigo),
            # mandato por verificar a mano: la pantalla no se queda revisando sola ni tapa este mensaje
            "porVerificar": est.mensaje_codigo == "por_verificar",
            "ultimaActualizacion": iso(est.ultima_ok), "ultimoIntento": iso(est.ultimo_intento),
            "documentos": datos.get("documentos") or 0, "accion": accion, "alertas": datos.get("alertas") or {},
            "situacion": _resumen_situacion(datos.get("situacion")),
            # misma regla que la portada y el asistente (verificacion_sms.mandatario_listo)
            "mandatario": {"nombre": config.sii_mandatario_nombre, "rut": verificacion_sms.rut_mandatario()}}


@router.get("/api/sii/estado")
def estado_sii(u: Usuario = Depends(cuentas.usuario_actual)):
    with sesion() as s:
        e = _empresa_activa(s, u)
        return _estado_sii(e, sync_sii.estado_de(s, e.id))


@router.post("/api/sii/mandatario", dependencies=Escritura)
def avisar_mandatario(u: Usuario = Depends(cuentas.usuario_actual)):
    """La persona dice que ya autorizó a Kickoff como Mandatario Digital en sii.cl. Se confirma al bajar el RCV:
    si el SII no reconoce el mandato, el estado queda en «sin_permiso» con un mensaje claro."""
    with sesion() as s:
        e = _empresa_activa(s, u)
        est = sync_sii.estado_de(s, e.id, para_escribir=True)
        ahora_ = datetime.now(timezone.utc)
        if est.mandatario_avisado is None:
            est.mandatario_avisado, est.solicitada = ahora_, ahora_  # aviso nuevo: cambia la configuración
        elif est.solicitada is None:
            est.solicitada = ahora_  # ya había avisado y no hay pedido en cola (p. ej. tras «sin_permiso»): vuelve
        # si ya había avisado y el pedido sigue en cola, repetir el aviso no crea un pedido distinto
        # sin verificar que la cuenta es de esa empresa, el Job no usa el mandato (ver sincronizar_sii._credenciales).
        # La columna en claro sirve para buscar; la que manda es la marca `verificado` de adentro del sobre, que
        # nadie cambia escribiendo en la base: el mensaje dice lo mismo que el Job va a hacer.
        verificado = sync_sii.mandato_verificado(est)
        clave = "pendiente" if verificado else "por_verificar"
        est.estado, est.mensaje_codigo = "pendiente", clave
        s.add(Auditoria(evento="sii_mandatario_avisado", actor="titular",
                        detalle=detalle_auditoria("sii_mandatario_avisado", empresa=e.id)))
        datos, empresa_id = _estado_sii(e, est), e.id
    disparar.sincronizar_ya(empresa_id)
    return datos


@router.delete("/api/sii/mandatario", dependencies=Escritura)
def quitar_mandatario(empresa: int | None = None, u: Usuario = Depends(cuentas.usuario_actual)):
    """Deja de usar el mandato (la revocación en sí la hace la persona en sii.cl). Lote 2B.2: deja sin efecto una
    pasada en vuelo y retira la verificación del mandato (ver borrado.desconectar_sii)."""
    with sesion() as s:
        e = _empresa_pedida(s, u, empresa)
        est, _ = borrado.desconectar_sii(s, e, "mandato")
        return _estado_sii(e, est)


@router.post("/api/sii/sincronizar", dependencies=Escritura)
def sincronizar(u: Usuario = Depends(cuentas.usuario_actual)):
    """«Actualizar ahora». La web no puede descifrar claves: deja la empresa en cola y lanza el Job para ella al
    tiro (si no se puede, la toma la pasada de cada 15 minutos). La pasada diaria corre igual para todas."""
    with sesion() as s:
        e = _empresa_activa(s, u)
        est = sync_sii.estado_de(s, e.id, para_escribir=True)
        datos = _estado_sii(e, est)
        if not datos["conectado"]:
            raise HTTPException(409, "Primero conecta tu empresa con el SII.")
        if est.estado == "clave_invalida" and not est.mandatario_avisado:
            raise HTTPException(409, "El SII no aceptó tu clave. Escríbela de nuevo para volver a conectar.")
        if est.solicitada is None or est.en_curso_desde is not None:
            # Sin corrida en curso, un pedido que ya está en cola no se duplica. Con una corrida en curso, esa
            # corrida pudo bajar los archivos antes del clic: el pedido pasa al momento del clic, así cambia la
            # versión (sincronizar_sii._version), el resultado de la corrida queda «reemplazado» y la empresa sigue
            # en la cola de 15 minutos. Antes la corrida lo daba por atendido y no se volvía a bajar hasta el otro día.
            est.solicitada = datetime.now(timezone.utc)
        if est.estado != "sin_permiso":
            est.estado, est.mensaje_codigo = "pendiente", "pendiente"
        datos, empresa_id = _estado_sii(e, est), e.id
    disparar.sincronizar_ya(empresa_id)
    return JSONResponse(datos, status_code=202)


# ---------------------------------------------------------------- RCV, cierre y libros

# Subida manual del libro: apagada salvo que CARGAS_CLIENTE nombre «rcv» («el cliente no sube nada»). El filtro previo
# (seguridad.FiltroPrevio) la rechaza antes de recibir el archivo; esta dependencia es la segunda barrera.
@router.post("/api/rcv", dependencies=[*Escritura, Depends(exigir_carga("rcv"))])
async def subir_rcv(request: Request, periodo: str, archivo: UploadFile = File(...),
                    u: Usuario = Depends(cuentas.usuario_actual)):
    try:
        periodo = cierre.normalizar_periodo(periodo)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    contenido = await archivo.read(MAX_RCV + 1)
    if len(contenido) > MAX_RCV:
        raise HTTPException(413, "El archivo pesa más de 5 MB.")
    try:
        libro, lineas = rcv.leer(contenido)
    except rcv.RCVInvalido as e:
        raise HTTPException(422, str(e)) from e
    with sesion() as s:
        e = _empresa_activa(s, u)
        # Mismo orden de bloqueos que el Job del SII (primero la fila de estado, después los documentos): si los dos
        # cargan el mismo libro a la vez, uno espera al otro en vez de trabarse entre sí. La fila se toma para
        # escribir porque aquí cambia un campo de su sobre (las huellas de lo ya bajado).
        est = sync_sii.estado_de(s, e.id, para_escribir=True)
        # el archivo del SII es el registro completo del período: reemplaza lo cargado antes (mismo código que la
        # sincronización automática, app/miva/carga.py)
        carga.cargar(s, e.id, periodo, libro, lineas, origen="rcv_csv")
        # si después llega lo mismo desde el SII, se vuelve a cargar (la huella vieja ya no corresponde). Lo leído
        # del sobre es una copia: se arma el diccionario nuevo y se asigna, solo si de verdad cambia.
        huellas, clave = est.huellas or {}, f"{periodo}:{libro}"
        revisiones = est.cargas_manuales or {}
        est.cargas_manuales = {**revisiones, clave: revisiones.get(clave, 0) + 1}
        if clave in huellas:
            est.huellas = {k: v for k, v in huellas.items() if k != clave}
        empresa_id = e.id
    return {"libro": libro, "periodo": periodo, "documentos": len(lineas), "cierre": cierre.calcular(empresa_id, periodo)}


@router.get("/api/cierre/actual")
def cierre_actual(periodo: str = "", u: Usuario = Depends(cuentas.usuario_actual)):
    with sesion() as s:
        empresa_id = _empresa_activa(s, u).id
    try:
        return cierre.calcular(empresa_id, periodo or cierre.periodo_actual())
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@router.get("/api/libros/{tipo}")
def libro(tipo: str, periodo: str, u: Usuario = Depends(cuentas.usuario_actual)):
    if tipo not in ("compras", "ventas"):
        raise HTTPException(404, "Libro no encontrado.")
    with sesion() as s:
        empresa_id = _empresa_activa(s, u).id
    try:
        contenido = cierre.libro_csv(empresa_id, tipo, periodo)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    p = cierre.normalizar_periodo(periodo)
    return Response(contenido, media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="libro-{tipo}-{p}.csv"', "Cache-Control": "no-store"})


# ---------------------------------------------------------------- contabilidad

def _rango(desde: str, hasta: str) -> tuple[str, str]:
    try:
        h = cierre.normalizar_periodo(hasta or cierre.periodo_actual())
        d = cierre.normalizar_periodo(desde) if desde else f"{h[:4]}-01"
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    if d > h:
        raise HTTPException(422, "El período inicial es posterior al final.")
    return d, h


@router.get("/api/contabilidad/plan")
def plan_de_cuentas(u: Usuario = Depends(cuentas.usuario_actual)):
    with sesion() as s:
        e = _empresa_activa(s, u)
        contabilidad.asegurar_plan(s, e.id)
        return {"cuentas": [{"codigo": c.codigo, "nombre": c.nombre, "tipo": c.tipo}
                            for c in s.scalars(select(contabilidad.Cuenta).where(contabilidad.Cuenta.empresa_id == e.id)
                                               .order_by(contabilidad.Cuenta.codigo))]}


@router.get("/api/contabilidad/balance")
def balance(desde: str = "", hasta: str = "", u: Usuario = Depends(cuentas.usuario_actual)):
    d, h = _rango(desde, hasta)
    with sesion() as s:
        return contabilidad.balance_ocho_columnas(s, _empresa_activa(s, u).id, d, h)


@router.get("/api/contabilidad/resultados")
def resultados(desde: str = "", hasta: str = "", u: Usuario = Depends(cuentas.usuario_actual)):
    d, h = _rango(desde, hasta)
    with sesion() as s:
        return contabilidad.estado_resultados(s, _empresa_activa(s, u).id, d, h)


@router.get("/api/contabilidad/balance-general")
def balance_general(hasta: str = "", u: Usuario = Depends(cuentas.usuario_actual)):
    _, h = _rango("", hasta)
    with sesion() as s:
        return contabilidad.balance_general(s, _empresa_activa(s, u).id, h)


@router.get("/api/contabilidad/diario")
def diario(periodo: str = "", u: Usuario = Depends(cuentas.usuario_actual)):
    _, p = _rango("", periodo)
    with sesion() as s:
        return {"periodo": p, "asientos": contabilidad.libro_diario(s, _empresa_activa(s, u).id, p)}


class LineaManual(BaseModel):
    cuenta: str = Field(max_length=12)
    debe: int = Field(ge=0, le=10**13)
    haber: int = Field(ge=0, le=10**13)


class AsientoManual(BaseModel):
    fecha: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    glosa: str = Field(min_length=1, max_length=200)
    lineas: list[LineaManual] = Field(min_length=2, max_length=50)


# Asiento a mano: apagado salvo que CARGAS_CLIENTE nombre «asientos» (la contabilidad se arma con lo que llega del SII)
@router.post("/api/contabilidad/asientos", dependencies=[*Escritura, Depends(exigir_carga("asientos"))])
def asiento_manual(d: AsientoManual, u: Usuario = Depends(cuentas.usuario_actual)):
    with sesion() as s:
        e = _empresa_activa(s, u)
        plan = contabilidad.asegurar_plan(s, e.id)  # {código: código}: las líneas guardan el código de la cuenta
        faltan = [l.cuenta for l in d.lineas if l.cuenta not in plan]
        if faltan:
            raise HTTPException(422, "Cuentas inexistentes: " + ", ".join(faltan))
        try:
            fecha = date.fromisoformat(d.fecha)
        except ValueError as x:
            raise HTTPException(422, "La fecha del asiento no existe en el calendario.") from x
        try:
            a = contabilidad.crear_asiento(s, e.id, fecha, d.glosa.strip(),
                                           [(plan[l.cuenta], l.debe, l.haber) for l in d.lineas], "manual")
        except contabilidad.AsientoDescuadrado as x:
            raise HTTPException(422, str(x)) from x
        return JSONResponse({"id": a.id, "periodo": a.periodo}, status_code=201)


class Clasificacion(BaseModel):
    cuenta: str = Field(max_length=12)


@router.put("/api/contabilidad/documentos/{documento_id}/cuenta", dependencies=Escritura)
def clasificar(documento_id: int, d: Clasificacion, u: Usuario = Depends(cuentas.usuario_actual)):
    """Cambia la cuenta de gasto de una compra (la IA la propone; la persona puede corregirla) y rehace su asiento."""
    if d.cuenta not in contabilidad.CUENTAS_GASTO_COMPRA:
        raise HTTPException(422, "Esa cuenta no sirve para una compra.")
    with sesion() as s:
        e = _empresa_activa(s, u)
        doc = s.get(Documento, documento_id)
        if doc is None or doc.empresa_id != e.id or doc.libro != "compras":
            raise HTTPException(404, "Documento no encontrado.")
        doc.cuenta_codigo = d.cuenta
        s.flush()
        contabilidad.asientos_desde_documentos(s, e.id, doc.periodo, "compras")
    return {"ok": True}


@router.post("/api/contabilidad/clasificar", dependencies=Escritura)
def clasificar_con_ia(periodo: str, u: Usuario = Depends(cuentas.usuario_actual)):
    """Ordena con IA las compras del período que las reglas no reconocieron (quedaron en gastos generales).
    Apagado salvo CLASIFICADOR_IA=1: con el interruptor apagado no se lee nada ni sale ningún dato."""
    if not clasificador.ia_encendida():
        raise HTTPException(403, clasificador.MENSAJE_APAGADO)
    try:
        periodo = cierre.normalizar_periodo(periodo)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    with sesion() as s:
        e = _empresa_activa(s, u)
        compras = _compras_del_periodo(s, e.id, periodo)
        # hacia afuera va solo el nombre del proveedor y el monto, que el clasificador reduce a un tramo; nunca el RUT
        items = [{"id": d.id, "proveedor": d.razon_social or "", "neto": d.neto + d.exento}
                 for d in compras if d.cuenta_codigo is None]
        total, empresa_id = len(compras), e.id
    if not items:
        return {"pendientes": 0, "clasificadas": 0, "total": total}
    asignadas = clasificador.clasificar_con_ia(items)
    if asignadas:
        with sesion() as s:
            for d in _compras_del_periodo(s, empresa_id, periodo):
                # solo las que siguen sin cuenta: lo que la persona eligió entretanto no se pisa
                if d.id in asignadas and d.cuenta_codigo is None:
                    d.cuenta_codigo = asignadas[d.id]
            s.flush()
            contabilidad.asientos_desde_documentos(s, empresa_id, periodo, "compras")
    return {"pendientes": len(items), "clasificadas": len(asignadas), "total": total}


def _compras_del_periodo(s, empresa_id: int, periodo: str) -> list[Documento]:
    """Compras de la empresa en el período: se buscan por la huella de la partición y se confirma con el período y
    el libro de adentro del sobre (la cuenta elegida también va adentro: se filtra en Python)."""
    return [d for d in s.scalars(select(Documento).where(
        Documento.empresa_id == empresa_id,
        Documento.particion_hash == carga.huella_particion(empresa_id, periodo, "compras")).order_by(Documento.id))
        if d.periodo == periodo and d.libro == "compras"]
