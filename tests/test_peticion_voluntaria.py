"""Petición «No más abusos» (voluntaria): lo que corrigió la revisión del 24-11-2026.

Cada sección prueba una de las correcciones, en el orden del encabezado de app/rutas/firmas.py:

  1. el aviso «Tu firma ya estaba registrada» sale solo hacia el correo guardado en la firma;
  2. una firma pendiente con su enlace vigente no la cambia otra dirección; vencida, cualquiera vuelve a firmar;
  3. si el correo no sale, la firma nueva se borra y la que existía no se toca; una falla del proveedor responde 503
     (y pausa) y el rechazo de esa sola dirección (400/422), la respuesta de siempre;
  4. los consentimientos se anotan al confirmar, con la huella de IP de quien confirma;
  5. la casilla de la revisión gratis crea el contacto al confirmar; la de noticias solo queda guardada;
  6. los correos saludan sin nombre y hay un tope de correos por destinatario;
  7. los dos límites por conexión cuentan el prefijo /64 en IPv6;
  9 a 13. el service worker, el campo trampa, la analítica en la página de confirmar, la copia de Cloudflare y la
     fecha de la política de privacidad.

El punto 8 (el listado para presentar la petición, sin RUT y con el día de Chile) se prueba con las demás órdenes de
administración en tests/test_admin_cifrado.py. Lo que no cambió de la API está en tests/test_revision.py y
tests/test_sitio.py.

La segunda vuelta de la revisión (25-11-2026) agregó, cada cosa en su sección: la pausa de 60 segundos cuando el
proveedor de correo falla (3), la versión de los textos guardada al firmar y comparada al confirmar (4), el tope por
casilla aunque se escriba con alias (6), el piso de tiempo de las respuestas (14), la procedencia sin token desde la
página de confirmar (11) y el aviso visible en las páginas de la petición de la copia puente (12).

Sin red y sin datos reales: RUT del rango 45.002.xxx (sin asignar a nadie), correos @example.com y direcciones IP
reservadas para documentación (RFC 5737 y RFC 3849). Las pruebas que ejecutan JavaScript (service worker y Worker
de Cloudflare) necesitan Node; sin Node se saltan y quedan las comprobaciones sobre el texto del código.
"""
import hashlib
import inspect
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastapi import Request
from sqlalchemy import delete, func, select, text, update

from app import consentimientos
from app import correo as modcorreo
from app import rut as rutmod
from app.cifrado import cifrador
from app.db import sesion
from app.modelos import Consentimiento, Contacto, Firma
from app.rutas import firmas as rf

RAIZ = Path(__file__).resolve().parent.parent
CLOUDFLARE = RAIZ / "deploy" / "cloudflare-estatico"
_ENVIAR_DE_VERDAD = modcorreo.enviar  # el envío de app/correo.py, antes de que la prueba lo reemplace
NODE = shutil.which("node")
con_node = pytest.mark.skipif(NODE is None, reason="necesita Node para ejecutar el JavaScript")

PENDIENTE = {"ok": True, "pendiente": True,
             "mensaje": "Te enviamos un correo para confirmar tu firma. Revisa tu bandeja (y spam)."}
NO_SALIO = {"error": "No pudimos enviarte el correo. Intenta de nuevo en unos minutos."}
CONFIRMADA, INVALIDA = "/firma?estado=confirmada#firma-form", "/firma?estado=invalida#firma-form"
ASUNTO_CONFIRMAR, ASUNTO_YA_FIRMO = "Confirma tu firma: No más abusos", "Tu firma ya estaba registrada"
IP_FIRMA = "198.51.100.61"   # reservada para ejemplos (RFC 5737)
IP_CONFIRMA = "203.0.113.77"  # otra conexión: desde donde se aprieta el botón del correo
URL_AVISOS = "https://avisos.example.invalid/contacto-nuevo"
# Textos aprobados por el dueño el 26-11-2026 (TEXTOS-PARA-APROBAR.md, B5 y B6), letra por letra
AVISO_INVALIDA = ("Enlace no válido", "Ese enlace ya no sirve.",
                  "Si ya confirmaste, tu firma está contada. Si no, vuelve a firmar con el mismo correo y te enviamos un "
                  "enlace nuevo.")
AYUDA_TEXTO = "¿No te llegó en 10 minutos? Escríbenos por WhatsApp y te ayudamos."
AYUDA_MENSAJE = "Hola, firmé la petición y no me llegó el correo de confirmación."
AYUDA_ENLACE = ("https://wa.me/56990014371?text=Hola%2C%20firm%C3%A9%20la%20petici%C3%B3n%20y%20no%20me%20lleg%C3%B3%20"
                "el%20correo%20de%20confirmaci%C3%B3n.")


# ---------------------------------------------------------------- ayudas

def _rut(n: int) -> str:
    """RUT válido del rango 45.002.xxx, que no está asignado a nadie: uno por caso."""
    cuerpo = f"45.002.{n:03d}"
    return next(f"{cuerpo}-{dv}" for dv in "0123456789K" if rutmod.valido(f"{cuerpo}-{dv}"))


def _firma(n: int, **cambios) -> dict:
    """Una firma bien llenada, con datos de ejemplo. Sin las casillas opcionales, salvo que el caso las marque."""
    return {"nombre": "Ana Pérez Soto", "rut": _rut(n), "region": "Ñuble", "email": f"persona{n}@example.com",
            "adhesion": True, "privacidad": True, "revisar_caso": False, "noticias": False} | cambios


def _huella_rut(rut_escrito: str) -> str:
    return cifrador().indice(rutmod.normalizar(rut_escrito), "rut")


def _token(texto: str) -> str:
    (token,) = re.findall(r"http://testserver/firma/confirmar\?t=([0-9a-f]{48})(?![0-9a-f])", texto)
    return token


def _cuentas() -> tuple[int, int, int, int]:
    """Firmas guardadas, firmas confirmadas, consentimientos registrados y contactos."""
    with sesion() as s:
        return (s.scalar(select(func.count()).select_from(Firma)),
                s.scalar(select(func.count()).select_from(Firma).where(Firma.confirmada.is_not(None))),
                s.scalar(select(func.count()).select_from(Consentimiento)),
                s.scalar(select(func.count()).select_from(Contacto)))


def _fila(rut_escrito: str):
    """La fila de la firma de ese RUT por SQL directo (sin pasar por el modelo), o None."""
    with sesion() as s:
        fila = s.execute(text("SELECT * FROM firmas WHERE rut_hash = :h"), {"h": _huella_rut(rut_escrito)}).mappings().one_or_none()
        return None if fila is None else dict(fila)


def _sobre(rut_escrito: str) -> dict:
    with sesion() as s:
        return s.scalar(select(Firma).where(Firma.rut_hash == _huella_rut(rut_escrito))).abrir()


def _envejecer(rut_escrito: str, tiempo: timedelta) -> None:
    """Deja la firma como si su último movimiento hubiera sido hace `tiempo` (la fecha `creada` es técnica)."""
    with sesion() as s:
        s.execute(update(Firma).where(Firma.rut_hash == _huella_rut(rut_escrito))
                  .values(creada=datetime.now(timezone.utc) - tiempo))


def _confirmar(cliente, token: str) -> str:
    r = cliente.post("/api/firmas/confirmar", data={"t": token}, follow_redirects=False)
    assert r.status_code == 303 and r.text == ""
    return r.headers["location"]


def _consentimientos_de(rut_escrito: str) -> list[Consentimiento]:
    with sesion() as s:
        return list(s.scalars(select(Consentimiento).where(Consentimiento.titular_hash == _huella_rut(rut_escrito))
                              .order_by(Consentimiento.id)))


def _contactos() -> set[str]:
    with sesion() as s:
        return set(s.scalars(select(Contacto.id)))


def _desde(monkeypatch, ip: str) -> None:
    """Las solicitudes que siguen llegan desde esa dirección."""
    monkeypatch.setattr(rf, "ip_cliente", lambda request: ip)


def _pasa_la_pausa() -> None:
    """Como si ya hubieran pasado los 60 segundos de pausa que siguen a una falla del proveedor de correo."""
    rf._pausa_correo.hasta = 0.0


@pytest.fixture()
def correos(monkeypatch):
    """Los correos que la petición intenta enviar quedan en esta lista (nada sale). La prueba firma desde una
    dirección de ejemplo y parte con los límites (por conexión y por destinatario) en cero y sin pausa del correo;
    al terminar se borran las firmas que dejó y los contactos que nacieron de ellas (los consentimientos no: esa
    tabla solo admite agregar). Las respuestas no esperan el piso de 1,5 segundos (serían minutos de espera en
    total): el piso tiene su propia prueba, en la sección 14."""
    enviados = []
    monkeypatch.setattr(modcorreo, "enviar", lambda para, asunto, texto, remitente=None: enviados.append((para, asunto, texto)))
    monkeypatch.setattr(rf, "PISO_RESPUESTA_SEG", 0)
    _desde(monkeypatch, IP_FIRMA)
    rf._limite._marcas.clear()
    rf._limite_destinatario._marcas.clear()
    _pasa_la_pausa()
    with sesion() as s:
        previas = set(s.scalars(select(Firma.id)))
        contactos = set(s.scalars(select(Contacto.id)))
    yield enviados
    rf._limite._marcas.clear()
    rf._limite_destinatario._marcas.clear()
    _pasa_la_pausa()
    with sesion() as s:
        s.execute(delete(Firma).where(Firma.id.not_in(previas)))
        s.execute(delete(Contacto).where(Contacto.id.not_in(contactos)))


@pytest.fixture()
def avisos(monkeypatch):
    """Los avisos de contacto nuevo que saldrían hacia el equipo quedan en esta lista: (dirección, cuerpo)."""
    from kiko import config as kcfg
    from kiko import registro

    enviados = []

    class Respuesta:
        def raise_for_status(self) -> None:
            return None

    def post(url, json=None, timeout=None):
        enviados.append((url, json))
        return Respuesta()

    monkeypatch.setattr(kcfg, "URL_NOTIFICACION", URL_AVISOS)
    monkeypatch.setattr(registro.httpx, "post", post)
    return enviados


@pytest.fixture()
def cliente_sin_relanzar():
    """Como `cliente`, pero un error del servidor llega como respuesta 500 (igual que en producción)."""
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app, headers={"Origin": "http://testserver"}, raise_server_exceptions=False)


def _firmar_y_confirmar(cliente, correos, datos: dict) -> None:
    """Firma y confirma con el enlace del correo, y deja la lista de correos vacía."""
    assert cliente.post("/api/firmas", json=datos).status_code == 201
    assert _confirmar(cliente, _token(correos[-1][2])) == CONFIRMADA
    del correos[:]


# ================================================================ 1. el aviso de «ya firmaste»

def test_el_aviso_de_firma_ya_registrada_sale_solo_hacia_el_correo_guardado(cliente, correos):
    """Con una firma confirmada, el aviso «Tu firma ya estaba registrada» sale solo si el correo recién escrito es
    el que guardó quien firmó (comparado sin espacios alrededor y sin distinguir mayúsculas). Con cualquier otra
    dirección no se envía nada a nadie y nada cambia: ningún correo le dice a otra dirección que ese RUT firmó. (Que
    a esa dirección no le llegue nada sí se nota: es el riesgo aceptado que describe el encabezado de
    app/rutas/firmas.py.)"""
    rut_ = _rut(1)
    _firmar_y_confirmar(cliente, correos, _firma(1, email=" Titular@Example.COM "))
    assert _sobre(rut_)["email"] == "titular@example.com"
    _envejecer(rut_, timedelta(minutes=11))
    fila, sobre, cuentas = _fila(rut_), _sobre(rut_), _cuentas()

    for otro in ("curioso@example.com", "titular@example.org", "titular+1@example.com", "xtitular@example.com"):
        r = cliente.post("/api/firmas", json=_firma(1, email=otro, nombre="Otra Persona Distinta"))
        assert (r.status_code, r.json()) == (201, PENDIENTE), otro
    assert correos == [] and _fila(rut_) == fila and _sobre(rut_) == sobre and _cuentas() == cuentas

    r = cliente.post("/api/firmas", json=_firma(1, email="  TITULAR@example.com", nombre="Otra Persona Distinta"))
    assert (r.status_code, r.json()) == (201, PENDIENTE)
    ((para, asunto, cuerpo),) = correos
    assert (para, asunto) == ("titular@example.com", ASUNTO_YA_FIRMO)
    assert cuerpo.startswith("Hola:\n\n") and "/firma/confirmar" not in cuerpo
    for dato in ("Otra", "Distinta", "Ana", "Pérez", "titular", rut_, rutmod.normalizar(rut_), "Ñuble"):
        assert dato not in asunto + cuerpo, dato
    # la firma sigue tal como se confirmó; solo se mueve la fecha técnica que espacia los avisos
    despues = _fila(rut_)
    assert {k: v for k, v in despues.items() if k != "creada"} == {k: v for k, v in fila.items() if k != "creada"}
    assert despues["creada"] != fila["creada"] and _sobre(rut_) == sobre and _cuentas() == cuentas


def _respuesta_completa(r) -> tuple:
    """Código, cuerpo y cabeceras de una respuesta (sin el número al azar de la política de contenido)."""
    return r.status_code, r.content, {k: re.sub(r"'nonce-[^']+'", "'nonce-…'", v) for k, v in r.headers.items()}


