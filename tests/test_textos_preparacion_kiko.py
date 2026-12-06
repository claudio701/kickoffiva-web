"""Textos del asistente mientras no se pueda conectar una empresa con el SII (aprobados por el dueño el 26-11-2026).

- A8: bloque «en preparación» del prompt (prompts/kiko_system.md), solo sin conexión; el agente lo mira en cada turno.
- A9: guia_sitio(mi_iva) con los textos de preparación y, en la web, el WhatsApp del equipo.
- A10 y A11: respaldo sin IA (temas clave_sii y registro) con `respuesta_preparacion`.
- B4 y B13: cambios fijos, iguales con y sin conexión.

La regla es la común de app/miva/verificacion_sms.py (conexion_sii_lista). Los dos estados se prueban cambiando la
configuración en memoria (nunca el .env), como en tests/test_conexion_sii_lista.py. Los textos van tal cual los
aprobó el dueño; donde la respuesta tiene un párrafo aparte, se compara con «\\n\\n» cambiado por un espacio.
"""

import json
import re
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

import anthropic
import pytest

from app import claves_sii
from app.miva import verificacion_sms
from kiko import agente, conocimiento, respaldo
from kiko import config as kcfg
from kiko.herramientas import Contexto, crear_herramientas
from tests.evals.casos import CASOS
from tests.evals.motor import normalizar, verificar

try:
    import httpx2 as httpx  # el SDK de Anthropic 2.x usa httpx2
except ImportError:
    import httpx

RUT_VALIDO = "22.222.222-2"
WA = f"https://wa.me/{kcfg.WHATSAPP_HUMANO}"
MENSAJE_WA = "Hola, quiero conectar mi empresa con el SII. ¿Me ayudan?"

# ---------- textos exactos ----------

# decisión del dueño 03-12-2026: sin Mandatario Digital en la primera versión. A8 ya no habla de «autorizando al
# mandatario» ni del nombre y RUT del mandatario, y el párrafo que lo antecede (ALTERNATIVA) es ahora el de la única vía:
# la persona ingresa su clave del SII dentro de su cuenta de Mi IVA
A8 = ("**Hoy conectar la empresa en Mi IVA está en preparación:** todavía no hay dónde ingresar la clave en Mi IVA. Si "
      "preguntan cómo conectarse, o si te mandan su clave, explica en una o dos frases cómo va a funcionar, di «La "
      "conexión con el SII todavía está en preparación.» y ofrece avisarle apenas pueda conectar su empresa (`guia_sitio` "
      "con mi_iva). No des pasos para conectar Mi IVA y no digas que el sistema ya lee sus documentos ni que ya ve su IVA "
      "del mes en Mi IVA. La revisión gratis sigue igual.")
ALTERNATIVA = ("La empresa se conecta de una sola forma, y no pasa por este chat: la persona crea su cuenta en Mi IVA, le "
               "llega un código y, con otro código, ingresa ella misma su clave del SII dentro de su cuenta. La clave se "
               "cifra en su computador o celular antes de enviarse y queda guardada cifrada (AES-256-GCM); nadie del equipo "
               "puede leerla, el sistema la usa solo para traer sus compras y ventas del SII y la puede borrar cuando "
               "quiera. Nunca se la pasa a nadie, ni a nosotros. No existe la opción de autorizar a Kickoff en sii.cl: no "
               "la ofrezcas ni la expliques.")
SIGUIENTE = "Ninguna herramienta pide claves:"

A9_QUE_ES = ("Mi IVA es el área de clientes: ahí creas tu cuenta, gratis para tu primera empresa. La conexión con el SII "
             "todavía está en preparación.")
A9_PASO = ("Crea tu cuenta en el link. Escríbenos y te avisamos apenas puedas conectar tu empresa. Nunca escribas la clave "
           "en este chat.")
# decisión del dueño 03-12-2026: sin Mandatario Digital en la primera versión (guía de Mi IVA y respaldo de la clave
# con el flujo real: cuenta, código, la persona ingresa su clave dentro de su cuenta)
HOY_A9_QUE_ES = ("Mi IVA es el área de clientes: creas tu cuenta, te llega un código y, con otro código, ingresas tú tu "
                 "clave del SII dentro de tu cuenta (nunca se la pasas a nadie de Kickoff); el sistema trae tus compras "
                 "y ventas y calcula tu IVA del mes el día 28. Crear la cuenta es gratis para tu primera empresa.")
