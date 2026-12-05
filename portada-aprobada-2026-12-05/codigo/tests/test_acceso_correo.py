"""Entrar con el correo: código por correo (sin RESEND_API_KEY no sale ningún correo). Direcciones de ejemplo."""

import dataclasses
import re
import uuid
from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select, update

from app.correo import CorreoNoEnviado
from app.db import sesion
from app.miva import acceso_celular, acceso_correo, cuentas
from app.modelos import Auditoria, CodigoAcceso, Consentimiento, Usuario

CLAVE = "clave-segura-1"
PEDIR, VERIFICAR, REGISTRO = "/api/auth/codigo-correo", "/api/auth/codigo-correo/verificar", "/api/auth/registro-correo"


def _correo() -> str:
    """Un correo de ejemplo distinto en cada prueba (la base se comparte entre pruebas)."""
    return f"prueba-{uuid.uuid4().hex[:10]}@example.com"


def _cel() -> str:
    return "+56 9 " + str(uuid.uuid4().int)[:8]


@pytest.fixture(autouse=True)
def sin_limites():
    from app.rutas import miva as r
    for limite in (r._limite_registro, r._limite_login, r._limite_codigo, r._limite_verificar):
        limite._marcas.clear()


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


def _huella(email: str) -> str:
    return acceso_correo.huella(acceso_correo.normalizar(email))


def _codigos(email: str) -> list[CodigoAcceso]:
    with sesion() as s:
        return list(s.scalars(select(CodigoAcceso).where(CodigoAcceso.telefono_hash == _huella(email))))


def _atrasar(email: str, minutos: int = 2) -> None:
    """Corre hacia atrás los códigos enviados a un correo (en Python: SQLite no resta fechas bien en SQL)."""
    with sesion() as s:
        for c in s.scalars(select(CodigoAcceso).where(CodigoAcceso.telefono_hash == _huella(email))):
            c.creado = c.creado - timedelta(minutes=minutos)


def _vencer(email: str) -> None:
    with sesion() as s:
        s.execute(update(CodigoAcceso).where(CodigoAcceso.telefono_hash == _huella(email))
                  .values(vence=acceso_celular.ahora() - timedelta(seconds=1)))


def _empresa():
    return {"nombre": "Verdulería Doña Rosa SpA", "rut": "76.086.428-5", "regimen": "no_se"}


def _datos_de(u: Usuario) -> dict:
    return u.abrir()  # el contenido del sobre de la cuenta


def _otro_cliente():
    """Otro navegador: no comparte la cookie de `cliente`."""
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app, headers={"Origin": "http://testserver"})


def _pedir(c, email) -> str:
    """Pide un código y devuelve el que habría llegado al correo."""
    r = c.post(PEDIR, json={"email": email})
    assert r.status_code == 200, r.text
    return acceso_correo.ultimo_simulado(email)


def _entrar(c, email):
    """Pide un código (saltándose la espera de un minuto) y lo usa."""
    _atrasar(email)
    return c.post(VERIFICAR, json={"email": email, "codigo": _pedir(c, email)})


def _pase(c, email) -> str:
    """Verifica un correo que no tiene cuenta y devuelve su pase de registro."""
    d = _entrar(c, email).json()
    assert d["nuevo"] is True and d["pase"]
    return d["pase"]


def _datos(pase, email, **cambios) -> dict:
    return {"pase": pase, "email": email, "nombre": "Rosa Pérez", "consentimiento": {"terminos": True, "whatsapp": True},
            "empresa": _empresa(), **cambios}


def _crear_por_correo(c, email, **cambios):
    return c.post(REGISTRO, json=_datos(_pase(c, email), email, **cambios))


def _pase_celular(c, cel) -> str:
    assert c.post("/api/auth/codigo", json={"telefono": cel}).status_code == 200
    d = c.post("/api/auth/codigo/verificar", json={"telefono": cel, "codigo": acceso_celular.ultimo_simulado(cel)}).json()
    assert d["nuevo"] is True and d["pase"]
    return d["pase"]


def _datos_celular(pase, cel, **cambios) -> dict:
    return {"pase": pase, "telefono": cel, "nombre": "Rosa Pérez", "consentimiento": {"terminos": True, "whatsapp": True},
            "empresa": _empresa(), **cambios}