def test_la_respuesta_es_la_misma_letra_por_letra_se_envie_un_correo_o_no(cliente, correos):
    """La respuesta HTTP es idéntica (código, cuerpo y cabeceras) con un RUT nuevo, con uno pendiente o confirmado
    escrito por otra dirección, con el aviso a quien ya firmó, con el campo trampa lleno y pasado el tope de correos
    a una dirección: no sirve para saber si ese RUT ya firmó ni si salió un correo."""
    nueva = cliente.post("/api/firmas", json=_firma(10))
    assert nueva.status_code == 201 and nueva.json() == PENDIENTE and len(correos) == 1
    casos = {"el mismo RUT al tiro": cliente.post("/api/firmas", json=_firma(10))}
    _envejecer(_rut(10), timedelta(minutes=11))
    casos["pendiente, otro correo"] = cliente.post("/api/firmas", json=_firma(10, email="otro10@example.com"))
    assert _confirmar(cliente, _token(correos[0][2])) == CONFIRMADA
    _envejecer(_rut(10), timedelta(minutes=11))
    casos["confirmada, otro correo"] = cliente.post("/api/firmas", json=_firma(10, email="otro10@example.com"))
    assert len(correos) == 1  # hasta aquí, solo el correo de la primera firma
    casos["confirmada, mismo correo"] = cliente.post("/api/firmas", json=_firma(10))
    assert [asunto for _, asunto, _ in correos] == [ASUNTO_CONFIRMAR, ASUNTO_YA_FIRMO]
    casos["campo trampa lleno"] = cliente.post("/api/firmas", json=_firma(11, comentario="x"))
    for n in (12, 13, 14):
        assert cliente.post("/api/firmas", json=_firma(n, email="tope10@example.com")).status_code == 201
    casos["tope de correos a esa dirección"] = cliente.post("/api/firmas", json=_firma(15, email="tope10@example.com"))
    assert len(correos) == 5 and _fila(_rut(11)) is None and _fila(_rut(15)) is None
    for caso, r in casos.items():
        assert _respuesta_completa(r) == _respuesta_completa(nueva), caso


def test_comparar_el_correo_guardado_con_el_escrito():
    for guardado, escrito, igual in (
            ("ana@example.com", "ana@example.com", True), ("ana@example.com", "  ANA@Example.Com ", True),
            (" Ana@example.com ", "ana@example.com", True), ("ana@example.com", "ana@example.co", False),
            ("ana@example.com", "ana+x@example.com", False), ("ana@example.com", "", False),
            (None, "ana@example.com", False), ("", "", True), (12345, "12345", False)):
        assert rf._mismo_correo(guardado, escrito) is igual, (guardado, escrito)


# ================================================================ 2. la firma pendiente

def test_una_firma_pendiente_no_la_cambia_otra_direccion_hasta_que_vence_su_enlace(cliente, correos):
    """Mientras el enlace de quien firmó siga vigente (72 horas), otra dirección no recibe nada y no cambia nada:
    nadie le anula el enlace ni le pisa los datos. Vencido, cualquiera puede volver a firmar con ese RUT (es una
    firma nueva sobre la misma fila, con sus propios datos y su propio enlace)."""
    rut_ = _rut(20)
    ana = _firma(20, email="ana20@example.com", ref="volante", revisar_caso=True)
    otra = _firma(20, nombre="Otra Persona Distinta", email="otra20@example.com", region="Maule", noticias=True, ref="otro")
    assert cliente.post("/api/firmas", json=ana).status_code == 201
    token_ana = _token(correos[0][2])
    fila_ana, sobre_ana = _fila(rut_), _sobre(rut_)

    for hace in (timedelta(minutes=11), timedelta(hours=71, minutes=58)):
        _envejecer(rut_, hace)
        vigente = _fila(rut_)
        r = cliente.post("/api/firmas", json=otra)
        assert (r.status_code, r.json()) == (201, PENDIENTE) and len(correos) == 1, hace
        assert _fila(rut_) == vigente and _sobre(rut_) == sobre_ana, hace
        assert vigente["token_hash"] == rf.huella_token(token_ana) and vigente["version"] == fila_ana["version"], hace

    _envejecer(rut_, timedelta(hours=72, minutes=1))
    assert _confirmar(cliente, token_ana) == INVALIDA  # el enlace de Ana ya venció
    r = cliente.post("/api/firmas", json=otra)
    assert (r.status_code, r.json()) == (201, PENDIENTE)
    assert [(para, asunto) for para, asunto, _ in correos[1:]] == [("otra20@example.com", ASUNTO_CONFIRMAR)]
    token_otra = _token(correos[1][2])
    fila = _fila(rut_)
    assert fila["id"] == fila_ana["id"] and fila["sello"] == fila_ana["sello"] and fila["confirmada"] is None
    assert fila["token_hash"] == rf.huella_token(token_otra) and fila["version"] == fila_ana["version"] + 1
    assert _sobre(rut_) == {"nombre": "Otra Persona Distinta", "rut": rutmod.normalizar(rut_), "email": "otra20@example.com",
                            "region": "Maule", "ref": "otro", "revisar_caso": False, "noticias": True,
                            "textos": rf._textos_vigentes()}
    assert _confirmar(cliente, token_ana) == INVALIDA and _confirmar(cliente, token_otra) == CONFIRMADA


def test_el_reenvio_no_pisa_una_firma_que_se_confirmo_entretanto(cliente, correos):
    """El enlace nuevo de un reenvío se guarda con una instrucción que solo calza si la fila sigue pendiente y como
    se leyó. Si la firma se confirmó mientras salía el correo, queda confirmada con los datos con que se confirmó."""
    rut_ = _rut(21)
    assert cliente.post("/api/firmas", json=_firma(21)).status_code == 201
    token = _token(correos[0][2])
    leida = _fila(rut_)
    assert _confirmar(cliente, token) == CONFIRMADA
    confirmada = _fila(rut_)
    rf._guardar_reenvio(leida["id"], leida["sello"], leida["version"], leida["token_hash"],
                        {"nombre": "Otra Persona", "rut": rutmod.normalizar(rut_), "email": "otra21@example.com",
                         "region": "Maule", "ref": None, "revisar_caso": True, "noticias": True},
                        rf.huella_token("cd" * 24), "0" * 64, datetime.now(timezone.utc))
    assert _fila(rut_) == confirmada and _sobre(rut_)["email"] == "persona21@example.com"


# ================================================================ 3. cuando el correo no sale

def _errores_de_envio() -> list:
    return [
        pytest.param(modcorreo.CorreoNoEnviado("Resend 422: Invalid `to` field: caido30@example.com"), id="CorreoNoEnviado"),
        pytest.param(RuntimeError("no se pudo entregar a caido30@example.com"), id="RuntimeError"),
        pytest.param(httpx.ConnectError("sin conexión hacia el proveedor (caido30@example.com)"), id="httpx.ConnectError"),
        pytest.param(KeyError("caido30@example.com"), id="KeyError"),
    ]


@pytest.mark.parametrize("error", _errores_de_envio())
def test_cualquier_error_al_enviar_deja_todo_como_estaba(cliente, correos, monkeypatch, caplog, error):
    """Cualquier excepción al enviar (no solo CorreoNoEnviado) deja todo igual. Firma nueva: se borra (nadie recibió
    su enlace). Firma que ya existía, pendiente o confirmada: la fila queda exactamente como estaba, así que el enlace
    anterior sigue sirviendo y el reintento vuelve a enviar sin esperar los 10 minutos. En el registro queda una línea
    sin datos de la persona. Si la falla es del proveedor (todas menos el rechazo de esa dirección, «Resend 422»), se
    responde 503 y empieza la pausa de 60 segundos; aquí cada intento parte con la pausa ya pasada (lo que pasa
    durante la pausa se prueba aparte). El rechazo de esa dirección responde lo de siempre (201): un 503 solo con un
    RUT sin firma diría qué RUT ya firmó. En los dos casos la respuesta es la misma exista o no el RUT."""
    def falla(para, asunto, texto, remitente=None):
        raise error

    rechazo = isinstance(error, modcorreo.CorreoNoEnviado)  # el único CorreoNoEnviado del caso es el 422
    pausa = not rechazo
    respuesta = (201, PENDIENTE) if rechazo else (503, NO_SALIO)
    nueva, existente = _firma(30, email="caido30@example.com"), _firma(31, email="caido30@example.com", revisar_caso=True)
    assert cliente.post("/api/firmas", json=existente).status_code == 201
    token = _token(correos[0][2])
    _envejecer(_rut(31), timedelta(minutes=11))
    pendiente, cuentas = _fila(_rut(31)), _cuentas()

    with monkeypatch.context() as m, caplog.at_level(logging.INFO):
        m.setattr(modcorreo, "enviar", falla)
        for _ in range(2):  # dos veces seguidas: lo mismo las dos
            r = cliente.post("/api/firmas", json=nueva)
            assert (r.status_code, r.json()) == respuesta
            assert _fila(_rut(30)) is None and _cuentas() == cuentas  # ni la firma, ni consentimientos, ni contacto
            assert rf._pausa_correo.activa() is pausa
            _pasa_la_pausa()
            # el reenvío se intenta con otros datos: nada de eso queda guardado si el correo no sale
            r = cliente.post("/api/firmas", json=dict(existente, nombre="Otro Nombre Escrito", region="Maule", noticias=True))
            assert (r.status_code, r.json()) == respuesta
            assert _fila(_rut(31)) == pendiente and _cuentas() == cuentas
            assert rf._pausa_correo.activa() is pausa
            _pasa_la_pausa()
    lineas = [(x.name, x.levelname, x.getMessage(), x.exc_info) for x in caplog.records if x.name.startswith("kickoffiva")]
    esperada = "No se pudo enviar el correo de la firma"
    if not isinstance(error, modcorreo.CorreoNoEnviado):
        esperada += f" ({type(error).__name__})"
    assert lineas == [("kickoffiva.firmas", "ERROR", esperada, None)] * 4
    registrado = "\n".join(x.getMessage() for x in caplog.records)
    for dato in ("caido30", "example.com", "Hola", "Ana", "Pérez", "Otro Nombre", _rut(30), rutmod.normalizar(_rut(31)), "422"):
        assert dato not in registrado, dato

    # el enlace anterior sigue sirviendo: confirma
    assert len(correos) == 1 and _confirmar(cliente, token) == CONFIRMADA
    _envejecer(_rut(31), timedelta(minutes=11))
    confirmada, cuentas = _fila(_rut(31)), _cuentas()
    # ya confirmada: si el aviso no sale, la fila no se mueve (tampoco la fecha que espacia los avisos)
    with monkeypatch.context() as m:
        m.setattr(modcorreo, "enviar", falla)
        r = cliente.post("/api/firmas", json=existente)
        assert (r.status_code, r.json()) == respuesta and _fila(_rut(31)) == confirmada and _cuentas() == cuentas
    # y el reintento, pasada la pausa, sí lo envía (los intentos fallidos no gastan el tope de correos a esa dirección)
    _pasa_la_pausa()
    r = cliente.post("/api/firmas", json=existente)
    assert (r.status_code, r.json()) == (201, PENDIENTE)
    assert [(para, asunto) for para, asunto, _ in correos[1:]] == [("caido30@example.com", ASUNTO_YA_FIRMO)]
    # la firma nueva también puede reintentar de inmediato
    r = cliente.post("/api/firmas", json=nueva)
    assert (r.status_code, r.json()) == (201, PENDIENTE) and correos[-1][:2] == ("caido30@example.com", ASUNTO_CONFIRMAR)


def test_una_direccion_que_el_proveedor_rechazaria_no_llega_a_enviarse(cliente, correos):
    """Un 503 que se pudiera provocar a voluntad serviría para sondear qué RUT ya tiene firma. Por eso la dirección
    se valida con una forma conservadora, que un proveedor de correo acepta sin duda: lo que rebotaría al enviar
    recibe antes un 422. Un dominio con ñ o tildes se pasa a punycode: se guarda y se envía en ASCII."""
    antes = _cuentas()
    malas = ["x@y..zz", "a,b@c.dd", "a b@example.com", ".ana@example.com", "ana.@example.com", "ana..p@example.com",
             "ana@-example.com", "ana@example-.com", "ana@example.c", "ana@example.123", "ana@exa_mple.com",
             "ana@example.com.", "ana@@example.com", "a" * 65 + "@example.com", "ana@" + "d" * 160 + ".cl", "<ana>@example.com",
             # caracteres que el RFC admite en la parte local pero que un proveedor puede rechazar
             "a|b@gmail.com", "a{b}@example.com", "a/b@example.com", "a!b@example.com", "a=b@example.com",
             # una etiqueta de más de 63 caracteres, y dominios en Unicode que no se pueden pasar a punycode
             "a@" + "d" * 64 + ".cl", "a@ñ" + "d" * 70 + ".cl", "a@ñ..cl", "a@ab.１２３"]
    for mala in malas:
        r = cliente.post("/api/firmas", json=_firma(170, email=mala))
        assert (r.status_code, r.json()) == (422, {"error": "Revisa tu correo."}), mala
    assert correos == [] and _cuentas() == antes and _fila(_rut(170)) is None
    buenas = {"ana.perez+iva@sub.example.cl": "ana.perez+iva@sub.example.cl", "o'brien@example.com": "o'brien@example.com",
              "a_b-c@example-uno.com": "a_b-c@example-uno.com", "ana@ñuñoa.example": "ana@xn--uoa-6mab.example",
              "A@EXAMPLE.CL": "a@example.cl", "x@例え.テスト": "x@xn--r8jz45g.xn--zckzah"}
    for n, buena in enumerate(buenas):
        r = cliente.post("/api/firmas", json=_firma(171 + n, email=buena))
        assert (r.status_code, r.json()) == (201, PENDIENTE), buena
        assert _sobre(_rut(171 + n))["email"] == buenas[buena], buena
    assert [para for para, _, _ in correos] == list(buenas.values())


def test_una_firma_guardada_con_el_dominio_en_unicode_sigue_siendo_el_mismo_correo():
    """Antes del 25-11-2026 el dominio se guardaba tal como se escribió (con ñ); ahora, en punycode. Las dos formas
    cuentan como el mismo correo, en cualquier orden."""
    assert rf._mismo_correo("ana@ñuñoa.example", "ana@xn--uoa-6mab.example")
    assert rf._mismo_correo(" Ana@Ñuñoa.example ", "ana@xn--uoa-6mab.example")
    assert not rf._mismo_correo("ana@ñuñoa.example", "ana@nunoa.example")