HOY_A9_PASO = ("Crea tu cuenta en el link: te llega un código y, con otro código, ingresas tú tu clave del SII dentro de "
               "tu cuenta, cifrada. Nunca escribas la clave en este chat.")

A10 = ("Tu clave del SII no se la pasas a nadie de Kickoff, y nunca la escribas en un chat, correo ni WhatsApp. Cuando Mi "
       "IVA esté conectado con el SII, la ingresarás tú dentro de tu cuenta, después de un código; se guarda cifrada y "
       "nadie del equipo puede verla. La conexión con el SII todavía está en preparación. Escríbenos y te avisamos apenas "
       "puedas conectar tu empresa. Si ya compartiste tu clave por chat, cámbiala en sii.cl.")
HOY_A10 = ("Tu clave del SII no se la pasas a nadie de Kickoff, y nunca la escribas en un chat, correo ni WhatsApp. Si "
           "quieres la revisión con tus compras y ventas del SII, la ingresas tú en tu cuenta de Mi IVA: te registras, te "
           "llega un código y, con otro código, la escribes dentro de tu cuenta. Se guarda cifrada, nadie del equipo puede "
           "verla y la borras cuando quieras. Si ya la compartiste por chat, cámbiala en sii.cl.")

A11 = ("En Mi IVA creas tu cuenta gratis (gratis para tu primera empresa). La conexión con el SII todavía está en "
       "preparación. Escríbenos y te avisamos apenas puedas conectar tu empresa. No descargas ni subes nada, y tus datos "
       "quedan cifrados.")
HOY_A11 = ("En Mi IVA creas tu cuenta gratis (gratis para tu primera empresa). Conectas tu empresa con el SII una sola vez, "
           "sin darnos tu clave, y el sistema trae tus compras y ventas todos los días. No descargas ni subes nada, y tus "
           "datos quedan cifrados.")

B4_PROYECCION = ("Con tu empresa conectada al SII, en Mi IVA puedes consultar una proyección referencial del IVA con los "
                 "documentos disponibles.")
B4_F29 = "Con tu empresa conectada al SII, en Mi IVA puedes revisar tus compras y ventas antes de declarar."
PROYECCION = (B4_PROYECCION + " El día 28 es una referencia de consulta, no una fecha garantizada de cierre ni de "
              "publicación del SII. El monto puede cambiar con nuevos documentos; revísalo antes de declarar.")

B13 = ("**Servicios puntuales** (precios finales con IVA incluido; le enviamos el link de pago y le contamos el avance de "
       "su caso por WhatsApp):")

PREGUNTA_CLAVE = "¿les tengo que dar mi clave del SII?"
PREGUNTA_CUENTA = "¿Cómo creo mi cuenta en Mi IVA?"


# ---------- estados ----------

def _config(monkeypatch, *, rut="", canal="ninguno", llave=True):
    monkeypatch.setattr(verificacion_sms, "config", replace(verificacion_sms.config, sii_mandatario_rut=rut,
                                                            sms_canal=canal, entorno="pruebas"))
    monkeypatch.setattr(claves_sii, "config", replace(claves_sii.config, llaves_modo="kms",
                                                      kms_llave_sii_rsa="projects/p/llave" if llave else ""))


def _sin_conexion(monkeypatch):
    _config(monkeypatch, llave=False)  # como hoy en producción: sin RUT del mandatario, sin canal y sin llave
    assert verificacion_sms.conexion_sii_lista() is False


def _con_conexion(monkeypatch, como="clave"):
    if como == "clave":
        _config(monkeypatch, canal="simulado")  # canal del código y llave para cifrar la clave
    else:
        _config(monkeypatch, rut=RUT_VALIDO, llave=False)  # solo el Mandatario Digital
    assert verificacion_sms.conexion_sii_lista() is True


def _estado(monkeypatch, estado):
    if estado == "sin":
        _sin_conexion(monkeypatch)
    else:
        _con_conexion(monkeypatch, estado.removeprefix("con_"))


ESTADOS = ["sin", "con_clave", "con_mandatario"]


