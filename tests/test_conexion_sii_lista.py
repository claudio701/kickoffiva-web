"""Regla común «¿se puede conectar hoy una empresa con el SII?» (app/miva/verificacion_sms.py) y la pregunta
frecuente de la portada que cambia mientras no se pueda (A4, aprobado por el dueño el 26-11-2026).

Los dos estados se prueban cambiando la configuración en memoria (nunca el .env)."""

import base64
import json
import re
import uuid
from dataclasses import replace
from datetime import timedelta
from html.parser import HTMLParser
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app import claves_sii
from app.db import motor, sesion
from app.miva import cuentas, verificacion_sms
from app.modelos import Usuario
from app.rutas import miva as rutas_miva
from app.rutas import paginas
from app.seguridad import LimiteMemoria
from kiko import conocimiento
from sqlalchemy import event
from sqlalchemy.orm import Session
from tests.ayuda_sms import CELULAR_PRUEBA

RUT_VALIDO = "22.222.222-2"
PREGUNTA_CLAVE = "¿Tengo que darles mi clave del SII?"
# textos aprobados por el dueño el 03-12-2026: esta pregunta sigue en conocimiento.FAQ pero no se muestra en la portada
DIA_28 = "¿Cómo calculan mi IVA el día 28"
FRASE = "La conexión con el SII todavía está en preparación."
# Texto exacto aprobado (ítem 4 del barrido de textos, 26-11-2026); reemplazado por decisión del dueño 03-12-2026 (sin
# Mandatario Digital en la primera versión; texto de cumplimiento del flujo con clave)
A4 = ("No. Hoy no hay dónde ingresarla: la conexión con el SII está en preparación y no tiene fecha. Nadie de Kickoff te "
      "la pedirá por chat, WhatsApp ni correo.")


def _config(monkeypatch, *, rut="", canal="ninguno", entorno="pruebas", llave=True):
    """Configura las dos vías: RUT del mandatario, canal del código, entorno y llave para cifrar la clave (KMS)."""
    monkeypatch.setattr(verificacion_sms, "config", replace(verificacion_sms.config, sii_mandatario_rut=rut,
                                                            sms_canal=canal, entorno=entorno))
    monkeypatch.setattr(claves_sii, "config", replace(claves_sii.config, llaves_modo="kms",
                                                      kms_llave_sii_rsa="projects/p/llave" if llave else ""))


def _sin_conexion(monkeypatch):
    _config(monkeypatch, llave=False)  # como hoy en producción: sin RUT del mandatario, sin canal y sin llave


def _con_conexion(monkeypatch):
    _config(monkeypatch, canal="simulado")  # la clave: canal y llave


# ---------- las tres funciones ----------

@pytest.mark.parametrize("rut, canal, entorno, llave, mandatario, clave", [
    ("", "ninguno", "produccion", False, False, False),            # producción hoy
    ("", "", "produccion", True, False, False),                    # sin canal, aunque haya llave
    ("", "identity_platform", "produccion", True, False, False),   # canal elegido sin configuración
    ("", "simulado", "produccion", True, False, False),            # simulado no cuenta en producción
    ("", "whatsapp", "produccion", False, False, False),           # canal sin llave para cifrar la clave
    ("", "whatsapp", "produccion", True, False, True),             # canal y llave
    ("", "simulado", "pruebas", True, False, True),
    (RUT_VALIDO, "ninguno", "produccion", False, True, False),     # solo el mandatario
    ("22222222-2", "ninguno", "produccion", False, True, False),
    ("22.222.222-3", "ninguno", "produccion", False, False, False),  # dígito verificador malo
    ("   ", "ninguno", "produccion", False, False, False),
    (RUT_VALIDO, "whatsapp", "produccion", True, True, True),      # las dos vías
])
def test_las_tres_funciones(monkeypatch, rut, canal, entorno, llave, mandatario, clave):
    _config(monkeypatch, rut=rut, canal=canal, entorno=entorno, llave=llave)
    assert verificacion_sms.mandatario_listo() is mandatario
    assert verificacion_sms.clave_lista() is clave
    assert verificacion_sms.conexion_sii_lista() is (mandatario or clave)
    assert verificacion_sms.rut_mandatario() == ("22.222.222-2" if mandatario else None)