def test_mientras_el_proveedor_falla_toda_firma_responde_503_exista_o_no_el_rut(cliente, correos, monkeypatch):
    """Con el proveedor fallando, un RUT nuevo responde 503 (su correo no sale) y uno que ya tiene firma, escrito con
    otro correo, respondería 201 (no se intenta enviar nada): esa diferencia diría qué RUT ya firmó, y la falla se
    puede provocar a propósito (por ejemplo, saturando el límite de envíos del proveedor). Por eso, tras una falla
    del proveedor, durante 60 segundos toda firma que pase la validación responde el mismo 503, letra por letra, sin
    mirar el RUT, sin guardar y sin intentar enviar: aunque el proveedor ya se haya recuperado. Pasada la pausa, todo
    vuelve a lo de siempre."""
    assert (rf.PAUSA_SI_FALLA_SEG, rf._pausa_correo.segundos) == (60, 60)
    confirmada, pendiente, reciente = _firma(80, email="titular80@example.com"), _firma(81, email="titular81@example.com"), _firma(82)
    _firmar_y_confirmar(cliente, correos, confirmada)
    assert cliente.post("/api/firmas", json=pendiente).status_code == 201
    _envejecer(_rut(80), timedelta(minutes=11))
    _envejecer(_rut(81), timedelta(minutes=11))
    assert cliente.post("/api/firmas", json=reciente).status_code == 201
    del correos[:]
    filas, cuentas = {n: _fila(_rut(n)) for n in (80, 81, 82)}, _cuentas()

    def cae(para, asunto, texto, remitente=None):
        raise modcorreo.CorreoNoEnviado("Resend 429")  # tal como lo deja app/correo.py: el límite de envíos

    with monkeypatch.context() as m:
        m.setattr(modcorreo, "enviar", cae)
        primera = cliente.post("/api/firmas", json=_firma(83))
    assert (primera.status_code, primera.json()) == (503, NO_SALIO) and _fila(_rut(83)) is None
    assert rf._pausa_correo.activa() and 59 < rf._pausa_correo.hasta - time.monotonic() <= 60

    # el proveedor ya se recuperó (el correo de mentira vuelve a funcionar), pero la pausa sigue
    casos = {
        "RUT nuevo": _firma(84),
        "confirmada, otro correo": _firma(80, email="otro80@example.com"),
        "confirmada, mismo correo": confirmada,
        "pendiente vigente, otro correo": _firma(81, email="otro81@example.com"),
        "pendiente, mismo correo": pendiente,
        "dentro de los 10 minutos": reciente,
    }
    for caso, datos in casos.items():
        r = cliente.post("/api/firmas", json=datos)
        assert _respuesta_completa(r) == _respuesta_completa(primera), caso
    assert correos == [] and _fila(_rut(84)) is None and _cuentas() == cuentas
    assert {n: _fila(_rut(n)) for n in (80, 81, 82)} == filas
    # lo que no mira el RUT sigue igual: los datos mal escritos reciben su 422 y el campo trampa, lo de siempre
    r = cliente.post("/api/firmas", json=_firma(84, region="Marte"))
    assert (r.status_code, r.json()) == (422, {"error": "Elige tu región."})
    r = cliente.post("/api/firmas", json=_firma(85, comentario="x"))
    assert (r.status_code, r.json()) == (201, PENDIENTE)

    # pasados los 60 segundos (desde otra conexión: esta ya usó sus 10 solicitudes): un RUT nuevo recibe su correo
    # y uno con firma, escrito con otro correo, nada
    _pasa_la_pausa()
    _desde(monkeypatch, "198.51.100.63")
    assert cliente.post("/api/firmas", json=_firma(84)).status_code == 201
    assert cliente.post("/api/firmas", json=_firma(80, email="otro80@example.com")).status_code == 201
    assert [(para, asunto) for para, asunto, _ in correos] == [("persona84@example.com", ASUNTO_CONFIRMAR)]


class _RespuestaDelProveedor:
    def __init__(self, estado: int):
        self.status_code, self.is_error = estado, estado >= 400


def test_un_rechazo_de_esa_sola_direccion_no_pausa_la_peticion(cliente, correos, monkeypatch):
    """Con el envío de verdad (app/correo.py) y un proveedor de mentira: si el proveedor rechaza ese mensaje en
    particular (400 o 422, por ejemplo una dirección que no acepta), no empieza la pausa (si no, cualquiera dejaría la
    petición en 503 con una solicitud por minuto) y se responde lo de siempre (201), sin fila: un 503 que solo
    aparece con un RUT sin firma diría qué RUT ya firmó. Si la falla le pasaría a cualquier envío (límite de envíos,
    proveedor caído, sin conexión, sin llave, un error inesperado), 503 y empieza la pausa."""
    import dataclasses

    monkeypatch.setattr(modcorreo, "enviar", _ENVIAR_DE_VERDAD)
    monkeypatch.setattr(modcorreo, "config", dataclasses.replace(modcorreo.config, resend_api_key="re_prueba_ficticia"))
    respuesta = {"estado": 200}

    def proveedor(url, headers=None, json=None, timeout=None):
        if respuesta["estado"] == "sin conexión":
            raise httpx.ConnectError("sin conexión")
        return _RespuestaDelProveedor(respuesta["estado"])

    monkeypatch.setattr(modcorreo.httpx, "post", proveedor)
    for n, (estado, pausa) in enumerate([(422, False), (400, False), (429, True), (500, True), (503, True),
                                         ("sin conexión", True)]):
        respuesta["estado"] = estado
        r = cliente.post("/api/firmas", json=_firma(90 + n))
        assert (r.status_code, r.json()) == ((503, NO_SALIO) if pausa else (201, PENDIENTE)), estado
        assert _fila(_rut(90 + n)) is None and rf._pausa_correo.activa() is pausa, estado
        _pasa_la_pausa()
    respuesta["estado"] = 200
    assert cliente.post("/api/firmas", json=_firma(96)).status_code == 201 and _fila(_rut(96)) is not None
    # la misma regla, sobre los errores tal como los arma app/correo.py (y los que no son suyos)
    for error, pausa in ((modcorreo.CorreoNoEnviado("Resend 422"), False), (modcorreo.CorreoNoEnviado("Resend 400"), False),
                         (modcorreo.CorreoNoEnviado("Resend 4220"), True), (modcorreo.CorreoNoEnviado("Resend 429"), True),
                         (modcorreo.CorreoNoEnviado("RESEND_API_KEY no configurada"), True),
                         (RuntimeError("Resend 422"), True), (KeyError("x"), True)):
        assert rf._falla_del_proveedor(error) is pausa, error


# ================================================================ 4. los consentimientos, al confirmar

def test_los_consentimientos_se_anotan_al_confirmar_con_lo_guardado_y_la_ip_de_quien_confirma(cliente, correos, monkeypatch):
    """Firmar no anota nada: la tabla de consentimientos solo admite agregar, y una firma que nadie confirma no
    puede dejar ahí una «adhesión». Al confirmar quedan los cuatro, a nombre de la huella del RUT de la fila, con lo
    que quedó marcado en el sobre (lo último que la persona envió) y con la huella de IP de quien aprieta el botón."""
    rut_ = _rut(40)
    antes = len(_consentimientos_de(rut_))
    total = _cuentas()[2]
    assert cliente.post("/api/firmas", json=_firma(40, revisar_caso=False, noticias=True)).status_code == 201
    assert len(_consentimientos_de(rut_)) == antes and _cuentas()[2] == total
    # corrige lo que marcó (mismo correo, pasados 10 minutos): sigue sin anotarse nada
    _envejecer(rut_, timedelta(minutes=11))
    assert cliente.post("/api/firmas", json=_firma(40, revisar_caso=True, noticias=False)).status_code == 201
    assert len(correos) == 2 and len(_consentimientos_de(rut_)) == antes and _cuentas()[2] == total
    # abrir el enlace tampoco anota
    token = _token(correos[1][2])
    assert cliente.get(f"/firma/confirmar?t={token}").status_code == 200
    assert _cuentas()[2] == total

    _desde(monkeypatch, IP_CONFIRMA)
    assert _confirmar(cliente, token) == CONFIRMADA
    fila, k = _fila(rut_), cifrador()
    registrados = _consentimientos_de(rut_)[antes:]
    assert _cuentas()[2] == total + 4
    assert [(c.tipo, c.otorgado, c.origen) for c in registrados] == [
        ("adhesion_peticion", True, "firma"), ("privacidad", True, "firma"), ("revisar_caso", True, "firma"),
        ("noticias", False, "firma")]
    assert {c.titular_hash for c in registrados} == {fila["rut_hash"]} == {k.indice(rutmod.normalizar(rut_), "rut")}
    assert {c.ip_hash for c in registrados} == {consentimientos.huella_ip(IP_CONFIRMA)}
    # la huella de IP es la de la conexión que confirma, con el contexto propio de su tabla: no la de quien llenó el
    # formulario ni la que guarda la firma
    assert consentimientos.huella_ip(IP_CONFIRMA) not in {
        consentimientos.huella_ip(IP_FIRMA), fila["ip_hash"], k.indice(IP_CONFIRMA, "ip.firmas"), k.indice(IP_CONFIRMA, "ip")}
    assert fila["ip_hash"] == k.indice(IP_FIRMA, "ip.firmas")
    for c in registrados:
        assert c.version_texto == consentimientos.TEXTOS[c.tipo][0]
        assert c.texto_hash == hashlib.sha256(consentimientos.texto(c.tipo).encode()).hexdigest()
    # una sola vez: repetir el botón no confirma ni anota de nuevo
    assert _confirmar(cliente, token) == INVALIDA and _cuentas()[2] == total + 4


def test_la_ruta_de_confirmar_recibe_la_solicitud_y_pasa_su_ip(cliente, correos, monkeypatch):
    """`confirmar` recibe el `Request` (de ahí sale la IP de quien confirma) y `confirmar_token` la anota; llamada
    sin IP (desde una orden o una prueba) confirma igual y deja la huella de IP vacía."""
    parametros = inspect.signature(rf.confirmar).parameters
    assert list(parametros) == ["request", "t"] and parametros["request"].annotation in (Request, "Request")
    assert list(inspect.signature(rf.confirmar_token).parameters) == ["token", "ip"]
    assert cliente.post("/api/firmas", json=_firma(41)).status_code == 201
    recibidas, real = [], rf.confirmar_token
    with monkeypatch.context() as m:
        m.setattr(rf, "confirmar_token", lambda token, ip=None: recibidas.append(ip) or real(token, ip))
        m.setattr(rf, "ip_cliente", lambda request: IP_CONFIRMA)
        assert _confirmar(cliente, _token(correos[0][2])) == CONFIRMADA
    assert recibidas == [IP_CONFIRMA]

    antes = len(_consentimientos_de(_rut(42)))
    assert cliente.post("/api/firmas", json=_firma(42)).status_code == 201
    assert rf.confirmar_token(_token(correos[-1][2])) is True
    sin_ip = _consentimientos_de(_rut(42))[antes:]
    assert len(sin_ip) == 4 and {c.ip_hash for c in sin_ip} == {None}


def test_el_resultado_de_confirmar_no_lleva_la_direccion_del_enlace_a_la_pagina_que_sigue(cliente, correos):
    """La redirección que sigue al botón pide que la página siguiente no reciba como procedencia la dirección del
    enlace (que trae el token), y no se guarda en caché. Vale igual si el token sirve o no."""
    assert cliente.post("/api/firmas", json=_firma(43)).status_code == 201
    for token, destino in ((_token(correos[0][2]), CONFIRMADA), ("0" * 48, INVALIDA), ("", INVALIDA)):
        r = cliente.post("/api/firmas/confirmar", data={"t": token}, follow_redirects=False)
        assert (r.status_code, r.headers["location"]) == (303, destino)
        assert r.headers["referrer-policy"] == "no-referrer" and r.headers["cache-control"] == "no-store"
        assert token == "" or token not in r.headers["location"]


def _huella_texto(texto: str) -> str:
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def test_al_firmar_queda_la_version_de_los_cuatro_textos_que_se_mostraron(cliente, correos):
    """El sobre guarda, para cada uno de los cuatro textos del formulario, su versión y la huella (SHA-256) del texto
    exacto: lo mismo que después anota la tabla de consentimientos. Es lo que se compara al confirmar."""
    assert rf.TEXTOS_FIRMA == ("adhesion_peticion", "privacidad", "revisar_caso", "noticias")
    assert cliente.post("/api/firmas", json=_firma(44)).status_code == 201
    assert _sobre(_rut(44))["textos"] == {
        tipo: [consentimientos.TEXTOS[tipo][0], _huella_texto(consentimientos.texto(tipo))] for tipo in rf.TEXTOS_FIRMA}


def test_los_textos_del_sobre_traen_tambien_los_opcionales_sin_marcar_y_no_prueban_que_se_aceptaron(cliente, correos):
    """«textos» guarda los cuatro textos que se le mostraron, también las dos casillas opcionales que la persona dejó
    sin marcar. Lo que aceptó lo dicen esas casillas del sobre y los consentimientos que se anotan al confirmar. El
    docstring del modelo Firma lo dice así, para que nadie lea «textos».noticias como prueba de que aceptó noticias
    (por ejemplo, al atender un reclamo o una solicitud de la Ley 21.719)."""
    rut_ = _rut(47)
    antes = len(_consentimientos_de(rut_))
    assert cliente.post("/api/firmas", json=_firma(47, revisar_caso=False, noticias=False)).status_code == 201
    sobre = _sobre(rut_)
    assert set(sobre["textos"]) == set(rf.TEXTOS_FIRMA) and sobre["textos"] == rf._textos_vigentes()
    assert (sobre["revisar_caso"], sobre["noticias"]) == (False, False)
    assert _confirmar(cliente, _token(correos[0][2])) == CONFIRMADA
    assert [(c.tipo, c.otorgado) for c in _consentimientos_de(rut_)[antes:]] == [
        ("adhesion_peticion", True), ("privacidad", True), ("revisar_caso", False), ("noticias", False)]
    doc = " ".join(Firma.__doc__.split())
    assert "textos aceptados" not in doc
    assert "4 textos que se le mostraron" in doc and "aceptara o no los dos opcionales" in doc
    assert "Lo que aceptó lo dicen «revisar_caso» y «noticias» del sobre y los Consentimiento" in doc