def _cuenta_con_contrasena(c, email) -> dict:
    r = c.post("/api/auth/register", json={"nombre": "Juan Soto", "email": email, "password": CLAVE,
                                           "consentimiento": {"terminos": True}, "empresa": _empresa()})
    assert r.status_code == 201, r.text
    return r.json()["user"]


def _verificaciones(uid: int) -> int:
    """Cuántas veces quedó en la auditoría que el correo de esa cuenta se verificó."""
    with sesion() as s:
        return sum(1 for a in s.scalars(select(Auditoria).where(Auditoria.evento == "correo_verificado"))
                   if a.detalle == {"usuario": uid})


def test_normalizar_correo():
    for e in ("ana@example.com", "  Ana@Example.COM ", "ANA@EXAMPLE.COM\n"):
        assert acceso_correo.normalizar(e) == "ana@example.com"
    for malo in ("", "ana", "ana@", "a b@c.cl", "a" * 150 + "@example.com"):
        with pytest.raises(HTTPException) as x:
            acceso_correo.normalizar(malo)
        assert x.value.status_code == 422, malo


def test_correo_mal_escrito_da_422(cliente):
    for malo in ("", "ana", "ana@", "a b@c.cl", "a" * 150 + "@example.com"):
        r = cliente.post(PEDIR, json={"email": malo})
        assert r.status_code == 422 and r.json()["error"], malo


def test_nuevo_crea_cuenta_y_despues_entra_con_codigo(cliente):
    email = _correo()
    assert cliente.post(PEDIR, json={"email": email}).json() == {"enviado": True, "canal": "correo"}
    d = cliente.post(VERIFICAR, json={"email": email, "codigo": acceso_correo.ultimo_simulado(email)}).json()
    assert d["nuevo"] is True and d["pase"]
    assert cliente.get("/api/auth/yo").status_code == 401  # con el puro código todavía no hay cuenta ni sesión
    r = cliente.post(REGISTRO, json=_datos(d["pase"], email))
    assert r.status_code == 201, r.text
    assert r.json()["empresa"]["nombre"] == "Verdulería Doña Rosa SpA"
    yo = cliente.get("/api/auth/yo").json()["user"]
    assert yo["nombre"] == "Rosa Pérez" and yo["conPassword"] is False and yo["email"] == email and yo["telefono"] is None
    with sesion() as s:
        u = s.get(Usuario, yo["id"])
        assert u.password_hash == "!" and u.email_hash == _huella(email) and u.telefono_hash is None
        assert "Rosa" not in u.datos_cifrados and email not in u.datos_cifrados
        assert _datos_de(u)["email_verificado"] is True
        # ni el correo ni el código quedan en la base: solo huellas (64 hexadecimales)
        filas = list(s.scalars(select(CodigoAcceso).where(CodigoAcceso.telefono_hash == u.email_hash)))
        assert filas
        for c in filas:
            assert all(re.fullmatch(r"[0-9a-f]{64}", h) for h in (c.telefono_hash, c.codigo_hash))
            assert c.registro_hash is None  # el pase ya se usó
    # otro día: pide código y entra directo
    cliente.cookies.clear()
    r = _entrar(cliente, email)
    assert r.status_code == 200 and r.json()["user"]["nombre"] == "Rosa Pérez" and "nuevo" not in r.json()
    assert cliente.get("/api/empresa").json()["rut"] == "76.086.428-5"


def test_el_correo_no_distingue_mayusculas_ni_espacios(cliente):
    email = _correo()
    raro = f"  {email.upper()} "
    assert cliente.post(PEDIR, json={"email": raro}).status_code == 200
    d = cliente.post(VERIFICAR, json={"email": email, "codigo": acceso_correo.ultimo_simulado(raro)}).json()
    r = cliente.post(REGISTRO, json=_datos(d["pase"], raro))
    assert r.status_code == 201 and r.json()["user"]["email"] == email


