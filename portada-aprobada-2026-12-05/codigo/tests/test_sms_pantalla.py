"""El paso del SMS en la pantalla Mi IVA: antes de guardar la clave del SII se confirma un código que llega al celular.

El servidor ya lo exigía (PUT /api/empresa/sii responde 403 sin ese paso; sus pruebas están en
tests/test_base_datos_2_0.py), pero la pantalla mandaba la clave directo. Aquí se fija lo que une a la pantalla con
el servidor, para que un cambio en uno no rompa a la otra en silencio:

  1. el servidor: dos confirmaciones en la misma sesión, lo que la pantalla pregunta antes de pedir nada
     (GET /api/sii/verificacion-sms), el dato `hayCodigo` de los rechazos (para no pedir otro SMS a ciegas), el
     código equivocado que no cierra la sesión y la regla de «la cuenta tiene celular»;
  2. la pantalla por su texto: plantilla, guion y CSS;
  3. el guion de verdad (si hay Node en la máquina), sobre una página de mentira con la misma forma de la servida;
  4. el arranque local que muestra el código de prueba en la ventana (tests/servidor_local_sms.py).

Datos inventados: RUT de ejemplo, correos @example.com y un celular de ejemplo.
"""

import functools
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import uuid
from dataclasses import replace
from datetime import timedelta
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app import claves_sii
from app.db import sesion
from app.miva import acceso_celular, cuentas, verificacion_sms
from app.modelos import CodigoAcceso, Empresa, Usuario
from tests.ayuda_sms import CELULAR_PRUEBA, envejecer_codigos, vencer_paso, verificar_sms

RAIZ = Path(__file__).resolve().parent.parent
GUION = (RAIZ / "static" / "js" / "mi-iva.js").read_text(encoding="utf-8")
PLANTILLA = (RAIZ / "templates" / "mi-iva.html").read_text(encoding="utf-8")
CSS = (RAIZ / "static" / "css" / "landing.css").read_text(encoding="utf-8")
RUT_SII, CLAVE = "12.345.678-5", "ClaveInventada1"

# Textos del servidor que la pantalla muestra tal cual
MALO = "El código no es correcto o ya venció. Revisa el último que te llegó o pide otro."
RECIEN = "Te acabamos de enviar un código. Espera un minuto para pedir otro."
TOPE = "Ya te enviamos varios códigos. Espera una hora e inténtalo de nuevo."
SEGUIDAS = "Demasiadas solicitudes seguidas. Espera unos minutos."
# (B12, 26-11-2026: «por WhatsApp» o «por mensaje de texto (SMS)» según el canal; en pruebas, el simulado = SMS)
FALTA = "Antes de guardar tu clave del SII, confirma el código que te enviamos por mensaje de texto (SMS)."
FALTA_CELULAR = "Escribe tu celular para recibir el código por mensaje de texto (SMS)."
# Textos que escribe la pantalla (cuenta con un celular terminado en 4321)
AVISO_PLANTILLA = "Te mandamos un código de 6 números por mensaje de texto (SMS) a tu celular."
AVISO_CON = "Te mandamos un código de 6 números por mensaje de texto (SMS) al celular terminado en 4321."
AVISO_SIN = "Escribe tu celular y te mandamos un código de 6 números por mensaje de texto (SMS)."
ENVIADO = ("Te enviamos un código por mensaje de texto (SMS) al celular terminado en 4321. Puede tardar un minuto en "
           "llegar. Escríbelo aquí.")
OTRO = "Te enviamos otro código por mensaje de texto (SMS) al celular terminado en 4321. Usa el último que te llegó."
YA = ("Ya te enviamos un código por mensaje de texto (SMS) al celular terminado en 4321. Escribe aquí el último que "
      "te llegó.")
NO_SIRVE = "Ese código ya no sirve. Aprieta «Enviarme otro código» y te mandamos uno nuevo."
OTRA_VEZ = "Pasó mucho rato. Por seguridad, confirma tu celular de nuevo y vuelve a escribir tu clave."
CELULAR_MALO = "Revisa tu celular: debe ser un número chileno, por ejemplo +56 9 1234 5678."
SESION_CERRADA = "Tu sesión se cerró por seguridad. Vuelve a ingresar."
SIN_ESCONDER = (["Mostrar", "false"], "password")  # el botón y el campo de la clave, de vuelta a oculto


@pytest.fixture(autouse=True)
def sin_limites():
    from app.rutas import miva as rutas_miva
    for limite in (rutas_miva._limite_registro, rutas_miva._limite_login, rutas_miva._limite_sms,
                   rutas_miva._limite_sms_verificar):
        limite._marcas.clear()


def _registrar(cliente, monkeypatch, telefono: str = ""):
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    r = cliente.post("/api/auth/register", json={
        "nombre": "Rosa Díaz", "email": f"sms-{uuid.uuid4().hex[:8]}@example.com", "password": "clave-segura-1",
        "telefono": telefono, "consentimiento": {"terminos": True},
        "empresa": {"nombre": "Almacén Rosa SpA", "rut": "76.086.428-5"}})
    assert r.status_code == 201, r.text
    return cliente, r.json()["empresa"]["id"], r.json()["user"]["id"]


@pytest.fixture()
def cuenta(cliente, monkeypatch):
    """Cuenta sin celular anotado: (cliente con sesión, id de la empresa, id de la cuenta)."""
    return _registrar(cliente, monkeypatch)


@pytest.fixture()
def cuenta_con_celular(cliente, monkeypatch):
    """Cuenta que anotó su celular al registrarse (terminado en 4321)."""
    return _registrar(cliente, monkeypatch, CELULAR_PRUEBA)


def _pedir(c, telefono: str = ""):
    return c.post("/api/sii/verificacion-sms", json={"telefono": telefono})


def _confirmar(c, codigo: str, telefono: str = ""):
    return c.post("/api/sii/verificacion-sms/confirmar", json={"codigo": codigo, "telefono": telefono})


def _estado(c) -> dict:
    r = c.get("/api/sii/verificacion-sms")
    assert r.status_code == 200, r.text
    return r.json()


def _guardar(c, clave: str = CLAVE):
    return c.put("/api/empresa/sii", json={"rutSii": RUT_SII, "claveSii": clave})


def _enviados() -> int:
    return len(verificacion_sms._simulado.enviados)


# ================================================================ 1. el servidor

def test_dos_confirmaciones_en_la_misma_sesion(cuenta):
    """El caso que dejaba atrapada a la persona: confirma, pasan más de 10 minutos, confirma de nuevo en la misma
    sesión y la clave se guarda. Antes `paso_vigente` miraba una sola fila, sin orden ni fecha: podía salir la
    confirmación vencida y el servidor respondía 403 justo después de confirmar."""
    c, _, uid = cuenta
    verificar_sms(c)
    assert _guardar(c).status_code == 200
    vencer_paso(c)  # pasan más de 10 minutos
    assert _guardar(c, "OtraClaveInventada2").status_code == 403
    envejecer_codigos(uid)  # y más de un minuto desde el código anterior
    verificar_sms(c)  # segunda confirmación, misma sesión
    assert _guardar(c, "OtraClaveInventada2").status_code == 200
    assert _estado(c)["vigente"] is True
    # un solo paso por sesión: la confirmación anterior dejó de contar
    huella = verificacion_sms._huella_paso(c.cookies.get(cuentas.COOKIE))
    with sesion() as s:
        assert len(list(s.scalars(select(CodigoAcceso.id).where(CodigoAcceso.registro_hash == huella)))) == 1


def test_dos_confirmaciones_seguidas_dejan_un_solo_paso(cuenta):
    c, _, uid = cuenta
    verificar_sms(c)
    envejecer_codigos(uid)
    verificar_sms(c)  # sin que venza la primera
    huella = verificacion_sms._huella_paso(c.cookies.get(cuentas.COOKIE))
    with sesion() as s:
        assert len(list(s.scalars(select(CodigoAcceso.id).where(CodigoAcceso.registro_hash == huella)))) == 1
    assert _guardar(c).status_code == 200


def test_paso_vigente_mira_todas_las_confirmaciones_de_la_sesion(cuenta):
    """Filas guardadas antes del arreglo, o dos confirmaciones al mismo tiempo: quedan varias filas con la huella de
    la sesión. Basta una vigente, salga en el orden que salga; con todas vencidas, no hay paso."""
    c, _, _ = cuenta
    token = c.cookies.get(cuentas.COOKIE)
    huella, ahora = verificacion_sms._huella_paso(token), verificacion_sms.base.ahora()

    def confirmacion(vence):
        return CodigoAcceso(telefono_hash=uuid.uuid4().hex, codigo_hash=uuid.uuid4().hex, registro_hash=huella,
                            intentos=1, usado=True, vence=vence, creado=ahora)

    with sesion() as s:
        s.add(confirmacion(ahora - timedelta(minutes=30)))  # la vencida primero: era la que la base entregaba
        s.flush()
        s.add(confirmacion(ahora + timedelta(minutes=5)))
        s.flush()
        s.add(confirmacion(ahora - timedelta(minutes=1)))
    with sesion() as s:
        assert verificacion_sms.paso_vigente(s, token) is True
        assert 0 < verificacion_sms.segundos_del_paso(s, token) <= 300  # cuenta la que vence más tarde
    assert _guardar(c).status_code == 200
    with sesion() as s:
        s.execute(update(CodigoAcceso).where(CodigoAcceso.registro_hash == huella)
                  .values(vence=verificacion_sms.base.ahora() - timedelta(seconds=1)))
    with sesion() as s:
        assert verificacion_sms.paso_vigente(s, token) is False and verificacion_sms.segundos_del_paso(s, token) == 0
        assert verificacion_sms.paso_vigente(s, None) is False and verificacion_sms.paso_vigente(s, "") is False
    assert _guardar(c).status_code == 403


def test_lo_que_la_pantalla_pregunta_antes_de_pedir_nada(cuenta):
    """GET /api/sii/verificacion-sms: solo lectura, sin el número ni el código, y no envía nada."""
    c, _, _ = cuenta
    assert TestClient(c.app).get("/api/sii/verificacion-sms").status_code == 401  # sin sesión
    antes = _enviados()
    r = c.get("/api/sii/verificacion-sms")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert r.json() == {"disponible": True, "canal": "sms", "tieneCelular": False, "hayCodigo": False,
                        "vigente": False, "segundos": 0}
    assert _enviados() == antes
    verificar_sms(c)  # con el número que escribe ahora: queda como el celular de su cuenta
    e = _estado(c)
    assert (e["tieneCelular"], e["hayCodigo"], e["vigente"]) == (True, False, True) and 580 <= e["segundos"] <= 600
    assert set(e) == {"disponible", "canal", "tieneCelular", "hayCodigo", "vigente", "segundos"}
    vencer_paso(c)
    e = _estado(c)
    assert (e["vigente"], e["segundos"]) == (False, 0)


def test_el_recorrido_de_una_cuenta_con_celular(cuenta_con_celular):
    """Lo mismo que hace la pantalla, paso a paso, con una cuenta que ya anotó su celular: no se escribe ningún número."""
    c, _, _ = cuenta_con_celular
    assert _estado(c) == {"disponible": True, "canal": "sms", "tieneCelular": True, "hayCodigo": False,
                          "vigente": False, "segundos": 0}
    assert c.get("/api/auth/yo").json()["user"]["telefono"].endswith("4321")  # de aquí sale «terminado en 4321»
    r = _guardar(c)
    assert r.status_code == 403 and r.json() == {"error": FALTA}
    r = _pedir(c)
    assert r.status_code == 200 and r.json() == {"enviado": True, "canal": "sms"}
    assert verificacion_sms._simulado.enviados[-1][0] == "56987654321"
    assert _estado(c)["hayCodigo"] is True  # si la página se recarga, la persona llega directo a la casilla del código
    r = _confirmar(c, verificacion_sms.ultimo_simulado())
    assert r.status_code == 200 and r.json() == {"verificado": True, "minutos": 10}
    e = _estado(c)
    assert (e["hayCodigo"], e["vigente"]) == (False, True)
    assert _guardar(c).status_code == 200


@pytest.mark.parametrize("anotado, tiene", [
    ("+56 9 1111 3333", True), ("911113333", True), ("56911113333", True),
    ("+56 2 2345 6789", False), ("+1 555 0100", False), ("no tengo", False), ("", False)])
