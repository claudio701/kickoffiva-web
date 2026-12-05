"""Alta con correo y contraseña mediante HTTP en la SQLite temporal de conftest."""

from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.db import sesion
from app.miva import cuentas
from app.modelos import Consentimiento, Empresa, SesionUsuario, Usuario


RUT_FICTICIO = "99.999.999-9"


@pytest.fixture(autouse=True)
def preparar_registro(monkeypatch):
    from app.rutas import miva

    miva._limite_registro._marcas.clear()
    miva._limite_login._marcas.clear()
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)


def _alta(rut=None):
    datos = {
        "nombre": "Persona Ficticia",
        "email": f"qa-{uuid4().hex}@example.invalid",
        "password": "clave-ficticia-1",
        "consentimiento": {"terminos": True},
    }
    if rut is not None:
        datos["empresa"] = {"nombre": "Empresa Ficticia SpA", "rut": rut}
    return datos


def _conteos():
    with sesion() as s:
        return tuple(s.scalar(select(func.count()).select_from(modelo))
                     for modelo in (Usuario, Empresa, Consentimiento, SesionUsuario))


@pytest.mark.parametrize("rut", [None, RUT_FICTICIO, "99.999.998-0", "99.999.997-2"])
def test_alta_salida_y_nuevo_login(cliente, rut):
    datos = _alta(rut)
    assert cliente.get("/api/auth/yo").status_code == 401
    alta = cliente.post("/api/auth/register", json=datos)
    assert alta.status_code == 201, alta.text
    usuario = alta.json()["user"]
    assert usuario["email"] == datos["email"] and usuario["conPassword"] is True
    assert cliente.get("/api/auth/yo").json()["user"] == usuario
    token_alta = cliente.cookies[cuentas.COOKIE]

    assert cliente.post("/api/auth/salir").status_code == 200
    assert cuentas.COOKIE not in cliente.cookies
    assert cliente.get("/api/auth/yo").status_code == 401
    antes = _conteos()
    credenciales = {"email": datos["email"], "password": datos["password"]}
    error = cliente.post("/api/auth/login", json={**credenciales, "password": "clave-incorrecta"})
    assert error.status_code == 401 and "set-cookie" not in error.headers
    assert cliente.get("/api/auth/yo").status_code == 401
    assert _conteos() == antes

    login = cliente.post("/api/auth/login", json=credenciales)
    assert login.status_code == 200, login.text
    assert cliente.cookies[cuentas.COOKIE] != token_alta
    assert cliente.get("/api/auth/yo").json()["user"] == usuario


@pytest.mark.parametrize(("cambios", "mensaje"), [
    pytest.param({"email": "correo-invalido"}, "Correo inválido", id="correo"),
    pytest.param({"password": "corta"}, "mínimo 8", id="clave"),
    pytest.param({"nombre": "Persona 1"}, "Escribe tu nombre", id="nombre"),
    pytest.param({"telefono": "123"}, "Revisa tu WhatsApp", id="telefono"),
    pytest.param(None, "Debes aceptar", id="terminos-ausentes"),
    pytest.param({"consentimiento": {"terminos": False}}, "Debes aceptar", id="terminos-rechazados"),
    pytest.param({"empresa": {"nombre": "Empresa Ficticia SpA", "rut": "99.999.999-1"}}, "Revisa el RUT", id="rut"),
])
def test_alta_invalida_no_persiste_datos_ni_sesion(cliente, cambios, mensaje):
    datos = _alta(RUT_FICTICIO)
    invalidos = datos.copy()
    if cambios is None:
        del invalidos["consentimiento"]
    else:
        invalidos.update(cambios)
    antes = _conteos()

    error = cliente.post("/api/auth/register", json=invalidos)
    assert error.status_code == 422 and mensaje in error.json()["error"]
    assert "set-cookie" not in error.headers and cuentas.COOKIE not in cliente.cookies
    assert cliente.get("/api/auth/yo").status_code == 401
    assert _conteos() == antes

    alta = cliente.post("/api/auth/register", json=datos)
    assert alta.status_code == 201, alta.text


def test_correo_duplicado_no_crea_ni_cambia_sesion(cliente):
    datos = _alta()
    assert cliente.post("/api/auth/register", json=datos).status_code == 201
    assert cliente.post("/api/auth/salir").status_code == 200
    repetidos = {**datos, "email": f" {datos['email'].upper()} "}
    antes = _conteos()

    error = cliente.post("/api/auth/register", json=repetidos)
    assert error.status_code == 409 and "cuenta con ese correo" in error.json()["error"]
    assert "set-cookie" not in error.headers and cuentas.COOKIE not in cliente.cookies
    assert cliente.get("/api/auth/yo").status_code == 401
    assert _conteos() == antes

    otra_alta = cliente.post("/api/auth/register", json=_alta())
    assert otra_alta.status_code == 201, otra_alta.text
    token = cliente.cookies[cuentas.COOKIE]
    antes = _conteos()
    error = cliente.post("/api/auth/register", json=repetidos)
    assert error.status_code == 409 and "set-cookie" not in error.headers
    assert cliente.cookies[cuentas.COOKIE] == token
    assert cliente.get("/api/auth/yo").json()["user"] == otra_alta.json()["user"]
    assert _conteos() == antes


def test_rut_duplicado_se_valida_por_cuenta(cliente):
    primera = cliente.post("/api/auth/register", json=_alta(RUT_FICTICIO))
    assert primera.status_code == 201, primera.text
    token = cliente.cookies[cuentas.COOKIE]
    antes = _conteos()
    error = cliente.post("/api/empresas", json={"nombre": "Otra Empresa Ficticia", "rut": "99999999-9"})
    assert error.status_code == 409 and "Ya registraste esa empresa" in error.json()["error"]
    assert "set-cookie" not in error.headers and cliente.cookies[cuentas.COOKIE] == token
    assert cliente.get("/api/empresa").json()["id"] == primera.json()["empresa"]["id"]
    assert _conteos() == antes

    assert cliente.post("/api/auth/salir").status_code == 200
    segunda = cliente.post("/api/auth/register", json=_alta("99999999-9"))
    assert segunda.status_code == 201, segunda.text
    assert segunda.json()["empresa"]["rut"] == primera.json()["empresa"]["rut"]
    assert segunda.json()["empresa"]["id"] != primera.json()["empresa"]["id"]
    assert cliente.get("/api/auth/yo").json()["user"] == segunda.json()["user"]
