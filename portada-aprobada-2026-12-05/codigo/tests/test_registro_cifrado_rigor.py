"""Persistencia y cifrado del registro de Mi IVA con datos ficticios."""

import base64
import hashlib
import hmac
import json
import sys
from dataclasses import replace
from itertools import count
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, call
from uuid import uuid4

import pytest
from cryptography.exceptions import InvalidTag
from fastapi import HTTPException, Request
from sqlalchemy import text

from app import correo, sobre
from app.cifrado import Cifrador, cifrador
from app.config import config
from app.db import sesion
from app.miva import cuentas
from app.modelos import Empresa, Usuario
from app.rutas import miva


_telefonos_ficticios = count(1)


def _solicitud(respuesta=None):
    headers = []
    if respuesta is not None:
        cookie = respuesta.headers["set-cookie"].split(";", 1)[0]
        headers.append((b"cookie", cookie.encode()))
    return Request({"type": "http", "client": ("127.0.0.1", 12345), "headers": headers})


@pytest.fixture()
def titular(monkeypatch):
    enviar = Mock()
    monkeypatch.setattr(correo, "enviar", enviar)
    cuenta = {
        "nombre": "Persona Ficticia de Prueba",
        "email": f"Cifrado-{uuid4().hex}@ejemplo.invalid",
        "telefono": f"+56 9 0000 {next(_telefonos_ficticios):04d}",
        "password": "Clave-Ficticia-de-Prueba-2026",
        "consentimiento": {"terminos": True},
        "empresa": {
            "nombre": "Empresa Ficticia de Prueba SpA",
            "rut": "11.111.111-1",
            "giro": "Giro Ficticio de Prueba",
            "regimen": "propyme_general",
            "comuna": "Comuna Ficticia de Prueba",
        },
    }
    respuesta = miva.registrar(miva.Registro.model_validate(cuenta), _solicitud())
    assert respuesta.status_code == 201
    yield cuenta, respuesta
    enviar.assert_not_called()


def test_persistencia_y_recuperacion_de_usuario_y_empresa(titular):
    cuenta, respuesta = titular
    creado = json.loads(respuesta.body)
    uid, eid = creado["user"]["id"], creado["empresa"]["id"]
    datos_usuario = {
        "nombre": cuenta["nombre"], "email": cuenta["email"].lower(), "telefono": cuenta["telefono"].replace(" ", ""),
    }
    datos_empresa = dict(cuenta["empresa"], rut="11111111-1")
    with sesion() as s:
        usuario = s.execute(text("SELECT * FROM usuarios WHERE id = :id"), {"id": uid}).mappings().one()
        empresa = s.execute(text("SELECT * FROM empresas WHERE id = :id"), {"id": eid}).mappings().one()

    almacenado = repr((dict(usuario), dict(empresa)))
    for dato in (*datos_usuario.values(), *datos_empresa.values(), cuenta["password"], cuenta["empresa"]["rut"]):
        assert dato not in almacenado
    assert "pbkdf2" not in almacenado  # ni siquiera el derivado de la contraseña queda a la vista
    assert empresa["usuario_id"] == uid and usuario["empresa_activa_id"] == eid
    # cada fila guarda un solo sobre v2, atado a su tabla, a su dueño y a su sello; ya no hay columna de contraseña
    assert "password_hash" not in usuario and "tasa_ppm" not in empresa
    for fila in (usuario, empresa):
        assert sobre.FORMATO_SOBRE.fullmatch(fila["datos_cifrados"]) and sobre.FORMATO_SELLO.fullmatch(fila["sello"])
        assert fila["version"] == 1
    abierto_usuario = sobre.abrir_suelto(Usuario, None, usuario["sello"], usuario["datos_cifrados"])
    guardado = abierto_usuario.pop("password_hash")
    assert abierto_usuario == datos_usuario
    assert sobre.abrir_suelto(Empresa, uid, empresa["sello"], empresa["datos_cifrados"]) == datos_empresa
    with pytest.raises(InvalidTag):  # el sobre de la empresa pertenece a su cuenta: con otro dueño no abre
        sobre.abrir_suelto(Empresa, uid + 1, empresa["sello"], empresa["datos_cifrados"])

    llave_hmac = base64.b64decode(config.llave_hmac)
    assert usuario["email_hash"] == hmac.new(llave_hmac, f"email|{datos_usuario['email']}".encode(), "sha256").hexdigest()
    # Defecto 4 del 18-11: el teléfono del registro con contraseña es dato de contacto (va cifrado, arriba), no
    # una forma de entrar: sin verificarlo con un código no se guarda su huella de acceso.
    assert usuario["telefono_hash"] is None
    assert empresa["rut_hash"] == hmac.new(llave_hmac, b"rut_empresa|11111111-1", "sha256").hexdigest()
    algoritmo, iteraciones, sal_b64, resumen_b64 = guardado.split("$")
    sal = base64.b64decode(sal_b64, validate=True)
    assert (algoritmo, int(iteraciones), len(sal)) == ("pbkdf2_sha256", 600_000, 16)
    assert base64.b64decode(resumen_b64, validate=True) == hashlib.pbkdf2_hmac(
        "sha256", cuenta["password"].encode(), sal, int(iteraciones),
    )
    assert not cuentas.verificar_password("Clave-Ficticia-Incorrecta", guardado)
    assert cuentas.verificar_password(cuenta["password"], guardado)

    ingreso = miva.login(miva.Login(email=cuenta["email"], password=cuenta["password"]), _solicitud())
    assert ingreso.status_code == 200 and json.loads(ingreso.body)["user"]["id"] == uid
    autenticado = cuentas.usuario_actual(_solicitud(ingreso))
    assert miva.empresa(autenticado) == creado["empresa"]