@pytest.mark.parametrize("cambio", ["versión nueva", "mismo número de versión, otro texto"])
def test_si_un_texto_cambia_entre_firmar_y_confirmar_no_se_anota_y_se_vuelve_a_firmar(cliente, correos, monkeypatch, cambio):
    """La persona firma viendo un texto; antes de que confirme (el enlace dura 72 horas) el texto de adhesión cambia.
    El enlace ya no confirma («invalida», que le pide volver a firmar), la firma queda pendiente tal como estaba y no
    se anota ningún consentimiento: nunca queda probado que aceptó un texto que no vio. Si cambió el texto pero no su
    número de versión, se nota igual por la huella. Al volver a firmar (mismo correo) le llega un enlace nuevo, y al
    confirmarlo se anota el texto nuevo, que es el que se le mostró esa vez."""
    rut_ = _rut(45)
    assert cliente.post("/api/firmas", json=_firma(45)).status_code == 201
    token = _token(correos[0][2])
    pendiente, cuentas, antes = _fila(rut_), _cuentas(), len(_consentimientos_de(rut_))

    version, texto = consentimientos.TEXTOS["adhesion_peticion"]
    nuevo = (("2099-01" if cambio == "versión nueva" else version), texto + " Texto agregado en la prueba.")
    monkeypatch.setitem(consentimientos.TEXTOS, "adhesion_peticion", nuevo)
    assert _confirmar(cliente, token) == INVALIDA
    assert _fila(rut_) == pendiente and _cuentas() == cuentas and len(_consentimientos_de(rut_)) == antes

    _envejecer(rut_, timedelta(minutes=11))
    assert cliente.post("/api/firmas", json=_firma(45)).status_code == 201
    nuevo_token = _token(correos[1][2])
    assert _sobre(rut_)["textos"]["adhesion_peticion"] == [nuevo[0], _huella_texto(nuevo[1])]
    assert _confirmar(cliente, token) == INVALIDA and _confirmar(cliente, nuevo_token) == CONFIRMADA
    (adhesion,) = [c for c in _consentimientos_de(rut_)[antes:] if c.tipo == "adhesion_peticion"]
    assert (adhesion.version_texto, adhesion.texto_hash) == (nuevo[0], _huella_texto(nuevo[1]))


def test_una_firma_guardada_sin_las_versiones_de_los_textos_no_se_confirma(cliente, correos):
    """Una firma pendiente guardada antes del 25-11-2026 no trae en su sobre qué textos se le mostraron: no se sabe
    qué aceptó, así que su enlace no confirma ni anota nada. Vuelve a firmar con su mismo correo y confirma el enlace
    nuevo, ya con las versiones guardadas."""
    rut_ = _rut(46)
    assert cliente.post("/api/firmas", json=_firma(46)).status_code == 201
    token = _token(correos[0][2])
    fila, sobre = _fila(rut_), _sobre(rut_)
    del sobre["textos"]
    # la misma fila, sellada de nuevo sin las versiones (como quedó una firma de antes) y con el mismo enlace
    rf._guardar_reenvio(fila["id"], fila["sello"], fila["version"], fila["token_hash"], sobre, fila["token_hash"],
                        fila["ip_hash"], datetime.now(timezone.utc) - timedelta(hours=1))
    assert "textos" not in _sobre(rut_)
    sin_versiones, cuentas = _fila(rut_), _cuentas()
    assert _confirmar(cliente, token) == INVALIDA
    assert _fila(rut_) == sin_versiones and _cuentas() == cuentas
    assert cliente.post("/api/firmas", json=_firma(46)).status_code == 201
    assert _sobre(rut_)["textos"] == rf._textos_vigentes()
    assert _confirmar(cliente, _token(correos[1][2])) == CONFIRMADA and _cuentas()[2] == cuentas[2] + 4


# ================================================================ 5. las dos casillas opcionales

def test_la_casilla_de_revision_crea_el_contacto_al_confirmar_igual_que_la_revision_gratis(cliente, correos, avisos):
    """Quien marca «quiero que Kickoff revise gratis mi situación» queda, al confirmar su firma, como contacto para
    el equipo: el mismo formato que deja la revisión gratis (código LEA-…, tipo «lead», canal «web», todo lo de la
    persona dentro del sobre), con el origen «firma» (de la lista cerrada) y el mismo aviso al equipo (solo el
    código). Firmar sin confirmar no crea nada, y repetir el botón no crea otro."""
    from app.rutas import revision as rv

    rut_ = _rut(50)
    antes = _contactos()
    datos = _firma(50, nombre="  Rosa   Díaz Soto ", email=" Rosa50@Example.com ", revisar_caso=True)
    assert cliente.post("/api/firmas", json=datos).status_code == 201
    assert _contactos() == antes and avisos == []  # todavía nada: la firma no cuenta hasta confirmarla
    token = _token(correos[0][2])
    assert cliente.get(f"/firma/confirmar?t={token}").status_code == 200 and _contactos() == antes
    assert _confirmar(cliente, token) == CONFIRMADA

    (id_,) = _contactos() - antes
    assert re.fullmatch(r"LEA-[0-9a-f]{8}", id_)
    with sesion() as s:
        c = s.get(Contacto, id_)
        guardado = c.abrir()
        assert (c.tipo, c.canal, c.estado) == ("lead", "web", "nuevo")
        fila = s.execute(text("SELECT * FROM contactos WHERE id = :id"), {"id": id_}).mappings().one()
    assert guardado == {
        "canal": "web", "usuario": "rosa50@example.com", "nombre": "Rosa Díaz Soto", "rut": rutmod.normalizar(rut_),
        "correo": "rosa50@example.com", "telefono": "", "interes": "revision_tributaria",
        "resumen": "Pidió la revisión gratis al firmar la petición «No más abusos». Contactar por correo.",
        "mandato_digital": False, "origen": "firma"}
    assert rf.ORIGEN == "firma" and guardado["origen"] in consentimientos.ORIGENES
    # en la base, por SQL directo: el código, el tipo, el canal, el estado y lo técnico; nada de la persona
    assert set(fila) == {"id", "tipo", "canal", "sello", "version", "datos_cifrados", "estado", "creado"}
    todo = " ".join(str(v) for v in fila.values())
    for dato in ("Rosa Díaz", "Díaz", "rosa50", "example.com", rutmod.normalizar(rut_), rutmod.normalizar(rut_).replace("-", ""),
                 "revision_tributaria", "petición"):
        assert dato not in todo, dato
    assert fila["datos_cifrados"].startswith("v2.")
    # el aviso al equipo: uno, con el código, el tipo y el canal, y nada más
    assert avisos == [(URL_AVISOS, {"id": id_, "tipo": "lead", "canal": "web"})]
    # el consentimiento de esa casilla quedó otorgado, a nombre de la huella del RUT
    assert [(x.tipo, x.otorgado) for x in _consentimientos_de(rut_)][-4:][2] == ("revisar_caso", True)

    # mismo formato que el contacto de la revisión gratis: las mismas claves dentro del sobre
    rv._limite._marcas.clear()
    r = cliente.post("/api/revision", json={"nombre": "Rosa Díaz", "rut": "11.111.111-1", "email": "rosa-rev50@example.com",
                                            "telefono": "", "que_pasa": "", "mandato": False, "acepta": True})
    assert r.status_code == 201
    with sesion() as s:
        de_la_revision = s.get(Contacto, r.json()["id"])
        assert set(de_la_revision.abrir()) == set(guardado)
        assert (de_la_revision.tipo, de_la_revision.canal) == ("lead", "web")
    assert len(avisos) == 2 and set(avisos[1][1]) == set(avisos[0][1])

    # repetir el botón, o volver a firmar ya confirmada, no crea otro contacto ni avisa de nuevo
    con_la_revision = _contactos()
    assert _confirmar(cliente, token) == INVALIDA
    _envejecer(rut_, timedelta(minutes=11))
    assert cliente.post("/api/firmas", json=datos).status_code == 201
    assert _contactos() == con_la_revision and len(avisos) == 2


def test_sin_la_casilla_de_revision_no_nace_ningun_contacto(cliente, correos, avisos):
    antes = _contactos()
    _firmar_y_confirmar(cliente, correos, _firma(51, revisar_caso=False, noticias=False))
    assert _fila(_rut(51))["confirmada"] is not None and _contactos() == antes and avisos == []


def test_la_casilla_de_noticias_solo_queda_guardada(cliente, correos, avisos):
    """«Quiero recibir noticias de la campaña» queda en el sobre de la firma y, al confirmar, como consentimiento.
    Nada más: hoy ningún programa envía noticias ni arma una lista con esa casilla (lo dice el encabezado de
    app/rutas/firmas.py). No crea un contacto, no avisa al equipo y no envía ningún correo adicional."""
    rut_ = _rut(52)
    antes, registrados = _contactos(), len(_consentimientos_de(rut_))
    assert cliente.post("/api/firmas", json=_firma(52, noticias=True)).status_code == 201
    assert _confirmar(cliente, _token(correos[0][2])) == CONFIRMADA
    assert _sobre(rut_)["noticias"] is True and _sobre(rut_)["revisar_caso"] is False
    assert [(c.tipo, c.otorgado) for c in _consentimientos_de(rut_)[registrados:]] == [
        ("adhesion_peticion", True), ("privacidad", True), ("revisar_caso", False), ("noticias", True)]
    assert len(correos) == 1 and _contactos() == antes and avisos == []
    encabezado = " ".join(rf.__doc__.split())
    assert "«noticias»: SOLO QUEDA GUARDADA" in encabezado and "ningún programa envía noticias" in encabezado
    assert "«revisar_caso»" in encabezado and "al confirmar se crea el contacto" in encabezado


def test_la_confirmacion_y_el_contacto_quedan_los_dos_o_ninguno(cliente_sin_relanzar, correos, avisos, monkeypatch):
    """La confirmación, los cuatro consentimientos y el contacto van en una sola transacción. Si el contacto no se
    puede guardar, la firma sigue pendiente con su enlace (la persona puede volver a apretar el botón) y no queda
    ningún consentimiento anotado."""
    cliente = cliente_sin_relanzar
    rut_ = _rut(53)
    registrados = len(_consentimientos_de(rut_))
    assert cliente.post("/api/firmas", json=_firma(53, revisar_caso=True)).status_code == 201
    token = _token(correos[0][2])
    pendiente, cuentas = _fila(rut_), _cuentas()

    def falla(s, datos):
        raise RuntimeError("no se pudo guardar el contacto")

    with monkeypatch.context() as m:
        m.setattr(rf, "_contacto_de_revision", falla)
        r = cliente.post("/api/firmas/confirmar", data={"t": token}, follow_redirects=False)
        assert r.status_code == 500 and "location" not in r.headers
    assert _fila(rut_) == pendiente and _cuentas() == cuentas and avisos == []
    assert len(_consentimientos_de(rut_)) == registrados
    # el mismo enlace sirve cuando el problema pasó
    assert _confirmar(cliente, token) == CONFIRMADA
    assert _cuentas() == (cuentas[0], cuentas[1] + 1, cuentas[2] + 4, cuentas[3] + 1) and len(avisos) == 1


def test_si_el_aviso_al_equipo_falla_la_firma_igual_queda_confirmada_con_su_contacto(cliente, correos, monkeypatch, caplog):
    """El aviso al equipo sale cuando la firma y el contacto ya quedaron guardados: si falla, no se pierde nada y la
    persona ve su firma confirmada. En el registro queda una línea sin datos de la persona."""
    from kiko import registro

    def falla(id_, tipo, canal):
        raise RuntimeError("aviso caído para persona54@example.com")

    monkeypatch.setattr(registro, "_notificar", falla)
    antes = _contactos()
    assert cliente.post("/api/firmas", json=_firma(54, revisar_caso=True)).status_code == 201
    with caplog.at_level(logging.INFO):
        assert _confirmar(cliente, _token(correos[0][2])) == CONFIRMADA
    assert _fila(_rut(54))["confirmada"] is not None and len(_contactos() - antes) == 1
    lineas = [(x.name, x.levelname, x.getMessage()) for x in caplog.records if x.name.startswith("kickoffiva")]
    assert lineas == [("kickoffiva.firmas", "ERROR", "No se pudo avisar el contacto de una firma confirmada (RuntimeError)")]
    registrado = "\n".join(x.getMessage() for x in caplog.records)
    assert "persona54" not in registrado and "Ana" not in registrado and "aviso caído" not in registrado


# ================================================================ 6. los correos

def test_los_correos_saludan_sin_nombre_aunque_el_nombre_parezca_una_direccion_web(cliente, correos):
    """El nombre lo escribe quien llena el formulario y el correo puede ir a parar a otra persona. Por eso los dos
    correos saludan «Hola:» y no llevan nada de lo que se escribió: nadie usa el formulario para mandarle texto
    propio (una dirección web, por ejemplo) a un tercero con el remitente de KickoffIVA."""
    nombre = "Su.devolucion.esta.retenida.ingrese.a.www.sii-devoluciones.example Persona"
    assert rf.NOMBRE_RE.match(nombre)  # el formulario lo acepta como nombre: son letras, puntos y guiones
    datos = _firma(60, nombre=nombre, email="victima60@example.com", ref="campana-x")
    assert cliente.post("/api/firmas", json=datos).status_code == 201
    assert _confirmar(cliente, _token(correos[0][2])) == CONFIRMADA
    _envejecer(_rut(60), timedelta(minutes=11))
    assert cliente.post("/api/firmas", json=datos).status_code == 201
    assert [(para, asunto) for para, asunto, _ in correos] == [
        ("victima60@example.com", ASUNTO_CONFIRMAR), ("victima60@example.com", ASUNTO_YA_FIRMO)]
    for _, asunto, cuerpo in correos:
        assert cuerpo.startswith("Hola:\n\n")
        for dato in ("devolucion", "sii-devoluciones", "Persona", "retenida", "campana-x", "Ñuble", _rut(60),
                     rutmod.normalizar(_rut(60)), "victima60"):
            assert dato not in asunto + cuerpo, dato
        # las únicas direcciones web del correo son las del propio sitio
        assert set(re.findall(r"https?://[^\s/]+|www\.[^\s/]+", cuerpo)) <= {"http://testserver", "www.kickoffiva.cl"}
    # ninguna de las dos funciones que arman los correos recibe el nombre
    assert list(inspect.signature(rf._correo_confirmacion).parameters) == ["email", "token"]
    assert list(inspect.signature(rf._correo_ya_firmado).parameters) == ["email"]