def test_consentimientos_con_y_sin_whatsapp(cliente):
    con, sin = _correo(), _correo()
    assert _crear_por_correo(cliente, con, telefono=_cel()).status_code == 201
    assert _crear_por_correo(cliente, sin).status_code == 201

    def tipos(email):
        with sesion() as s:
            return {c.tipo: c.otorgado
                    for c in s.scalars(select(Consentimiento).where(Consentimiento.titular_hash == _huella(email)))}
    assert tipos(con) == {"terminos_miva": True, "whatsapp_miva": True}
    assert tipos(sin) == {"terminos_miva": True}  # sin número no hay WhatsApp que autorizar


def test_el_whatsapp_de_contacto_no_sirve_para_entrar(cliente):
    email, cel = _correo(), _cel()
    r = _crear_por_correo(cliente, email, telefono=cel)
    assert r.status_code == 201 and r.json()["user"]["telefono"] == "+" + acceso_celular.normalizar(cel)
    with sesion() as s:
        assert s.get(Usuario, r.json()["user"]["id"]).telefono_hash is None
    # el número nunca se verificó: con su código no se llega a esta cuenta
    cliente.cookies.clear()
    assert _pase_celular(cliente, cel)


def test_codigo_malo_cuenta_intentos_y_bloquea(cliente):
    email = _correo()
    bueno = _pedir(cliente, email)
    malo = f"{(int(bueno) + 1) % 10**6:06d}"
    for _ in range(acceso_celular.MAX_INTENTOS):
        assert cliente.post(VERIFICAR, json={"email": email, "codigo": malo}).status_code == 401
    assert [c.intentos for c in _codigos(email)] == [acceso_celular.MAX_INTENTOS]
    # ya no sirve ni el correcto
    assert cliente.post(VERIFICAR, json={"email": email, "codigo": bueno}).status_code == 401
    assert cliente.get("/api/auth/yo").status_code == 401


def test_codigo_vencido(cliente):
    email = _correo()
    codigo = _pedir(cliente, email)
    _vencer(email)
    assert cliente.post(VERIFICAR, json={"email": email, "codigo": codigo}).status_code == 401


def test_codigo_de_un_solo_uso(cliente):
    email = _correo()
    assert _crear_por_correo(cliente, email).status_code == 201
    cliente.cookies.clear()
    _atrasar(email)
    codigo = _pedir(cliente, email)
    assert cliente.post(VERIFICAR, json={"email": email, "codigo": codigo}).status_code == 200
    cliente.cookies.clear()
    assert cliente.post(VERIFICAR, json={"email": email, "codigo": codigo}).status_code == 401  # el mismo, otra vez
    assert cliente.get("/api/auth/yo").status_code == 401


def test_codigo_nuevo_anula_el_anterior(cliente):
    email = _correo()
    viejo = _pedir(cliente, email)
    _atrasar(email)
    nuevo = _pedir(cliente, email)
    if viejo != nuevo:  # uno en un millón: salieron iguales
        assert cliente.post(VERIFICAR, json={"email": email, "codigo": viejo}).status_code == 401
    assert cliente.post(VERIFICAR, json={"email": email, "codigo": nuevo}).json()["nuevo"] is True


def test_limites_de_envio(cliente):
    email = _correo()
    assert cliente.post(PEDIR, json={"email": email}).status_code == 200
    r = cliente.post(PEDIR, json={"email": email})
    assert r.status_code == 429 and "un minuto" in r.json()["error"]
    for _ in range(2):
        _atrasar(email)
        assert cliente.post(PEDIR, json={"email": email}).status_code == 200
    _atrasar(email)
    r = cliente.post(PEDIR, json={"email": email})
    assert r.status_code == 429 and "una hora" in r.json()["error"]


def test_no_revela_si_el_correo_tiene_cuenta(cliente):
    a, b = _correo(), _correo()
    assert _crear_por_correo(cliente, a).status_code == 201
    cliente.cookies.clear()
    _atrasar(a)
    ra, rb = cliente.post(PEDIR, json={"email": a}), cliente.post(PEDIR, json={"email": b})
    assert ra.status_code == rb.status_code == 200
    assert ra.json() == rb.json() == {"enviado": True, "canal": "correo"}