def test_llave_local_cuenta_como_disponible(monkeypatch):
    """Fuera de KMS (pruebas y desarrollo) la llave para cifrar está siempre: basta el canal."""
    monkeypatch.setattr(verificacion_sms, "config", replace(verificacion_sms.config, sii_mandatario_rut="",
                                                            sms_canal="simulado", entorno="pruebas"))
    monkeypatch.setattr(claves_sii, "config", replace(claves_sii.config, llaves_modo="local"))
    assert verificacion_sms.clave_lista() is True and verificacion_sms.conexion_sii_lista() is True


def test_se_leen_en_cada_llamada(monkeypatch):
    """Sin reiniciar nada: el día que se cargue el RUT o se encienda el canal, la regla cambia sola."""
    _sin_conexion(monkeypatch)
    assert verificacion_sms.conexion_sii_lista() is False
    monkeypatch.setattr(verificacion_sms, "config", replace(verificacion_sms.config, sii_mandatario_rut=RUT_VALIDO))
    assert verificacion_sms.mandatario_listo() is True and verificacion_sms.conexion_sii_lista() is True
    monkeypatch.setattr(verificacion_sms, "config", replace(verificacion_sms.config, sii_mandatario_rut=""))
    assert verificacion_sms.conexion_sii_lista() is False


def test_mi_iva_usa_la_misma_regla(monkeypatch):
    """La tarjeta del Mandatario (sii.mandatario.rut en /api/sii/estado) sale de la misma regla."""
    est = SimpleNamespace(mandatario_avisado=None, estado="nunca", via=None, mensaje_codigo=None, ultima_ok=None,
                          ultimo_intento=None, abrir=lambda: {})
    e = SimpleNamespace(sii_clave_cifrada=None)
    _sin_conexion(monkeypatch)
    assert rutas_miva._estado_sii(e, est)["mandatario"]["rut"] is None
    _config(monkeypatch, rut="22222222-2")
    assert rutas_miva._estado_sii(e, est)["mandatario"]["rut"] == "22.222.222-2" == verificacion_sms.rut_mandatario()


# ---------- globales de Jinja ----------

@pytest.mark.parametrize("rut, canal, esperado", [
    ("", "ninguno", "False|False|False"), (RUT_VALIDO, "ninguno", "True|True|False"),
    ("", "simulado", "True|False|True"), (RUT_VALIDO, "simulado", "True|True|True")])
def test_globales_de_jinja(monkeypatch, rut, canal, esperado):
    _config(monkeypatch, rut=rut, canal=canal)
    t = paginas.plantillas.env.from_string("{{ conexion_sii_lista() }}|{{ mandatario_listo() }}|{{ clave_lista() }}")
    assert t.render() == esperado


# ---------- portada: pregunta frecuente visible y JSON-LD ----------

class _Faq(HTMLParser):
    """(pregunta, respuesta) de cada <details> de la portada, como texto (sin el enlace a la política)."""

    def __init__(self):
        super().__init__()
        self.items, self._donde, self._actual = [], None, None

    def handle_starttag(self, tag, attrs):
        if tag == "details":
            self._actual = ["", ""]
        elif self._actual is not None and tag in ("summary", "p"):
            self._donde = 0 if tag == "summary" else 1

    def handle_endtag(self, tag):
        if tag in ("summary", "p"):
            self._donde = None
        elif tag == "details" and self._actual is not None:
            self.items.append(tuple(self._actual))
            self._actual = None

    def handle_data(self, data):
        if self._actual is not None and self._donde is not None:
            self._actual[self._donde] += data


def _portada(cliente) -> tuple[list[tuple[str, str]], list[tuple[str, str]], str]:
    html = cliente.get("/").text
    p = _Faq()
    p.feed(html)
    visibles = [i for i in p.items if i[0] in {f["pregunta"] for f in conocimiento.FAQ}]
    ld = next(d for d in (json.loads(b) for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>',
                                                           html, re.S))
              if d.get("@type") == "FAQPage")
    google = [(q["name"], q["acceptedAnswer"]["text"]) for q in ld["mainEntity"]]
    return visibles, google, html


def test_a4_texto_exacto_y_faq_intacta():
    assert conocimiento.FAQ_PREPARACION == {PREGUNTA_CLAVE: A4}
    assert PREGUNTA_CLAVE in [p["pregunta"] for p in conocimiento.FAQ]  # la pregunta existe en la portada
    original = next(p["respuesta"] for p in conocimiento.FAQ if p["pregunta"] == PREGUNTA_CLAVE)
    # decisión del dueño 03-12-2026: sin Mandatario Digital (antes empezaba «No necesariamente: tienes dos vías.»)
    assert original.startswith("No: nunca se la pasas a nadie de nuestro equipo.") and FRASE not in original