def test_si_la_cuenta_tiene_celular_lo_decide_la_regla_del_envio(cuenta, anotado, tiene):
    """La pantalla no repite la regla por su lado: pregunta `tieneCelular`, que sale de la misma función con que el
    servidor decide a qué número va el código. Un teléfono anotado que no es un celular chileno no cuenta."""
    c, _, uid = cuenta
    with sesion() as s:
        u = s.get(Usuario, uid)
        u.sellar(u.abrir() | {"telefono": anotado})
    with sesion() as s:
        u = s.get(Usuario, uid)
        assert verificacion_sms.tiene_celular(u) is tiene
        if tiene:
            assert verificacion_sms._numero_de(u, "") == ("56911113333", False)
    assert _estado(c)["tieneCelular"] is tiene
    antes = _enviados()
    r = _pedir(c)  # sin escribir ningún número, como hace la pantalla cuando la cuenta tiene celular
    if tiene:
        assert r.status_code == 200 and verificacion_sms._simulado.enviados[-1][0] == "56911113333"
    else:
        assert r.status_code == 422 and r.json() == {"error": FALTA_CELULAR} and _enviados() == antes


def test_codigo_equivocado_no_cierra_la_sesion_y_dice_si_queda_codigo(cuenta):
    """El servidor responde 401 al código equivocado. La pantalla no puede tomarlo por «sesión cerrada»: la sesión
    sigue abierta, y la respuesta dice si queda un código que todavía sirva (hasta el quinto intento)."""
    c, _, _ = cuenta
    assert _pedir(c, CELULAR_PRUEBA).status_code == 200
    bueno = verificacion_sms.ultimo_simulado()
    malo = f"{(int(bueno) + 1) % 10**6:06d}"
    for intento in range(1, 6):
        r = _confirmar(c, malo, CELULAR_PRUEBA)
        assert r.status_code == 401 and r.json() == {"error": MALO, "hayCodigo": intento < 5}, intento
        assert c.get("/api/auth/yo").status_code == 200  # la persona sigue dentro de su cuenta
    r = _confirmar(c, bueno, CELULAR_PRUEBA)  # agotados los intentos, ni el correcto sirve
    assert r.status_code == 401 and r.json() == {"error": MALO, "hayCodigo": False}
    assert _guardar(c).status_code == 403
    # sin sesión es otro 401, el de siempre, sin el dato: así se distingue
    r = TestClient(c.app, headers={"Origin": "http://testserver"}).post(
        "/api/sii/verificacion-sms/confirmar", json={"codigo": bueno, "telefono": CELULAR_PRUEBA})
    assert r.status_code == 401 and set(r.json()) == {"error"}


def test_cuando_no_se_envia_otro_codigo_el_servidor_dice_si_queda_uno_que_sirva(cuenta):
    """Los tres 429 de pedir no significan lo mismo. Con `hayCodigo` la pantalla sabe si la persona puede escribir
    el último que le llegó o si tiene que esperar: no adivina por el texto ni pide otro SMS a ciegas."""
    from app.rutas import miva as rutas_miva
    c, _, uid = cuenta
    assert _pedir(c, CELULAR_PRUEBA).status_code == 200
    # 1. recién se envió uno: ese sirve
    antes = _enviados()
    r = _pedir(c, CELULAR_PRUEBA)
    assert r.status_code == 429 and r.json() == {"error": RECIEN, "hayCodigo": True} and _enviados() == antes
    # 2. tope de la hora (3 enviados): el último todavía sirve...
    for _ in range(2):
        envejecer_codigos(uid)
        assert _pedir(c, CELULAR_PRUEBA).status_code == 200
    envejecer_codigos(uid)
    rutas_miva._limite_sms._marcas.clear()
    antes = _enviados()
    r = _pedir(c, CELULAR_PRUEBA)
    assert r.status_code == 429 and r.json() == {"error": TOPE, "hayCodigo": True} and _enviados() == antes
    # ...hasta que vence: mismo 429, pero ya no hay nada que escribir
    envejecer_codigos(uid, vencer=True)
    r = _pedir(c, CELULAR_PRUEBA)
    assert r.status_code == 429 and r.json() == {"error": TOPE, "hayCodigo": False} and _enviados() == antes
    # ninguna respuesta repite el número ni un código
    assert "4321" not in r.text and not re.search(r"\d{6}", r.text)


def test_el_limite_por_cuenta_de_las_rutas_responde_con_el_mismo_dato(cuenta):
    from app.rutas import miva as rutas_miva
    c, _, uid = cuenta
    assert _pedir(c, CELULAR_PRUEBA).status_code == 200
    codigo, antes = verificacion_sms.ultimo_simulado(), _enviados()

    def agotar(limite):
        with pytest.raises(HTTPException):
            for _ in range(100):
                limite.revisar(f"u{uid}")

    agotar(rutas_miva._limite_sms)
    r = _pedir(c, CELULAR_PRUEBA)
    assert r.status_code == 429 and r.json() == {"error": SEGUIDAS, "hayCodigo": True} and _enviados() == antes
    agotar(rutas_miva._limite_sms_verificar)
    r = _confirmar(c, codigo, CELULAR_PRUEBA)
    assert r.status_code == 429 and r.json() == {"error": SEGUIDAS, "hayCodigo": True}
    # el código no se gastó: pasado el límite, sirve
    rutas_miva._limite_sms_verificar._marcas.clear()
    assert _confirmar(c, codigo, CELULAR_PRUEBA).status_code == 200


@pytest.mark.parametrize("canal, entorno, esperado", [
    ("simulado", "pruebas", "sms"), ("simulado", "desarrollo", "sms"), ("simulado", "produccion", ""),
    ("whatsapp", "produccion", "whatsapp"), (" WhatsApp ", "pruebas", "whatsapp"), ("ninguno", "produccion", ""),
    ("identity_platform", "produccion", ""), ("", "produccion", ""), ("otro", "pruebas", "")])
def test_el_canal_que_ve_la_pantalla(cuenta, monkeypatch, canal, entorno, esperado):
    """Sin canal de envío (como parte producción) la pantalla muestra «En preparación» en vez de un botón que
    termina en error: lo sabe por `disponible`."""
    c, _, _ = cuenta
    monkeypatch.setattr(verificacion_sms, "config", replace(verificacion_sms.config, sms_canal=canal, entorno=entorno))
    assert verificacion_sms.canal_para_pantalla() == esperado
    e = _estado(c)
    assert e["disponible"] is bool(esperado) and e["canal"] == (esperado or "sms")


def test_sin_llave_para_cifrar_la_tarjeta_queda_en_preparacion_y_no_se_gasta_un_mensaje(cuenta, monkeypatch):
    """Con el canal encendido pero sin KMS_LLAVE_SII_RSA, «Enviarme el código» terminaría en el 503 de la llave
    pública (y la persona quedaría entre dos tarjetas «En preparación»). La pantalla queda en «En preparación» y
    el servidor no envía nada aunque se llame la ruta directo."""
    c, _, uid = cuenta
    monkeypatch.setattr(verificacion_sms, "config", replace(verificacion_sms.config, sms_canal="simulado"))
    assert _estado(c)["disponible"] is True  # control: con la llave, hay paso
    monkeypatch.setattr(claves_sii, "config", replace(claves_sii.config, llaves_modo="kms", kms_llave_sii_rsa=""))
    assert claves_sii.sobre_disponible() is False
    assert _estado(c)["disponible"] is False
    antes = list(verificacion_sms._simulado.enviados)
    r = _pedir(c, CELULAR_PRUEBA)
    assert r.status_code == 503 and "todavía no está disponible" in r.json()["error"]
    assert verificacion_sms._simulado.enviados == antes
    assert not verificacion_sms.codigo_pendiente(uid, CELULAR_PRUEBA)  # ni siquiera se creó el código


def test_pedir_responde_el_canal_por_donde_salio_el_codigo(cuenta, monkeypatch):
    from kiko import whatsapp
    c, _, uid = cuenta
    assert _pedir(c, CELULAR_PRUEBA).json() == {"enviado": True, "canal": "sms"}
    monkeypatch.setattr(whatsapp, "_post", lambda cuerpo: None)
    monkeypatch.setattr(verificacion_sms, "config", replace(verificacion_sms.config, sms_canal="whatsapp"))
    envejecer_codigos(uid)
    assert _pedir(c, CELULAR_PRUEBA).json() == {"enviado": True, "canal": "whatsapp"}
    # y la pantalla lo usa: si la lectura del estado falló al cargar, no dice «SMS» cuando el código salió por WhatsApp
    pedir = _trozo("  async function pedirSms(b) {", "  $('f-sms').addEventListener('submit'")
    assert "if (r && r.canal) porWhatsApp = r.canal === 'whatsapp';" in pedir
    assert pedir.index("porWhatsApp = r.canal") < pedir.index("mostrarCodigo(enCodigo ?")


# ================================================================ 2. la pantalla por su texto