def test_pase_de_registro_es_del_mismo_correo(cliente):
    email, otro = _correo(), _correo()
    pase = _pase(cliente, email)
    assert cliente.post(REGISTRO, json=_datos(pase, otro)).status_code == 401  # otro correo
    assert cliente.post(REGISTRO, json=_datos(pase, email)).status_code == 401  # ya se quemó
    with sesion() as s:
        assert s.scalar(select(Usuario.id).where(Usuario.email_hash.in_([_huella(email), _huella(otro)]))) is None


def test_pase_de_registro_es_de_un_solo_uso(cliente):
    email = _correo()
    pase = _pase(cliente, email)
    assert cliente.post(REGISTRO, json=_datos(pase, email)).status_code == 201
    cliente.cookies.clear()
    assert cliente.post(REGISTRO, json=_datos(pase, email)).status_code == 401
    assert cliente.get("/api/auth/yo").status_code == 401


def test_pase_de_registro_vencido(cliente):
    email = _correo()
    pase = _pase(cliente, email)
    _vencer(email)
    assert cliente.post(REGISTRO, json=_datos(pase, email)).status_code == 401


def test_registro_de_un_correo_que_ya_tiene_cuenta(cliente):
    email = _correo()
    primero, segundo = _pase(cliente, email), _pase(cliente, email)  # dos pestañas verificaron el mismo correo
    assert cliente.post(REGISTRO, json=_datos(primero, email)).status_code == 201
    cliente.cookies.clear()
    r = cliente.post(REGISTRO, json=_datos(segundo, email))
    assert r.status_code == 409 and "ya tiene una cuenta" in r.json()["error"]
    assert cliente.get("/api/auth/yo").status_code == 401


def test_los_pases_de_correo_y_de_celular_no_se_cruzan(cliente):
    email, cel = _correo(), _cel()
    pase_correo, pase_celular = _pase(cliente, email), _pase_celular(cliente, cel)
    assert cliente.post("/api/auth/registro-celular", json=_datos_celular(pase_correo, cel)).status_code == 401
    assert cliente.post(REGISTRO, json=_datos(pase_celular, email)).status_code == 401
    assert cliente.get("/api/auth/yo").status_code == 401
    # cada pase sigue sirviendo para lo suyo
    assert cliente.post(REGISTRO, json=_datos(pase_correo, email)).status_code == 201
    cliente.cookies.clear()
    assert cliente.post("/api/auth/registro-celular", json=_datos_celular(pase_celular, cel)).status_code == 201


def test_registro_exige_terminos_y_datos(cliente):
    email = _correo()
    base = _datos(_pase(cliente, email), email)
    for malo in ({"consentimiento": {"terminos": False}}, {"empresa": {**_empresa(), "rut": "1-1"}}, {"nombre": "R2"}):
        assert cliente.post(REGISTRO, json={**base, **malo}).status_code == 422, malo
    # los errores de datos no queman el pase
    assert cliente.post(REGISTRO, json=base).status_code == 201


def test_whatsapp_opcional_mal_escrito(cliente):
    email = _correo()
    base = _datos(_pase(cliente, email), email)
    r = cliente.post(REGISTRO, json={**base, "telefono": "+56 2 2345 6789"})  # fijo: no es un celular
    assert r.status_code == 422 and "WhatsApp" in r.json()["error"]
    assert cliente.post(REGISTRO, json={**base, "telefono": "+56 9 1234 5678"}).status_code == 201  # tampoco lo quema


def test_cuenta_con_contrasena_entra_con_codigo_y_desde_ahi_manda_el_correo(cliente, monkeypatch):
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    email = _correo()
    antes = _cuenta_con_contrasena(cliente, email)
    assert antes["conPassword"] is True and cliente.get("/api/auth/yo").status_code == 200
    otro = _otro_cliente()
    r = _entrar(otro, email)
    assert r.status_code == 200, r.text
    assert r.json()["user"]["id"] == antes["id"] and r.json()["user"]["conPassword"] is False
    assert otro.get("/api/auth/yo").json()["user"]["nombre"] == "Juan Soto"
    # la sesión que estaba abierta se cerró y la contraseña dejó de servir
    assert cliente.get("/api/auth/yo").status_code == 401
    assert cliente.post("/api/auth/login", json={"email": email, "password": CLAVE}).status_code == 401
    with sesion() as s:
        u = s.get(Usuario, antes["id"])
        assert u.password_hash == "!" and _datos_de(u)["email_verificado"] is True
    assert _verificaciones(antes["id"]) == 1


