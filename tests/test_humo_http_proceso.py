"""Arranque real de Uvicorn y flujo HTTP en loopback con SQLite desechable.

El proceso hijo carga conftest: no utiliza la base, llaves ni proveedores reales.
Esta prueba complementa TestClient y no acredita despliegue en Cloud Run.
"""

import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from uuid import uuid4

import httpx
import pytest


@pytest.fixture(scope="module")
def servidor_http(tmp_path_factory):
    raiz = Path(__file__).resolve().parents[1]
    with socket.socket() as puerto_libre:
        puerto_libre.bind(("127.0.0.1", 0))
        puerto = puerto_libre.getsockname()[1]
    base = f"http://127.0.0.1:{puerto}"
    carpeta = tmp_path_factory.mktemp("humo-http")
    log = carpeta / "servidor.log"
    codigo = (
        "import tests.conftest; import uvicorn; "
        f"uvicorn.run('app.main:app', host='127.0.0.1', port={puerto}, log_level='warning')"
    )
    entorno = dict(os.environ, PYTHON_DOTENV_DISABLED="1", KIKO_EVAL_REAL="0",
                   PYTHONIOENCODING="utf-8", TMP=str(carpeta), TEMP=str(carpeta))
    with log.open("w", encoding="utf-8") as salida:
        proceso = subprocess.Popen(
            [sys.executable, "-B", "-u", "-c", codigo], cwd=raiz, env=entorno,
            stdout=salida, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        try:
            with httpx.Client(base_url=base, timeout=3, trust_env=False,
                              headers={"Origin": "http://testserver"}) as cliente:
                limite = time.monotonic() + 45
                while time.monotonic() < limite:
                    if proceso.poll() is not None:
                        pytest.fail("Uvicorn terminó al arrancar: " + log.read_text(encoding="utf-8"))
                    try:
                        if cliente.get("/salud").status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(0.1)
                else:
                    pytest.fail("Uvicorn no quedó disponible: " + log.read_text(encoding="utf-8"))
                yield cliente
        finally:
            proceso.terminate()
            try:
                proceso.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proceso.kill()
                proceso.wait(timeout=10)


def test_arranque_paginas_y_activos_http(servidor_http):
    c = servidor_http
    assert c.get("/salud").json() == {"ok": True}
    for ruta in ("/", "/mi-iva", "/revision-gratis", "/firma", "/firma/confirmar", "/static/js/sitio.js", "/manifest.webmanifest"):
        r = c.get(ruta)
        assert r.status_code == 200, (ruta, r.status_code)
        assert r.headers["x-content-type-options"] == "nosniff"
    assert c.get("/api/auth/yo").status_code == 401


def test_la_peticion_voluntaria_por_http(servidor_http):
    """La petición «No más abusos» volvió como algo voluntario (24-11-2026). Por HTTP real: una firma incompleta no
    se recibe, una completa queda pendiente del correo (la respuesta no trae ningún número y sale recién cumplido el
    piso de 1,5 segundos, que tapa si se llamó al proveedor de correo), un token que nadie tiene no confirma nada,
    desde otro sitio no se acepta y no hay nada que entregue cuántas firmas van."""
    c = servidor_http
    r = c.post("/api/firmas", json={"nombre": "Persona Ficticia", "rut": "99.999.999-9"})
    assert (r.status_code, r.json()) == (422, {"error": "Revisa los datos del formulario."})
    firma = {"nombre": "Persona Ficticia", "rut": "99.999.999-9", "region": "Maule", "adhesion": True, "privacidad": True,
             "email": f"humo-{uuid4().hex}@example.invalid"}
    r = c.post("/api/firmas", json=firma, headers={"Origin": "https://otro-sitio.example"})
    assert (r.status_code, r.json()) == (403, {"error": "Origen no permitido."})
    inicio = time.monotonic()
    r = c.post("/api/firmas", json=firma, timeout=10)
    demora = time.monotonic() - inicio
    assert (r.status_code, r.json()) == (201, {
        "ok": True, "pendiente": True, "mensaje": "Te enviamos un correo para confirmar tu firma. Revisa tu bandeja (y spam)."})
    assert demora >= 1.5, demora
    r = c.post("/api/firmas/confirmar", data={"t": "ab" * 24})
    assert (r.status_code, r.headers["location"]) == (303, "/firma?estado=invalida#firma-form")
    assert c.get("/firma?estado=invalida").status_code == 200
    assert c.get("/api/firmas/total").status_code == 404 and c.get("/api/firmas").status_code == 405


def test_alta_ingreso_y_cierre_por_http(servidor_http):
    c = servidor_http
    correo = f"humo-{uuid4().hex}@example.invalid"
    datos = {
        "nombre": "Persona Ficticia", "email": correo, "password": "Clave-Ficticia-2026",
        "consentimiento": {"terminos": True},
        "empresa": {"nombre": "Empresa Ficticia SpA", "rut": "99.999.999-9"},
    }
    r = c.post("/api/auth/register", json=datos)
    assert r.status_code == 201, r.text
    assert "HttpOnly" in r.headers["set-cookie"]
    uid = r.json()["user"]["id"]
    assert c.get("/api/auth/yo").json()["user"]["id"] == uid
    assert c.post("/api/auth/salir").status_code == 200
    assert c.get("/api/auth/yo").status_code == 401
    r = c.post("/api/auth/login", json={"email": correo, "password": datos["password"]})
    assert r.status_code == 200, r.text
    assert c.get("/api/auth/yo").json()["user"]["id"] == uid
    assert c.post("/api/auth/salir").status_code == 200