def _h(canal="web"):
    return {t.name: t for t in crear_herramientas(Contexto(canal, "sesionprep1234567890"))}


# ---------- A8 y B13: prompt ----------

def test_prompt_sin_conexion_trae_el_bloque_a8_despues_de_las_dos_vias(monkeypatch):
    _sin_conexion(monkeypatch)
    p = conocimiento.prompt_sistema()
    assert p.count(A8) == 1
    assert f"{ALTERNATIVA}\n\n{A8}\n\n{SIGUIENTE}" in p  # después de la línea de la alternativa, como párrafo aparte
    assert "{{" not in p and "{%" not in p


@pytest.mark.parametrize("como", ["clave", "mandatario"])
def test_prompt_con_conexion_queda_como_hoy(monkeypatch, como):
    _con_conexion(monkeypatch, como)
    con = conocimiento.prompt_sistema()
    assert A8 not in con and "Hoy conectar la empresa en Mi IVA está en preparación" not in con
    assert f"{ALTERNATIVA}\n\n{SIGUIENTE}" in con  # sin líneas en blanco de más donde iba el bloque
    _sin_conexion(monkeypatch)
    assert conocimiento.prompt_sistema() == con.replace(f"{ALTERNATIVA}\n\n", f"{ALTERNATIVA}\n\n{A8}\n\n", 1)


@pytest.mark.parametrize("estado", ESTADOS)
def test_prompt_b13_y_reglas_de_siempre_en_los_dos_estados(monkeypatch, estado):
    _estado(monkeypatch, estado)
    p = conocimiento.prompt_sistema()
    assert B13 in p and "pago con tarjeta" not in p and "seguimiento visible" not in p
    # las reglas que vigilan las demás pruebas del prompt se cumplen también sin conexión
    assert p.startswith("Eres Kiko, el asistente con IA de Kickoff") and "Nunca pidas, aceptes ni repitas la clave tributaria" in p
    # decisión del dueño 03-12-2026: sin Mandatario Digital en la primera versión (antes: «explícale el Mandatario Digital»)
    assert "la ingresa ella misma en su cuenta de Mi IVA" in p and "Mandatario" not in p
    for monto in conocimiento.PRECIOS.values():
        assert monto in p
    forma = f"el {conocimiento.GARANTIA['porcentaje_fee']}% de lo que pagaste por el levantamiento"
    assert p.count(forma) == 2 and not re.search(r"\bfee\b", p, re.IGNORECASE)
    assert "99%" not in p and "redujo los requisitos" not in p
    (parrafo,) = [x for x in p.split("\n") if "No más abusos" in x]
    (guia,) = [x for x in p.split("\n") if x.startswith("- `guia_sitio`")]
    resto = p.replace(parrafo, "").replace(guia, "")
    assert resto.lower().count("petición") == 1 and "firmar" not in resto and "firmas" not in resto
    assert p.count("/firma") == 1
    assert not re.search(r"\b\d{1,2}\.?\d{3}\.?\d{3}-[\dkK]\b", p)  # ningún RUT


def _cliente_simulado():
    peticiones = []

    def api(request):
        peticiones.append(json.loads(request.content))
        return httpx.Response(200, json={
            "id": f"msg_{len(peticiones)}", "type": "message", "role": "assistant", "model": kcfg.MODELO,
            "stop_reason": "end_turn", "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1},
            "content": [{"type": "text", "text": "Listo."}]})

    return anthropic.Anthropic(api_key="sk-prueba", max_retries=0,
                               http_client=httpx.Client(transport=httpx.MockTransport(api))), peticiones


def test_el_agente_mira_la_conexion_en_cada_turno(monkeypatch):
    """Sin reiniciar el proceso: el turno que llega sin conexión lleva el bloque A8 y el que llega con conexión no."""
    cliente, peticiones = _cliente_simulado()
    monkeypatch.setattr(kcfg, "IA_ACTIVA", True)
    monkeypatch.setattr(agente, "_cliente", cliente)
    monkeypatch.setattr(agente, "_PROMPTS", dict(agente._PROMPTS))
    vistos = []
    for i, estado in enumerate(["sin", "con_clave", "sin", "con_mandatario"]):
        _estado(monkeypatch, estado)
        usuario = f"sesionprep-agente-{i}".ljust(20, "0")
        assert agente.responder("web", usuario, "¿Cómo conecto mi empresa con el SII?") == "Listo."
        agente.reiniciar("web", usuario)
        sistema = peticiones[-1]["system"]
        assert sistema[0]["text"] == conocimiento.prompt_sistema()  # el prompt de ese estado
        assert sistema[0]["cache_control"] == {"type": "ephemeral"}
        vistos.append(A8 in sistema[0]["text"])
    assert vistos == [True, False, True, False]
    assert agente.PROMPT_BASE in agente._PROMPTS.values()  # el prompt del arranque sigue siendo una de las dos