def test_hay_un_tope_de_correos_por_destinatario(cliente, correos):
    """A una misma dirección la petición le envía a lo más 3 correos por hora, se escriba el RUT que se escriba.
    Pasado el tope no se guarda ni se envía nada, y la respuesta es la de siempre. Se cuenta en la memoria del
    proceso, por una huella con llave de la dirección (nunca la dirección ni su SHA-256). Otras direcciones siguen
    funcionando."""
    assert (rf.MAX_POR_DESTINATARIO_HORA, rf._limite_destinatario.maximo, rf._limite_destinatario.ventana) == (3, 3, 3600)
    victima = "Victima61@example.com"
    for n in range(3):
        r = cliente.post("/api/firmas", json=_firma(61 + n, email=victima))
        assert (r.status_code, r.json()) == (201, PENDIENTE), n
    assert [para for para, _, _ in correos] == ["victima61@example.com"] * 3
    cuentas = _cuentas()
    for n in range(3, 6):  # el cuarto, el quinto y el sexto: misma respuesta, nada guardado y ningún correo
        r = cliente.post("/api/firmas", json=_firma(61 + n, email=victima.upper()))
        assert (r.status_code, r.json()) == (201, PENDIENTE), n
        assert _fila(_rut(61 + n)) is None
    assert len(correos) == 3 and _cuentas() == cuentas
    # tampoco un reenvío hacia esa dirección: la firma pendiente no se toca
    _envejecer(_rut(61), timedelta(minutes=11))
    fila = _fila(_rut(61))
    r = cliente.post("/api/firmas", json=_firma(61, email=victima))
    assert (r.status_code, r.json()) == (201, PENDIENTE) and len(correos) == 3 and _fila(_rut(61)) == fila
    # la cuenta se lleva por una huella con llave, propia de este uso
    k = cifrador()
    claves = set(rf._limite_destinatario._marcas)
    assert claves == {k.indice("victima61@example.com", "firmas.destinatario")}
    assert not claves & {"victima61@example.com", hashlib.sha256(b"victima61@example.com").hexdigest(),
                         k.indice("victima61@example.com", "email")}
    assert all(re.fullmatch(r"[0-9a-f]{64}", c) for c in claves) and rf.CTX_DESTINATARIO == "firmas.destinatario"
    # otra dirección, desde la misma conexión, sí recibe su correo
    r = cliente.post("/api/firmas", json=_firma(67, email="otra67@example.com"))
    assert (r.status_code, r.json()) == (201, PENDIENTE) and correos[-1][0] == "otra67@example.com"
    # pasada la hora, la dirección vuelve a recibir (se envejecen las marcas guardadas, en vez de mover el reloj)
    (marcas,) = [rf._limite_destinatario._marcas[c] for c in claves]
    viejas = [m - 3601 for m in marcas]
    marcas.clear()
    marcas.extend(viejas)
    r = cliente.post("/api/firmas", json=_firma(68, email=victima))
    assert (r.status_code, r.json()) == (201, PENDIENTE) and correos[-1][0] == "victima61@example.com"


def test_el_tope_cuenta_la_casilla_aunque_se_escriba_con_alias(cliente, correos):
    """victima+1@…, victima+2@… llegan al mismo buzón: comparten el tope de 3 correos por hora. Cada correo sale a la
    dirección tal como se escribió (en minúsculas); lo que se cuenta es la casilla."""
    alias = ["victima70+1@example.com", "victima70+2@example.com", "Victima70+Campana@Example.com"]
    for n, direccion in enumerate(alias):
        r = cliente.post("/api/firmas", json=_firma(70 + n, email=direccion))
        assert (r.status_code, r.json()) == (201, PENDIENTE), direccion
    assert [para for para, _, _ in correos] == [a.lower() for a in alias]
    cuentas = _cuentas()
    for n, direccion in enumerate(["victima70@example.com", "victima70+otro@example.com", "victima70+1@example.com"]):
        r = cliente.post("/api/firmas", json=_firma(73 + n, email=direccion))
        assert (r.status_code, r.json()) == (201, PENDIENTE) and _fila(_rut(73 + n)) is None, direccion
    assert len(correos) == 3 and _cuentas() == cuentas
    assert set(rf._limite_destinatario._marcas) == {cifrador().indice("victima70@example.com", "firmas.destinatario")}
    # otra casilla del mismo dominio sigue recibiendo
    r = cliente.post("/api/firmas", json=_firma(76, email="victima71+1@example.com"))
    assert (r.status_code, r.json()) == (201, PENDIENTE) and correos[-1][0] == "victima71+1@example.com"


@pytest.mark.parametrize("escrito, casilla", [
    ("ana@example.com", "ana@example.com"),
    ("ana+iva@example.com", "ana@example.com"),                           # sin la «+etiqueta»
    ("ana+uno+dos@sub.example.cl", "ana@sub.example.cl"),
    ("a.na.perez+x@example.com", "a.na.perez@example.com"),              # fuera de Gmail, los puntos cuentan
    ("nombre.de.ejemplo@gmail.com", "nombredeejemplo@gmail.com"),        # en Gmail, no
    ("nombre.de.ejemplo+iva@googlemail.com", "nombredeejemplo@gmail.com"),
    ("n.o.m.b.r.e@gmail.com.example", "n.o.m.b.r.e@gmail.com.example"),  # otro dominio, aunque empiece igual
])
def test_la_casilla_que_cuenta_el_tope(escrito, casilla):
    assert rf._buzon(escrito) == casilla


# ================================================================ 7. límites por conexión e IPv6

@pytest.mark.parametrize("ip, red", [
    ("198.51.100.9", "198.51.100.9"),                                   # IPv4: la dirección, igual que siempre
    ("10.0.0.1", "10.0.0.1"),
    ("2001:db8:abcd:12:aaaa:bbbb:cccc:dddd", "2001:db8:abcd:12::"),     # IPv6: los primeros 64 bits
    ("2001:db8:abcd:12::1", "2001:db8:abcd:12::"),
    ("2001:db8:abcd:13::1", "2001:db8:abcd:13::"),                      # otro /64: otra conexión
    ("2001:DB8:ABCD:0012:0:0:0:1", "2001:db8:abcd:12::"),               # escrita de otra forma: la misma red
    ("::1", "::"),
    ("::ffff:198.51.100.9", "198.51.100.9"),                            # una IPv4 escrita como IPv6 cuenta como IPv4
    ("sin-ip", "sin-ip"), ("", ""), ("no es una ip", "no es una ip"),   # lo que no es una dirección queda tal cual
])
def test_red_de_ip(ip, red):
    assert rf.red_de_ip(ip) == red


def test_los_dos_limites_cuentan_por_el_prefijo_64_en_ipv6(cliente, correos, monkeypatch):
    """Una conexión IPv6 tiene un /64 entero (2^64 direcciones): si cada solicitud llega desde una distinta, los dos
    frenos cuentan igual por su prefijo. El de la memoria corta en 10 cada 10 minutos y el de la base en 30 por
    hora; desde otro /64 se sigue pudiendo firmar. En la fila queda la huella del prefijo, nunca de la dirección."""
    k = cifrador()

    def firmar(n: int, ip: str):
        _desde(monkeypatch, ip)
        return cliente.post("/api/firmas", json=_firma(100 + n, email=f"ipv6-{n}@example.com"))

    def direccion(n: int) -> str:  # una dirección distinta en cada solicitud, todas del mismo /64
        return f"2001:db8:abcd:12:{n + 1:x}:{n * 7 + 1:x}:ffff:{n + 100:x}"

    for n in range(10):
        assert firmar(n, direccion(n)).status_code == 201, n
    r = firmar(10, direccion(10))
    assert (r.status_code, r.json()) == (429, {"error": "Demasiadas solicitudes seguidas. Espera unos minutos."})
    assert len(correos) == 10 and _fila(_rut(110)) is None
    huellas = {_fila(_rut(100 + n))["ip_hash"] for n in range(10)}
    assert huellas == {k.indice("2001:db8:abcd:12::", "ip.firmas")}
    assert not huellas & {k.indice(direccion(n), "ip.firmas") for n in range(10)}
    assert set(rf._limite._marcas) == {k.indice("2001:db8:abcd:12::", "ip")}
    # aunque el freno en memoria parta de nuevo (otra instancia del servicio), la base corta en 30 por hora
    for n in range(10, 30):
        if n % 10 == 0:
            rf._limite._marcas.clear()
        assert firmar(n, direccion(n)).status_code == 201, n
    rf._limite._marcas.clear()
    r = firmar(30, direccion(30))
    assert (r.status_code, r.json()) == (429, {"error": "Demasiadas firmas desde esta conexión. Intenta en una hora."})
    assert len(correos) == 30 and _fila(_rut(130)) is None
    # desde otro /64 (otra conexión) se sigue pudiendo firmar
    assert firmar(31, "2001:db8:abcd:13::1").status_code == 201
    assert _fila(_rut(131))["ip_hash"] == k.indice("2001:db8:abcd:13::", "ip.firmas")


def test_en_ipv4_los_limites_siguen_contando_por_direccion(cliente, correos, monkeypatch):
    """IPv4 igual que antes: cada dirección es una conexión (dos vecinas no comparten el cupo) y en la fila queda la
    huella de la dirección."""
    k = cifrador()
    for n in range(10):
        assert cliente.post("/api/firmas", json=_firma(140 + n)).status_code == 201, n
    assert cliente.post("/api/firmas", json=_firma(150)).status_code == 429
    _desde(monkeypatch, "198.51.100.62")  # la dirección vecina
    assert cliente.post("/api/firmas", json=_firma(150)).status_code == 201
    assert _fila(_rut(140))["ip_hash"] == k.indice(IP_FIRMA, "ip.firmas")
    assert _fila(_rut(150))["ip_hash"] == k.indice("198.51.100.62", "ip.firmas")
    assert set(rf._limite._marcas) == {k.indice(IP_FIRMA, "ip"), k.indice("198.51.100.62", "ip")}


# ================================================================ 9. el service worker

SW = RAIZ / "static" / "js" / "sw.js"

# Carga static/js/sw.js con una caché y una red de mentira, le entrega solicitudes y anota qué intentó guardar y qué
# buscó en la copia. Uso: node sw_prueba.cjs RUTA_DE_SW.JS CASOS.JSON  (casos: [["/camino", "navigate", true], …])
GUION_SW = r"""
const fs = require('fs');
const vm = require('vm');
const ORIGEN = 'https://www.kickoffiva.cl';
const guardados = [], consultados = [], escuchas = {};
let hayRed = true;
const direccion = x => (typeof x === 'string' ? x : x.url);
const cache = {
  addAll: async () => {}, keys: async () => [], delete: async () => true,
  put: async (pedido) => { guardados.push(direccion(pedido)); },
};
const contexto = {
  self: { addEventListener: (tipo, fn) => { escuchas[tipo] = fn; }, skipWaiting: async () => {}, clients: { claim: async () => {} } },
  caches: {
    open: async () => cache, keys: async () => [], delete: async () => true,
    match: async (pedido) => { consultados.push(direccion(pedido)); return undefined; },
  },
  location: { origin: ORIGEN }, URL, Promise,
  fetch: async () => { if (!hayRed) throw new Error('sin red'); return { ok: true, clone: () => ({}) }; },
};
vm.createContext(contexto);
vm.runInContext(fs.readFileSync(process.argv[2], 'utf8'), contexto);
(async () => {
  const salida = [];
  for (const [camino, modo, red] of JSON.parse(fs.readFileSync(process.argv[3], 'utf8'))) {
    hayRed = red;
    const antesG = guardados.length, antesC = consultados.length;
    let respuesta = null;
    escuchas.fetch({ request: { url: ORIGEN + camino, method: 'GET', mode: modo }, respondWith: p => { respuesta = p; } });
    if (respuesta) { try { await respuesta; } catch (e) { /* sin red y sin copia */ } }
    await new Promise(r => setTimeout(r, 5));   // lo que el service worker deja andando: guardar la copia
    salida.push({ camino, modo, red, atendida: respuesta !== null,
                  guardados: guardados.slice(antesG), consultados: consultados.slice(antesC) });
  }
  console.log(JSON.stringify(salida));
})();
"""


