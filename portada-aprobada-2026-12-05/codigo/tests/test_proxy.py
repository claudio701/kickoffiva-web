"""Filtros de entrada.

SoloPorProxy: con PROXY_SECRETO, solo entra lo que trae la cabecera del Worker de Cloudflare.
FiltroPrevio (mantención): con MANTENIMIENTO=1, las rutas /api/ y /webhook/ responden 503 con mensaje y las páginas
siguen. (Lo que ese mismo filtro hace con las cargas apagadas está en tests/test_produccion.py.)
"""
import dataclasses

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import seguridad
from app.config import Config, config


def _app(monkeypatch, secreto):
    monkeypatch.setenv("PROXY_SECRETO", secreto)
    from app.seguridad import SoloPorProxy
    a = FastAPI()
    a.get("/")(lambda: {"ok": True})
    a.get("/salud")(lambda: {"ok": True})
    a.add_middleware(SoloPorProxy)
    return TestClient(a)


def test_sin_secreto_no_entra(monkeypatch):
    c = _app(monkeypatch, "s3creto-largo")
    assert c.get("/").status_code == 403
    assert c.get("/", headers={"X-Kio-Proxy": "otro"}).status_code == 403
    assert c.get("/", headers={"X-Kio-Proxy": "s3creto-largo"}).status_code == 200
    assert c.get("/salud").status_code == 200


def test_sin_configurar_no_bloquea(monkeypatch):
    assert _app(monkeypatch, "").get("/").status_code == 200


# ---------------------------------------------------------------- filtro de mantención

MENSAJE = "Estamos actualizando la seguridad de tus datos. Vuelve en unos minutos."


def _mantencion(monkeypatch, encendido=True):
    monkeypatch.setattr(seguridad, "config", dataclasses.replace(config, mantenimiento=encendido))


def _app_chica(con_proxy=False):
    a = FastAPI()
    llamadas = []

    def ruta(nombre):
        def f():
            llamadas.append(nombre)
            return {"ok": nombre}
        return f

    for camino in ("/", "/mi-iva", "/salud", "/apio", "/api", "/webhook"):
        a.get(camino)(ruta(camino))
    for camino in ("/api/x", "/api/a/b/c", "/webhook/whatsapp"):
        a.get(camino)(ruta(camino))
        a.post(camino)(ruta(camino))
        a.put(camino)(ruta(camino))
        a.delete(camino)(ruta(camino))
    a.add_middleware(seguridad.FiltroPrevio)
    if con_proxy:
        a.add_middleware(seguridad.SoloPorProxy)  # por fuera del filtro, como en app.main
    return TestClient(a), llamadas


def test_mantencion_apagada_no_cambia_nada(monkeypatch):
    assert config.mantenimiento is False  # por omisión
    c, llamadas = _app_chica()
    for camino in ("/", "/salud", "/api/x", "/webhook/whatsapp"):
        assert c.get(camino).status_code == 200
    assert c.post("/api/x").status_code == 200
    assert len(llamadas) == 5


def test_mantencion_responde_503_en_api_y_webhook_y_las_paginas_siguen(monkeypatch):
    _mantencion(monkeypatch)
    c, llamadas = _app_chica()
    for metodo in ("get", "post", "put", "delete"):
        for camino in ("/api/x", "/api/a/b/c", "/webhook/whatsapp", "/api/no-existe", "/webhook/no-existe"):
            r = getattr(c, metodo)(camino)
            assert r.status_code == 503, (metodo, camino)
            assert r.json() == {"error": MENSAJE}
            assert r.headers["retry-after"] == "600"
            assert r.headers["cache-control"] == "no-store"
    assert llamadas == []  # ninguna ruta de datos llegó a ejecutarse
    for camino in ("/", "/mi-iva", "/salud", "/apio", "/api", "/webhook"):  # solo los prefijos /api/ y /webhook/
        assert c.get(camino).status_code == 200, camino
    assert llamadas == ["/", "/mi-iva", "/salud", "/apio", "/api", "/webhook"]


