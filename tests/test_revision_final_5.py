"""Hallazgo 5 (revisión i-final): el tope de tamaño por solicitud (256 KB con las cargas de archivos apagadas) solo mira
la cabecera Content-Length. Un cuerpo enviado «por trozos» (Transfer-Encoding: chunked, sin Content-Length) pasa el
tope y la aplicación lo lee y lo convierte entero en memoria.

`seguridad.LimiteCuerpo.__call__` recorre las cabeceras buscando `content-length`; si no está, deja pasar sin contar
los bytes que llegan. Las rutas con `d: dict = Body(...)` (remuneraciones) o cualquier JSON leen el cuerpo completo.

Corre con el conftest del repositorio (copiar a tests/). Falla hoy.
"""

import json

from app.config import config


def _cuerpo(n: int) -> bytes:
    return json.dumps({"email": "x@example.com", "password": "a" * n}).encode()


def test_el_tope_de_cuerpo_tambien_vale_sin_content_length(cliente, monkeypatch):
    monkeypatch.setattr(type(config), "max_cuerpo_bytes", property(lambda self: 256 * 1024))
    grande = _cuerpo(2 * 1024 * 1024)  # 2 MB, ocho veces el tope
    con_largo = cliente.post("/api/auth/login", content=grande, headers={"Content-Type": "application/json"})
    assert con_largo.status_code == 413  # con Content-Length el tope funciona

    def trozos():
        for i in range(0, len(grande), 64 * 1024):
            yield grande[i:i + 64 * 1024]

    sin_largo = cliente.post("/api/auth/login", content=trozos(), headers={"Content-Type": "application/json"})
    assert sin_largo.status_code == 413, (
        f"sin Content-Length el cuerpo de 2 MB entró y se procesó (respuesta {sin_largo.status_code})")