def test_portada_sin_conexion_muestra_a4_y_google_lee_lo_mismo(cliente, monkeypatch):
    _sin_conexion(monkeypatch)
    visibles, google, html = _portada(cliente)
    # textos aprobados por el dueño el 03-12-2026: la pregunta del día 28 no se muestra (ni se le entrega a Google)
    esperado = [(p["pregunta"], A4 if p["pregunta"] == PREGUNTA_CLAVE else p["respuesta"]) for p in conocimiento.FAQ
                if not p["pregunta"].startswith(DIA_28)]
    assert visibles == esperado
    assert google == esperado  # lo que lee Google es lo que se ve
    assert '<a href="/privacidad/">política de privacidad</a>' in html  # el enlace de la política sigue (cierre)
    # la lista FAQ no se tocó
    assert next(p["respuesta"] for p in conocimiento.FAQ if p["pregunta"] == PREGUNTA_CLAVE) != A4


@pytest.mark.parametrize("como", ["clave", "mandatario"])
def test_portada_con_conexion_muestra_la_respuesta_de_siempre(cliente, monkeypatch, como):
    if como == "clave":
        _con_conexion(monkeypatch)
    else:
        _sin_conexion(monkeypatch)
        monkeypatch.setattr(verificacion_sms, "config", replace(verificacion_sms.config, sii_mandatario_rut=RUT_VALIDO))
    assert verificacion_sms.conexion_sii_lista() is True
    visibles, google, html = _portada(cliente)
    # textos aprobados por el dueño el 03-12-2026: la pregunta del día 28 no se muestra
    esperado = [(p["pregunta"], p["respuesta"]) for p in conocimiento.FAQ if not p["pregunta"].startswith(DIA_28)]
    assert visibles == esperado and google == esperado
    assert A4 not in html and FRASE not in json.dumps(google, ensure_ascii=False)


def test_portada_cambia_sin_reiniciar(cliente, monkeypatch):
    """Cada visita lee la configuración de ese momento (nada queda guardado entre una y otra)."""
    _sin_conexion(monkeypatch)
    assert dict(_portada(cliente)[1])[PREGUNTA_CLAVE] == A4
    monkeypatch.setattr(verificacion_sms, "config", replace(verificacion_sms.config, sii_mandatario_rut=RUT_VALIDO))
    assert dict(_portada(cliente)[1])[PREGUNTA_CLAVE] != A4
    monkeypatch.setattr(verificacion_sms, "config", replace(verificacion_sms.config, sii_mandatario_rut=""))
    assert dict(_portada(cliente)[1])[PREGUNTA_CLAVE] == A4


def test_b1_dia_28_igual_con_y_sin_conexion(cliente, monkeypatch):
    """Textos aprobados por el dueño el 03-12-2026: la pregunta del día 28 (B1) sigue en conocimiento.FAQ, pero la
    portada no la muestra ni se la entrega a Google, con o sin conexión."""
    pregunta = "¿Cómo calculan mi IVA el día 28 si el SII aún no publica nada?"
    assert pregunta in [p["pregunta"] for p in conocimiento.FAQ]
    for estado in (_sin_conexion, _con_conexion):
        estado(monkeypatch)
        visibles, google, html = _portada(cliente)
        assert pregunta not in dict(visibles) and pregunta not in dict(google) and pregunta not in html


# ---------- asistente: guía de Mi IVA y prompt ----------

def test_guia_mi_iva_trae_los_textos_de_preparacion():
    g = conocimiento.GUIA_SITIO["mi_iva"]
    assert g["que_es_preparacion"] == ("Mi IVA es el área de clientes: ahí creas tu cuenta, gratis para tu primera "
                                       "empresa. La conexión con el SII todavía está en preparación.")
    assert g["paso_siguiente_preparacion"] == ("Crea tu cuenta en el link. Escríbenos y te avisamos apenas puedas "
                                               "conectar tu empresa. Nunca escribas la clave en este chat.")
    assert g["paso_siguiente_preparacion"].format(**conocimiento.VALORES) == g["paso_siguiente_preparacion"]