def test_con_el_correo_ya_verificado_los_codigos_siguientes_solo_entran(cliente, monkeypatch):
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    email = _correo()
    uid = _cuenta_con_contrasena(cliente, email)["id"]
    assert _entrar(cliente, email).status_code == 200  # primera vez: aquí se verifica el correo
    otro = _otro_cliente()
    r = _entrar(otro, email)
    assert r.status_code == 200 and r.json()["user"]["id"] == uid and r.json()["user"]["conPassword"] is False
    # esta vez no se cierra ninguna sesión ni se anota otra verificación
    assert cliente.get("/api/auth/yo").status_code == 200 and otro.get("/api/auth/yo").status_code == 200
    assert _verificaciones(uid) == 1


def test_correo_de_contacto_de_una_cuenta_de_celular_no_abre_esa_cuenta(cliente):
    cel, email = _cel(), _correo()
    r = cliente.post("/api/auth/registro-celular", json=_datos_celular(_pase_celular(cliente, cel), cel, email=email))
    assert r.status_code == 201, r.text
    otro = _otro_cliente()  # alguien que recibe ese correo, pero no verificó el celular
    r = _entrar(otro, email)
    assert r.status_code == 409 and "celular" in r.json()["error"]
    assert otro.get("/api/auth/yo").status_code == 401
    # el código se gastó igual: no sirve por segunda vez
    assert otro.post(VERIFICAR, json={"email": email, "codigo": acceso_correo.ultimo_simulado(email)}).status_code == 401
    # la cuenta queda como estaba: abierta para quien entró con el celular y con el correo sin verificar
    yo = cliente.get("/api/auth/yo")
    assert yo.status_code == 200
    with sesion() as s:
        u = s.get(Usuario, yo.json()["user"]["id"])
        assert u.password_hash == "!" and u.telefono_hash and not _datos_de(u).get("email_verificado")


def test_eliminar_cuenta_sin_contrasena(cliente):
    email = _correo()
    assert _crear_por_correo(cliente, email).status_code == 201
    assert _codigos(email)
    assert cliente.post("/api/cuenta/eliminar", json={"confirmar": "no"}).status_code == 401
    assert cliente.post("/api/cuenta/eliminar", json={"confirmar": "ELIMINAR"}).status_code == 200
    assert cliente.get("/api/auth/yo").status_code == 401
    assert _codigos(email) == []  # también se van los códigos pedidos para ese correo
    with sesion() as s:
        assert s.scalar(select(Usuario.id).where(Usuario.email_hash == _huella(email))) is None


def test_correo_caido_avisa_claro(cliente, monkeypatch):
    def falla(*a, **k):
        raise CorreoNoEnviado("Resend 500")
    monkeypatch.setattr(acceso_correo.correo, "enviar", falla)
    email = _correo()
    r = cliente.post(PEDIR, json={"email": email})
    assert r.status_code == 503 and "No pudimos enviarte el correo" in r.json()["error"]
    # el código que no salió no cuenta: no queda guardado y se puede pedir otro de inmediato, sin esperar un minuto
    assert _codigos(email) == []
    monkeypatch.undo()
    assert cliente.post(PEDIR, json={"email": email}).status_code == 200


def test_contenido_del_correo(cliente, monkeypatch):
    from app.config import config
    enviados = []
    monkeypatch.setattr(acceso_correo.correo, "enviar",
                        lambda para, asunto, texto, remitente=None: enviados.append((para, asunto, texto, remitente)))
    email = _correo()
    assert cliente.post(PEDIR, json={"email": f"  {email.upper()} "}).status_code == 200
    (para, asunto, texto, remitente), = enviados
    codigo = acceso_correo.ultimo_simulado(email)
    assert para == email  # la dirección ya normalizada
    assert remitente and remitente == config.remitente_acceso
    assert re.fullmatch(r"\d{6}", codigo) and codigo in asunto and codigo in texto
    assert "10 minutos" in texto and "+56 9 9001 4371" in texto