VACIOS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class _Arbol(HTMLParser):
    """La página como una lista de elementos: etiqueta, atributos, texto propio y cuál es su padre."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.nodos: list[dict] = []
        self.pila: list[int] = []

    def handle_starttag(self, tag, attrs):
        self.nodos.append({"tag": tag, "attrs": {k: "" if v is None else v for k, v in attrs},
                           "padre": self.pila[-1] if self.pila else None, "texto": ""})
        if tag not in VACIOS:
            self.pila.append(len(self.nodos) - 1)

    def handle_endtag(self, tag):
        for i in range(len(self.pila) - 1, -1, -1):
            if self.nodos[self.pila[i]]["tag"] == tag:
                del self.pila[i:]
                return

    def handle_data(self, data):
        if self.pila:
            self.nodos[self.pila[-1]]["texto"] += data


@functools.lru_cache(maxsize=1)
def _pagina() -> str:
    from app.main import app
    r = TestClient(app).get("/mi-iva")
    assert r.status_code == 200
    return r.text


@functools.lru_cache(maxsize=1)
def _nodos() -> tuple:
    arbol = _Arbol()
    arbol.feed(_pagina())
    return tuple(arbol.nodos)


def _por_id(id_: str) -> dict:
    return next(n for n in _nodos() if n["attrs"].get("id") == id_)


def _ancestros(n: dict) -> list[dict]:
    salida = []
    while n["padre"] is not None:
        n = _nodos()[n["padre"]]
        salida.append(n)
    return salida


def _dentro_de(n: dict, contenedor: dict) -> bool:
    return any(a is contenedor for a in _ancestros(n))


def _textos_del_guion(codigo: str) -> list[str]:
    """Las frases que el guion escribe en pantalla: sus textos entre comillas simples que traen espacios."""
    sin_comentarios = re.sub(r"(?m)(^|\s)//.*$", "", codigo)
    return [t for t in re.findall(r"'([^'\n]*)'", sin_comentarios) if " " in t.strip() and len(t) >= 12]


def _tarjeta_de_la_clave() -> dict:
    """La tarjeta «Escribe tu clave del SII aquí» (decisión del dueño 03-12-2026: sin Mandatario Digital en la primera
    versión, es la única tarjeta; antes se titulaba «O escribe…» por ser la segunda opción)."""
    h3 = next(n for n in _nodos() if n["tag"] == "h3" and n["texto"] == "Escribe tu clave del SII aquí")
    tarjeta = _nodos()[h3["padre"]]
    assert tarjeta["attrs"]["class"] == "sii-opcion"
    return tarjeta


def _trozo(desde: str, hasta: str) -> str:
    a, b = GUION.index(desde), GUION.index(hasta)
    assert a < b, (desde, hasta)
    return GUION[a:b]


def _trozo_sms() -> str:
    """La parte del guion del paso nuevo: el cifrado de la clave y los tres pasos."""
    return _trozo("  async function pedirLlave() {", "  $('b-borrar-sii').addEventListener(")


def test_los_tres_pasos_van_en_la_tarjeta_de_la_clave_y_solo_uno_a_la_vista():
    html, tarjeta = _pagina(), _tarjeta_de_la_clave()
    nuevos = ("f-sms", "f-scodigo", "f-sii", "err-sii", "s-sin-numero", "sii-clave-prep")
    for i in nuevos:
        assert _dentro_de(_por_id(i), tarjeta), i
    orden =[html.index(f'id="{i}"') for i in nuevos] + [html.index('id="b-cancelar-sii"')]
    assert orden == sorted(orden)
    # celular → código → RUT y clave: al cargar se ve solo el primero; la clave parte escondida
    assert [_por_id(i)["tag"] for i in ("f-sms", "f-scodigo", "f-sii")] == ["form"] * 3
    assert "hidden" not in _por_id("f-sms")["attrs"]
    for i in ("f-scodigo", "f-sii", "sii-clave-prep", "s-tel-caja", "b-sotro", "s-sin-numero"):
        assert "hidden" in _por_id(i)["attrs"], i
    for campo, paso in (("s-tel", "f-sms"), ("b-sms", "f-sms"), ("s-codigo", "f-scodigo"), ("b-scodigo", "f-scodigo"),
                        ("b-sreenviar", "f-scodigo"), ("b-sotro", "f-scodigo"), ("sii-rut", "f-sii"),
                        ("sii-clave", "f-sii"), ("b-guardar-sii", "f-sii")):
        assert _dentro_de(_por_id(campo), _por_id(paso)), campo
    # un solo lugar para los avisos de los tres pasos, fuera de los formularios (como err-mail)
    assert [n["tag"] for n in _ancestros(_por_id("err-sii"))].count("form") == 0
    assert _por_id("err-sii")["attrs"]["role"] == "alert"
    # los formularios van siempre en la página (el guion muestra uno a la vez): ninguno depende de un «if»
    assert html.count("<form") == PLANTILLA.count("<form")
    # decisión del dueño 03-12-2026: sin Mandatario Digital en la primera versión, la tarjeta ya no es «O escribe…»
    zona = PLANTILLA[PLANTILLA.index("Escribe tu clave del SII aquí"):PLANTILLA.index('id="b-cancelar-sii"')]
    assert "{%" not in zona and zona.count("<form") == 3
    # la clave conserva sus cuidados de siempre
    clave = _por_id("sii-clave")["attrs"]
    assert (clave["type"], clave["name"], clave["autocomplete"], clave["data-lpignore"]) == \
        ("password", "clave-sii-una-vez", "new-password", "true")


def test_el_paso_se_ve_igual_que_el_codigo_al_correo():
    """Mismos campos, mismos botones grandes y mismas palabras que f-mail y f-mcodigo."""
    # sin el id ni aria-describedby (que apunta al aviso de cada formulario: s-enviado, m-enviado)
    sin_id = lambda i: {k: v for k, v in _por_id(i)["attrs"].items() if k not in ("id", "aria-describedby")}  # noqa: E731
    assert sin_id("s-codigo") == sin_id("m-codigo")  # teclado de números, código que ofrece el celular, 6 dígitos
    assert sin_id("s-codigo")["autocomplete"] == "one-time-code" and sin_id("s-codigo")["class"] == "acc-codigo"
    etiqueta = lambda i: next(n["texto"] for n in _nodos() if n["tag"] == "label" and n["attrs"].get("for") == i)  # noqa: E731
    assert etiqueta("s-codigo") == etiqueta("m-codigo") == "Código de 6 números"
    assert _por_id("b-sms")["texto"] == _por_id("b-mail")["texto"] == "Enviarme el código"
    assert _por_id("b-sreenviar")["texto"] == _por_id("b-mreenviar")["texto"] == "Enviarme otro código"
    for i in ("b-sms", "b-scodigo", "b-guardar-sii"):
        assert _por_id(i)["attrs"]["class"] == "btn btn-primary btn-grande sii-btn", i
        assert _por_id(i)["attrs"]["type"] == "submit"
    for i in ("b-sotro", "b-sreenviar"):
        assert (_por_id(i)["attrs"]["class"], _por_id(i)["attrs"]["type"]) == ("link", "button")
    assert _por_id("s-tel")["attrs"]["type"] == "tel" and _por_id("s-tel")["attrs"]["autocomplete"] == "tel"
    assert _por_id("s-aviso")["texto"] == AVISO_PLANTILLA
    # el guion no busca ningún elemento del paso que la página no traiga
    ids = {n["attrs"]["id"] for n in _nodos() if "id" in n["attrs"]}
    usados = set(re.findall(r"\$\('([a-z0-9-]+)'\)", _trozo_sms()))
    assert {"f-sms", "f-scodigo", "f-sii", "s-aviso", "s-enviado", "s-codigo", "s-tel", "s-tel-caja", "b-sms",
            "b-scodigo", "b-sotro", "b-sreenviar", "s-sin-numero", "sii-clave-prep", "sii-clave-prep-que",
            "sii-clave-prep-wa", "err-sii"} <= usados
    assert usados <= ids, sorted(usados - ids)


def test_textos_simples_sin_jerga_ni_ingles():
    tarjeta = _tarjeta_de_la_clave()
    en_pantalla = " ".join(n["texto"] for n in _nodos() if _dentro_de(n, tarjeta))
    del_guion = " | ".join(_textos_del_guion(_trozo_sms()))
    assert "Te mandamos un código de 6 números por " in del_guion and "mensaje de texto (SMS)" in _trozo_sms()
    for texto in (en_pantalla, del_guion):
        # «SMS» nunca a secas: «mensaje de texto (SMS)»
        assert not re.search(r"(?<!mensaje de texto \()SMS", texto), texto
        for palabra in ("OTP", "token", "login", "password", "submit", "verificación en dos pasos", "2FA", "timeout"):
            assert palabra.lower() not in texto.lower(), palabra
    for frase in ("Primero, confirma tu celular.", "Queda guardado como el celular de tu cuenta.",
                  "Nadie de Kickoff te va a pedir este código, ni por teléfono ni por WhatsApp.",
                  "✓ Celular confirmado. Ahora escribe tu RUT y tu clave del SII.", "En preparación."):
        assert frase in en_pantalla, frase
    for frase in ("Puede tardar un minuto en llegar.", "Usa el último que te llegó.", "Ya no tengo ese número",
                  NO_SIRVE, OTRA_VEZ, CELULAR_MALO):
        assert frase in del_guion, frase


def test_un_codigo_equivocado_no_saca_a_la_persona_de_su_cuenta():
    """En api() todo 401 fuera de /api/auth/ se trata como sesión cerrada, y el código equivocado responde 401:
    la ruta de confirmar (y la de eliminar la cuenta, que tenía el mismo defecto) van aparte."""
    api = _trozo("  const SIN_SALIR_POR_401", "  // mientras se espera")
    lista = re.search(r"const SIN_SALIR_POR_401 = \[([^\]]+)\];", api).group(1)
    assert re.findall(r"'([^']+)'", lista) == ["/api/sii/verificacion-sms/confirmar", "/api/cuenta/eliminar"]
    assert "if (r.status === 401 && !ruta.startsWith('/api/auth/') && !SIN_SALIR_POR_401.includes(ruta)) {" in api
    assert "x.status = r.status; x.datos = d;" in api  # quien llama distingue 401, 403, 422 y 429 por el estado
    # solo si la sesión de verdad se cerró (se le pregunta al servidor) la persona vuelve al ingreso
    cerrada = api[api.index("async function sesionCerrada("):]
    assert "await V.sesion(true)" in cerrada and f"dejarAcceso('{SESION_CERRADA}')" in cerrada
    assert GUION.count("await sesionCerrada(x)") == 2  # al confirmar el código y al eliminar la cuenta


def test_el_guion_no_guarda_nada_en_el_navegador_ni_nombra_rutas_de_prueba():
    assert not re.search(r"localStorage|sessionStorage|document\.cookie|indexedDB", GUION)
    assert not re.search(r"\bconsole\s*\.", GUION)
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function", GUION)
    # el código de prueba no tiene por dónde salir en la pantalla
    assert not re.search(r"/api/desarrollo|/api/dev|simulado|código de prueba", GUION, re.I)
    # ni el código ni el celular viajan en la dirección: siempre en el cuerpo
    assert not re.search(r"[?&](codigo|telefono|clave)=", GUION)
    assert sorted(set(re.findall(r"/api/sii/verificacion-sms[a-z/-]*", GUION))) == \
        ["/api/sii/verificacion-sms", "/api/sii/verificacion-sms/confirmar"]
    assert "const RUTA_SMS = '/api/sii/verificacion-sms';" in GUION and "api(RUTA_SMS + '/confirmar', json('POST'," in GUION
    assert GUION.count("api('/api/empresa/sii', json('PUT', sobre))") == 1 == GUION.count("json('PUT', sobre)")


def test_la_clave_se_limpia_en_todos_los_caminos():
    trozo = _trozo_sms()
    limpiar = trozo[trozo.index("function limpiarClave()"):trozo.index("// A qué va el foco")]
    # campo vacío, de vuelta a puntos y el botón otra vez en «Mostrar» (reset() no devuelve el campo a oculto)
    assert "campo.value = ''; campo.type = 'password';" in limpiar
    assert "b.textContent = 'Mostrar'; b.setAttribute('aria-pressed', 'false');" in limpiar
    # al cifrar (resulte o no), si guardar falla, al cambiar de paso, al volver, al cargar otra empresa y al dejar la página
    assert "finally { limpiarClave(); }" in trozo
    guardar = trozo[trozo.index("$('f-sii').addEventListener('submit'"):trozo.index("// al salir de la cuenta")]
    assert "} catch (x) {\n      limpiarClave();" in guardar
    assert guardar.index("const llave = await pedirLlave();") < guardar.index("$('sii-clave').value);")  # la llave antes de tocar la clave
    # se revisa que haya algo escrito, se revisa otra vez cuando llega la llave (pudo borrarse mientras) y se lee una sola vez
    assert guardar.count("$('sii-clave').value") == 3
    revisa = "if (vuelta !== vueltaClave || $('f-sii').closest('[hidden]') || !pasoVigente() || !$('sii-clave').value) return false;"
    assert guardar.index("const llave = await pedirLlave();") < guardar.index(revisa) < guardar.index("$('sii-clave').value);")
    assert "vueltaClave += 1;" in limpiar  # cada vez que se borra la clave, se nota
    assert "if (!rutSii || !claveSii) throw new Error(" in trozo  # nunca se arma un sobre sin clave
    assert "if (id !== 'f-sii') limpiarClave();" in trozo
    assert "function prepararSms() {\n    limpiarClave();" in trozo
    assert "window.addEventListener('pagehide', () => { limpiarClave(); $('s-codigo').value = ''; });" in trozo
    assert "finally { sobre.fill(0); }" in trozo  # los bytes sin cifrar no quedan en memoria
    cargar = _trozo("  async function cargar() {", "  // Enlace del menú")
    assert "PASOS_SMS.forEach(f => $(f).reset()); limpiarClave();" in cargar
    volver = _trozo("  $('b-cancelar-sii').addEventListener(", "  $('b-sii-arreglar').addEventListener(")
    assert "prepararSms();" in volver
    # el foco nunca va a un campo escondido: se revisa justo antes de moverlo
    assert "if (!el || el.closest('[hidden]')) return;" in trozo
    elegir = _trozo("  const abrirElegir = foco => {", "  $('b-conectar').addEventListener(")
    assert "if (foco === 'sii-clave') foco = focoSms();" in elegir and "!$(foco).closest('[hidden]')" in elegir


def test_el_sondeo_del_pendiente_no_cierra_la_tarjeta_de_conectarse():
    """Con la conexión «pendiente», la pantalla vuelve a preguntar cada 20 a 60 segundos. Si la persona abrió «Cambiar
    conexión» (pide el SMS, escribe el código o la clave), repintar le cerraría la tarjeta a mitad del trámite y
    podría descartar en silencio un «Guardar y conectar». La revisión se salta (y se reprograma) mientras la tarjeta
    está abierta, también si la abrió mientras llegaba la respuesta. Si la tarjeta se cerró mientras llegaba la llave,
    la clave no queda escrita en el campo escondido."""
    pintar = _trozo("  async function pintarSii(datos) {", "  // El mandatario tiene RUT cargado")
    revisar = pintar.split("const revisar = async () => {", 1)[1].split("\n        };\n", 1)[0]
    abierta = "if (document.hidden || !$('sii-elegir').hidden) { vigilancia = setTimeout(revisar, espera); return; }"
    despues = "if (!$('sii-elegir').hidden) { vigilancia = setTimeout(revisar, espera); return; }"
    pedido = "const datos = await (await api('/api/sii/estado')).json();"
    assert revisar.index(abierta) < revisar.index(pedido) < revisar.index(despues) < revisar.index("await pintarSii(datos);")
    assert "pintarSii().catch" not in revisar  # ya no repinta sin mirar la tarjeta
    guardar = _trozo("  $('f-sii').addEventListener('submit'", "  // al salir de la cuenta")
    sin_guardar = guardar.split("if (!guardado) {", 1)[1].split("return;", 1)[0]
    assert "else limpiarClave();" in sin_guardar


def test_volver_sube_la_pantalla_al_comienzo_del_panel():
    """«← Volver» está al final de la lista larga de «Elige cómo conectarte»: al achicarse el panel, la pantalla sube a
    su comienzo (como al guardar la clave), después de que pintarSii cambió la vista."""
    volver = _trozo("  $('b-cancelar-sii').addEventListener(", "  $('b-sii-arreglar').addEventListener(")
    assert "pintarSii(sii).catch(siiSinRespuesta).finally(() => $('sii-panel').scrollIntoView({ block: 'start' }));" in volver
    # la revisión automática no mueve la pantalla: el scroll va en el clic, no en verSii
    ver = _trozo("  const verSii = v => {", "  function siiSinRespuesta() {")
    assert "scrollIntoView" not in ver


def test_las_dos_opciones_lado_a_lado_solo_con_has():
    """En computador, con «Elige cómo conectarte» abierta, el panel usa todo el ancho y las dos opciones van lado a
    lado. Todo el bloque depende de que el navegador entienda :has: sin :has (Firefox ESR 115, Safari 15.3) la regla
    que ensancha el panel se descartaría pero la de las dos columnas no, y quedarían dos columnas en media pantalla."""
    marca = "@supports selector(:has(*)) {"
    assert CSS.count(marca) == 1
    bloque = CSS[CSS.index(marca):]  # va al final del archivo
    assert "@media (min-width: 901px) {" in bloque
    for regla in (".miva .miva-grid:has(#sii-elegir:not([hidden])) { grid-template-columns: 1fr; }",
                  ".miva #sii-elegir:not([hidden]) { display: grid; grid-template-columns: 1fr 1fr;",
                  ".miva #sii-elegir:not([hidden]) > .sii-opcion { margin: 0; }"):
        assert regla in bloque, regla
        assert CSS.count(regla) == 1, regla  # ninguna copia fuera del @supports
    assert "[hidden] { display: none !important; }" in CSS  # lo escondido sigue escondido


def test_el_aviso_de_a_que_celular_fue_el_codigo_lo_lee_el_lector_de_pantalla():
    for campo, aviso in (("s-codigo", "s-enviado"), ("b-sms", "s-aviso"), ("c-codigo", "c-enviado"), ("m-codigo", "m-enviado")):
        assert _por_id(campo)["attrs"].get("aria-describedby") == aviso, campo
        _por_id(aviso)  # existe en la página
    # «s-tel» no: validar.js le cambia aria-describedby al marcar el número
    assert "aria-describedby" not in _por_id("s-tel")["attrs"]


def test_el_css_nuevo_va_al_final_y_gana_por_especificidad():
    marca = "/* ---------- Mi IVA: código por SMS antes de guardar la clave del SII"
    assert CSS.count(marca) == 1
    desde = CSS.index(marca)
    assert desde > CSS.index(".counter-card .firma-tambien")  # después de todo lo que ya existía
    comentario, _, resto = CSS[desde:].partition("*/")
    assert "Para el paso nuevo de la tarjeta" in comentario  # el comentario dice para qué son
    reglas = []
    for linea in resto.strip().splitlines():
        if not linea.startswith(".miva .sii-opcion .sms-"):
            break  # otro bloque, de otro trabajo
        reglas.append(linea)
    assert len(reglas) >= 7
    # «.sii-opcion p» y «.miva .sii-opcion p» le quitan el margen, el tamaño y el color a los párrafos de la tarjeta
    assert ".sii-opcion p { font-size: 1.02rem; line-height: 1.5; color: #D8D8D0; margin: 0; }" in CSS
    assert ".miva .sii-opcion p," in CSS
    for regla in reglas:
        selector = regla.split("{")[0]
        assert re.fullmatch(r"[^{}]+\{[^{}]+\}", regla), regla
        assert len(re.findall(r"\.[a-z]", selector)) >= 3, selector  # tres clases le ganan a dos clases y una etiqueta
    definidas = set(re.findall(r"\.(sms-[a-z]+)", "\n".join(reglas)))
    en_la_pagina = {c for n in _nodos() for c in n["attrs"].get("class", "").split() if c.startswith("sms-")}
    assert en_la_pagina == definidas == {"sms-paso", "sms-dato", "sms-prep", "sms-listo", "sms-nota", "sms-enlaces",
                                         "sms-err"}
    # lo nuevo va en <div> (y el aviso en <small>), nunca en <p>: así ninguna regla de párrafos lo alcanza
    assert {n["tag"] for n in _nodos() if n["attrs"].get("class", "").startswith(("sms-", "err sms-"))} == {"div", "form", "small"}
    tarjeta = _tarjeta_de_la_clave()
    parrafos = [n for n in _nodos() if n["tag"] == "p" and _dentro_de(n, tarjeta)]
    assert len(parrafos) == 1 and parrafos[0]["texto"].startswith("Se cifra en tu propio computador")
    # letra grande: nada del paso por debajo de 1rem
    tamanos = [float(t) for t in re.findall(r"font(?:-size)?:[^;}]*?(\d+(?:\.\d+)?)rem", "\n".join(reglas))]
    assert tamanos and min(tamanos) >= 1
    # un «display» propio no vuelve a mostrar lo escondido
    assert "[hidden] { display: none !important; }" in CSS


# ================================================================ 3. el guion de verdad, con Node

NODE = shutil.which("node")
con_node = pytest.mark.skipif(NODE is None, reason="sin Node en esta máquina: el guion se revisa solo por su texto")
CELULARES = ["+56 9 8765 4321", "987654321", "56987654321", "(+56) 9-8765.4321", " 9 8765 4321 ", "0987654321",
             "+56 2 2345 6789", "223456789", "9876543210", "98765432", "+56 9 8765 432", "+56 9 8765 43210",
             "+1 555 0100", "569", "", "abc", "nueve ocho siete"]

ARNES = r"""
'use strict';
const entrada = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const R = { ESTADO: 'GET /api/sii/verificacion-sms', PEDIR: 'POST /api/sii/verificacion-sms',
  CONFIRMAR: 'POST /api/sii/verificacion-sms/confirmar', GUARDAR: 'PUT /api/empresa/sii', LLAVE: 'GET /api/sii/llave-publica' };