def test_prompt_recibe_conexion_sii_lista(monkeypatch, tmp_path):
    plantilla = tmp_path / "prompt.md"
    plantilla.write_text("{% if conexion_sii_lista %}CON{% else %}SIN{% endif %} {{ precio_plan }}", encoding="utf-8")
    _sin_conexion(monkeypatch)
    assert conocimiento.prompt_sistema(plantilla) == f"SIN {conocimiento.VALORES['precio_plan']}"
    sin = conocimiento.prompt_sistema()  # el prompt real se arma en los dos estados
    _con_conexion(monkeypatch)
    assert conocimiento.prompt_sistema(plantilla) == f"CON {conocimiento.VALORES['precio_plan']}"
    con = conocimiento.prompt_sistema()
    assert sin and con and "{{" not in sin + con


# ---------- Identity Platform ----------

RUTA_SMS = "/api/sii/verificacion-sms"
RUTA_IDENTITY = "/mi-iva/verificar-celular"
OTRO_CELULAR = "+56 9 1111 2222"


def _token_sintetico(nombre: str) -> str:
    """Con forma de token de Firebase (cabecera RS256 con kid), pero sin firma válida: aquí la verificación de Google
    está simulada (fixture `identity`)."""
    def segmento(datos: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(datos).encode()).rstrip(b"=").decode()
    cabecera = segmento({"alg": "RS256", "kid": "llave-sintetica", "typ": "JWT"})
    return f"{cabecera}.{segmento({'nombre': nombre})}.ZmlybWE"


TOKEN_PRUEBA = _token_sintetico("id-token-sintetico")


def _crear_cuenta(cliente, telefono=""):
    r = cliente.post("/api/auth/register", json={
        "nombre": "Persona de prueba", "email": f"identity-{uuid.uuid4().hex}@example.com",
        "password": "clave-de-prueba", "telefono": telefono, "consentimiento": {"terminos": True},
        "empresa": {"nombre": "Empresa de prueba", "rut": RUT_VALIDO},
    })
    assert r.status_code == 201
    return r.json()["user"]["id"]


def _otro_cliente(cliente, uid=None):
    cabeceras = {"Origin": "http://testserver"}
    if uid is not None:
        cabeceras["Authorization"] = "Bearer " + cuentas.crear_sesion(uid)
    return TestClient(cliente.app, headers=cabeceras)


@pytest.fixture()
def identity(monkeypatch):
    _config(monkeypatch, canal="identity_platform")
    monkeypatch.setattr(verificacion_sms, "config", replace(
        verificacion_sms.config, identity_platform_api_key="api-key-de-prueba",
        identity_platform_auth_domain="prueba.firebaseapp.com", identity_platform_project_id="prueba",
        identity_platform_app_id="app-de-prueba", identity_platform_tenant_id="tenant-temporal"))
    monkeypatch.setattr(claves_sii, "config", replace(claves_sii.config, llaves_modo="local"))
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    monkeypatch.setattr(rutas_miva, "_limite_registro", LimiteMemoria(maximo=5, ventana_seg=3600))
    monkeypatch.delenv("FIREBASE_AUTH_EMULATOR_HOST", raising=False)
    reloj = SimpleNamespace(ahora=verificacion_sms.base.ahora())
    monkeypatch.setattr(verificacion_sms.base, "ahora", lambda: reloj.ahora)

    # La ruta nueva (L-IDP, B1): google.oauth2.id_token.verify_firebase_token con el transporte de google-auth. Aquí
    # se simula la verificación; las pruebas con tokens RS256 firmados de verdad están en tests/test_e1_idp.py.
    from google.auth import exceptions as errores_google
    from google.oauth2 import id_token as tokens_google

    transporte = object()
    prueba = {"iss": "https://securetoken.google.com/prueba", "aud": "prueba", "sub": f"prueba-{uuid.uuid4().hex}",
              "phone_number": "+" + verificacion_sms.base.normalizar(CELULAR_PRUEBA),
              "auth_time": int(reloj.ahora.timestamp()), "firebase": {"sign_in_provider": "phone", "tenant": "tenant-temporal"}}
    verificar, borrar = Mock(return_value=prueba), Mock()
    monkeypatch.setattr(tokens_google, "verify_firebase_token", verificar)
    monkeypatch.setattr(verificacion_sms, "_transporte_google", lambda: transporte, raising=False)
    # B3: el borrado de la cuenta en Google tampoco sale a la red.
    monkeypatch.setattr(verificacion_sms, "_borrar_cuenta_google", borrar, raising=False)
    return SimpleNamespace(reloj=reloj, prueba=prueba, verificar=verificar, transporte=transporte, borrar=borrar,
                           invalido=errores_google.InvalidValue)


def _pedir_identity(cliente, telefono=CELULAR_PRUEBA):
    return cliente.post(RUTA_SMS, json={"identityPlatform": True, "telefono": telefono})