# ---------- interruptor ACCESO_CORREO: apagado, queda solo correo y contraseña (o el celular, si está encendido) ----------

def test_sin_correo_no_se_piden_ni_se_aceptan_codigos(cliente, sin_correo):
    email = _correo()
    for ruta, cuerpo in [(PEDIR, {"email": email}), (VERIFICAR, {"email": email, "codigo": "123456"}),
                         (REGISTRO, _datos("x", email))]:
        r = cliente.post(ruta, json=cuerpo)
        assert r.status_code == 503 and "correo y contraseña" in r.json()["error"], ruta
    assert acceso_correo.ultimo_simulado(email) is None and _codigos(email) == []
    # el código por WhatsApp no depende de este interruptor
    assert cliente.post("/api/auth/codigo", json={"telefono": _cel()}).status_code == 200


def test_en_produccion_el_correo_parte_encendido(monkeypatch):
    from app.config import Config
    monkeypatch.setenv("ENTORNO", "produccion")
    for nombre in ("ACCESO_CORREO", "ACCESO_CELULAR", "REMITENTE_ACCESO"):
        monkeypatch.delenv(nombre, raising=False)
    c = Config()
    assert c.acceso_correo is True and c.acceso_celular is False and c.canal_acceso == "correo"
    assert c.remitente_acceso == "KickoffIVA <acceso@kickoffiva.cl>"
    monkeypatch.setenv("ACCESO_CORREO", "0")
    assert Config().acceso_correo is False and Config().canal_acceso == "clave"
    monkeypatch.setenv("ACCESO_CELULAR", "1")
    assert Config().canal_acceso == "celular"


def test_en_pruebas_parten_encendidos_el_celular_y_el_correo():
    from app.config import config
    assert config.acceso_celular is True and config.acceso_correo is True and config.canal_acceso == "celular"


@pytest.mark.parametrize("celular, correo, canal", [(True, True, "celular"), (True, False, "celular"),
                                                    (False, True, "correo"), (False, False, "clave")])
def test_canal_de_acceso(celular, correo, canal):
    from app.config import config
    assert dataclasses.replace(config, acceso_celular=celular, acceso_correo=correo).canal_acceso == canal


# ---------- la página: cuál de los tres ingresos parte a la vista ----------

def _a_la_vista(html: str) -> str:
    """El panel de ingreso que parte visible; los otros dos tienen que venir con `hidden`."""
    paneles = ("cel", "correo", "clave")
    visibles = [p for p in paneles if f'<div id="acc-{p}">' in html]
    ocultos = [p for p in paneles if f'<div id="acc-{p}" hidden>' in html]
    assert len(visibles) == 1 and sorted(visibles + ocultos) == sorted(paneles), (visibles, ocultos)
    return visibles[0]


def test_pagina_con_celular_ofrece_pasar_al_correo(cliente):
    html = cliente.get("/mi-iva").text
    assert 'id="v-acceso" data-canal="celular"' in html and _a_la_vista(html) == "cel"
    assert "Prefiero entrar con mi correo" in html and "Prefiero entrar con correo y contraseña" not in html
    assert "Entra con tu correo" in html and "Prefiero entrar con contraseña" in html  # el panel está, oculto


def test_pagina_con_celular_y_sin_correo_ofrece_correo_y_contrasena(cliente, sin_correo):
    html = cliente.get("/mi-iva").text
    assert 'id="v-acceso" data-canal="celular"' in html and _a_la_vista(html) == "cel"
    assert "Prefiero entrar con correo y contraseña" in html and "Prefiero entrar con mi correo" not in html


def test_pagina_sin_celular_parte_pidiendo_el_correo(cliente, sin_celular):
    html = cliente.get("/mi-iva").text
    assert 'id="v-acceso" data-canal="correo"' in html and _a_la_vista(html) == "correo"
    assert "Entra con tu correo" in html and 'autocomplete="one-time-code"' in html
    assert "Prefiero entrar con contraseña" in html


def test_pagina_sin_celular_ni_correo_parte_con_correo_y_contrasena(cliente, sin_celular, sin_correo):
    html = cliente.get("/mi-iva").text
    assert 'id="v-acceso" data-canal="clave"' in html and _a_la_vista(html) == "clave"