const estado = mas => ({ status: 200, body: Object.assign({ disponible: true, canal: 'sms', tieneCelular: true,
  hayCodigo: false, vigente: false, segundos: 0 }, mas || {}) });
const ok = body => ({ status: 200, body: body || {} });
const rechazo = (status, error, mas) => ({ status, body: Object.assign({ error }, mas || {}) });
const BOTONES = ['b-sms', 'b-scodigo', 'b-sreenviar', 'b-guardar-sii'];

// Una página de mentira con la misma forma (padres e hijos) de la página servida, un reloj que avanza a mano y un
// servidor de mentira que responde lo que diga cada caso. Adentro corre el código del guion, sin copiarlo.
function montar(cfg) {
  cfg = cfg || {};
  const reloj = { t: 1700000000000, cola: [], n: 0 };
  const Date = { now: () => reloj.t };
  const setTimeout = (fn, ms) => { reloj.n += 1; reloj.cola.push({ id: reloj.n, fn, en: reloj.t + (ms || 0) }); return reloj.n; };
  const clearTimeout = id => { reloj.cola = reloj.cola.filter(x => x.id !== id); };
  const avanzar = ms => {
    const hasta = reloj.t + ms;
    for (;;) {
      const prox = reloj.cola.filter(x => x.en <= hasta).sort((a, b) => a.en - b.en || a.id - b.id)[0];
      if (!prox) break;
      reloj.cola = reloj.cola.filter(x => x !== prox); reloj.t = Math.max(reloj.t, prox.en); prox.fn();
    }
    reloj.t = hasta;
  };
  const focos = [], llamadas = [], imprevistas = [], salidas = [], erroresCampo = {}, pendientes = [];
  const calza = (e, sel) => {
    if (sel === '[hidden]') return !!e.hidden;
    const m = /^\[([a-z-]+)="([^"]*)"\]$/.exec(sel);
    if (m) return e.attrs[m[1]] === m[2];
    if (sel[0] === '#') return e.id === sel.slice(1);
    if (sel[0] === '.') return (' ' + e.className + ' ').includes(' ' + sel.slice(1) + ' ');
    return e.tag === sel;
  };
  const todos = e => [e].concat(...e.hijos.map(todos));
  const disparar = (el, tipo, ev) => Promise.all((el.oyentes[tipo] || []).map(f => f(ev)));
  const hace = (tag, attrs, texto) => {
    const el = {
      tag, id: attrs.id || '', padre: null, hijos: [], attrs: Object.assign({}, attrs), oyentes: {}, dataset: {},
      hidden: 'hidden' in attrs, disabled: false, value: attrs.value || '', type: attrs.type || '',
      textContent: texto || '', className: attrs.class || '', href: '', target: '', rel: '',
      setAttribute(k, v) { this.attrs[k] = String(v); },
      getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; },
      addEventListener(t, f) { (this.oyentes[t] = this.oyentes[t] || []).push(f); },
      closest(sel) { for (let e = this; e; e = e.padre) if (calza(e, sel)) return e; return null; },
      contains(otro) { for (let e = otro; e; e = e.padre) if (e === this) return true; return false; },
      querySelector(sel) { return todos(this).find(e => e !== this && calza(e, sel)) || null; },
      focus() { focos.push([this.id || this.tag, !!this.closest('[hidden]')]); document.activeElement = this; },
      scrollIntoView() {},
      replaceChildren(...n) { this.hijos.forEach(h => { h.padre = null; }); this.hijos = []; this.append(...n); },
      append(...n) { n.forEach(h => { h.padre = this; this.hijos.push(h); }); },
      reset() { todos(this).forEach(e => { if (['input', 'select', 'textarea'].includes(e.tag)) e.value = ''; }); },
      requestSubmit() { pendientes.push(disparar(this, 'submit', { preventDefault() {} })); },
    };
    Object.keys(attrs).forEach(k => { if (k.startsWith('data-')) el.dataset[k.slice(5)] = attrs[k]; });
    return el;
  };
  const nodos = entrada.nodos.map(n => hace(n.tag, n.attrs, n.texto));
  entrada.nodos.forEach((n, i) => { if (n.padre !== null) { nodos[i].padre = nodos[n.padre]; nodos[n.padre].hijos.push(nodos[i]); } });
  const porId = {};
  nodos.forEach(e => { if (e.id && !porId[e.id]) porId[e.id] = e; });
  const $ = id => { if (!porId[id]) throw new Error('el guion busca un elemento que la página no trae: ' + id); return porId[id]; };
  const oyentesDoc = {}, oyentesVentana = {};
  const document = {
    activeElement: null, hidden: false,
    addEventListener(t, f) { (oyentesDoc[t] = oyentesDoc[t] || []).push(f); },
    querySelector: sel => nodos.find(e => calza(e, sel)) || null,
    createElement: tag => hace(tag, {}, ''),
  };
  const window = { crypto: globalThis.crypto, addEventListener(t, f) { (oyentesVentana[t] = oyentesVentana[t] || []).push(f); } };
  const empresaMostrada = String(entrada.llave.empresa);
  const respuestas = Object.assign({ [R.LLAVE]: [ok(entrada.llave)] }, cfg.respuestas || {});
  const fetch = async (ruta, opciones) => {
    if (ruta === "/api/sii/llave-publica?empresa=" + empresaMostrada) ruta = "/api/sii/llave-publica";
    const o = opciones || {}, clave = (o.method || 'GET').toUpperCase() + ' ' + ruta;
    // con cada llamada: qué viaja, qué hay escrito en la clave en ese instante y qué botones están ocupados
    llamadas.push({ clave, cuerpo: o.body ? JSON.parse(o.body) : null, claveEscrita: $('sii-clave').value,
      tipoClave: $('sii-clave').type, ocupados: BOTONES.filter(i => $(i).disabled).map(i => [i, $(i).textContent]) });
    const lista = respuestas[clave];
    if (!lista || !lista.length) { imprevistas.push(clave); throw new Error('llamada no prevista'); }
    const r0 = lista.length > 1 ? lista.shift() : lista[0];
    // una respuesta puede ser una función: lo que pasa en la pantalla mientras el servidor contesta
    const r = typeof r0 === 'function'
      ? r0({ $, avanzar, prepararSms, alDocumento: t => (oyentesDoc[t] || []).forEach(f => f()) }) : r0;
    if (r === 'sin red') throw new Error('sin red');
    return { status: r.status, ok: r.status >= 200 && r.status < 300, json: async () => r.body };
  };
  const V = {
    sesion: async () => (cfg.sesionCerrada ? null : { user: { nombre: 'Persona Inventada' } }),
    campos: reglas => Object.keys(reglas).map(id => { erroresCampo[id] = reglas[id]($(id).value); return !erroresCampo[id]; }).every(x => x),
    rutValido: () => true,
  };
  const sii = cfg.sii === undefined ? { mandatario: { rut: '12.345.678-5' } } : cfg.sii;
  const pintarSii = { vueltas: 0 };
  let cargas = 0;
  const verSii = v => ['sii-sin', 'sii-elegir', 'sii-ok'].forEach(x => { $(x).hidden = x !== v; });
  async function cargar() { cargas += 1; verSii('sii-ok'); }  // la clave quedó guardada: el panel pasa a «Recibimos tu conexión»
  function dejarAcceso(mensaje) {
    salidas.push(mensaje); $('v-acceso').hidden = false; $('v-panel').hidden = true;
    (oyentesDoc['miva:salir'] || []).forEach(f => f());
  }
  // la persona está dentro de su cuenta, en «Elige cómo conectarte»
  $('v-acceso').hidden = true; $('v-empresa').hidden = true; $('v-panel').hidden = false; verSii('sii-elegir');
  $('sii-panel').dataset.wa = cfg.wa === undefined ? '56900000000' : cfg.wa;