def _confirmar_identity(cliente, telefono=CELULAR_PRUEBA, token=TOKEN_PRUEBA):
    return cliente.post(RUTA_SMS + "/confirmar", json={"idToken": token, "telefono": telefono})


def test_identity_prepara_y_habilita_la_clave_solo_en_esta_sesion(cliente, identity, monkeypatch):
    uid = _crear_cuenta(cliente)
    monkeypatch.setattr(rutas_miva, "config", replace(rutas_miva.config, sii_clave_en_claro=True))
    monkeypatch.setattr(rutas_miva.disparar, "sincronizar_ya", lambda *_: None)
    clave = {"rutSii": RUT_VALIDO, "claveSii": "clave-sii-sintetica"}
    assert cliente.put("/api/empresa/sii", json=clave).status_code == 403
    assert cliente.get(RUTA_SMS).json()["identityPlatform"] is True
    assert cliente.post(RUTA_SMS, json={"telefono": CELULAR_PRUEBA}).json() == {"identityPlatform": True}
    r = _pedir_identity(cliente)
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    assert r.json() == {"identityPlatform": True, "canal": "sms", "telefono": identity.prueba["phone_number"]}
    assert _pedir_identity(cliente).status_code == 429
    with _otro_cliente(cliente, uid) as otro:
        assert _confirmar_identity(otro).status_code == 401
        identity.verificar.assert_not_called()
        assert _confirmar_identity(cliente).status_code == 200
        assert cliente.get(RUTA_SMS).json()["vigente"] is True
        assert otro.get(RUTA_SMS).json()["vigente"] is False
        assert otro.put("/api/empresa/sii", json=clave).status_code == 403
    assert cliente.put("/api/empresa/sii", json=clave).status_code == 200
    identity.verificar.assert_called_once_with(TOKEN_PRUEBA, identity.transporte, audience="prueba")
    identity.borrar.assert_not_called()  # el barrido es diferido y limitado al tenant
    with sesion() as s:
        u = s.get(Usuario, uid)  # lote 2D: queda solo como contacto, no como forma de entrar
        assert u.telefono_verificado is False and u.telefono_hash is None
    assert _confirmar_identity(cliente).status_code == 401


@pytest.mark.parametrize("cambio", ["telefono", "proveedor", "antiguo", "tenant"])
def test_identity_rechaza_prueba_que_no_corresponde_a_la_solicitud(cliente, identity, cambio):
    _crear_cuenta(cliente, CELULAR_PRUEBA)
    r = _pedir_identity(cliente, OTRO_CELULAR)
    assert r.json()["telefono"] == identity.prueba["phone_number"]  # prevalece el teléfono de la cuenta
    if cambio == "telefono":
        identity.prueba["phone_number"] = "+" + verificacion_sms.base.normalizar(OTRO_CELULAR)
    elif cambio == "proveedor":
        identity.prueba["firebase"]["sign_in_provider"] = "password"
    elif cambio == "antiguo":
        identity.prueba["auth_time"] -= 1
    else:
        identity.prueba["firebase"]["tenant"] = "otro-tenant"
    assert _confirmar_identity(cliente, OTRO_CELULAR).status_code == 401
    assert cliente.get(RUTA_SMS).json()["vigente"] is False


def test_identity_rechaza_reusar_la_autenticacion_aunque_cambie_el_token(cliente, identity):
    _crear_cuenta(cliente)
    with _otro_cliente(cliente) as otra_cuenta:
        _crear_cuenta(otra_cuenta)
        assert _pedir_identity(cliente).status_code == 200
        assert _pedir_identity(otra_cuenta).status_code == 200
        assert _confirmar_identity(cliente).status_code == 200
        assert _confirmar_identity(otra_cuenta, token=_token_sintetico("id-token-refrescado")).status_code == 401
        assert otra_cuenta.get(RUTA_SMS).json()["vigente"] is False


def test_identity_no_verifica_si_vencio_la_solicitud(cliente, identity):
    _crear_cuenta(cliente)
    assert _pedir_identity(cliente).status_code == 200
    identity.reloj.ahora += verificacion_sms.base.VIGENCIA + timedelta(seconds=1)
    assert _confirmar_identity(cliente).status_code == 401
    identity.verificar.assert_not_called()


