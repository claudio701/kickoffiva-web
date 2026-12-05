"""Regresión de contraseña, sesiones y código consumido en los dos canales."""

from collections import defaultdict, deque
from dataclasses import replace
from re import search
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app.db import sesion
from app.miva import acceso_celular, acceso_correo, cuentas
from app.modelos import Usuario
from app.rutas import miva


@pytest.mark.parametrize("canal", ["correo", "celular"])
def test_acceso_por_codigo_cuenta_existente(cliente, monkeypatch, canal):
    for limite in (miva._limite_registro, miva._limite_login, miva._limite_codigo, miva._limite_verificar):
        monkeypatch.setattr(limite, "_marcas", defaultdict(deque))
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)

    solicitudes = []

    def post_simulado(url, *, headers, json, timeout):
        solicitudes.append((url, headers["Authorization"], json))
        return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post_simulado)
    correo = f"rigor-{uuid4().hex}@example.test"
    telefono = "+569" + f"{uuid4().int % 10**8:08d}"
    credenciales = {"email": correo, "password": "clave-ficticia-registro"}
    registro = cliente.post("/api/auth/register", json={
        **credenciales, "nombre": "Persona Ficticia", "telefono": telefono,
        "consentimiento": {"terminos": True},
    })
    assert registro.status_code == 201
    uid = registro.json()["user"]["id"]

    otra_sesion = TestClient(cliente.app, headers=cliente.headers)
    assert otra_sesion.post("/api/auth/login", json=credenciales).status_code == 200
    sesion_codigo = TestClient(cliente.app, headers=cliente.headers)
    if canal == "correo":
        cfg = replace(acceso_correo.config, resend_api_key="resend-ficticio",
                      remitente_acceso="acceso@example.test", whatsapp_humano="56900000000")
        monkeypatch.setattr(acceso_correo, "config", cfg)
        monkeypatch.setattr(acceso_correo.correo, "config", cfg)
        ruta, contacto = "/api/auth/codigo-correo", {"email": correo}
    else:
        from kiko import whatsapp

        monkeypatch.setattr(acceso_celular, "config", replace(acceso_celular.config, codigo_canal="whatsapp"))
        monkeypatch.setattr(whatsapp.config, "WA_TOKEN", "whatsapp-ficticio")
        monkeypatch.setattr(whatsapp.config, "WA_PHONE_NUMBER_ID", "id-ficticio")
        ruta, contacto = "/api/auth/codigo", {"telefono": telefono}
        # Defecto 4 del 18-11: el teléfono escrito al registrarse es solo de contacto. Para probar el ingreso por
        # código a una cuenta existente, la cuenta debe tener ese celular VERIFICADO: se deja como lo deja una
        # verificación real (huella de acceso + marca `telefono_verificado`).
        with sesion() as s:
            u = s.get(Usuario, uid)
            assert u.telefono_hash is None
            u.telefono_verificado = True  # campo del sobre de la cuenta: asignarlo lo vuelve a sellar
            u.telefono_hash = acceso_celular.huella_telefono(acceso_celular.normalizar(telefono))

    assert sesion_codigo.post(ruta, json=contacto).status_code == 200
    (url, autorizacion, cuerpo), = solicitudes
    if canal == "correo":
        assert url == "https://api.resend.com/emails" and autorizacion == "Bearer resend-ficticio"
        assert cuerpo["to"] == [correo]
        codigo = search(r"\b\d{6}\b", cuerpo["subject"]).group()
    else:
        assert url.endswith("/id-ficticio/messages") and autorizacion == "Bearer whatsapp-ficticio"
        assert cuerpo["to"] == telefono[1:]
        codigo = cuerpo["template"]["components"][0]["parameters"][0]["text"]

    datos = {**contacto, "codigo": codigo}
    resultado = sesion_codigo.post(ruta + "/verificar", json=datos)
    assert resultado.status_code == 200
    assert resultado.json()["user"]["id"] == uid
    assert resultado.json()["user"]["conPassword"] is (canal == "celular")
    assert sesion_codigo.get("/api/auth/yo").json()["user"]["id"] == uid

    estado_anterior = 200 if canal == "celular" else 401
    assert cliente.get("/api/auth/yo").status_code == estado_anterior
    assert otra_sesion.get("/api/auth/yo").status_code == estado_anterior
    sin_sesion = TestClient(cliente.app, headers=cliente.headers)
    assert sin_sesion.post(ruta + "/verificar", json=datos).status_code == 401
    assert sin_sesion.get("/api/auth/yo").status_code == 401
    assert sin_sesion.post("/api/auth/login", json=credenciales).status_code == estado_anterior