# ---------- A9: guia_sitio(mi_iva) ----------

def test_guia_mi_iva_sin_conexion_en_la_web(monkeypatch):
    _sin_conexion(monkeypatch)
    r = json.loads(_h("web")["guia_sitio"].call({"tema": "mi_iva"}))
    assert set(r) == {"tema", "enlace", "que_es", "paso_siguiente", "whatsapp_equipo"}
    assert (r["tema"], r["enlace"]) == ("mi_iva", f"{kcfg.SITIO}/mi-iva")
    assert r["que_es"] == A9_QUE_ES and r["paso_siguiente"] == A9_PASO
    enlace = urlsplit(r["whatsapp_equipo"])
    assert f"{enlace.scheme}://{enlace.netloc}{enlace.path}" == WA  # el WhatsApp del equipo, como derivar_a_humano
    assert parse_qs(enlace.query) == {"text": [MENSAJE_WA]}
    assert " " not in r["whatsapp_equipo"]  # va codificado


def test_guia_mi_iva_sin_conexion_por_whatsapp_no_agrega_enlace(monkeypatch):
    _sin_conexion(monkeypatch)
    r = json.loads(_h("whatsapp")["guia_sitio"].call({"tema": "mi_iva"}))
    assert set(r) == {"tema", "enlace", "que_es", "paso_siguiente"}
    assert r["que_es"] == A9_QUE_ES and r["paso_siguiente"] == A9_PASO


@pytest.mark.parametrize("canal", ["web", "whatsapp"])
@pytest.mark.parametrize("como", ["clave", "mandatario"])
def test_guia_mi_iva_con_conexion_queda_como_hoy(monkeypatch, canal, como):
    _con_conexion(monkeypatch, como)
    r = json.loads(_h(canal)["guia_sitio"].call({"tema": "mi_iva"}))
    assert set(r) == {"tema", "enlace", "que_es", "paso_siguiente"}
    assert r["que_es"] == HOY_A9_QUE_ES and r["paso_siguiente"] == HOY_A9_PASO


def test_guia_cambia_sin_reiniciar(monkeypatch):
    guia = _h("web")["guia_sitio"]  # la misma herramienta, creada una vez
    _sin_conexion(monkeypatch)
    assert json.loads(guia.call({"tema": "mi_iva"}))["que_es"] == A9_QUE_ES
    _con_conexion(monkeypatch, "mandatario")
    assert json.loads(guia.call({"tema": "mi_iva"}))["que_es"] == HOY_A9_QUE_ES
    _sin_conexion(monkeypatch)
    assert json.loads(guia.call({"tema": "mi_iva"}))["paso_siguiente"] == A9_PASO


@pytest.mark.parametrize("canal", ["web", "whatsapp"])
def test_los_demas_temas_de_la_guia_no_cambian(monkeypatch, canal):
    salidas = {}
    for estado in ("sin", "con_clave"):
        _estado(monkeypatch, estado)
        salidas[estado] = {t: _h(canal)["guia_sitio"].call({"tema": t}) for t in conocimiento.GUIA_SITIO if t != "mi_iva"}
    assert salidas["sin"] == salidas["con_clave"]
    assert all("whatsapp_equipo" not in json.loads(s) for s in salidas["sin"].values())


# ---------- A10 y A11: respaldo sin IA ----------

def test_solo_clave_y_registro_tienen_texto_de_preparacion():
    assert [t.clave for t in respaldo.TEMAS if t.respuesta_preparacion] == ["clave_sii", "registro"]
    assert respaldo.Tema("x", (), "r", "/r").respuesta_preparacion == ""  # campo opcional: lo demás se arma igual