/*__GUION_API__*/
/*__GUION_SMS__*/
/*__GUION_ELEGIR__*/

  const foto = () => {
    const sn = $('s-sin-numero'), ver = document.querySelector('[data-ver="sii-clave"]');
    return {
      visibles: ['f-sms', 'f-scodigo', 'f-sii', 'sii-clave-prep'].filter(i => !$(i).closest('[hidden]')),
      aviso: $('s-aviso').textContent, enviado: $('s-enviado').textContent, err: $('err-sii').textContent,
      codigo: $('s-codigo').value, clave: $('sii-clave').value, tipoClave: $('sii-clave').type,
      ver: [ver.textContent, ver.getAttribute('aria-pressed')],
      telCaja: !$('s-tel-caja').hidden, tel: $('s-tel').value, otroNumero: !$('b-sotro').hidden,
      sinNumero: sn.hidden ? null : sn.hijos.map(a => [a.textContent, a.href, a.className]),
      prepQue: $('sii-clave-prep-que').textContent,
      prepWa: $('sii-clave-prep-wa').hijos.map(a => [a.textContent, a.href, a.className]),
      botones: BOTONES.map(i => [$(i).textContent, $(i).disabled]),
      // B11: el plazo del paso de la clave. A6: «Paso 1». (A7, la tarjeta del mandatario «En preparación», salió de la
      // plantilla por decisión del dueño 03-12-2026: sin Mandatario Digital en la primera versión; ya no se fotografía)
      listo: $('s-listo').textContent,
      paso1: { lead: !$('sii-sin-lead').hidden, prep: !$('sii-sin-prep').hidden, conectar: !$('b-conectar').hidden,
        wa: $('sii-sin-wa').hijos.map(a => [a.textContent, a.href, a.className]) },
    };
  };
  return {
    $, llamadas, imprevistas, focos, salidas, erroresCampo, reloj, avanzar, foto, cargas: () => cargas,
    submit: id => disparar($(id), 'submit', { preventDefault() {} }),
    click: id => disparar($(id), 'click', { currentTarget: $(id), target: $(id) }),
    escribir: async (id, v) => { $(id).value = v; await disparar($(id), 'input', { target: $(id) }); await Promise.all(pendientes.splice(0)); },
    alDocumento: t => (oyentesDoc[t] || []).forEach(f => f()),
    aLaVentana: t => (oyentesVentana[t] || []).forEach(f => f()),
    // la persona aprieta «Mostrar» y escribe su RUT y su clave
    escribirClave: () => {
      const b = document.querySelector('[data-ver="sii-clave"]');
      $('sii-clave').type = 'text'; b.textContent = 'Ocultar'; b.setAttribute('aria-pressed', 'true');
      $('sii-rut').value = entrada.rut; $('sii-clave').value = entrada.clave;
    },
    api, leerSms, prepararSms, abrirElegir, celularChileno, pedirLlave, cifrarClave,
  };
}

const MALO = 'El código no es correcto o ya venció. Revisa el último que te llegó o pide otro.';
const RECIEN = 'Te acabamos de enviar un código. Espera un minuto para pedir otro.';
const TOPE = 'Ya te enviamos varios códigos. Espera una hora e inténtalo de nuevo.';
const FALTA = 'Antes de guardar tu clave del SII, confirma el código que te enviamos por mensaje de texto (SMS).';
const cuantas = (e, clave) => e.llamadas.filter(x => x.clave === clave).length;
// la persona entró a su cuenta y la pantalla ya preguntó cómo está la verificación
const dentro = async (respuestas, mas) => {
  const e = montar(Object.assign({ respuestas }, mas || {}));
  await e.leerSms(mas && 'telefono' in mas ? mas.telefono : '+56987654321'); e.prepararSms();
  return e;
};

const escenarios = {
  async api() {
    const e = montar({ respuestas: {
      [R.CONFIRMAR]: [rechazo(401, MALO, { hayCodigo: true })], 'POST /api/cuenta/eliminar': [rechazo(401, 'Contraseña incorrecta.')],
      [R.GUARDAR]: [rechazo(403, 'Origen no permitido.')], [R.PEDIR]: [rechazo(429, RECIEN, { hayCodigo: true })],
      'GET /api/sii/estado': [rechazo(401, 'Sesión expirada. Vuelve a ingresar.')] } });
    const intento = async (ruta, metodo) => {
      try { await e.api(ruta, { method: metodo }); return null; }
      catch (x) { return { mensaje: x.message, status: x.status === undefined ? null : x.status, datos: x.datos || null, salidas: e.salidas.length }; }
    };
    const confirmar = await intento('/api/sii/verificacion-sms/confirmar', 'POST');
    const eliminar = await intento('/api/cuenta/eliminar', 'POST');
    const guardar = await intento('/api/empresa/sii', 'PUT');
    const pedir = await intento('/api/sii/verificacion-sms', 'POST');
    const otra = await intento('/api/sii/estado', 'GET');
    return { confirmar, eliminar, guardar, pedir, otra, salidas: e.salidas };
  },

  async conCelular() {
    const e = await dentro({ [R.ESTADO]: [estado()], [R.PEDIR]: [ok({ enviado: true, canal: 'sms' })],
      [R.CONFIRMAR]: [ok({ verificado: true, minutos: 10 })], [R.GUARDAR]: [ok({ ok: true, siiConectado: true })] });
    const inicio = e.foto();
    await e.submit('f-sms'); e.avanzar(50);
    const codigo = e.foto();
    await e.escribir('s-codigo', '12a 34-56'); e.avanzar(50);  // quedan solo los números y, al sexto, se envía solo
    const clave = e.foto();
    e.escribirClave();
    await e.submit('f-sii'); e.avanzar(50);
    return { inicio, codigo, clave, fin: e.foto(), llamadas: e.llamadas, focos: e.focos, cargas: e.cargas(), imprevistas: e.imprevistas };
  },

  async codigoMalo() {
    const e = await dentro({ [R.ESTADO]: [estado({ hayCodigo: true })],
      [R.CONFIRMAR]: [rechazo(401, MALO, { hayCodigo: true }), rechazo(401, MALO, { hayCodigo: false })] });
    const inicio = e.foto();
    await e.escribir('s-codigo', '111111'); e.avanzar(50);
    const primero = e.foto();
    await e.escribir('s-codigo', '222222'); e.avanzar(50);
    return { inicio, primero, agotado: e.foto(), salidas: e.salidas, pedidos: cuantas(e, R.PEDIR), focos: e.focos, imprevistas: e.imprevistas };
  },

  async codigoMaloSesionCerrada() {
    const e = await dentro({ [R.ESTADO]: [estado({ hayCodigo: true })], [R.CONFIRMAR]: [rechazo(401, 'Sesión expirada. Vuelve a ingresar.')] },
      { sesionCerrada: true });
    await e.escribir('s-codigo', '111111'); e.avanzar(50);
    return { salidas: e.salidas, foto: e.foto(), focos: e.focos };
  },

  async limites() {
    const caso = async (desdeLaCasilla, respuesta) => {
      const e = await dentro({ [R.ESTADO]: [estado({ hayCodigo: desdeLaCasilla })], [R.PEDIR]: [respuesta] });
      if (desdeLaCasilla) await e.click('b-sreenviar'); else await e.submit('f-sms');
      e.avanzar(50);
      return { foto: e.foto(), pedidos: cuantas(e, R.PEDIR), focos: e.focos, imprevistas: e.imprevistas };
    };
    return {
      recienDesdePedir: await caso(false, rechazo(429, RECIEN, { hayCodigo: true })),
      topeDesdePedir: await caso(false, rechazo(429, TOPE, { hayCodigo: false })),
      topeDesdeLaCasilla: await caso(true, rechazo(429, TOPE, { hayCodigo: false })),
      recienDesdeLaCasilla: await caso(true, rechazo(429, RECIEN, { hayCodigo: true })),
      sinDato: await caso(false, rechazo(429, 'Demasiadas solicitudes seguidas. Espera unos minutos.')),
      noSalio: await caso(false, rechazo(503, 'No pudimos enviarte el código por mensaje de texto (SMS). Intenta en unos minutos.')),
      otroCodigo: await caso(true, ok({ enviado: true, canal: 'sms' })),
    };
  },

  async rechazoAlGuardar() {
    const caso = async (error, despues) => {
      const e = await dentro({ [R.ESTADO]: [estado({ vigente: true, segundos: 500 }), despues], [R.GUARDAR]: [rechazo(403, error)] });
      e.escribirClave();
      await e.submit('f-sii'); e.avanzar(50);
      return { foto: e.foto(), pedidos: cuantas(e, R.PEDIR), guardados: cuantas(e, R.GUARDAR), focos: e.focos, imprevistas: e.imprevistas };
    };
    return {
      faltaElCodigo: await caso(FALTA, estado({ vigente: false, segundos: 0 })),
      otroMotivo: await caso('Origen no permitido.', estado({ vigente: true, segundos: 480 })),
      sinRespuesta: await caso(FALTA, 'sin red'),
    };
  },

  async llaveEnCamino() {
    // la persona aprieta «Guardar y conectar» y, mientras llega la llave, pasa algo que borra la clave escrita
    const caso = async mientras => {
      const e = await dentro({ [R.ESTADO]: [estado({ vigente: true, segundos: 600 })],
        [R.LLAVE]: [x => { mientras(x); return ok(entrada.llave); }], [R.GUARDAR]: [ok({ ok: true, siiConectado: true })] });
      e.escribirClave();
      await e.submit('f-sii'); e.avanzar(50);
      return { foto: e.foto(), llamadas: e.llamadas.map(x => x.clave), cargas: e.cargas(), focos: e.focos, imprevistas: e.imprevistas };
    };
    const sobreVacio = async (rut, clave) => {
      const e = montar({});
      try { await e.cifrarClave(await e.pedirLlave(), rut, clave); return 'se armó'; } catch (x) { return x.message; }
    };
    return {
      venceElPlazo: await caso(x => x.avanzar(600000)),  // el reloj de la pantalla vence justo en ese momento
      aprietaVolver: await caso(x => { x.prepararSms(); x.$('sii-elegir').hidden = true; }),  // lo que hace «← Volver»
      saleDeSuCuenta: await caso(x => x.alDocumento('miva:salir')),
      borraLoEscrito: await caso(x => { x.$('sii-clave').value = ''; }),
      sinNadaEnMedio: await caso(() => {}),
      sobreVacio: [await sobreVacio(entrada.rut, ''), await sobreVacio('', entrada.clave)],
    };
  },

  async plazo() {
    const conLaClaveEscrita = async () => {
      const e = await dentro({ [R.ESTADO]: [estado({ vigente: true, segundos: 600 })] });
      e.escribirClave();
      return e;
    };
    const porReloj = await conLaClaveEscrita();
    porReloj.avanzar(570000);  // nueve minutos y medio
    const antes = porReloj.foto();
    porReloj.avanzar(20000);  // la pantalla corta 20 segundos antes que el servidor
    const alApretar = await conLaClaveEscrita();
    alApretar.reloj.t += 700000;  // el reloj de la página no alcanzó a correr (pestaña en segundo plano)
    await alApretar.submit('f-sii');
    const alVolver = await conLaClaveEscrita();
    alVolver.reloj.t += 700000; alVolver.alDocumento('visibilitychange');
    return { antes, porReloj: porReloj.foto(), alApretar: alApretar.foto(), llamadasAlApretar: alApretar.llamadas.map(x => x.clave),
      alVolver: alVolver.foto(), focos: [porReloj.focos, alApretar.focos, alVolver.focos] };
  },

  async sinCanal() {
    const caso = async (sii, wa) => {
      const e = await dentro({ [R.ESTADO]: [estado({ disponible: false })] }, { sii, wa });
      e.abrirElegir('sii-clave'); e.avanzar(50);  // «Escribir mi clave de nuevo»
      return { foto: e.foto(), focos: e.focos, llamadas: e.llamadas.map(x => x.clave) };
    };
    return { conMandatario: await caso({ mandatario: { rut: '12.345.678-5' } }), sinMandatario: await caso({ mandatario: { rut: '' } }),
      sinWhatsApp: await caso({ mandatario: { rut: '' } }, '') };
  },

  // A6 y A7 (26-11-2026): «Paso 1» y la tarjeta del mandatario según las dos vías, y lo original al salir
  async paso1() {
    const caso = async (est, sii) => (await dentro({ [R.ESTADO]: [est] }, { sii })).foto();
    const sinNada = await dentro({ [R.ESTADO]: [estado({ disponible: false })] }, { sii: { mandatario: { rut: '' } } });
    const antes = sinNada.foto();
    sinNada.alDocumento('miva:salir');
    return {
      ninguna: antes, alSalir: sinNada.foto(),
      soloClave: await caso(estado(), { mandatario: { rut: '' } }),
      soloMandatario: await caso(estado({ disponible: false }), { mandatario: { rut: '12.345.678-5' } }),
      lasDos: await caso(estado(), { mandatario: { rut: '12.345.678-5' } }),
      sinEstadoSii: await caso(estado({ disponible: false }), null),  // /api/sii/estado no respondió
    };
  },

  // B11 (26-11-2026): cuánto queda para escribir el RUT y la clave, con el reloj de la pantalla
  async plazoDelPaso() {
    const con = async segundos => (await dentro({ [R.ESTADO]: [estado({ vigente: true, segundos })] })).foto().listo;
    return { s600: await con(600), s200: await con(200), s110: await con(110), s109: await con(109), s80: await con(80),
      s79: await con(79), s21: await con(21) };
  },

  // A6: «Paso 1» se pinta apenas se sabe si hay canal, sin esperar a que respondan el cierre y el estado del SII
  async paso1AlLeer() {
    const e = montar({ respuestas: { [R.ESTADO]: [estado({ disponible: false })] }, sii: { mandatario: { rut: '' } } });
    await e.leerSms('');
    return e.foto().paso1;
  },

  // B11: la persona deja la pestaña para buscar su clave y vuelve con el plazo vigente
  async plazoAlVolver() {
    const e = await dentro({ [R.ESTADO]: [estado({ vigente: true, segundos: 600 })] });
    e.escribirClave();
    const alEntrar = e.foto();
    e.reloj.t += 480000;  // ocho minutos con la pestaña en segundo plano: el reloj de la página no alcanzó a correr
    e.alDocumento('visibilitychange');
    return { alEntrar, alVolver: e.foto(), focos: e.focos, llamadas: e.llamadas.map(x => x.clave) };
  },

  async foco() {
    const caso = async (est, antes) => {
      const e = await dentro({ [R.ESTADO]: [est] });
      if (antes) antes(e);
      e.abrirElegir('sii-clave'); e.avanzar(50);
      return e.focos;
    };
    return {
      faltaConfirmar: await caso(estado()),
      faltaConfirmarSinCelular: await caso(estado({ tieneCelular: false })),
      hayCodigo: await caso(estado({ hayCodigo: true })),
      confirmado: await caso(estado({ vigente: true, segundos: 500 })),
      confirmadoConRut: await caso(estado({ vigente: true, segundos: 500 }), e => { e.$('sii-rut').value = entrada.rut; }),
      seFueAntes: await (async () => {
        // pide el código y aprieta «← Volver» antes de que el foco alcance a moverse: la casilla ya no está a la vista
        const e = await dentro({ [R.ESTADO]: [estado()], [R.PEDIR]: [ok({ enviado: true, canal: 'sms' })] });
        await e.submit('f-sms'); e.$('sii-elegir').hidden = true; e.avanzar(50);
        return e.focos;
      })(),
    };
  },

  async sinCelular() {
    const e = await dentro({ [R.ESTADO]: [estado({ tieneCelular: false })], [R.PEDIR]: [ok({ enviado: true, canal: 'sms' })],
      [R.CONFIRMAR]: [ok({ verificado: true, minutos: 10 })] }, { telefono: null });
    const inicio = e.foto();
    await e.submit('f-sms');
    const vacio = { err: e.erroresCampo['s-tel'], llamadas: e.llamadas.length };
    e.$('s-tel').value = '2 2345 6789'; await e.submit('f-sms');
    const fijo = { err: e.erroresCampo['s-tel'], llamadas: e.llamadas.length };
    e.$('s-tel').value = ' +56 9 8765 4321 '; await e.submit('f-sms'); e.avanzar(50);
    const codigo = e.foto();
    await e.click('b-sotro'); e.avanzar(50);  // «Cambiar número»
    const cambiar = e.foto();
    await e.submit('f-sms'); e.avanzar(50);
    await e.escribir('s-codigo', '123456'); e.avanzar(50);
    return { inicio, vacio, fijo, codigo, cambiar, fin: e.foto(), llamadas: e.llamadas, focos: e.focos, imprevistas: e.imprevistas };
  },

  async sinEstado() {  // la pantalla no alcanzó a preguntar: el servidor dice que falta el celular
    const e = montar({ respuestas: { [R.PEDIR]: [rechazo(422, 'Escribe tu celular para recibir el código por mensaje de texto (SMS).')] } });
    e.prepararSms();
    const inicio = e.foto();
    await e.submit('f-sms'); e.avanzar(50);
    return { inicio, despues: e.foto(), focos: e.focos };
  },

  async salir() {
    const e = await dentro({ [R.ESTADO]: [estado()], [R.PEDIR]: [ok({ enviado: true, canal: 'sms' })] });
    await e.submit('f-sms'); e.avanzar(50);
    e.$('s-codigo').value = '123'; e.escribirClave();
    const antes = e.foto();
    e.aLaVentana('pagehide');
    const alDejarLaPagina = e.foto();
    e.alDocumento('miva:salir');
    return { antes, alDejarLaPagina, alSalir: e.foto() };
  },

  async whatsapp() {
    const e = await dentro({ [R.ESTADO]: [estado({ canal: 'whatsapp' })], [R.PEDIR]: [ok({ enviado: true, canal: 'whatsapp' })] });
    const inicio = e.foto();
    await e.submit('f-sms'); e.avanzar(50);
    return { inicio, codigo: e.foto() };
  },

  async celulares() {
    const e = montar({});
    return entrada.celulares.map(t => e.celularChileno(t));
  },
};