def test_identity_consume_antes_de_bloquear_usuario_y_revalida_el_telefono(cliente, identity, monkeypatch):
    _crear_cuenta(cliente)
    assert _pedir_identity(cliente).status_code == 200
    orden = []

    def observar_consumo(con, cursor, sql, parametros, contexto, muchos):
        if sql.startswith("UPDATE codigos_acceso SET usado="):
            orden.append("consumir")

    original = Session.get

    def leer_usuario(s, modelo, *args, **kw):
        u = original(s, modelo, *args, **kw)
        if modelo is Usuario and kw.get("with_for_update"):
            orden.append("bloquear_usuario")
            assert kw.get("populate_existing")
            # Lo que vería el SELECT al adquirir el bloqueo si cambió el teléfono desde que leyó la solicitud.
            u.sellar(u.abrir() | {"telefono": OTRO_CELULAR})
        return u

    bd = motor()
    event.listen(bd, "before_cursor_execute", observar_consumo)
    try:
        with monkeypatch.context() as m:
            m.setattr(Session, "get", leer_usuario)
            assert _confirmar_identity(cliente).status_code == 401
    finally:
        event.remove(bd, "before_cursor_execute", observar_consumo)
    assert orden == ["consumir", "bloquear_usuario"]
    assert _confirmar_identity(cliente).status_code == 200  # el rechazo revirtió el consumo


def test_paso_sms_no_toca_la_huella_de_ingreso_ni_la_consulta(monkeypatch):
    """Lote 2D: el paso solo anota el contacto; no bloquea ni consulta la huella de ingreso, y no marca verificado."""
    s = Mock()
    s.get_bind.return_value.dialect.name = "postgresql"
    cerrar = Mock()
    monkeypatch.setattr(verificacion_sms, "cerrar_paso", cerrar)
    numero = verificacion_sms.base.normalizar(CELULAR_PRUEBA)
    u = SimpleNamespace(id=1, abrir=lambda: {}, sellar=Mock(), telefono_verificado=False, telefono_hash=None)
    c = SimpleNamespace()
    verificacion_sms._registrar_paso(s, u, c, "sesion-sintetica", numero, True)
    s.scalar.assert_not_called()
    s.execute.assert_not_called()
    cerrar.assert_called_once()
    assert u.telefono_hash is None
    u.sellar.assert_called_once_with({"telefono": "+" + numero})


@pytest.mark.parametrize("tipo, codigo", [("invalido", 401), ("proveedor", 503)])
def test_identity_oculta_los_errores_del_sdk(cliente, identity, caplog, tipo, codigo):
    _crear_cuenta(cliente)
    assert _pedir_identity(cliente).status_code == 200
    texto_del_sdk = "detalle-del-proveedor-sintetico"
    identity.verificar.side_effect = (identity.invalido if tipo == "invalido" else RuntimeError)(texto_del_sdk)
    r = _confirmar_identity(cliente)
    assert r.status_code == codigo
    for privado in (texto_del_sdk, TOKEN_PRUEBA, identity.prueba["phone_number"]):
        assert privado not in r.text and privado not in caplog.text
    assert cliente.get(RUTA_SMS).json()["vigente"] is False
    identity.borrar.assert_not_called()  # sin token válido no se sabe qué cuenta borrar


def test_identity_sdk_y_csp_se_limitan_a_la_pantalla_de_verificacion(cliente, identity, monkeypatch):
    sin_sesion = cliente.get(RUTA_IDENTITY, follow_redirects=False)  # B4: vuelve a Mi IVA, no un 401 en JSON
    assert sin_sesion.status_code == 303 and sin_sesion.headers["location"] == "/mi-iva"
    _crear_cuenta(cliente, CELULAR_PRUEBA)
    r = cliente.get(RUTA_IDENTITY)
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    assert "mi-iva-identity.js" in r.text and identity.prueba["phone_number"] not in r.text
    assert "https://www.gstatic.com/firebasejs/" in r.headers["Content-Security-Policy"]
    assert "https://identitytoolkit.googleapis.com" in r.headers["Content-Security-Policy"]
    principal = cliente.get("/mi-iva")
    assert "mi-iva-identity.js" not in principal.text
    assert "firebasejs" not in principal.headers["Content-Security-Policy"]
    assert "identitytoolkit" not in principal.headers["Content-Security-Policy"]
    monkeypatch.setenv("FIREBASE_AUTH_EMULATOR_HOST", "localhost:9000")
    assert cliente.get(RUTA_IDENTITY, follow_redirects=False).status_code == 303
    assert _pedir_identity(cliente).status_code == 503
    identity.verificar.assert_not_called()