@pytest.mark.parametrize("origen,destino", [("usuarios", "empresas"), ("empresas", "usuarios")])
def test_rechaza_alteracion_y_contexto_distinto(origen, destino):
    """El sobre v2 solo abre con su tabla, su columna, su dueño y su sello; un byte cambiado tampoco abre."""
    c = cifrador()
    datos = {"nombre": "Registro Ficticio"}
    sello, otro_sello = sobre.nuevo_sello(), sobre.nuevo_sello()
    token = c.sellar(datos, origen, "datos_cifrados", "u7", sello)
    assert c.abrir(token, origen, "datos_cifrados", "u7", sello) == datos
    for tabla, columna, dueno, marca in ((destino, "datos_cifrados", "u7", sello),       # otra tabla
                                          (origen, "nombre_cifrado", "u7", sello),        # otra columna
                                          (origen, "datos_cifrados", "u8", sello),        # otro dueño
                                          (origen, "datos_cifrados", "e7", sello),        # dueño de otro tipo
                                          (origen, "datos_cifrados", "u7", otro_sello)):  # otra fila
        with pytest.raises(InvalidTag):
            c.abrir(token, tabla, columna, dueno, marca)

    version, llave, cuerpo = token.split(".")
    assert version == "v2"
    modificado = bytearray(base64.urlsafe_b64decode(cuerpo + "=" * (-len(cuerpo) % 4)))
    modificado[12] ^= 1
    cuerpo_modificado = base64.urlsafe_b64encode(modificado).decode().rstrip("=")
    with pytest.raises(InvalidTag):
        c.abrir(f"{version}.{llave}.{cuerpo_modificado}", origen, "datos_cifrados", "u7", sello)


def test_empresas_aisladas_entre_cuentas(titular):
    _, registro = titular
    propietario = cuentas.usuario_actual(_solicitud(registro))
    eid = json.loads(registro.body)["empresa"]["id"]

    otra_cuenta = {
        "nombre": "Otra Persona Ficticia",
        "email": f"Otra-{uuid4().hex}@ejemplo.invalid",
        "password": "Otra-Clave-Ficticia-2026",
        "consentimiento": {"terminos": True},
    }
    respuesta = miva.registrar(miva.Registro.model_validate(otra_cuenta), _solicitud())
    assert respuesta.status_code == 201
    otro = cuentas.usuario_actual(_solicitud(respuesta))
    assert miva.empresas(otro) == {"empresas": []}
    with pytest.raises(HTTPException) as error:
        miva.activar(eid, otro)
    assert error.value.status_code == 404
    assert miva.empresa(propietario)["id"] == eid


def test_desenvuelve_llaves_con_kms_simulado(monkeypatch):
    recurso = "projects/ficticio/locations/global/keyRings/pruebas/cryptoKeys/datos"
    google = ModuleType("google")
    google.cloud = ModuleType("google.cloud")
    google.cloud.kms = ModuleType("google.cloud.kms")
    cliente_kms = Mock()
    cliente_kms.decrypt.side_effect = [
        SimpleNamespace(plaintext=base64.b64decode(config.llave_datos)),
        SimpleNamespace(plaintext=base64.b64decode(config.llave_hmac)),
    ]
    google.cloud.kms.KeyManagementServiceClient = Mock(return_value=cliente_kms)
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.cloud", google.cloud)
    cfg = replace(
        config, llaves_modo="kms", kms_llave=recurso,
        llave_datos=base64.b64encode(b"sobre-dek-ficticio").decode(),
        llave_hmac=base64.b64encode(b"sobre-hmac-ficticio").decode(),
        llaves_anteriores=[],
    )

    c = Cifrador(cfg)
    datos = {"nombre": "Persona Ficticia"}
    sello = sobre.nuevo_sello()
    token = cifrador().sellar(datos, "usuarios", "datos_cifrados", "-", sello)
    assert c.abrir(token, "usuarios", "datos_cifrados", "-", sello) == datos
    email = "persona@ejemplo.invalid"
    assert c.indice(email, "email") == cifrador().indice(email, "email")
    assert cliente_kms.decrypt.call_args_list == [
        call(request={"name": recurso, "ciphertext": b"sobre-dek-ficticio"}),
        call(request={"name": recurso, "ciphertext": b"sobre-hmac-ficticio"}),
    ]
