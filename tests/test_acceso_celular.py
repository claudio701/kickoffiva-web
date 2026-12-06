"""Entrar con el celular: código por WhatsApp (canal simulado: no sale ningún mensaje). Números de ejemplo."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from app.db import sesion
from app.miva import acceso_celular, cuentas
from app.modelos import CodigoAcceso, Consentimiento, Usuario


def _cel() -> str:
    """Un celular chileno de ejemplo distinto en cada prueba (la base se comparte entre pruebas)."""
    return "+56 9 " + str(uuid.uuid4().int)[:8]


@pytest.fixture(autouse=True)
def sin_limites():
    from app.rutas import miva as r
    for limite in (r._limite_registro, r._limite_login, r._limite_codigo, r._limite_verificar):
        limite._marcas.clear()


def _atrasar(cel=None, minutos=2):
    """Corre hacia atrás los códigos enviados (en Python: SQLite no resta fechas bien en SQL)."""
    with sesion() as s:
        q = select(CodigoAcceso)
        if cel:
            q = q.where(CodigoAcceso.telefono_hash == acceso_celular.huella_telefono(acceso_celular.normalizar(cel)))
        for c in s.scalars(q):
            c.creado = c.creado - timedelta(minutes=minutos)


def _empresa():
    return {"nombre": "Verdulería Doña Rosa SpA", "rut": "76.086.428-5", "regimen": "no_se"}


def _crear_por_celular(c, cel):
    assert c.post("/api/auth/codigo", json={"telefono": cel}).status_code == 200
    d = c.post("/api/auth/codigo/verificar", json={"telefono": cel, "codigo": acceso_celular.ultimo_simulado(cel)}).json()
    assert d["nuevo"] is True and d["pase"]
    return c.post("/api/auth/registro-celular", json={"pase": d["pase"], "telefono": cel, "nombre": "Rosa Pérez",
                                                       "consentimiento": {"terminos": True, "whatsapp": True},
                                                       "empresa": _empresa()})


def test_normalizar_celular():
    for t in ("+56 9 1234 5678", "56912345678", "9 1234 5678", "+56-9-1234-5678"):
        assert acceso_celular.normalizar(t) == "56912345678"
    for malo in ("1234", "+56 2 2345 6789", "+54 9 11 2345 6789", ""):
        with pytest.raises(Exception):
            acceso_celular.normalizar(malo)


def test_nuevo_crea_cuenta_y_despues_entra_con_codigo(cliente):
    cel = _cel()
    r = _crear_por_celular(cliente, cel)
    assert r.status_code == 201, r.text
    assert r.json()["empresa"]["nombre"] == "Verdulería Doña Rosa SpA"
    yo = cliente.get("/api/auth/yo").json()["user"]
    assert yo["nombre"] == "Rosa Pérez" and yo["conPassword"] is False and yo["email"] == ""
    with sesion() as s:
        u = s.get(Usuario, yo["id"])
        assert u.email_hash is None and u.telefono_hash and "Rosa" not in u.datos_cifrados
        assert {c.tipo for c in s.scalars(select(Consentimiento).where(Consentimiento.titular_hash == u.telefono_hash))} \
            == {"terminos_miva", "whatsapp_miva"}
        # ni el número ni el código quedan en la base
        for c in s.scalars(select(CodigoAcceso).where(CodigoAcceso.telefono_hash == u.telefono_hash)):
            assert acceso_celular.normalizar(cel) not in c.codigo_hash
    # otro día: pide código y entra directo
    cliente.cookies.clear()
    _atrasar(cel)  # se salta la espera de un minuto entre códigos
    assert cliente.post("/api/auth/codigo", json={"telefono": cel}).json()["terminacion"] == acceso_celular.normalizar(cel)[-4:]
    r = cliente.post("/api/auth/codigo/verificar", json={"telefono": cel, "codigo": acceso_celular.ultimo_simulado(cel)})
    assert r.status_code == 200 and r.json()["user"]["nombre"] == "Rosa Pérez"
    assert cliente.get("/api/empresa").json()["rut"] == "76.086.428-5"


def test_codigo_malo_cuenta_intentos_y_bloquea(cliente):
    cel = _cel()
    cliente.post("/api/auth/codigo", json={"telefono": cel})
    bueno = acceso_celular.ultimo_simulado(cel)
    malo = f"{(int(bueno) + 1) % 10**6:06d}"
    for _ in range(acceso_celular.MAX_INTENTOS):
        assert cliente.post("/api/auth/codigo/verificar", json={"telefono": cel, "codigo": malo}).status_code == 401
    # ya no sirve ni el correcto
    assert cliente.post("/api/auth/codigo/verificar", json={"telefono": cel, "codigo": bueno}).status_code == 401


def test_codigo_vencido_y_de_un_solo_uso(cliente):
    cel = _cel()
    cliente.post("/api/auth/codigo", json={"telefono": cel})
    codigo = acceso_celular.ultimo_simulado(cel)
    with sesion() as s:
        s.execute(update(CodigoAcceso).where(CodigoAcceso.telefono_hash == acceso_celular.huella_telefono(
            acceso_celular.normalizar(cel))).values(vence=acceso_celular.ahora() - timedelta(seconds=1)))
    assert cliente.post("/api/auth/codigo/verificar", json={"telefono": cel, "codigo": codigo}).status_code == 401


def test_limites_de_envio(cliente):
    cel = _cel()
    assert cliente.post("/api/auth/codigo", json={"telefono": cel}).status_code == 200
    r = cliente.post("/api/auth/codigo", json={"telefono": cel})
    assert r.status_code == 429 and "un minuto" in r.json()["error"]
    for _ in range(2):
        _atrasar(cel)
        assert cliente.post("/api/auth/codigo", json={"telefono": cel}).status_code == 200
    _atrasar(cel)
    r = cliente.post("/api/auth/codigo", json={"telefono": cel})
    assert r.status_code == 429 and "una hora" in r.json()["error"]


def test_no_revela_si_el_numero_tiene_cuenta(cliente):
    a, b = _cel(), _cel()
    _crear_por_celular(cliente, a)
    cliente.cookies.clear()
    _atrasar(a)
    ra = cliente.post("/api/auth/codigo", json={"telefono": a}).json()
    rb = cliente.post("/api/auth/codigo", json={"telefono": b}).json()
    assert set(ra) == set(rb) == {"enviado", "canal", "terminacion"}


def test_pase_de_registro_es_de_un_solo_uso_y_del_mismo_numero(cliente):
    cel, otro = _cel(), _cel()
    cliente.post("/api/auth/codigo", json={"telefono": cel})
    pase = cliente.post("/api/auth/codigo/verificar",
                        json={"telefono": cel, "codigo": acceso_celular.ultimo_simulado(cel)}).json()["pase"]
    datos = {"pase": pase, "telefono": otro, "nombre": "Rosa Pérez", "consentimiento": {"terminos": True},
             "empresa": _empresa()}
    assert cliente.post("/api/auth/registro-celular", json=datos).status_code == 401  # otro número
    assert cliente.post("/api/auth/registro-celular", json={**datos, "telefono": cel}).status_code == 401  # ya se quemó


def test_registro_exige_terminos_y_datos(cliente):
    cel = _cel()
    cliente.post("/api/auth/codigo", json={"telefono": cel})
    pase = cliente.post("/api/auth/codigo/verificar",
                        json={"telefono": cel, "codigo": acceso_celular.ultimo_simulado(cel)}).json()["pase"]
    base = {"pase": pase, "telefono": cel, "nombre": "Rosa Pérez", "consentimiento": {"terminos": True}, "empresa": _empresa()}
    assert cliente.post("/api/auth/registro-celular", json={**base, "consentimiento": {"terminos": False}}).status_code == 422
    assert cliente.post("/api/auth/registro-celular", json={**base, "empresa": {**_empresa(), "rut": "1-1"}}).status_code == 422
    # los errores de datos no queman el pase
    assert cliente.post("/api/auth/registro-celular", json=base).status_code == 201


def test_cuenta_con_correo_no_se_abre_con_un_celular_de_contacto(cliente, monkeypatch):
    """Defecto 4 del 18-11: el teléfono anotado al registrarse con correo y contraseña es solo de contacto. Quien
    recibe el código de ese número no demostró ser dueño de esa cuenta: recibe un pase para crear la suya."""
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    cel = _cel()
    correo = f"j-{uuid.uuid4().hex[:6]}@example.com"
    r = cliente.post("/api/auth/register", json={"nombre": "Juan Soto", "email": correo,
                                                 "password": "clave-segura-1", "telefono": cel,
                                                 "consentimiento": {"terminos": True}})
    assert r.status_code == 201
    uid = r.json()["user"]["id"]
    with sesion() as s:
        assert s.get(Usuario, uid).telefono_hash is None
    cliente.cookies.clear()
    cliente.post("/api/auth/codigo", json={"telefono": cel})
    r = cliente.post("/api/auth/codigo/verificar", json={"telefono": cel, "codigo": acceso_celular.ultimo_simulado(cel)})
    assert r.status_code == 200 and r.json().get("nuevo") is True and r.json()["pase"] and "user" not in r.json()
    assert cliente.get("/api/auth/yo").status_code == 401
    # la cuenta sigue entrando con su correo y contraseña, y eso tampoco habilita el celular
    assert cliente.post("/api/auth/login", json={"email": correo, "password": "clave-segura-1"}).status_code == 200
    with sesion() as s:
        assert s.get(Usuario, uid).telefono_hash is None


def test_eliminar_cuenta_sin_contrasena(cliente):
    _crear_por_celular(cliente, _cel())
    assert cliente.post("/api/cuenta/eliminar", json={"confirmar": "no"}).status_code == 401
    assert cliente.post("/api/cuenta/eliminar", json={"confirmar": "eliminar"}).status_code == 200
    assert cliente.get("/api/auth/yo").status_code == 401


def test_whatsapp_caido_avisa_claro(cliente, monkeypatch):
    def falla(*a):
        raise RuntimeError("Meta no responde")
    monkeypatch.setattr(acceso_celular, "_enviar", falla)
    cel = _cel()
    r = cliente.post("/api/auth/codigo", json={"telefono": cel})
    assert r.status_code == 503 and "correo" in r.json()["error"]
    # el código que no salió no cuenta: se puede pedir otro de inmediato, sin esperar un minuto
    monkeypatch.undo()
    assert cliente.post("/api/auth/codigo", json={"telefono": cel}).status_code == 200


def test_plantilla_de_whatsapp(monkeypatch):
    from app import config as cfg
    import dataclasses
    from kiko import whatsapp
    enviado = {}
    monkeypatch.setattr(acceso_celular, "config", dataclasses.replace(cfg.config, codigo_canal="whatsapp"))
    monkeypatch.setattr(whatsapp, "_post", lambda cuerpo: enviado.update(cuerpo))
    acceso_celular._enviar("56912345678", "123456")
    assert enviado["type"] == "template" and enviado["to"] == "56912345678"
    t = enviado["template"]
    assert t["name"] == "codigo_acceso" and t["components"][0]["parameters"][0]["text"] == "123456"
    assert t["components"][1]["sub_type"] == "url"  # botón «copiar código» de las plantillas de autenticación


def test_pagina_ofrece_entrar_con_celular(cliente):
    html = cliente.get("/mi-iva").text
    assert "Entra con tu celular" in html and 'autocomplete="one-time-code"' in html
    assert "Prefiero entrar con mi correo" in html and "Prefiero entrar con correo y contraseña" not in html


# ---------- interruptores ACCESO_CELULAR y ACCESO_CORREO: sin plantilla de WhatsApp se entra con un código al correo
#            (tests/test_acceso_correo.py); con los dos apagados, con correo y contraseña ----------

@pytest.fixture()
def sin_celular():
    from app.config import config
    object.__setattr__(config, "acceso_celular", False)
    yield
    object.__setattr__(config, "acceso_celular", True)


@pytest.fixture()
def sin_correo():
    from app.config import config
    object.__setattr__(config, "acceso_correo", False)
    yield
    object.__setattr__(config, "acceso_correo", True)


def test_con_celular_la_pagina_parte_pidiendo_el_numero(cliente):
    html = cliente.get("/mi-iva").text
    assert 'id="v-acceso" data-canal="celular"' in html
    assert '<div id="acc-cel">' in html and '<div id="acc-correo" hidden>' in html and '<div id="acc-clave" hidden>' in html


def test_con_celular_y_sin_correo_el_enlace_lleva_a_correo_y_contrasena(cliente, sin_correo):
    html = cliente.get("/mi-iva").text
    assert 'id="v-acceso" data-canal="celular"' in html
    assert '<div id="acc-cel">' in html and '<div id="acc-correo" hidden>' in html and '<div id="acc-clave" hidden>' in html
    assert "Prefiero entrar con correo y contraseña" in html and "Prefiero entrar con mi correo" not in html


def test_sin_celular_el_ingreso_principal_es_el_codigo_al_correo(cliente, sin_celular):
    html = cliente.get("/mi-iva").text
    assert 'id="v-acceso" data-canal="correo"' in html
    assert '<div id="acc-cel" hidden>' in html and '<div id="acc-correo">' in html and '<div id="acc-clave" hidden>' in html
    assert "Entra con tu correo" in html and "Prefiero entrar con contraseña" in html
    # no se piden ni se aceptan códigos por WhatsApp, y el aviso dice qué hacer
    for ruta, cuerpo in [("/api/auth/codigo", {"telefono": _cel()}),
                         ("/api/auth/codigo/verificar", {"telefono": _cel(), "codigo": "123456"}),
                         ("/api/auth/registro-celular", {"pase": "x", "telefono": _cel(), "nombre": "Ana Pérez",
                                                         "consentimiento": {"terminos": True}, "empresa": _empresa()})]:
        r = cliente.post(ruta, json=cuerpo)
        assert r.status_code == 503 and "correo y contraseña" in r.json()["error"], ruta
    # el código al correo sí se puede pedir
    r = cliente.post("/api/auth/codigo-correo", json={"email": f"prueba-{uuid.uuid4().hex[:8]}@example.com"})
    assert r.status_code == 200 and r.json() == {"enviado": True, "canal": "correo"}


def test_sin_celular_ni_correo_el_ingreso_principal_es_correo_y_contrasena(cliente, sin_celular, sin_correo, monkeypatch):
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    html = cliente.get("/mi-iva").text
    assert 'id="v-acceso" data-canal="clave"' in html
    assert '<div id="acc-cel" hidden>' in html and '<div id="acc-correo" hidden>' in html and '<div id="acc-clave">' in html
    # crear la cuenta con correo y contraseña sigue funcionando
    correo = f"prueba-{uuid.uuid4().hex[:8]}@example.com"
    r = cliente.post("/api/auth/register", json={"nombre": "Ana Pérez", "email": correo, "password": "clave-segura-1",
                                                 "telefono": "", "consentimiento": {"terminos": True, "whatsapp": False},
                                                 "empresa": _empresa()})
    assert r.status_code == 201, r.text
    assert cliente.get("/api/auth/yo").status_code == 200


def test_en_produccion_el_celular_parte_apagado(monkeypatch):
    from app.config import Config
    monkeypatch.setenv("ENTORNO", "produccion")
    monkeypatch.delenv("ACCESO_CELULAR", raising=False)
    assert Config().acceso_celular is False
    monkeypatch.setenv("ACCESO_CELULAR", "1")
    assert Config().acceso_celular is True