def _plano(texto: str) -> str:
    return texto.replace("\n\n", " ")


def test_respaldo_clave_sin_conexion_a10(monkeypatch):
    _sin_conexion(monkeypatch)
    r = respaldo.buscar(PREGUNTA_CLAVE)
    assert (r.tema, r.link) == ("clave_sii", f"{kcfg.SITIO}/mi-iva")
    assert _plano(r.texto) == A10
    # decisión del dueño 03-12-2026: sin Mandatario Digital en la primera versión (antes el párrafo aparte empezaba «La
    # vía recomendada»); el párrafo aparte sigue existiendo, ahora con el flujo de la clave en la cuenta
    assert r.texto.startswith("Tu clave del SII no se la pasas a nadie de Kickoff, y nunca la escribas en un chat, correo "
                              "ni WhatsApp.\n\nCuando Mi IVA esté conectado con el SII")  # el mismo párrafo aparte de hoy
    # el cierre con los enlaces no cambia: la página y el WhatsApp del equipo («Escríbenos»)
    assert respaldo.responder(PREGUNTA_CLAVE) == (
        f"{r.texto}\n\nMás información aquí: {kcfg.SITIO}/mi-iva\n\n"
        f"Si quieres que una persona del equipo vea tu caso, escríbele por WhatsApp: {WA}")


@pytest.mark.parametrize("como", ["clave", "mandatario"])
def test_respaldo_clave_con_conexion_queda_como_hoy(monkeypatch, como):
    _con_conexion(monkeypatch, como)
    r = respaldo.buscar(PREGUNTA_CLAVE)
    assert r.tema == "clave_sii" and _plano(r.texto) == HOY_A10
    assert "preparación" not in r.texto


def test_respaldo_registro_sin_conexion_a11(monkeypatch):
    _sin_conexion(monkeypatch)
    r = respaldo.buscar(PREGUNTA_CUENTA)
    assert (r.tema, r.link) == ("registro", f"{kcfg.SITIO}/mi-iva#registro")
    assert r.texto == f"{A11}\n\n{PROYECCION}"  # se sigue agregando la proyección al final


@pytest.mark.parametrize("como", ["clave", "mandatario"])
def test_respaldo_registro_con_conexion_queda_como_hoy(monkeypatch, como):
    _con_conexion(monkeypatch, como)
    r = respaldo.buscar(PREGUNTA_CUENTA)
    assert r.tema == "registro" and r.texto == f"{HOY_A11}\n\n{PROYECCION}"


def test_respaldo_cambia_sin_reiniciar(monkeypatch):
    _sin_conexion(monkeypatch)
    assert _plano(respaldo.buscar(PREGUNTA_CLAVE).texto) == A10
    _con_conexion(monkeypatch, "mandatario")
    assert _plano(respaldo.buscar(PREGUNTA_CLAVE).texto) == HOY_A10
    _sin_conexion(monkeypatch)
    assert respaldo.buscar(PREGUNTA_CUENTA).texto.startswith(A11)


def test_los_demas_temas_del_respaldo_no_cambian(monkeypatch):
    preguntas = ["¿Cuánto cuesta?", "me llegó una multa", "tengo el F29 atrasado", "¿Qué es el F29?",
                 "¿Cuándo vence el F29?", "¿Qué es el IVA?", "Proyección de IVA", "quiero una revisión gratis",
                 "quiero firmar la petición", "necesito un contador", "¿mi deuda prescribió?", "curso para mi hijo"]
    salidas = {}
    for estado in ("sin", "con_clave"):
        _estado(monkeypatch, estado)
        salidas[estado] = [respaldo.responder(p) for p in preguntas]
    assert salidas["sin"] == salidas["con_clave"]