def test_mantencion_no_afloja_el_paso_por_el_proxy(monkeypatch):
    monkeypatch.setenv("PROXY_SECRETO", "s3creto-largo")
    _mantencion(monkeypatch)
    c, llamadas = _app_chica(con_proxy=True)
    assert c.post("/api/x").status_code == 403  # sin la cabecera del Worker no entra, con o sin mantención
    assert c.post("/api/x", headers={"X-Kio-Proxy": "s3creto-largo"}).status_code == 503
    assert c.get("/", headers={"X-Kio-Proxy": "s3creto-largo"}).status_code == 200
    assert llamadas == ["/"]


@pytest.mark.parametrize("valor, esperado", [(None, False), ("0", False), ("1", True), ("", False)])
def test_mantenimiento_se_lee_del_entorno(monkeypatch, valor, esperado):
    monkeypatch.delenv("MANTENIMIENTO", raising=False)
    if valor is not None:
        monkeypatch.setenv("MANTENIMIENTO", valor)
    assert Config().mantenimiento is esperado


@pytest.mark.parametrize("valor", ["si", "true", "on", "2", "encendido"])
def test_mantenimiento_mal_escrito_no_deja_arrancar(monkeypatch, valor):
    # MANTENIMIENTO=true no enciende el filtro: si se dejara pasar, se creería en mantención un sitio que sigue escribiendo
    monkeypatch.setenv("MANTENIMIENTO", valor)
    cfg = Config()
    assert cfg.mantenimiento is False
    with pytest.raises(RuntimeError, match="MANTENIMIENTO solo admite 0 o 1"):
        cfg.validar()
    with pytest.raises(RuntimeError, match="MANTENIMIENTO solo admite 0 o 1"):
        cfg.validar_trabajo()


def test_mantencion_en_la_aplicacion_real(cliente, monkeypatch):
    from sqlalchemy import func, select

    from app.db import sesion
    from app.modelos import Firma, Usuario

    def filas():
        with sesion() as s:
            return s.scalar(select(func.count()).select_from(Usuario)), s.scalar(select(func.count()).select_from(Firma))

    antes = filas()
    assert cliente.get("/api/auth/yo").status_code == 401  # sin mantención la API atiende
    _mantencion(monkeypatch)
    alta = {"nombre": "Persona Ficticia", "email": "mantencion@example.invalid", "password": "Clave-Ficticia-2026",
            "consentimiento": {"terminos": True}, "empresa": {"nombre": "Empresa Ficticia SpA", "rut": "99.999.999-9"}}
    for r in (cliente.get("/api/auth/yo"), cliente.post("/api/auth/register", json=alta),
              cliente.post("/api/firmas", json={"nombre": "X"}), cliente.post("/api/chat", json={"mensaje": "hola"}),
              cliente.post("/api/firmas/confirmar", json={"token": "x"}), cliente.get("/webhook/whatsapp"),
              cliente.post("/webhook/whatsapp", json={}), cliente.get("/api/no-existe")):
        assert r.status_code == 503, r.request.url
        assert r.json() == {"error": MENSAJE} and r.headers["retry-after"] == "600"
        assert r.headers["x-content-type-options"] == "nosniff"  # también lleva las cabeceras de seguridad
        assert "content-security-policy" in r.headers
    assert filas() == antes  # nadie escribió
    for pagina in ("/", "/mi-iva", "/revision-gratis", "/privacidad/", "/static/js/sitio.js", "/manifest.webmanifest", "/salud"):
        assert cliente.get(pagina).status_code == 200, pagina
    # una solicitud demasiado grande también recibe el 503, sin leerse (el filtro va antes del tope de tamaño)
    grande = cliente.post("/api/firmas", content=b"x" * (config.max_cuerpo_bytes + 1), headers={"Content-Type": "application/json"})
    assert grande.status_code == 503
    _mantencion(monkeypatch, False)
    assert cliente.get("/api/auth/yo").status_code == 401
    assert cliente.post("/api/firmas", content=b"x" * (config.max_cuerpo_bytes + 1),
                        headers={"Content-Type": "application/json"}).status_code == 413


def test_orden_de_los_filtros_en_la_aplicacion_real():
    # De afuera hacia adentro: cabeceras, compresión, paso por el proxy, filtro previo, tope de tamaño
    from app.main import app

    nombres = [m.cls.__name__ for m in app.user_middleware]
    assert nombres == ["CabecerasSeguridad", "GZipMiddleware", "SoloPorProxy", "FiltroPrevio", "LimiteCuerpo"]