(async () => {
  const salida = {};
  for (const nombre of Object.keys(escenarios)) {
    if (entrada.solo && !entrada.solo.includes(nombre)) continue;
    try { salida[nombre] = await escenarios[nombre](); } catch (x) { salida[nombre] = { fallo: String((x && x.stack) || x) }; }
  }
  process.stdout.write(JSON.stringify(salida));
})();
"""


def _correr(carpeta: Path, llave: dict, solo: list[str] | None = None) -> dict:
    """Corre el código del archivo (api, el paso del SMS y abrirElegir, sin copiarlo aquí) dentro del arnés y
    devuelve lo que pasó en cada caso."""
    arnes = (ARNES
             .replace("/*__GUION_API__*/", _trozo("  const SIN_SALIR_POR_401", "  // ---------- datos de la empresa"))
             .replace("/*__GUION_SMS__*/", _trozo_sms())
             .replace("/*__GUION_ELEGIR__*/", _trozo("  const abrirElegir = foco => {", "  $('b-conectar').addEventListener(")))
    archivo = carpeta / "arnes_sms.js"
    archivo.write_text(arnes, encoding="utf-8")
    entrada = {"nodos": list(_nodos()), "llave": llave, "rut": RUT_SII, "clave": CLAVE, "celulares": CELULARES,
               "solo": solo}
    r = subprocess.run([NODE, str(archivo)], input=json.dumps(entrada), capture_output=True, text=True,
                       encoding="utf-8", timeout=120, check=False)
    assert r.returncode == 0, r.stderr[-3000:]
    salida = json.loads(r.stdout)
    fallos = {n: v["fallo"] for n, v in salida.items() if isinstance(v, dict) and "fallo" in v}
    assert not fallos, fallos
    return salida


@pytest.fixture(scope="module")
def recorridos(tmp_path_factory) -> dict:
    """Todos los casos, en una sola pasada de Node."""
    return _correr(tmp_path_factory.mktemp("guion-sms"), {**claves_sii.llave_publica(), "empresa": 7})


def _nunca_a_lo_escondido(focos: list) -> None:
    assert all(not escondido for _, escondido in focos), focos


@con_node
def test_guion_un_401_del_codigo_no_cierra_la_sesion_y_los_demas_si(recorridos):
    r = recorridos["api"]
    # código equivocado y contraseña equivocada: llega el mensaje del servidor con su estado, y nadie sale de su cuenta
    assert r["confirmar"] == {"mensaje": MALO, "status": 401, "datos": {"error": MALO, "hayCodigo": True}, "salidas": 0}
    assert (r["eliminar"]["mensaje"], r["eliminar"]["status"], r["eliminar"]["salidas"]) == ("Contraseña incorrecta.", 401, 0)
    assert (r["guardar"]["mensaje"], r["guardar"]["status"]) == ("Origen no permitido.", 403)
    assert (r["pedir"]["status"], r["pedir"]["datos"]["hayCodigo"], r["pedir"]["salidas"]) == (429, True, 0)
    # en cualquier otra ruta, un 401 sigue siendo «sesión cerrada»
    assert (r["otra"]["mensaje"], r["otra"]["salidas"]) == (SESION_CERRADA, 1) and r["salidas"] == [SESION_CERRADA]


@con_node
def test_guion_cuenta_con_celular_de_punta_a_punta(recorridos):
    r = recorridos["conCelular"]
    assert r["imprevistas"] == []
    inicio, codigo, clave, fin = r["inicio"], r["codigo"], r["clave"], r["fin"]
    # paso 1: no se pregunta el número; se dice a cuál va y se ofrece ayuda si ya no lo tiene
    assert inicio["visibles"] == ["f-sms"] and inicio["telCaja"] is False and inicio["aviso"] == AVISO_CON
    assert [x[0] for x in inicio["sinNumero"]] == ["Ya no tengo ese número"]
    assert inicio["sinNumero"][0][1].startswith("https://wa.me/56900000000?text=Hola") and inicio["sinNumero"][0][2] == "link"
    # paso 2: la casilla del código
    assert codigo["visibles"] == ["f-scodigo"] and codigo["enviado"] == ENVIADO and codigo["err"] == ""
    assert codigo["otroNumero"] is False and codigo["sinNumero"] is not None
    # paso 3: recién ahora se ven el RUT y la clave
    assert clave["visibles"] == ["f-sii"] and clave["codigo"] == "" and clave["sinNumero"] is None
    assert (clave["clave"], clave["tipoClave"]) == ("", "password")
    # al final: la clave no quedó escrita ni a la vista, y el panel se actualizó
    assert (fin["clave"], fin["ver"], fin["tipoClave"]) == ("", *SIN_ESCONDER) and r["cargas"] == 1 and fin["err"] == ""
    assert fin["botones"] == [["Enviarme el código", False], ["Confirmar", False], ["Enviarme otro código", False],
                              ["Guardar y conectar", False]]
    ll = r["llamadas"]
    assert [x["clave"] for x in ll] == [
        "GET /api/sii/verificacion-sms",
        "GET /api/sii/llave-publica", "POST /api/sii/verificacion-sms",  # si no se puede cifrar, no se gasta un mensaje
        "POST /api/sii/verificacion-sms/confirmar",
        "GET /api/sii/llave-publica", "PUT /api/empresa/sii"]
    assert ll[2]["cuerpo"] == {"telefono": ""} and ll[2]["ocupados"] == [["b-sms", "Enviando…"]]
    assert ll[3]["cuerpo"] == {"codigo": "123456", "telefono": ""} and ll[3]["ocupados"] == [["b-scodigo", "Revisando…"]]
    # la llave se pide con la clave todavía en su campo; cuando sale el sobre, el campo ya está vacío y en puntos
    assert (ll[4]["claveEscrita"], ll[4]["tipoClave"]) == (CLAVE, "text")
    assert (ll[5]["claveEscrita"], ll[5]["tipoClave"]) == ("", "password") and ll[5]["ocupados"] == [["b-guardar-sii", "Guardando…"]]
    assert set(ll[5]["cuerpo"]) == {"version", "cifrado", "empresa"} and ll[5]["cuerpo"]["empresa"] == 7
    assert all(CLAVE not in json.dumps(x["cuerpo"]) and RUT_SII not in json.dumps(x["cuerpo"]) for x in ll)
    # el foco: la casilla del código, el RUT y, al terminar, el título del panel. Nunca algo escondido.
    assert r["focos"] == [["s-codigo", False], ["sii-rut", False], ["sii-titulo", False]]


@con_node
def test_guion_codigo_equivocado_la_persona_sigue_en_su_cuenta(recorridos):
    r = recorridos["codigoMalo"]
    assert r["imprevistas"] == [] and r["salidas"] == [] and r["pedidos"] == 0  # no se pide otro código por su cuenta
    # al recargar con un código ya enviado se llega directo a la casilla
    assert r["inicio"]["visibles"] == ["f-scodigo"] and r["inicio"]["enviado"] == YA
    assert r["primero"]["visibles"] == ["f-scodigo"] and (r["primero"]["codigo"], r["primero"]["err"]) == ("", MALO)
    # agotados los intentos (lo dice el servidor) no sirve seguir probando: se le dice qué apretar
    assert r["agotado"]["visibles"] == ["f-scodigo"] and (r["agotado"]["codigo"], r["agotado"]["err"]) == ("", NO_SIRVE)
    _nunca_a_lo_escondido(r["focos"])
    # solo si la sesión de verdad se cerró, la persona vuelve al ingreso
    cerrada = recorridos["codigoMaloSesionCerrada"]
    assert cerrada["salidas"] == [SESION_CERRADA] and cerrada["foto"]["codigo"] == ""
    assert "4321" not in json.dumps(cerrada["foto"], ensure_ascii=False)  # al salir no queda la terminación de su celular
    _nunca_a_lo_escondido(cerrada["focos"])


@con_node
def test_guion_cuando_el_servidor_no_manda_otro_codigo_no_se_insiste_a_ciegas(recorridos):
    r = recorridos["limites"]
    for nombre, caso in r.items():
        assert caso["pedidos"] == 1 and caso["imprevistas"] == [], nombre  # una sola llamada: la que hizo la persona
        _nunca_a_lo_escondido(caso["focos"])
    # recién se envió uno y todavía sirve: pasa a la casilla, a escribir ese
    foto = r["recienDesdePedir"]["foto"]
    assert foto["visibles"] == ["f-scodigo"] and (foto["enviado"], foto["err"]) == (YA, "")
    # tope de la hora sin código que sirva: se queda donde se pide, con el mensaje que dice cuánto esperar
    foto = r["topeDesdePedir"]["foto"]
    assert foto["visibles"] == ["f-sms"] and foto["err"] == TOPE
    # lo mismo desde la casilla: no queda frente a una casilla sin salida
    foto = r["topeDesdeLaCasilla"]["foto"]
    assert foto["visibles"] == ["f-sms"] and foto["err"] == TOPE
    # desde la casilla, con un código que sirve: sigue ahí y lee que espere un minuto
    foto = r["recienDesdeLaCasilla"]["foto"]
    assert foto["visibles"] == ["f-scodigo"] and foto["err"] == RECIEN
    # sin el dato (límite sin más información) o si el mensaje no salió: se queda donde está, con el mensaje del servidor
    assert (r["sinDato"]["foto"]["visibles"], r["sinDato"]["foto"]["err"]) == (["f-sms"], SEGUIDAS)
    assert (r["noSalio"]["foto"]["visibles"], r["noSalio"]["foto"]["err"]) == \
        (["f-sms"], "No pudimos enviarte el código por mensaje de texto (SMS). Intenta en unos minutos.")
    # «Enviarme otro código» con éxito: se dice cuál vale
    foto = r["otroCodigo"]["foto"]
    assert foto["visibles"] == ["f-scodigo"] and (foto["enviado"], foto["err"], foto["codigo"]) == (OTRO, "", "")


@con_node
def test_guion_un_403_al_guardar_no_manda_ningun_sms(recorridos):
    r = recorridos["rechazoAlGuardar"]
    for nombre, caso in r.items():
        assert (caso["pedidos"], caso["guardados"]) == (0, 1) and caso["imprevistas"] == [], nombre
        assert (caso["foto"]["clave"], caso["foto"]["ver"], caso["foto"]["tipoClave"]) == ("", *SIN_ESCONDER), nombre
        _nunca_a_lo_escondido(caso["focos"])
    # falta el código (venció o es de otra sesión): vuelve al primer paso y la persona decide pedirlo
    assert (r["faltaElCodigo"]["foto"]["visibles"], r["faltaElCodigo"]["foto"]["err"]) == (["f-sms"], OTRA_VEZ)
    # el 403 era por otra cosa (el servidor confirma que el paso sigue vigente): se muestra su mensaje
    assert (r["otroMotivo"]["foto"]["visibles"], r["otroMotivo"]["foto"]["err"]) == (["f-sii"], "Origen no permitido.")
    # no se pudo preguntar: lo prudente, confirmar de nuevo
    assert (r["sinRespuesta"]["foto"]["visibles"], r["sinRespuesta"]["foto"]["err"]) == (["f-sms"], OTRA_VEZ)


@con_node
def test_guion_pasado_el_plazo_la_clave_escrita_se_borra(recorridos):
    r = recorridos["plazo"]
    assert r["antes"]["visibles"] == ["f-sii"] and (r["antes"]["clave"], r["antes"]["tipoClave"]) == (CLAVE, "text")
    for caso in ("porReloj", "alApretar", "alVolver"):
        foto = r[caso]
        assert foto["visibles"] == ["f-sms"] and foto["err"] == OTRA_VEZ, caso
        assert (foto["clave"], foto["ver"], foto["tipoClave"]) == ("", *SIN_ESCONDER), caso
    # al apretar «Guardar y conectar» fuera de plazo no sale nada: ni la llave, ni la clave
    assert r["llamadasAlApretar"] == ["GET /api/sii/verificacion-sms"]
    for focos in r["focos"]:
        _nunca_a_lo_escondido(focos)


@con_node
def test_guion_si_la_clave_se_borra_mientras_llega_la_llave_no_sale_nada(recorridos):
    """«Guardar y conectar» pide primero la llave y recién después lee la clave. Si mientras llega la llave vence el
    plazo, la persona aprieta «← Volver», sale de su cuenta o borra lo escrito, no se cifra ni se envía nada. Antes
    salía un sobre con la clave vacía: el servidor no puede revisarlo (va cifrado) y reemplazaba la clave guardada."""
    r = recorridos["llaveEnCamino"]
    for nombre in ("venceElPlazo", "aprietaVolver", "saleDeSuCuenta", "borraLoEscrito"):
        caso = r[nombre]
        assert caso["imprevistas"] == [] and caso["cargas"] == 0, nombre
        assert caso["llamadas"] == ["GET /api/sii/verificacion-sms", "GET /api/sii/llave-publica"], nombre  # ningún PUT
        assert (caso["foto"]["clave"], caso["foto"]["ver"], caso["foto"]["tipoClave"]) == ("", *SIN_ESCONDER), nombre
        assert caso["foto"]["botones"][3] == ["Guardar y conectar", False], nombre
        _nunca_a_lo_escondido(caso["focos"])
    # venció el plazo: vuelve al primer paso con el aviso de siempre
    assert (r["venceElPlazo"]["foto"]["visibles"], r["venceElPlazo"]["foto"]["err"]) == (["f-sms"], OTRA_VEZ)
    # dejó la tarjeta o salió de su cuenta: no hay nada que mostrarle
    assert (r["aprietaVolver"]["foto"]["visibles"], r["aprietaVolver"]["foto"]["err"]) == ([], "")
    assert (r["saleDeSuCuenta"]["foto"]["visibles"], r["saleDeSuCuenta"]["foto"]["err"]) == (["f-sms"], "")
    # borró lo escrito: sigue en el paso de la clave y se le pide escribirla
    assert (r["borraLoEscrito"]["foto"]["visibles"], r["borraLoEscrito"]["foto"]["err"]) == \
        (["f-sii"], "Escribe tu RUT y tu clave del SII.")
    # con nada en el medio se guarda como siempre (el caso de control)
    sin_nada = r["sinNadaEnMedio"]
    assert sin_nada["llamadas"][-1] == "PUT /api/empresa/sii" and sin_nada["cargas"] == 1 and sin_nada["imprevistas"] == []
    # y si algún día se llegara a cifrar sin RUT o sin clave, el sobre no se arma
    assert r["sobreVacio"] == ["Escribe tu RUT y tu clave del SII."] * 2


@con_node
def test_guion_sin_canal_de_envio_se_lee_en_preparacion(recorridos):
    r = recorridos["sinCanal"]
    for nombre, caso in r.items():
        assert caso["foto"]["visibles"] == ["sii-clave-prep"] and caso["foto"]["sinNumero"] is None, nombre
        assert caso["llamadas"] == ["GET /api/sii/verificacion-sms"], nombre  # no hay botón que termine en error
        # «Escribir mi clave de nuevo»: el foco va al título, no a un campo escondido
        assert caso["focos"] == [["h2", False]], nombre
    # decisión del dueño 03-12-2026: sin Mandatario Digital en la primera versión. Antes, con el RUT del mandatario cargado,
    # la tarjeta de la clave mandaba a «la otra opción» (B10) y sin él ofrecía WhatsApp; ahora la clave es la única vía y
    # siempre ofrece WhatsApp, haya o no RUT del mandatario en el servidor
    for nombre in ("conMandatario", "sinMandatario"):
        foto = r[nombre]["foto"]
        assert foto["prepQue"] == "Mientras tanto, escríbenos y te avisamos apenas puedas conectar tu empresa.", nombre
        assert [x[0] for x in foto["prepWa"]] == ["Escribir por WhatsApp"], nombre
        assert foto["prepWa"][0][1].startswith("https://wa.me/56900000000?text="), nombre
    assert r["sinWhatsApp"]["foto"]["prepWa"] == []


PASO1_ORIGINAL = {"lead": True, "prep": False, "conectar": True, "wa": []}
WA_CONECTAR = "https://wa.me/56900000000?text=Hola%2C%20quiero%20conectar%20mi%20empresa%20con%20el%20SII.%20%C2%BFMe%20ayudan%3F"


@con_node
def test_guion_paso_1_y_tarjeta_del_mandatario_segun_las_dos_vias(recorridos):
    """A6 y A7 (26-11-2026). Sin ninguna vía: «Paso 1» dice la frase común con un solo botón de WhatsApp y sin
    «Conectar mi empresa →», y la tarjeta del mandatario no manda a la clave. Con cualquier vía, lo de siempre."""
    r = recorridos["paso1"]
    ninguna = r["ninguna"]
    assert ninguna["paso1"] == {"lead": False, "prep": True, "conectar": False,
                                "wa": [["Escribir por WhatsApp", WA_CONECTAR, "btn btn-ghost btn-chico"]]}
    # en «Elige cómo conectarte» el único botón de WhatsApp es el de la tarjeta de la clave
    assert [x[0] for x in ninguna["prepWa"]] == ["Escribir por WhatsApp"] and ninguna["prepWa"][0][1] == WA_CONECTAR
    # al salir de la cuenta se repone lo original (nada de la sesión anterior queda a la vista)
    assert r["alSalir"]["paso1"] == PASO1_ORIGINAL
    # decisión del dueño 03-12-2026: sin Mandatario Digital en la primera versión. Antes «mandPrep» fotografiaba la tarjeta
    # del mandato y «soloMandatario» contaba como vía lista (PASO1_ORIGINAL y B10 «la otra opción»); ahora la única vía
    # es la clave: con el RUT del mandatario y sin canal, «Paso 1» se lee igual que sin ninguna vía
    for nombre in ("soloClave", "lasDos"):
        assert r[nombre]["paso1"] == PASO1_ORIGINAL, nombre
    assert r["soloMandatario"]["paso1"] == ninguna["paso1"]
    assert r["soloMandatario"]["prepQue"] == "Mientras tanto, escríbenos y te avisamos apenas puedas conectar tu empresa."
    assert [x[0] for x in r["soloMandatario"]["prepWa"]] == ["Escribir por WhatsApp"]
    # si el estado del SII no llegó, no se sabe si hay mandatario: sin canal, se dice lo que hoy es seguro
    assert r["sinEstadoSii"]["paso1"]["prep"] is True and r["sinEstadoSii"]["paso1"]["conectar"] is False


@con_node
def test_guion_dice_cuantos_minutos_quedan_para_la_clave(recorridos):
    """B11 (26-11-2026): N sale del reloj de la pantalla (20 segundos antes que el servidor), en singular con 1, y con
    menos de un minuto su propia frase. Recién confirmado el código (600 s del servidor) dice 10."""
    r = recorridos["plazoDelPaso"]
    frase = "✓ Celular confirmado. Tienes {} para escribir tu RUT y tu clave del SII."
    menos = "✓ Celular confirmado. Te queda menos de un minuto para escribir tu RUT y tu clave del SII."
    assert r == {"s600": frase.format("10 minutos"), "s200": frase.format("3 minutos"), "s110": frase.format("2 minutos"),
                 "s109": frase.format("1 minuto"), "s80": frase.format("1 minuto"), "s79": menos, "s21": menos}
    # justo después de confirmar el código, en el recorrido completo
    assert recorridos["conCelular"]["clave"]["listo"] == frase.format("10 minutos")


@con_node
def test_guion_paso_1_se_pinta_apenas_se_sabe_si_hay_canal(recorridos):
    """A6: «Paso 1» no espera a que respondan el cierre y el estado del SII. Apenas se lee la verificación (sin canal y
    sin mandatario) ya no se ve el texto de hoy ni «Conectar mi empresa →», y queda un solo botón de WhatsApp."""
    assert recorridos["paso1AlLeer"] == {"lead": False, "prep": True, "conectar": False,
                                         "wa": [["Escribir por WhatsApp", WA_CONECTAR, "btn btn-ghost btn-chico"]]}


@con_node
def test_guion_al_volver_a_la_pestana_dice_los_minutos_que_quedan(recorridos):
    """B11: quien deja la pestaña para buscar su clave y vuelve con el plazo vigente lee lo que de verdad le queda (no
    los 10 minutos del comienzo). Lo escrito sigue ahí, no aparece ningún aviso y no se llama al servidor."""
    r = recorridos["plazoAlVolver"]
    frase = "✓ Celular confirmado. Tienes {} para escribir tu RUT y tu clave del SII."
    assert r["alEntrar"]["listo"] == frase.format("10 minutos")
    assert r["alVolver"]["listo"] == frase.format("2 minutos")  # 600 s − 20 s de margen − 480 s = 100 s
    assert r["alVolver"]["visibles"] == ["f-sii"] and r["alVolver"]["err"] == ""
    assert (r["alVolver"]["clave"], r["alVolver"]["tipoClave"]) == (CLAVE, "text")
    assert r["llamadas"] == ["GET /api/sii/verificacion-sms"] and r["focos"] == []


@con_node
def test_guion_escribir_mi_clave_de_nuevo_lleva_el_foco_a_lo_que_esta_a_la_vista(recorridos):
    assert recorridos["foco"] == {
        "faltaConfirmar": [["b-sms", False]], "faltaConfirmarSinCelular": [["s-tel", False]],
        "hayCodigo": [["s-codigo", False]], "confirmado": [["sii-rut", False]], "confirmadoConRut": [["sii-clave", False]],
        "seFueAntes": []}  # si lo que se iba a enfocar ya no está a la vista, el foco no se mueve


@con_node
def test_guion_cuenta_sin_celular_lo_escribe_una_vez(recorridos):
    r = recorridos["sinCelular"]
    assert r["imprevistas"] == []
    inicio = r["inicio"]
    assert inicio["visibles"] == ["f-sms"] and inicio["telCaja"] is True and inicio["aviso"] == AVISO_SIN
    assert inicio["sinNumero"] is None
    # vacío o mal escrito: queda marcado en su campo y no se envía nada
    assert r["vacio"] == {"err": "Escribe tu celular.", "llamadas": 1}
    assert r["fijo"] == {"err": CELULAR_MALO, "llamadas": 1}
    assert r["codigo"]["visibles"] == ["f-scodigo"] and r["codigo"]["enviado"] == ENVIADO and r["codigo"]["otroNumero"] is True
    # «Cambiar número»: vuelve al primer paso con lo escrito, para corregirlo
    assert r["cambiar"]["visibles"] == ["f-sms"] and r["cambiar"]["tel"].strip() == "+56 9 8765 4321"
    assert r["fin"]["visibles"] == ["f-sii"] and r["fin"]["tel"] == ""
    cuerpos = [(x["clave"], x["cuerpo"]) for x in r["llamadas"] if x["cuerpo"] is not None]
    assert cuerpos == [("POST /api/sii/verificacion-sms", {"telefono": "+56 9 8765 4321"})] * 2 + \
        [("POST /api/sii/verificacion-sms/confirmar", {"codigo": "123456", "telefono": "+56 9 8765 4321"})]
    _nunca_a_lo_escondido(r["focos"])
    # si la pantalla no alcanzó a preguntar, el servidor lo dice al pedir el código y recién ahí aparece el campo
    r = recorridos["sinEstado"]
    assert r["inicio"]["visibles"] == ["f-sms"] and r["inicio"]["telCaja"] is False and r["inicio"]["aviso"] == AVISO_PLANTILLA
    assert r["despues"]["telCaja"] is True and (r["despues"]["aviso"], r["despues"]["err"]) == (AVISO_SIN, FALTA_CELULAR)
    assert r["focos"][-1] == ["s-tel", False]


@con_node
def test_guion_al_salir_no_queda_nada_de_la_persona(recorridos):
    r = recorridos["salir"]
    assert (r["antes"]["codigo"], r["antes"]["clave"], r["antes"]["tipoClave"]) == ("123", CLAVE, "text")
    # al dejar la página (también con la flecha «atrás»): ni la clave ni el código
    assert (r["alDejarLaPagina"]["codigo"], r["alDejarLaPagina"]["clave"]) == ("", "")
    assert (r["alDejarLaPagina"]["ver"], r["alDejarLaPagina"]["tipoClave"]) == SIN_ESCONDER
    # al salir de la cuenta: tampoco la terminación de su celular
    fuera = r["alSalir"]
    assert "4321" in json.dumps(r["alDejarLaPagina"]) and "4321" not in json.dumps(fuera)
    assert fuera["visibles"] == ["f-sms"] and (fuera["aviso"], fuera["enviado"]) == (AVISO_PLANTILLA, "")
    assert fuera["sinNumero"] is None
    # y con el canal WhatsApp se dice «por WhatsApp»
    w = recorridos["whatsapp"]
    assert w["inicio"]["aviso"] == "Te mandamos un código de 6 números por WhatsApp al celular terminado en 4321."
    assert w["codigo"]["enviado"] == ("Te enviamos un código por WhatsApp al celular terminado en 4321. Puede tardar un "
                                      "minuto en llegar. Escríbelo aquí.")


@con_node
def test_guion_revisa_el_celular_escrito_igual_que_el_servidor(recorridos):
    """El número que la persona escribe (cuenta sin celular) se revisa en la pantalla con la misma regla del servidor."""
    def servidor(t: str) -> bool:
        try:
            acceso_celular.normalizar(t)
            return True
        except HTTPException:
            return False

    assert recorridos["celulares"] == [servidor(t) for t in CELULARES]
    assert recorridos["celulares"][:5] == [True] * 5 and not any(recorridos["celulares"][5:])


@con_node
def test_guion_el_sobre_que_arma_la_pantalla_lo_acepta_el_servidor(cuenta_con_celular, tmp_path):
    """De punta a punta con el servidor de verdad: el guion cifra con la llave pública que entrega el servidor, y el
    sobre que sale de ahí se guarda solo después de confirmar el código. Solo el trabajo del SII lo abre."""
    c, eid, _ = cuenta_con_celular
    r = _correr(tmp_path, c.get("/api/sii/llave-publica").json(), solo=["conCelular"])["conCelular"]
    sobre = next(x["cuerpo"] for x in r["llamadas"] if x["clave"] == "PUT /api/empresa/sii")
    assert sobre["empresa"] == eid and CLAVE not in json.dumps(sobre)
    assert c.put("/api/empresa/sii", json=sobre).status_code == 403  # el sobre solo no basta: falta el código
    verificar_sms(c, telefono="")
    assert c.put("/api/empresa/sii", json=sobre).status_code == 200
    with sesion() as s:
        guardado = s.get(Empresa, eid).sii_clave_cifrada
    assert guardado.startswith("rsa1.") and CLAVE not in guardado
    assert claves_sii.abrir_sobre(guardado, eid) == ("12345678-5", CLAVE)


# ================================================================ 4. el arranque local (tests/servidor_local_sms.py)

def test_el_arranque_local_se_niega_en_produccion_y_en_cloud_run():
    """En un proceso aparte, como lo correría una persona: termina con error antes de cargar la aplicación."""
    base = {"SYSTEMROOT": os.environ.get("SYSTEMROOT", ""), "PYTHON_DOTENV_DISABLED": "1",
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
    for extra, frase in (({"ENTORNO": "produccion"}, "no parte con ENTORNO=produccion"),
                         ({"ENTORNO": " Produccion "}, "no parte con ENTORNO=produccion"),
                         ({"ENTORNO": "desarrollo", "K_SERVICE": "kickoffiva"}, "no parte en Cloud Run"),
                         ({"CLOUD_RUN_JOB": "kickoffiva-sync-sii"}, "no parte en Cloud Run")):
        r = subprocess.run([sys.executable, str(RAIZ / "tests" / "servidor_local_sms.py")], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", cwd=RAIZ, env=base | extra, timeout=60,
                           check=False)
        assert r.returncode != 0 and frase in r.stderr, (extra, r.stderr[-300:])
        assert "localhost" not in r.stdout and "CÓDIGO" not in r.stdout + r.stderr, extra


def test_el_arranque_local_revisa_primero_el_entorno_y_despues_la_configuracion(monkeypatch):
    from tests import servidor_local_sms as local
    assert local.motivo_para_no_partir({}) is None and local.motivo_para_no_partir({"ENTORNO": "desarrollo"}) is None
    for entorno in ({"K_SERVICE": "x"}, {"CLOUD_RUN_JOB": "x"}, {"ENTORNO": "produccion"}, {"ENTORNO": "PRODUCCION"}):
        assert "solo para un computador de desarrollo" in local.motivo_para_no_partir(entorno), entorno
    # con la configuración ya cargada (ENTORNO también puede venir del archivo .env): ni producción ni otro canal
    for cambio, frase in (({"entorno": "produccion"}, "no parte en producción"),
                          ({"sms_canal": "ninguno"}, "SMS_CANAL=simulado"), ({"sms_canal": "whatsapp"}, "SMS_CANAL=simulado")):
        with monkeypatch.context() as m:
            m.setattr(verificacion_sms, "config", replace(verificacion_sms.config, **cambio))
            with pytest.raises(SystemExit) as x:
                local.preparar(lambda texto: None)
            assert frase in str(x.value), cambio
        assert "enviar" not in vars(verificacion_sms._simulado)  # el canal simulado quedó como estaba
    with monkeypatch.context() as m:
        m.setenv("K_SERVICE", "kickoffiva")
        with pytest.raises(SystemExit):
            local.preparar(lambda texto: None)
    assert "enviar" not in vars(verificacion_sms._simulado)


def test_el_arranque_local_muestra_el_codigo_solo_en_la_ventana(cuenta, caplog):
    """El código de prueba aparece en la ventana de quien arrancó el servidor, sin el número. La aplicación sigue
    sin escribirlo en sus registros ni en sus respuestas."""
    from tests import servidor_local_sms as local
    c, _, uid = cuenta
    ventana: list[str] = []
    deshacer = local.preparar(ventana.append)
    try:
        with caplog.at_level(logging.DEBUG):
            r = _pedir(c, CELULAR_PRUEBA)
        codigo = verificacion_sms.ultimo_simulado()
        assert r.status_code == 200 and re.fullmatch(r"\d{6}", codigo) and codigo not in r.text
        assert len(ventana) == 1 and codigo in ventana[0] and "CÓDIGO DE PRUEBA" in ventana[0]
        sin_codigo = ventana[0].replace(codigo, "")
        assert not re.search(r"\d{4}", sin_codigo)  # ni el número ni su terminación
        assert codigo not in "\n".join(x.getMessage() for x in caplog.records)
        assert _confirmar(c, codigo, CELULAR_PRUEBA).status_code == 200  # el mismo código que se confirma
    finally:
        deshacer()
    assert "enviar" not in vars(verificacion_sms._simulado)
    envejecer_codigos(uid)
    assert _pedir(c, CELULAR_PRUEBA).status_code == 200 and len(ventana) == 1  # deshecho: ya no muestra nada


def test_el_arranque_local_no_entra_a_la_imagen_y_la_aplicacion_no_tiene_rutas_de_prueba():
    copiado = re.findall(r"^COPY\s+(\S+)", (RAIZ / "Dockerfile").read_text(encoding="utf-8"), re.M)
    assert copiado and not [c for c in copiado if c in (".", "./") or c.startswith("tests")]
    assert "tests" in (RAIZ / ".dockerignore").read_text(encoding="utf-8").split()
    # ninguna ruta de la aplicación entrega el código simulado ni existe solo para desarrollo
    from fastapi.routing import APIRoute

    from app.main import app

    def rutas(contenedor):
        for r in getattr(contenedor, "routes", []):
            if isinstance(r, APIRoute):
                yield r
            elif hasattr(r, "original_router"):  # routers incluidos con include_router
                yield from rutas(r.original_router)
            else:
                yield from rutas(r)

    caminos = sorted({r.path for r in rutas(app)})
    assert len(caminos) > 60  # se recorrieron de verdad las rutas de la aplicación
    assert [p for p in caminos if "verificacion-sms" in p] == ["/api/sii/verificacion-sms",
                                                              "/api/sii/verificacion-sms/confirmar"]
    assert not [p for p in caminos if re.search(r"desarrollo|simulado|/dev(/|$)", p)]
    fuentes = {p.relative_to(RAIZ).as_posix(): p.read_text(encoding="utf-8") for p in (RAIZ / "app").rglob("*.py")}
    assert not [n for n, t in fuentes.items() if "servidor_local_sms" in t]
    assert not [n for n, t in fuentes.items() if n.startswith("app/rutas/") and re.search(r"ultimo_simulado|_simulados?\b", t)]
    # y el canal simulado de la aplicación sigue sin registrar nada: el único que muestra el código es el arranque local
    simulado = fuentes["app/miva/verificacion_sms.py"]
    clase = simulado[simulado.index("class EnviadorSimulado"):simulado.index("class SinProveedor")]
    assert "log." not in clase and "print(" not in clase