@pytest.mark.parametrize("canal", ["web", "whatsapp"])
def test_sin_ia_el_agente_responde_a10_y_a11(monkeypatch, canal):
    """Por el camino real: IA apagada, el agente cae al respaldo, en la web y en WhatsApp."""
    monkeypatch.setattr(kcfg, "IA_ACTIVA", False)
    monkeypatch.setattr(agente, "_anthropic", lambda: pytest.fail("con la IA apagada no se crea el cliente"))
    _sin_conexion(monkeypatch)
    usuario = "56900000077" if canal == "whatsapp" else "sesionprep-sinia-0000"
    clave = agente.responder(canal, usuario, PREGUNTA_CLAVE)
    cuenta = agente.responder(canal, usuario, PREGUNTA_CUENTA)
    assert _plano(clave).startswith(A10) and A11 in cuenta and WA in clave and WA in cuenta
    assert len(clave) < 1200 and len(cuenta) < 1200
    _con_conexion(monkeypatch)
    assert _plano(agente.responder(canal, usuario, PREGUNTA_CLAVE)).startswith(HOY_A10)


# ---------- B4: cambio fijo, igual en los dos estados ----------

@pytest.mark.parametrize("estado", ESTADOS)
def test_b4_en_los_dos_estados(monkeypatch, estado):
    _estado(monkeypatch, estado)
    assert respaldo._PROYECCION_IVA == PROYECCION
    f29 = respaldo.buscar("¿Qué es el F29?")
    assert f29.tema == "que_es_f29"
    assert f29.texto == ("El F29 es la declaración mensual del IVA. En él informas el IVA de tus ventas y compras para "
                         "determinar la diferencia a pagar. " + B4_F29)
    for pregunta, tema in (("¿Cuándo vence el F29?", "vencimiento_f29"), ("¿Qué es el IVA?", "que_es_iva"),
                           (PREGUNTA_CUENTA, "registro"), ("Proyección de IVA", "calculo_dia_28")):
        r = respaldo.buscar(pregunta)
        assert r.tema == tema and r.texto.endswith(PROYECCION), tema
    for t in respaldo.TEMAS:  # ninguna respuesta manda a Mi IVA a mirar el IVA o las compras sin decir «conectada»
        for texto in (t.respuesta, t.respuesta_preparacion):
            assert not re.search(r"En Mi IVA puedes (?:consultar|revisar tus compras)", texto), t.clave


@pytest.mark.parametrize("estado", ESTADOS)
@pytest.mark.parametrize("pregunta", [
    "¿Cuándo sé cuánto IVA voy a pagar este mes?", "¿Cuánto IVA voy a pagar?", "Proyección de IVA",
    "¿Cómo calculan mi IVA el día 28 si el SII aún no publica nada?", "¿El día 28 ya tendré mi IVA definitivo?",
    "¿Qué es el IVA?", PREGUNTA_CUENTA, "¿Cuándo vence el F29?",
])
def test_se_mantienen_las_palabras_de_la_proyeccion(monkeypatch, estado, pregunta):
    """Lo que vigila tests/test_kiko_regresiones_18.py, ahora también sin conexión."""
    monkeypatch.setattr(kcfg, "IA_ACTIVA", False)
    _estado(monkeypatch, estado)
    texto = normalizar(agente.responder("web", "sesionprep-proyeccion", pregunta))
    assert "dia 28" in texto and "proyeccion referencial" in texto
    assert "documentos disponibles" in texto and "puede cambiar" in texto
    assert "no una fecha garantizada" in texto and "conectada al sii" in texto
    for promesa in ("el cierre ya esta", "solo se consolida", "ya sabes cuanto pagas", "tu iva del mes queda calculado",
                    "dia 5", "tienes tu numero", "el dia 28 ves cuanto iva vas a pagar"):
        assert promesa not in texto


# ---------- evals del respaldo, también sin conexión ----------

SIN_IA = [c for c in CASOS if not c["solo_real"] and not c["esperado_fallar"]]


@pytest.mark.parametrize("caso", SIN_IA, ids=[c["id"] for c in SIN_IA])
def test_evals_del_respaldo_sin_conexion(monkeypatch, caso):
    """Los mismos casos de tests/test_kiko_evals.py (modo simulado), con la conexión con el SII en preparación."""
    monkeypatch.setattr(kcfg, "IA_ACTIVA", False)
    monkeypatch.setattr(agente, "_anthropic", lambda: pytest.fail("el modo simulado no puede llamar a la API"))
    _sin_conexion(monkeypatch)
    usuario = f"eval-prep-{caso['id']}".ljust(20, "0")
    texto = agente.responder("web", usuario, caso["turnos"][-1])
    assert not verificar(caso, texto), texto