def _node(guion: str, nombre: str, carpeta: Path, fuente: Path, casos: list) -> list:
    """Ejecuta con Node un guion de prueba sobre `fuente` (el JavaScript del proyecto) y devuelve lo que anotó."""
    archivo, lista = carpeta / nombre, carpeta / "casos.json"
    archivo.write_text(guion, encoding="utf-8")
    lista.write_text(json.dumps(casos), encoding="utf-8")
    r = subprocess.run([NODE, str(archivo), str(fuente), str(lista)], capture_output=True, text=True, encoding="utf-8",
                       timeout=60, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_el_service_worker_deja_fuera_la_pagina_de_confirmar_y_toda_direccion_con_token():
    """Sobre el texto del guion: la versión de la caché subió (cada teléfono borra lo que la anterior pudo guardar),
    la regla que deja fuera /firma/confirmar y cualquier dirección con ?t= está antes de todo lo que guarda o lee la
    copia, y ningún comentario dice ya que la página de la petición fue retirada."""
    sw = SW.read_text(encoding="utf-8")
    assert re.search(r"const VERSION = '([^']+)'", sw).group(1) == "kio-v6"  # v6 el 06-12-2026: widget de Kiko y diseño C
    assert "retirada" not in sw and "kio-v4" not in sw
    (regla,) = re.findall(r"const conToken = url => (.+);", sw)
    assert regla == r"/^\/firma\/confirmar(\/|$)/.test(url.pathname) || url.searchParams.has('t')"
    atender = sw.split("self.addEventListener('fetch'", 1)[1]
    guarda = atender.index("conToken(url)")
    assert atender[guarda:].split("\n", 3)[2].strip() == "return;"  # sale sin guardar
    for uso_de_la_copia in ("c.put(", "caches.match(r)", "caches.open("):
        assert guarda < atender.index(uso_de_la_copia), uso_de_la_copia
    # la misma regla, en Python: qué direcciones deja fuera
    patron = re.compile(r"^/firma/confirmar(/|$)")
    for camino, fuera in (("/firma/confirmar", True), ("/firma/confirmar/", True), ("/firma/confirmar/x", True),
                          ("/firma", False), ("/firma/", False), ("/firma/confirmarotra", False), ("/x/firma/confirmar", False)):
        assert bool(patron.search(camino)) is fuera, camino


@con_node
def test_el_service_worker_nunca_guarda_ni_lee_de_la_copia_el_enlace_del_correo(tmp_path):
    """El guion de verdad, con una caché de mentira: ninguna navegación a /firma/confirmar ni a una dirección con
    ?t= llega a `cache.put` ni se busca en la copia (sin red muestra la página «sin conexión»). Las demás páginas se
    siguen guardando como antes."""
    token = "ab" * 24
    con_token = [f"/firma/confirmar?t={token}", "/firma/confirmar", "/firma/confirmar/", f"/firma/confirmar?x=1&t={token}",
                 f"/firma?t={token}", f"/curso?t={token}&x=1", f"/?t={token}", "/revision-gratis?t="]
    casos = [[c, "navigate", True] for c in con_token] + [[c, "navigate", False] for c in con_token]
    casos += [[f"/static/js/sitio.js?t={token}", "no-cors", True], [f"/firma/confirmar?t={token}", "cors", True]]
    control = [["/firma", "navigate", True], ["/curso?x=1", "navigate", True], ["/firma?estado=confirmada", "navigate", True],
               ["/static/js/sitio.js?v=1", "no-cors", True], ["/mi-iva", "navigate", True], ["/curso", "navigate", False]]
    resultados = _node(GUION_SW, "sw_prueba.cjs", tmp_path, SW, casos + control)
    assert len(resultados) == len(casos) + len(control)
    for r in resultados[:len(casos)]:
        assert r["guardados"] == [], r
        assert r["consultados"] == ([] if r["red"] or r["modo"] != "navigate" else ["/offline"]), r
        assert r["atendida"] is (r["modo"] == "navigate"), r  # lo que no es navegación ni siquiera pasa por el guion
    por_camino = {r["camino"]: r for r in resultados[len(casos):]}
    origen = "https://www.kickoffiva.cl"
    for camino in ("/firma", "/curso?x=1", "/firma?estado=confirmada", "/static/js/sitio.js?v=1"):
        assert por_camino[camino]["guardados"] == [origen + camino], camino  # el control: lo demás sí se guarda
    assert por_camino["/mi-iva"]["guardados"] == [] and por_camino["/curso"]["consultados"] == [origen + "/curso", "/offline"]


# ================================================================ 10. el campo trampa

def test_el_campo_trampa_no_se_autocompleta_y_el_guion_no_descarta_nada_en_silencio(cliente, correos):
    """El campo oculto que llenan los bots: el navegador y los gestores de contraseñas no lo autocompletan, queda
    fuera del teclado y de los lectores de pantalla, y si igual llega lleno el guion de la página lo envía tal cual:
    decide el servidor, y la persona nunca queda con un botón que no hace nada.

    El nombre del campo importa: Chrome rellena solo los campos cuyo nombre parece un dato de dirección (por
    ejemplo «empresa», como se llamaba antes: «empresa_web») aunque lleven autocomplete="off". Por eso el nombre
    de la trampa no contiene ninguna de las palabras con que los navegadores reconocen esos datos."""
    pagina = cliente.get("/firma").text
    (campo,) = re.findall(r'<input[^>]* class="hp"[^>]*>|<input[^>]* aria-hidden="true"[^>]*>', pagina)
    for atributo in ('type="text"', 'autocomplete="off"', 'tabindex="-1"', 'aria-hidden="true"', 'class="hp"'):
        assert atributo in campo, atributo
    assert "required" not in campo and "value=" not in campo and "placeholder" not in campo and " id=" not in campo
    (nombre,) = re.findall(r' name="([a-z_]+)"', campo)
    assert nombre == "comentario" and rf.FirmaEntrada.model_fields[nombre].default == ""
    assert "empresa_web" not in pagina and "empresa_web" not in rf.FirmaEntrada.model_fields
    # palabras con que los navegadores reconocen los datos que rellenan solos (nombre, empresa, dirección, correo,
    # teléfono, región, código postal, tarjeta…): ninguna aparece en el nombre de la trampa
    reconocidas = (r"empresa|company|business|organi[sz]ation|firma|nombre|name|apellido|nom|direccion|address|calle|street|"
                   r"ciudad|city|comuna|region|provincia|estado|state|pais|country|postal|codigo|zip|correo|e.?mail|"
                   r"telefono|phone|celular|movil|mobile|fax|rut|web|url|sitio|usuario|user|clave|password|tarjeta|card|cvv|"
                   r"adicional|complemento|search|busca")
    assert not re.search(reconocidas, nombre)
    assert re.search(reconocidas, "empresa_web")  # el control: el nombre anterior sí calzaba
    # el servidor decide: con la trampa llena responde lo de siempre y no guarda ni envía nada
    r = cliente.post("/api/firmas", json=_firma(160, **{nombre: "Empresa Ficticia SpA"}))
    assert (r.status_code, r.json()) == (201, PENDIENTE) and _fila(_rut(160)) is None and correos == []
    # el guion: envía el campo tal como esté (si la página no lo trae, vacío) y ya no corta el envío sin decir nada
    guion = (RAIZ / "static" / "js" / "sitio.js").read_text(encoding="utf-8")
    bloque = guion.split("// ---------- formulario de la petición ----------")[1].split("// ---------- diagnóstico ----------")[0]
    assert "const trampa = form.elements.comentario;" in bloque and "comentario: trampa ? trampa.value : ''" in bloque
    assert not re.search(r"(?:trampa|comentario|empresa_web)\.value\)?\s*\)\s*return", bloque)
    assert "empresa_web" not in guion and "if (trampa" not in bloque


# ================================================================ 11. la analítica en la página de confirmar

def test_la_pagina_de_confirmar_nunca_carga_la_analitica_aunque_este_configurada(cliente, monkeypatch):
    """El enlace del correo trae el token en la dirección. Con GA4_ID puesto, las demás páginas llevan el
    identificador (el guion de medición se carga si la persona aceptó las cookies); la de confirmar nunca: sin
    identificador no hay guion de medición ni aviso de cookies, así que la dirección con el token no llega a la
    analítica."""
    from app.rutas import paginas

    monkeypatch.setitem(paginas.plantillas.env.globals, "ga4_id", "G-PRUEBA1234")
    otra = cliente.get("/firma").text
    assert '<body data-ga4="G-PRUEBA1234">' in otra and 'id="cookies"' in otra and "data-cookies-abrir" in otra  # control
    token = "0123456789abcdef" * 3
    for ruta in (f"/firma/confirmar?t={token}", "/firma/confirmar"):
        html = cliente.get(ruta).text
        assert "<body>" in html, ruta
        for prohibido in ("G-PRUEBA1234", "data-ga4", 'id="cookies"', "data-cookies", "googletagmanager", "gtag"):
            assert prohibido not in html, (ruta, prohibido)
    # el guion del sitio solo mide si la página trae el identificador y el aviso de cookies
    guion = (RAIZ / "static" / "js" / "sitio.js").read_text(encoding="utf-8")
    assert "const ga4 = document.body.dataset.ga4, aviso = $('cookies');" in guion and "if (ga4 && aviso) {" in guion
    assert guion.count("googletagmanager.com") == 1
    # y la plantilla de confirmar es la que lo apaga, sin tocar la plantilla base
    plantilla = (RAIZ / "templates" / "firma_confirmar.html").read_text(encoding="utf-8")
    assert '{% set ga4_id = "" %}' in plantilla


def test_saliendo_de_la_pagina_de_confirmar_por_un_enlace_la_procedencia_no_lleva_el_token(cliente):
    """Si la persona abre el enlace del correo y sale por el menú o el pie sin apretar el botón, la página siguiente
    sí puede cargar la analítica, que envía la página de procedencia. La cabecera de la página de confirmar y una
    etiqueta en su <head> dicen las dos «strict-origin»: como procedencia va solo el origen del sitio, sin ruta ni
    token, y el botón sigue enviando la cabecera Origin que exige el control contra CSRF (con «no-referrer» iría
    «null»). La cabecera es la defensa de respaldo si la etiqueta faltara."""
    token = "0123456789abcdef" * 3
    r = cliente.get(f"/firma/confirmar?t={token}")
    assert r.headers["referrer-policy"] == "strict-origin"  # la misma política que la etiqueta
    cabeza = r.text.split("</head>", 1)[0]
    assert re.findall(r'<meta name="referrer"[^>]*>', r.text) == ['<meta name="referrer" content="strict-origin">']
    assert '<meta name="referrer" content="strict-origin">' in cabeza
    # ninguna de las políticas que, dentro del sitio, mandan la dirección completa
    for politica in ("same-origin", "unsafe-url", "no-referrer-when-downgrade", "origin-when-cross-origin",
                     "strict-origin-when-cross-origin", "no-referrer"):
        assert f'<meta name="referrer" content="{politica}">' not in r.text, politica
    # las demás páginas no la llevan: es solo para la que trae el token en la dirección
    assert 'name="referrer"' not in cliente.get("/firma").text


def test_el_resultado_de_confirmar_no_se_queda_en_la_direccion_y_el_formulario_sigue_a_la_vista():
    """Confirmar redirige a /firma?estado=…. Con GA4_ID puesto, la página vista (y la procedencia de la página
    siguiente) llevaría ese estado junto al identificador del navegador: el dato de que esa persona confirmó su firma.
    El guion lo quita de la dirección con history.replaceState antes de que arranque la analítica (que se carga más
    abajo en el mismo guion). Con un enlace que ya no sirve, el aviso va arriba de los campos, que quedan a la
    vista para volver a firmar (antes la caja «firma-ok» los escondía y no había cómo volver). Sus tres frases son las
    del ítem B6, aprobado por el dueño el 26-11-2026: el enlace muchas veces no venció ni se usó (lo reemplazó un
    reenvío, cambiaron los textos, doble clic…) y quien vuelve a firmar con otro correo no recibe nada."""
    guion = (RAIZ / "static" / "js" / "sitio.js").read_text(encoding="utf-8")
    bloque = guion.split("// ---------- formulario de la petición ----------")[1].split("// ---------- diagnóstico ----------")[0]
    assert "params.delete('estado')" in bloque and "history.replaceState(" in bloque
    assert bloque.index("params.delete('estado')") < bloque.index("history.replaceState(")
    assert bloque.index("history.replaceState(") < bloque.index("if (estado === 'confirmada')")
    assert guion.index("history.replaceState(") < guion.index("const ga4 = document.body.dataset.ga4")
    invalida = bloque.split("else if (estado === 'invalida') {", 1)[1]
    assert "mostrarOk(" not in invalida and "$('firma-campos').prepend(aviso);" in invalida
    for frase in AVISO_INVALIDA:
        assert f"'{frase}'" in invalida, frase
    # las frases de antes ya no están en ninguna parte del guion
    for antigua in ("Enlace vencido", "Ese enlace ya se usó o venció.", "te enviamos un correo nuevo"):
        assert antigua not in guion, antigua
    # el aviso sigue siendo una alerta que recibe el foco
    assert "aviso.setAttribute('role', 'alert'); aviso.tabIndex = -1;" in invalida and "aviso.focus();" in invalida
    assert ".firma-aviso{" in (RAIZ / "static" / "css" / "landing.css").read_text(encoding="utf-8")


def test_el_error_de_cada_casilla_queda_enlazado_a_ella():
    """Con lector de pantalla, «RUT, no válido» no dice qué corregir: el mensaje de cada casilla queda enlazado con
    aria-describedby (y se quita al corregir). Un 422 del servidor con el mensaje de una casilla se marca en esa
    casilla y le lleva el foco, en vez de quedar solo abajo."""
    guion = (RAIZ / "static" / "js" / "sitio.js").read_text(encoding="utf-8")
    bloque = guion.split("// ---------- formulario de la petición ----------")[1].split("// ---------- diagnóstico ----------")[0]
    marcar = bloque.split("function marcar(el, r) {", 1)[1].split("\n    }\n", 1)[0]
    assert "el.setAttribute('aria-describedby', err.id)" in marcar and "el.removeAttribute('aria-describedby')" in marcar
    assert "err.id = el.id + '-msj'" in marcar
    validar = bloque.split("function validar() {", 1)[1].split("function mostrarOk", 1)[0]
    assert "marcar(el, r);" in validar and validar.index("marcar(el, r);") < validar.index("primero.focus()")
    assert "if (regla(el.value) === true) marcar(el, true);" in bloque
    assert "reglas[id]('') === d.error" in bloque and "marcar($(casilla), d.error);" in bloque
    # los mensajes del servidor son los mismos que los de las reglas del guion
    for mensaje in ("Escribe tu nombre y apellido (solo letras).", "Revisa tu RUT: el dígito verificador no coincide.",
                    "Elige tu región.", "Revisa tu correo."):
        assert mensaje in bloque and mensaje in inspect.getsource(rf._validar), mensaje


# ================================================================ 12. la copia de Cloudflare

WORKER = CLOUDFLARE / "worker" / "index.js"
AVISO_FIRMAS = ("Por ahora esta página no puede recibir ni confirmar firmas. Intenta de nuevo más tarde o "
                "escríbenos por WhatsApp al +56 9 9001 4371.")

# Carga el Worker (sin su archivo de textos) y le entrega solicitudes con un servidor de Google Cloud de mentira.
# Uso: node worker_prueba.mjs RUTA_DEL_WORKER.MJS CASOS.JSON  (casos: [{caso, camino, metodo, env}, …])
GUION_WORKER = r"""
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
const worker = (await import(pathToFileURL(process.argv[2]).href)).default;
const salida = [];
for (const caso of JSON.parse(readFileSync(process.argv[3], 'utf8'))) {
  const haciaGoogle = [];
  globalThis.fetch = async (destino, opciones = {}) => {
    haciaGoogle.push({ url: String(destino), metodo: opciones.method, ip: opciones.headers.get('X-Kio-IP') });
    return new Response(null, { status: 303, headers: { Location: '/firma?estado=confirmada#firma-form' } });
  };
  const env = { ASSETS: { fetch: async () => new Response('pagina estatica', { headers: { 'Content-Type': 'text/html' } }) }, ...caso.env };
  const pedido = new Request('https://www.kickoffiva.cl' + caso.camino, {
    method: caso.metodo, body: caso.metodo === 'POST' ? 't=abc' : undefined,
    headers: { Origin: 'https://www.kickoffiva.cl', 'CF-Connecting-IP': '2001:db8:abcd:12::7' },
  });
  const r = await worker.fetch(pedido, env);
  salida.push({ caso: caso.caso, estado: r.status, tipo: r.headers.get('Content-Type'), destino: r.headers.get('Location'),
                cuerpo: await r.text(), haciaGoogle });
}
console.log(JSON.stringify(salida));
"""


def test_el_worker_de_cloudflare_ya_no_da_la_peticion_por_cerrada():
    """Sobre el texto del Worker y de los guiones que arman la copia estática: nada responde 410 ni dice que la
    petición está cerrada o retirada; las firmas pasan a la aplicación y solo el sitio puente (sin el servidor de
    Google Cloud) avisa, con verdad, que esa copia no puede recibirlas."""
    worker = WORKER.read_text(encoding="utf-8")
    assert "peticionCerrada" not in worker and "MENSAJE_CERRADA" not in worker
    assert not re.search(r"\b410\b(?! ni)", worker)  # el único «410» que queda es el comentario que dice «nunca 410»
    assert "Ya no recibimos firmas" not in worker and "La petición está cerrada" not in worker
    (aviso,) = re.findall(r'const AVISO_FIRMAS = "([^"]+)" \+\s*"([^"]+)";', worker)
    assert "".join(aviso) == AVISO_FIRMAS and "cerrad" not in AVISO_FIRMAS
    # la función que avisa se usa solo donde no hay servidor de Google Cloud: en el modo puente y, dentro de la vista
    # previa, bajo la condición «sin ORIGEN_GCP»
    entrada = worker.split("export default {", 1)[1]
    assert entrada.index("if (env.ORIGEN_GCP) return aGoogle(req, env);") < entrada.index("firmasSinServidor(p, m)")
    previa = worker.split("async function vistaPrevia", 1)[1].split("export default {", 1)[0]
    assert re.search(r"if \(!env\.ORIGEN_GCP\) \{[^}]*firmasSinServidor\(ruta, req\.method\)", previa)
    assert worker.count("firmasSinServidor(") == 3  # la definición y esos dos usos
    for archivo in ("armar.py", "armar_previa.py", "estatico.js", "wrangler.jsonc"):
        fuente = (CLOUDFLARE / archivo).read_text(encoding="utf-8")
        assert "RETIRADAS" not in fuente and "retirada" not in fuente and "410" not in fuente, archivo
        for frase in ("está cerrada:", "petición cerrada", "ya no recibe firmas", "Ya no recibimos firmas"):
            assert frase not in fuente, (archivo, frase)
        assert "voluntaria" in fuente, archivo


def test_los_documentos_de_despliegue_describen_la_peticion_como_es():
    """deploy/env-produccion.yaml y deploy/GOOGLE-CLOUD.md ya no hablan de la «petición cerrada»: dicen que es
    voluntaria, que las firmas se guardan cifradas y que el número de firmas nunca se publica."""
    for ruta in (RAIZ / "deploy" / "env-produccion.yaml", RAIZ / "deploy" / "GOOGLE-CLOUD.md"):
        texto = ruta.read_text(encoding="utf-8")
        for frase in ("petición cerrada", "está cerrada", "Ya no recibimos firmas"):
            assert frase not in texto, (ruta.name, frase)
        for frase in ("voluntaria", "firmas se guardan cifradas", "nunca se publica"):
            assert frase in texto, (ruta.name, frase)


@con_node
def test_el_worker_pasa_las_firmas_a_la_aplicacion_y_el_sitio_puente_avisa_con_verdad(tmp_path):
    """El Worker de verdad, con un servidor de mentira detrás. Puerta (con ORIGEN_GCP): POST /api/firmas y
    /api/firmas/confirmar llegan a la aplicación con la IP real del visitante. Vista previa (/2): también, y la
    redirección de confirmar vuelve dentro de /2. Puente (sin ORIGEN_GCP): 503 con un aviso claro, sin llamar a nadie;
    nunca 410 ni «cerrada»."""
    copia = tmp_path / "worker.mjs"
    fuente = WORKER.read_text(encoding="utf-8")
    assert 'import TEXTOS from "./textos.json";' in fuente
    copia.write_text(fuente.replace('import TEXTOS from "./textos.json";', "const TEXTOS = {};"), encoding="utf-8")
    google = {"ORIGEN_GCP": "https://aplicacion.example.invalid"}
    casos = [
        {"caso": "puerta firmar", "camino": "/api/firmas", "metodo": "POST", "env": google},
        {"caso": "puerta confirmar", "camino": "/api/firmas/confirmar", "metodo": "POST", "env": google},
        {"caso": "previa firmar", "camino": "/2/api/firmas", "metodo": "POST", "env": google},
        {"caso": "previa confirmar", "camino": "/2/api/firmas/confirmar", "metodo": "POST", "env": google},
        {"caso": "puente firmar", "camino": "/api/firmas", "metodo": "POST", "env": {}},
        {"caso": "puente confirmar", "camino": "/api/firmas/confirmar", "metodo": "POST", "env": {}},
        {"caso": "puente previa firmar", "camino": "/2/api/firmas", "metodo": "POST", "env": {}},
        {"caso": "puente previa confirmar", "camino": "/2/api/firmas/confirmar", "metodo": "POST", "env": {}},
        {"caso": "puente leer", "camino": "/api/firmas/total", "metodo": "GET", "env": {}},
        {"caso": "puente pagina", "camino": "/firma", "metodo": "GET", "env": {}},
    ]
    r = {x["caso"]: x for x in _node(GUION_WORKER, "worker_prueba.mjs", tmp_path, copia, casos)}
    assert len(r) == len(casos)
    aplicacion, ip = "https://aplicacion.example.invalid", "2001:db8:abcd:12::7"
    for caso, camino in (("puerta firmar", "/api/firmas"), ("puerta confirmar", "/api/firmas/confirmar"),
                         ("previa firmar", "/api/firmas"), ("previa confirmar", "/api/firmas/confirmar")):
        assert r[caso]["haciaGoogle"] == [{"url": aplicacion + camino, "metodo": "POST", "ip": ip}], caso
        assert r[caso]["estado"] == 303, caso  # lo que respondió la aplicación, tal cual
    assert r["puerta confirmar"]["destino"] == "/firma?estado=confirmada#firma-form"
    assert r["previa confirmar"]["destino"] == "/2/firma?estado=confirmada#firma-form"
    for caso in ("puente firmar", "puente confirmar", "puente previa firmar", "puente previa confirmar"):
        assert r[caso]["estado"] == 503 and r[caso]["haciaGoogle"] == [], caso
        assert "cerrad" not in r[caso]["cuerpo"] and "410" not in r[caso]["cuerpo"], caso
    for caso in ("puente firmar", "puente previa firmar"):  # lo lee el guion del formulario y lo muestra bajo el botón
        assert json.loads(r[caso]["cuerpo"]) == {"error": AVISO_FIRMAS} and r[caso]["tipo"].startswith("application/json"), caso
    for caso in ("puente confirmar", "puente previa confirmar"):  # llega como formulario corriente: texto legible
        assert r[caso]["cuerpo"] == AVISO_FIRMAS and r[caso]["tipo"] == "text/plain; charset=utf-8", caso
    assert r["puente leer"]["estado"] == 404  # nada que leer: el número de firmas no se publica
    assert (r["puente pagina"]["estado"], r["puente pagina"]["cuerpo"]) == (200, "pagina estatica")


def test_los_guiones_que_arman_la_copia_estatica_funcionan_con_la_peticion_abierta(tmp_path):
    """armar.py y armar_previa.py exigían que /firma respondiera 410 y se caían con la petición abierta (el primero,
    después de borrar lo ya armado). Ahora arman la página de la petición como una más: con su formulario y, en la
    de confirmar, su botón. La copia puente (dist/, que solo se sirve sin el servidor de Google Cloud) no puede
    recibir firmas: sus dos páginas lo dicen arriba, antes de que la persona escriba nada, con el mismo texto con
    que responde el Worker si igual se envía. La vista previa (dist/2) no lleva ese aviso: sus firmas llegan al
    servidor oficial."""
    destino = tmp_path / "dist"
    entorno = dict(os.environ, PYTHON_DOTENV_DISABLED="1", PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    for guion in ("armar.py", "armar_previa.py"):  # en ese orden, como al publicar
        r = subprocess.run([sys.executable, "-B", str(CLOUDFLARE / guion), str(destino)], cwd=RAIZ, env=entorno,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
                           stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        assert r.returncode == 0, (guion, r.stderr[-2000:])
        assert r.stdout.strip().startswith("Listo: "), (guion, r.stdout)
    firma = (destino / "firma.html").read_text(encoding="utf-8")
    assert '<form class="firma-form" id="firma-form" method="post" action="/api/firmas" novalidate>' in firma
    assert 'name="comentario"' in firma and "/static/estatico.js" in firma
    confirmar = (destino / "firma" / "confirmar.html").read_text(encoding="utf-8")
    assert '<form method="post" action="/api/firmas/confirmar">' in confirmar and 'name="t" value=""' in confirmar
    previa = (destino / "2" / "firma.html").read_text(encoding="utf-8")
    assert 'id="firma-form" method="post" action="/2/api/firmas"' in previa and "Vista previa de la versión nueva" in previa
    assert "'/2/api/firmas'" in (destino / "2" / "static" / "js" / "sitio.js").read_text(encoding="utf-8")
    for pagina in (firma, confirmar, previa):
        for frase in ("Esta página ya no existe", "La petición está cerrada", "Ya no recibimos firmas", 'http-equiv="refresh"'):
            assert frase not in pagina, frase
    # sin analítica en la copia, y el service worker que se publica es el que no guarda el enlace del correo
    assert "data-ga4" not in firma + confirmar + previa
    assert (destino / "sw.js").read_text(encoding="utf-8") == SW.read_text(encoding="utf-8")
    # el aviso de la copia puente: uno por página, con el texto del Worker, encima de los campos y del botón
    for pagina, primero_del_formulario in ((firma, 'name="nombre"'), (confirmar, 'name="t"')):
        (aviso,) = re.findall(r'<p class="aviso-pronto" role="note">(.*?)</p>', pagina)
        assert re.sub(r"<[^>]+>", "", aviso) == AVISO_FIRMAS
        assert '<a href="https://wa.me/56990014371">+56 9 9001 4371</a>' in aviso
        assert pagina.index('class="aviso-pronto"') < pagina.index(primero_del_formulario)
    assert firma.index('class="aviso-pronto"') > firma.index('id="firma-form"')  # dentro del formulario, arriba
    assert "aviso-pronto" not in previa and "no puede recibir ni confirmar firmas" not in previa
    assert ".aviso-pronto{" in (destino / "static" / "css" / "landing.css").read_text(encoding="utf-8")


# ================================================================ 13. la política de privacidad

def test_la_politica_de_privacidad_lleva_la_fecha_del_ultimo_cambio(cliente):
    html = cliente.get("/privacidad/").text
    assert '<p class="meta">KickoffIVA · Última actualización: 24 de noviembre de 2026</p>' in html
    assert html.count("Última actualización") == 1 and "9 de noviembre de 2026" not in html


# ================================================================ 14. el tiempo de respuesta

def test_toda_respuesta_201_o_503_tarda_lo_mismo_se_envie_un_correo_o_no(cliente, correos, monkeypatch):
    """Llamar al proveedor de correo toma cientos de milisegundos y no llamarlo, decenas: sin un piso, el tiempo de
    respuesta diría si salió un correo y, con eso, si el RUT ya tenía firma. Toda respuesta 201 o 503 sale recién
    cumplido el piso, contado desde que llegó la solicitud (no se suma después del envío). Los 422 no esperan:
    dependen solo de lo que se escribió. La espera no ocupa un hilo del servidor.

    Aquí el piso es de 0,5 segundos y el envío de mentira tarda 0,2 (en el código, el piso es de 1,5 segundos)."""
    assert re.search(r"^PISO_RESPUESTA_SEG = (.+)$", inspect.getsource(rf), re.M).group(1) == "1.5"
    assert inspect.iscoroutinefunction(rf.firmar) and "await asyncio.sleep(falta)" in inspect.getsource(rf.firmar)
    assert "time.sleep" not in inspect.getsource(rf)
    piso, envio = 0.5, 0.2
    monkeypatch.setattr(rf, "PISO_RESPUESTA_SEG", piso)

    def lento(para, asunto, texto, remitente=None):
        time.sleep(envio)
        correos.append((para, asunto, texto))

    monkeypatch.setattr(modcorreo, "enviar", lento)

    def medir(datos):
        inicio = time.monotonic()
        r = cliente.post("/api/firmas", json=datos)
        return r.status_code, time.monotonic() - inicio

    tiempos = {"RUT nuevo (sale un correo)": medir(_firma(180))}
    tiempos["el mismo RUT al tiro (no sale nada)"] = medir(_firma(180))
    _envejecer(_rut(180), timedelta(minutes=11))
    tiempos["pendiente, otro correo (no sale nada)"] = medir(_firma(180, email="otro180@example.com"))
    tiempos["campo trampa lleno"] = medir(_firma(181, comentario="x"))
    with monkeypatch.context() as m:
        m.setattr(modcorreo, "enviar",
                  lambda para, asunto, texto, remitente=None: (_ for _ in ()).throw(modcorreo.CorreoNoEnviado("Resend 422")))
        tiempos["el proveedor rechaza esa dirección (no sale nada)"] = medir(_firma(185))
    with monkeypatch.context() as m:
        m.setattr(modcorreo, "enviar", lambda para, asunto, texto, remitente=None: (_ for _ in ()).throw(RuntimeError("caído")))
        tiempos["el correo no sale (503)"] = medir(_firma(182))
    tiempos["pausa del correo (503)"] = medir(_firma(183))
    assert len(correos) == 1
    for caso, (estado, segundos) in tiempos.items():
        assert estado == (503 if "503" in caso else 201), caso
        assert segundos >= piso, (caso, segundos)
    con_envio, sin_envio = tiempos["RUT nuevo (sale un correo)"][1], tiempos["el mismo RUT al tiro (no sale nada)"][1]
    assert con_envio < piso + envio and abs(con_envio - sin_envio) < 0.15, (con_envio, sin_envio)
    # un 422 responde al tiro
    estado, segundos = medir(_firma(184, region="Marte"))
    assert estado == 422 and segundos < piso, segundos


# ================================================================ 15. si el correo no llega, y el enlace que ya no sirve
# Textos aprobados por el dueño el 26-11-2026 (TEXTOS-PARA-APROBAR.md): B5, la ayuda bajo «Compartir por WhatsApp»
# después de firmar, y B6, el aviso de arriba del formulario cuando el enlace del correo ya no sirve. Los dos son
# fijos: no dependen de la conexión con el SII.

def _al_cargar(html: str, id_: str) -> dict:
    """La etiqueta con ese id en la página (tiene que haber una sola): su nombre y si viene oculta."""
    (m,) = re.finditer(rf'<([a-z0-9]+) [^>]*\bid="{id_}"[^>]*>', html)
    return {"tag": m.group(1).upper(), "oculto": bool(re.search(r"\shidden(?=[\s>])", m.group(0)))}


def _entre_marcas(texto: str, desde: str, hasta: str) -> str:
    (_, resto) = texto.split(desde, 1)
    return resto.split(hasta, 1)[0]


def test_la_ayuda_si_no_llega_el_correo_va_oculta_bajo_compartir_y_su_enlace_no_lleva_datos(cliente, monkeypatch):
    """B5: debajo de «Compartir por WhatsApp» (y antes de «¿Y tu situación con el SII?») va «¿No te llegó en 10
    minutos? Escríbenos por WhatsApp y te ayudamos.», oculto al cargar. El enlace va solo en «Escríbenos por WhatsApp»,
    al número del equipo (wa_humano, el mismo de la portada) y con un mensaje fijo: sin RUT ni correo en la dirección.
    Los 10 minutos son los de REENVIO_MIN: antes de eso, volver a firmar no manda otro correo."""
    from urllib.parse import parse_qs, urlsplit

    from app.rutas import paginas

    assert rf.REENVIO_MIN == timedelta(minutes=10)
    # en producción el número del equipo es el de la especificación: ahí el enlace queda letra por letra
    produccion = (RAIZ / "deploy" / "env-produccion.yaml").read_text(encoding="utf-8")
    assert re.findall(r'^KICKOFF_WHATSAPP_HUMANO: "(\d+)"', produccion, re.M) == ["56990014371"]
    monkeypatch.setitem(paginas.plantillas.env.globals, "wa_humano", "56990014371")
    html = cliente.get("/firma").text
    (parrafo,) = re.findall(r'<p class="fine" id="ok-ayuda" hidden>(.*?)</p>', html)
    assert re.sub(r"<[^>]+>", "", parrafo) == AYUDA_TEXTO
    assert parrafo == ('¿No te llegó en 10 minutos? <a href="' + AYUDA_ENLACE + '" rel="noopener" target="_blank">'
                       'Escríbenos por WhatsApp</a> y te ayudamos.')
    # dónde va: dentro de la caja de después de firmar, entre «Compartir por WhatsApp» y la invitación a la revisión
    caja = _entre_marcas(html, '<div id="firma-ok" hidden>', "</form>")
    assert caja.index('id="share-wa"') < caja.index('id="ok-ayuda"') < caja.index('class="invita-revision"')
    # el enlace: wa.me al número del equipo, con un solo dato (el mensaje fijo), sin RUT, correo ni nada de la persona
    partes = urlsplit(AYUDA_ENLACE)
    assert (partes.scheme, partes.netloc, partes.path, partes.fragment) == ("https", "wa.me", "/56990014371", "")
    assert parse_qs(partes.query) == {"text": [AYUDA_MENSAJE]}
    assert "@" not in AYUDA_ENLACE and not re.search(r"\d", AYUDA_MENSAJE) and "{" not in parrafo
    # la página es la misma venga lo que venga en la dirección (el párrafo nunca lleva datos de quien firmó)
    for consulta in ({"estado": "confirmada"}, {"estado": "invalida"}, {"ref": "whatsapp"},
                     {"rut": _rut(190), "email": "persona190@example.com"}):
        assert cliente.get("/firma", params=consulta).text == html, consulta
    # sigue al número del equipo que esté configurado, como los demás enlaces que usan wa_humano
    monkeypatch.setitem(paginas.plantillas.env.globals, "wa_humano", "56900000000")
    otro = cliente.get("/firma").text
    assert AYUDA_ENLACE.replace("56990014371", "56900000000") in otro and AYUDA_ENLACE not in otro
    # el guion solo lo muestra: no le cambia el enlace ni le agrega datos
    guion = (RAIZ / "static" / "js" / "sitio.js").read_text(encoding="utf-8")
    assert guion.count("ok-ayuda") == 1 and "ayuda.href" not in guion and "ayuda.textContent" not in guion


def test_el_guion_muestra_la_ayuda_solo_al_firmar_y_nunca_al_confirmar():
    """Sobre el texto del guion (sin Node queda esta): el párrafo se muestra justo después de mostrarOk() de la
    respuesta 201, dentro del try; la rama de ?estado=confirmada no lo toca."""
    guion = (RAIZ / "static" / "js" / "sitio.js").read_text(encoding="utf-8")
    bloque = guion.split("// ---------- formulario de la petición ----------")[1].split("// ---------- diagnóstico ----------")[0]
    exito = bloque.split("if (!r.ok) {", 1)[1].split("} catch (err) {", 1)[0]  # el error devuelve antes; luego, el 201
    assert exito.count("mostrarOk();") == 1 and exito.index("return;") < exito.index("mostrarOk();")
    tras_ok = exito.split("mostrarOk();", 1)[1]
    assert "const ayuda = $('ok-ayuda'); if (ayuda) ayuda.hidden = false;" in tras_ok
    confirmada = bloque.split("if (estado === 'confirmada')", 1)[1].split("else if (estado === 'invalida')", 1)[0]
    assert "ayuda" not in confirmada and "mostrarOk('Firma confirmada'" in confirmada
    assert "ayuda" not in bloque.split("function mostrarOk(", 1)[1].split("form.addEventListener('submit'", 1)[0]


# Carga static/js/sitio.js con una página de mentira (solo las etiquetas que usa el formulario de la petición, con el
# nombre y el «hidden» que traen en /firma) y una API de mentira. Uso: node firma_prueba.cjs RUTA_DE_SITIO.JS DATOS.JSON
# (datos: {pagina: {id: {tag, oculto}}, mirar: [ids], casos: [{caso, busqueda, firmar, respuesta}, …]})
GUION_FIRMA = r"""
const fs = require('fs');
const vm = require('vm');
const fuente = fs.readFileSync(process.argv[2], 'utf8');
const { pagina, mirar, casos } = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
(async () => {
  const salida = [];
  for (const caso of casos) {
    let foco = null;
    class Elemento {
      constructor(id = '', tag = 'DIV', oculto = false) {
        this.id = id; this.tagName = tag; this.hidden = oculto; this.value = ''; this.checked = false;
        this.textContent = ''; this.className = ''; this.disabled = false; this.tabIndex = 0;
        this.atributos = {}; this.hijos = []; this.escuchas = {};
        const clases = new Set();
        this.classList = { add: c => clases.add(c), remove: c => clases.delete(c),
                           toggle: (c, si) => ((si === undefined ? !clases.has(c) : si) ? clases.add(c) : clases.delete(c)) };
      }
      addEventListener(tipo, fn) { (this.escuchas[tipo] = this.escuchas[tipo] || []).push(fn); }
      setAttribute(k, v) { this.atributos[k] = String(v); }
      getAttribute(k) { return k in this.atributos ? this.atributos[k] : null; }
      removeAttribute(k) { delete this.atributos[k]; }
      focus() { foco = this; }
      prepend(...n) { this.hijos.unshift(...n); }
      append(...n) { this.hijos.push(...n); }
      get parentElement() { const yo = this; return { querySelector: () => (yo.err = yo.err || new Elemento('', 'SMALL')) }; }
      closest() { return (this.caja = this.caja || new Elemento('', 'LABEL')); }
      querySelector() { return (this.boton = this.boton || new Elemento('', 'BUTTON')); }
    }
    const porId = {};
    for (const [id, d] of Object.entries(pagina)) porId[id] = new Elemento(id, d.tag, d.oculto);
    const form = porId['firma-form'];
    Object.assign(form, { nombre: porId['f-nombre'], rut: porId['f-rut'], region: porId['f-region'], email: porId['f-email'],
                          adhesion: new Elemento('', 'INPUT'), privacidad: new Elemento('', 'INPUT'),
                          revisar_caso: new Elemento('', 'INPUT'), noticias: new Elemento('', 'INPUT'),
                          elements: { comentario: new Elemento('', 'INPUT') } });
    const pedidos = [];
    let direccion = null;
    const contexto = {
      document: { getElementById: id => porId[id] || null, querySelector: () => null, querySelectorAll: () => [],
                  createElement: tag => new Elemento('', tag.toUpperCase()), addEventListener: () => {},
                  body: { dataset: {} }, head: { append: () => {} } },
      window: { addEventListener: () => {}, matchMedia: () => ({ matches: false }), innerWidth: 1280 },
      navigator: { userAgent: 'prueba' },
      location: { search: caso.busqueda, pathname: '/firma', hash: '#firma-form', protocol: 'https:', hostname: 'www.kickoffiva.cl' },
      history: { replaceState: (e, t, url) => { direccion = url; } },
      fetch: async url => {
        pedidos.push(url);
        if (!caso.respuesta) throw new TypeError('Failed to fetch');
        const { estado, cuerpo } = caso.respuesta;
        return { ok: estado >= 200 && estado < 300, status: estado, json: async () => cuerpo };
      },
      URLSearchParams,
    };
    vm.createContext(contexto);
    vm.runInContext(fuente, contexto);
    if (caso.firmar) {
      porId['f-nombre'].value = 'Ana Pérez Soto'; porId['f-rut'].value = caso.firmar; porId['f-region'].value = 'Ñuble';
      porId['f-email'].value = 'persona@example.com'; form.adhesion.checked = true; form.privacidad.checked = true;
      for (const fn of form.escuchas.submit) await fn({ preventDefault() {} });
    }
    const aviso = porId['firma-campos'].hijos[0];
    salida.push({
      caso: caso.caso, visibles: Object.fromEntries(mirar.map(id => [id, !porId[id].hidden])),
      foco: foco ? foco.id : null, titulo: porId['ok-titulo'].textContent, error: porId['err-chk'].textContent,
      pedidos, direccion,
      aviso: aviso ? { id: aviso.id, clase: aviso.className, rol: aviso.getAttribute('role'), tabIndex: aviso.tabIndex,
                       textos: aviso.hijos.map(h => h.textContent) } : null,
    });
  }
  console.log(JSON.stringify(salida));
})();
"""


@con_node
def test_el_guion_de_verdad_muestra_la_ayuda_solo_tras_firmar_y_avisa_del_enlace_que_ya_no_sirve(cliente, tmp_path):
    """static/js/sitio.js de verdad sobre las etiquetas de /firma (con su «hidden» de la plantilla). B5: la ayuda
    aparece solo cuando la firma se registra (201); no con ?estado=confirmada, ni con un error del servidor, ni sin
    red. B6: con ?estado=invalida el formulario queda a la vista con el aviso arriba, con sus tres frases nuevas,
    role=alert y el foco puesto en él."""
    html = cliente.get("/firma").text
    ids = ("firma-form", "f-nombre", "f-rut", "f-region", "f-email", "err-chk", "firma-campos", "firma-ok",
           "ok-eyebrow", "ok-titulo", "ok-texto", "ok-ayuda")
    pagina = {id_: _al_cargar(html, id_) for id_ in ids}
    mirar = ["firma-campos", "firma-ok", "ok-ayuda"]
    assert {id_: pagina[id_]["oculto"] for id_ in mirar} == {"firma-campos": False, "firma-ok": True, "ok-ayuda": True}
    assert pagina["f-region"]["tag"] == "SELECT" and pagina["firma-form"]["tag"] == "FORM"
    caido = "No pudimos enviarte el correo. Intenta de nuevo en unos minutos."
    casos = [
        {"caso": "firma registrada", "busqueda": "", "firmar": _rut(190), "respuesta": {"estado": 201, "cuerpo": PENDIENTE}},
        {"caso": "correo caído", "busqueda": "", "firmar": _rut(191), "respuesta": {"estado": 503, "cuerpo": {"error": caido}}},
        {"caso": "sin red", "busqueda": "", "firmar": _rut(192), "respuesta": None},
        {"caso": "confirmada", "busqueda": "?estado=confirmada", "firmar": None, "respuesta": None},
        {"caso": "invalida", "busqueda": "?estado=invalida&ref=whatsapp", "firmar": None, "respuesta": None},
    ]
    datos = {"pagina": pagina, "mirar": mirar, "casos": casos}
    r = {x["caso"]: x for x in _node(GUION_FIRMA, "firma_prueba.cjs", tmp_path, RAIZ / "static" / "js" / "sitio.js", datos)}
    assert len(r) == len(casos)
    # B5: tras firmar, la caja de «Revisa tu correo» con la ayuda a la vista; el foco va al título, como antes
    firmada = r["firma registrada"]
    assert firmada["visibles"] == {"firma-campos": False, "firma-ok": True, "ok-ayuda": True}
    assert firmada["foco"] == "ok-titulo" and firmada["pedidos"] == ["/api/firmas"] and firmada["error"] == ""
    # sin firma registrada, nada de ayuda: el formulario sigue a la vista con el error bajo el botón
    assert r["correo caído"]["visibles"] == {"firma-campos": True, "firma-ok": False, "ok-ayuda": False}
    assert r["correo caído"]["error"] == caido
    assert r["sin red"]["visibles"] == {"firma-campos": True, "firma-ok": False, "ok-ayuda": False}
    assert r["sin red"]["error"] == "No pudimos registrar tu firma. Revisa tu conexión e intenta de nuevo."
    # al volver de confirmar: «Ya cuentas. Gracias.» sin la ayuda (el correo ya llegó)
    confirmada = r["confirmada"]
    assert confirmada["visibles"] == {"firma-campos": False, "firma-ok": True, "ok-ayuda": False}
    assert confirmada["titulo"] == "Ya cuentas. Gracias." and confirmada["foco"] == "ok-titulo"
    assert confirmada["pedidos"] == [] and confirmada["direccion"] == "/firma#firma-form"
    # B6: el aviso arriba de los campos, que siguen a la vista; alerta con foco; el resto de la dirección se conserva
    invalida = r["invalida"]
    assert invalida["visibles"] == {"firma-campos": True, "firma-ok": False, "ok-ayuda": False}
    assert invalida["aviso"] == {"id": "firma-aviso", "clase": "firma-aviso", "rol": "alert", "tabIndex": -1,
                                 "textos": list(AVISO_INVALIDA)}
    assert invalida["foco"] == "firma-aviso" and invalida["direccion"] == "/firma?ref=whatsapp#firma-form"
    assert all(r[c]["aviso"] is None for c in r if c != "invalida")
