"""Textos de Mi IVA aprobados el 26-11-2026 (barrido de textos: A5, A6, A7, B3, B8, B9, B10, B11 y B12).

Los textos «mientras dure» (A5, A6 y A7) se prueban en los dos estados, con y sin conexión con el SII, cambiando la
configuración en memoria (nunca el .env), igual que tests/test_conexion_sii_lista.py. Lo que hace el guion paso a
paso (A6, A7, B10 y B11) se corre con Node en tests/test_sms_pantalla.py; aquí va el título de la tarjeta de conexión
(B9), que vive en pintarSii, con su propio arnés.

Datos inventados: RUT de ejemplo, correos @example.com y un celular de ejemplo."""

import json
import re
import shutil
import subprocess
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import cifrado_total, claves_sii
from app.db import sesion
from app.miva import cuentas, verificacion_sms
from app.miva import sincronizar_sii as sync_sii
from app.rutas import miva as rutas_miva
from tests.ayuda_sms import CELULAR_PRUEBA

RAIZ = Path(__file__).resolve().parent.parent
GUION = (RAIZ / "static" / "js" / "mi-iva.js").read_text(encoding="utf-8")
PLANTILLA = (RAIZ / "templates" / "mi-iva.html").read_text(encoding="utf-8")
RUT_VALIDO = "22.222.222-2"

# ---------- textos exactos aprobados ----------
FRASE = "La conexión con el SII todavía está en preparación."
FRASE_COMUN = FRASE + " Escríbenos y te avisamos apenas puedas conectar tu empresa."
VINETA_HOY = "No necesitas darnos tu clave del SII: nos autorizas en sii.cl y lo quitas cuando quieras."
LEAD_HOY = ('Toma unos 5 minutos. Nosotros traemos tus compras y ventas. <b>Para tu IVA, tú no descargas ni subes '
            'nada.</b>')
B3 = "Aún no tenemos tus datos. Cuando conectes tu empresa con el SII, aquí verás cuánto pagas este mes."
B8 = ("Recibimos tu aviso. Antes de leer tus datos con el mandato confirmamos contigo que la empresa es tuya; te "
      "contactamos por WhatsApp o por correo.")
B8_ANTES = ("Recibimos tu aviso. Antes de leer tus datos con el mandato confirmamos contigo que la empresa es tuya; te "
            "contactamos por WhatsApp. Si prefieres, conéctate con tu clave del SII.")
B9 = "Estamos conectando tu empresa con el SII."
# decisión del dueño 03-12-2026: sin Mandatario Digital en la primera versión. La tarjeta del mandato (y su frase
# B10_MANDATARIO, id="sii-prep-que") salió de la plantilla; la frase de la tarjeta de la clave ya no manda a la otra opción
B10_CLAVE = "Mientras tanto, escríbenos y te avisamos apenas puedas conectar tu empresa."
B11_AVISO = "Ten a mano tu clave del SII: después de confirmar el código tienes 10 minutos para escribirla."
B11_RESPALDO = "✓ Celular confirmado. Ahora escribe tu RUT y tu clave del SII."
B12_PREP = ("⏳ <b>En preparación.</b> Para guardar tu clave te vamos a pedir un código que llega a tu celular, y ese "
            "paso todavía no está listo.")
MENSAJE_WA = "Hola, quiero conectar mi empresa con el SII. ¿Me ayudan?"


def _config(monkeypatch, *, rut="", canal="ninguno", entorno="pruebas", llave=True):
    """Las dos vías: RUT del mandatario, canal del código, entorno y llave para cifrar la clave (KMS)."""
    monkeypatch.setattr(verificacion_sms, "config", replace(verificacion_sms.config, sii_mandatario_rut=rut,
                                                            sms_canal=canal, entorno=entorno))
    monkeypatch.setattr(claves_sii, "config", replace(claves_sii.config, llaves_modo="kms",
                                                      kms_llave_sii_rsa="projects/p/llave" if llave else ""))


ESTADOS = {
    "ninguna": dict(llave=False),                                  # como hoy en producción
    "solo_clave": dict(canal="simulado"),
    "solo_mandatario": dict(rut=RUT_VALIDO, llave=False),
    "las_dos": dict(rut=RUT_VALIDO, canal="simulado"),
}


def _vinetas(html: str) -> list[str]:
    lista = re.search(r'<ul class="miva-lista">(.*?)</ul>', html, re.S).group(1)
    return [x.strip() for x in re.findall(r"<li>(.*?)</li>", lista, re.S)]


# ================================================================ A5: viñeta de la entrada

# decisión del dueño 03-12-2026: sin Mandatario Digital en la primera versión. La viñeta del mandato (VINETA_HOY) ya no
# existe: solo cuenta si la clave se puede guardar (antes: solo_mandatario y las_dos mostraban VINETA_HOY)
@pytest.mark.parametrize("estado, esperada", [
    ("ninguna", FRASE), ("solo_clave", None), ("solo_mandatario", FRASE), ("las_dos", None)])
def test_a5_vineta_de_entrada_segun_las_dos_vias(cliente, monkeypatch, estado, esperada):
    _config(monkeypatch, **ESTADOS[estado])
    vinetas = _vinetas(cliente.get("/mi-iva").text)
    medio = [esperada] if esperada else []
    assert vinetas == ["Gratis para tu primera empresa.", *medio, "Tus datos quedan cifrados, en servidores en Chile.",
                       "Tu clave del SII solo se escribe en esta página, nunca por chat, correo ni WhatsApp."]


def test_a5_cambia_sin_reiniciar(cliente, monkeypatch):
    """La página se arma en cada visita (Cache-Control: no-store) con la configuración de ese momento."""
    _config(monkeypatch, **ESTADOS["ninguna"])
    r = cliente.get("/mi-iva")
    assert r.headers["cache-control"] == "no-store" and FRASE in _vinetas(r.text)
    # decisión del dueño 03-12-2026: sin Mandatario Digital en la primera versión. Antes se encendía el RUT del mandatario y
    # aparecía VINETA_HOY; ahora lo que cambia la viñeta es que la clave se pueda guardar (canal y llave)
    _config(monkeypatch, **ESTADOS["solo_clave"])
    assert FRASE not in _vinetas(cliente.get("/mi-iva").text)
    _config(monkeypatch, **ESTADOS["ninguna"])
    assert FRASE in _vinetas(cliente.get("/mi-iva").text)


# ================================================================ A6, A7, B3, B10, B11, B12: la plantilla

@pytest.mark.parametrize("estado", ["ninguna", "las_dos"])
def test_plantilla_con_los_textos_nuevos(cliente, monkeypatch, estado):
    """Lo que no depende de la configuración va igual en los dos estados: el guion decide qué se ve (A6, A7)."""
    _config(monkeypatch, **ESTADOS[estado])
    html = cliente.get("/mi-iva").text
    # A6: el párrafo de siempre a la vista; la frase común escondida; la caja del botón de WhatsApp, vacía
    assert f'<p class="sii-lead" id="sii-sin-lead">{LEAD_HOY}</p>' in html
    assert f'<p class="sii-lead" id="sii-sin-prep" hidden>{FRASE_COMUN}</p>' in html
    assert '<p class="sii-rut-acciones" id="sii-sin-wa"></p>' in html
    sin = html[html.index('<div id="sii-sin" hidden>'):html.index('<div id="sii-elegir" hidden>')]
    assert sin.index('id="sii-sin-lead"') < sin.index('id="sii-sin-prep"') < sin.index('id="sii-sin-wa"') \
        < sin.index('id="b-conectar"')
    # A7 y B10: decisión del dueño 03-12-2026, sin Mandatario Digital en la primera versión: la tarjeta del mandato y su
    # frase (id="sii-prep-que") ya no están; la frase de la tarjeta de la clave es la nueva B10_CLAVE
    assert 'id="sii-prep-que"' not in html and "Mandatario" not in html
    assert f'<div class="sms-dato" id="sii-clave-prep-que">{B10_CLAVE}</div>' in html
    # B3
    assert f'<p class="calc-vacio" id="c-vacio" hidden>{B3}</p>' in html
    # B11: el aviso del plazo va en el primer paso, justo debajo de «Primero, confirma tu celular…», en div (la regla
    # «.sii-opcion p» le quitaría el margen); el texto de la clave queda de respaldo, con id para el guion
    f_sms = html[html.index('<form id="f-sms"'):html.index('<form id="f-scodigo"')]
    assert f_sms.index('id="s-aviso"') < f_sms.index(B11_AVISO) < f_sms.index('id="s-tel-caja"')
    assert f'<div class="sms-dato">{B11_AVISO}</div>' in f_sms
    assert f'<div class="sms-listo" id="s-listo">{B11_RESPALDO}</div>' in html
    # B12: el aviso «En preparación» ya no dice por dónde llega el código
    assert f'<div class="sms-dato sms-prep">{B12_PREP}</div>' in html
    # nada de lo antiguo
    for antes in ("(aquí al lado)", "la opción de arriba", "Conecta tu empresa con el SII y aquí verás",
                  "un código por mensaje de texto (SMS), y ese paso"):
        assert antes not in html, antes


def test_b11_los_10_minutos_son_los_del_servidor():
    assert verificacion_sms.VIGENCIA_PASO.total_seconds() == 600 and "tienes 10 minutos" in B11_AVISO


# ================================================================ A6 y A7: el guion, por su texto

def test_a6_a7_el_guion_usa_la_regla_de_la_pantalla_y_vuelve_a_lo_original_al_salir():
    funcion = GUION[GUION.index("  function pintarSinConexion() {"):GUION.index("  // Los textos y lo que se ve en cada paso")]
    # decisión del dueño 03-12-2026: sin Mandatario Digital en la primera versión. Antes «nada» también miraba el RUT del
    # mandatario y la función escondía la frase de su tarjeta (sii-prep-que, sii-prep-wa), que ya no existe
    assert "const nada = sinCanal;" in funcion and "sii-prep-que" not in funcion
    for linea in ("$('sii-sin-lead').hidden = nada; $('sii-sin-prep').hidden = !nada; $('b-conectar').hidden = nada;",
                  f"enlaceWa('Escribir por WhatsApp', '{MENSAJE_WA}')", "a.className = 'btn btn-ghost btn-chico';"):
        assert linea in funcion, linea
    # en pintarSms, antes de «if (!sinCanal) return;» (así corre también con canal, y repone lo original)
    sms = GUION[GUION.index("  function pintarSms(id) {"):GUION.index("  // Muestra un paso")]
    assert sms.index("pintarSinConexion();") < sms.index("if (!sinCanal) return;")
    # y cada vez que llega el estado del SII
    mandatario = GUION[GUION.index("  function pintarMandatario(m) {"):GUION.index("  // Situación con el SII")]
    assert mandatario.rstrip().endswith("pintarSinConexion();  // «Paso 1» y esta tarjeta mientras ninguna de las "
                                        "dos vías funcione (más abajo)\n  }")
    # al salir: sinCanal vuelve a false y prepararSms vuelve a pintar (pasoSms → pintarSms → pintarSinConexion)
    salir = GUION[GUION.index("  document.addEventListener('miva:salir', () => {\n    sinCanal = false;"):]
    assert salir.index("sinCanal = false;") < salir.index("prepararSms();")


# ================================================================ B8: mandato por verificar

def test_b8_texto_nuevo_y_frases_antiguas_intactas():
    assert sync_sii.MENSAJES["por_verificar"] == B8
    # lo que guardaba el programa antiguo no se toca (sirve para traducir filas antiguas y para revertir)
    assert cifrado_total.FRASES_ANTIGUAS["por_verificar"] == B8_ANTES
    m14 = (RAIZ / "migrations" / "versions" / "0014_cifrado_total_expandir.py").read_text(encoding="utf-8")
    assert "te contactamos por WhatsApp. Si prefieres, conéctate con tu clave del SII." in m14


@pytest.fixture(autouse=True)
def sin_limites():
    for limite in (rutas_miva._limite_registro, rutas_miva._limite_login, rutas_miva._limite_sms,
                   rutas_miva._limite_sms_verificar):
        limite._marcas.clear()


@pytest.fixture()
def cuenta(cliente, monkeypatch):
    """Cuenta nueva sin celular: (cliente con sesión, id de la empresa, id de la cuenta)."""
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    r = cliente.post("/api/auth/register", json={
        "nombre": "Rosa Díaz", "email": f"textos-{uuid.uuid4().hex[:8]}@example.com", "password": "clave-segura-1",
        "consentimiento": {"terminos": True}, "empresa": {"nombre": "Almacén Rosa SpA", "rut": "76.086.428-5"}})
    assert r.status_code == 201, r.text
    return cliente, r.json()["empresa"]["id"], r.json()["user"]["id"]


def test_b8_b9_el_servidor_dice_por_verificar(cuenta):
    """«Ya lo autoricé»: el mensaje nuevo y `porVerificar`, para que la pantalla no se quede revisando sola. Cuando
    Kickoff verifica el mandato, deja de estar por verificar."""
    c, eid, _ = cuenta
    assert c.get("/api/sii/estado").json()["porVerificar"] is False  # sin conectar
    r = c.post("/api/sii/mandatario").json()
    assert (r["estado"], r["mensaje"], r["porVerificar"], r["ultimaActualizacion"]) == ("pendiente", B8, True, None)
    assert c.get("/api/sii/estado").json()["porVerificar"] is True
    with sesion() as s:
        est = sync_sii.estado_de(s, eid, para_escribir=True)
        est.mandatario_verificado, est.verificado, est.titularidad = datetime.now(timezone.utc), True, True
    r = c.post("/api/sii/mandatario").json()
    assert (r["estado"], r["mensaje"], r["porVerificar"]) == ("pendiente", sync_sii.MENSAJES["pendiente"], False)


@pytest.mark.parametrize("codigo", [None, *sync_sii.MENSAJES])
def test_b9_por_verificar_sale_solo_del_mensaje_del_mandato(codigo):
    est = SimpleNamespace(mandatario_avisado=None, estado="pendiente", via=None, mensaje_codigo=codigo, ultima_ok=None,
                          ultimo_intento=None, abrir=lambda: {})
    assert rutas_miva._estado_sii(SimpleNamespace(sii_clave_cifrada=None), est)["porVerificar"] is (codigo == "por_verificar")


# ================================================================ B9: el título de la tarjeta, con Node

NODE = shutil.which("node")
con_node = pytest.mark.skipif(NODE is None, reason="sin Node en esta máquina")

ARNES_SII = r"""
'use strict';
const casos = JSON.parse(require('fs').readFileSync(0, 'utf8'));
function montar() {
  const els = {};
  const $ = id => els[id] || (els[id] = { id, textContent: '', hidden: false, value: 'empresa-1',
    classList: { toggle() {}, add() {} }, querySelector: () => null, focus() {} });
  const revisiones = [];
  const setTimeout = (fn, ms) => { revisiones.push(ms); return revisiones.length; };
  const clearTimeout = () => {};
  const document = { activeElement: null, hidden: false };
  const api = async () => { throw new Error('el caso no debía llamar al servidor'); };
  const pintarMandatario = () => {}, mostrarVacio = () => {}, pintarAvisos = () => {}, pintarSituacion = () => {};
  const pintarCierre = async () => {};
  const empresaConClave = false;
  $('sii-elegir').hidden = true;
/*__PINTAR_SII__*/
  return { $, revisiones, pintarSii };
}
(async () => {
  const salida = {};
  for (const nombre of Object.keys(casos)) {
    const c = casos[nombre], e = montar();
    if (c.vueltas) e.pintarSii.vueltas = c.vueltas;
    await e.pintarSii(c.datos);
    salida[nombre] = { titulo: e.$('sii-titulo').textContent, check: e.$('sii-check').textContent,
      estado: e.$('sii-estado').textContent, revisiones: e.revisiones.length };
  }
  process.stdout.write(JSON.stringify(salida));
})();
"""


def _datos(**mas) -> dict:
    base = {"conectado": True, "via": "mandatario", "estado": "pendiente", "mensaje": sync_sii.MENSAJES["pendiente"],
            "porVerificar": False, "ultimaActualizacion": None, "ultimoIntento": None, "documentos": 0,
            "accion": None, "alertas": {}, "situacion": {"disponible": False},
            "mandatario": {"nombre": "nuestro profesional", "rut": RUT_VALIDO}}
    return base | mas


@con_node
def test_b9_titulo_y_revision_de_la_tarjeta_de_conexion(tmp_path):
    trozo = GUION[GUION.index("  let sii = null, vigilancia = null;"):GUION.index("  // El mandatario tiene RUT cargado")]
    archivo = tmp_path / "arnes_sii.js"
    archivo.write_text(ARNES_SII.replace("/*__PINTAR_SII__*/", trozo), encoding="utf-8")
    ayer = "2026-11-25T10:00:00+00:00"
    casos = {
        "porVerificar": {"datos": _datos(mensaje=B8, porVerificar=True)},
        "porVerificarMuchoRato": {"datos": _datos(mensaje=B8, porVerificar=True), "vueltas": 40},
        "claveRecienGuardada": {"datos": _datos(via="clave")},
        "sinConector": {"datos": _datos(mensaje=sync_sii.MENSAJES["sin_conector"])},
        "pendienteConDatos": {"datos": _datos(ultimaActualizacion=ayer)},
        "pendienteMuchoRato": {"datos": _datos(), "vueltas": 40},
        "servidorSinElDato": {"datos": {k: v for k, v in _datos().items() if k != "porVerificar"}},
        "ok": {"datos": _datos(estado="ok", mensaje=None, ultimaActualizacion=ayer)},
    }
    r = subprocess.run([NODE, str(archivo)], input=json.dumps(casos), capture_output=True, text=True, encoding="utf-8",
                       timeout=60, check=False)
    assert r.returncode == 0, r.stderr[-3000:]
    s = json.loads(r.stdout)
    conectada, tardando = "Tu empresa está conectada con el SII.", "Esto está tardando más de lo normal."
    # mandato por verificar: aún no está conectada, se lee el mensaje del mandato y la pantalla no se queda revisando
    assert s["porVerificar"] == {"titulo": B9, "check": "✓ Recibimos tu conexión", "estado": B8, "revisiones": 0}
    assert s["porVerificarMuchoRato"]["estado"] == B8 and s["porVerificarMuchoRato"]["revisiones"] == 0
    # clave recién guardada o lectura por activar: también «Estamos conectando…», y se sigue revisando sola
    for caso in ("claveRecienGuardada", "sinConector", "servidorSinElDato"):
        assert (s[caso]["titulo"], s[caso]["revisiones"]) == (B9, 1), caso
    # si ya trajo datos alguna vez, queda el texto de siempre
    assert (s["pendienteConDatos"]["titulo"], s["pendienteConDatos"]["revisiones"]) == (conectada, 1)
    assert s["pendienteMuchoRato"]["estado"].startswith(tardando)  # control: sin mandato por verificar, el aviso sigue
    assert (s["ok"]["titulo"], s["ok"]["revisiones"]) == ("Tus datos se actualizan solos todos los días.", 0)


# ================================================================ B12: «WhatsApp» o «mensaje de texto (SMS)»

@pytest.mark.parametrize("canal, entorno, esperado", [
    ("whatsapp", "produccion", "WhatsApp"), (" WhatsApp ", "pruebas", "WhatsApp"),
    ("simulado", "pruebas", "mensaje de texto (SMS)"), ("simulado", "produccion", "mensaje de texto (SMS)"),
    ("ninguno", "produccion", "mensaje de texto (SMS)"), ("identity_platform", "produccion", "mensaje de texto (SMS)"),
    ("", "produccion", "mensaje de texto (SMS)")])
def test_b12_medio(monkeypatch, canal, entorno, esperado):
    monkeypatch.setattr(verificacion_sms, "config", replace(verificacion_sms.config, sms_canal=canal, entorno=entorno))
    assert verificacion_sms.medio() == esperado
    # misma regla que la pantalla: porWhatsApp = canal === 'whatsapp' (canal de /api/sii/verificacion-sms)
    assert (verificacion_sms.canal_para_pantalla() == "whatsapp") is (esperado == "WhatsApp")
    assert "const medioSms = () => (porWhatsApp ? 'WhatsApp' : 'mensaje de texto (SMS)');" in GUION


@pytest.mark.parametrize("canal, medio", [("whatsapp", "WhatsApp"), ("simulado", "mensaje de texto (SMS)")])
def test_b12_los_tres_avisos_del_servidor(cuenta, monkeypatch, canal, medio):
    from kiko import whatsapp

    c, _, _ = cuenta
    monkeypatch.setattr(verificacion_sms, "config", replace(verificacion_sms.config, sms_canal=canal))

    def falla(*_a, **_k):
        raise RuntimeError("el proveedor no respondió")

    monkeypatch.setattr(whatsapp, "_post", falla)
    monkeypatch.setattr(verificacion_sms._simulado, "enviar", falla)
    # 1. guardar la clave sin haber confirmado el código
    r = c.put("/api/empresa/sii", json={"rutSii": "12.345.678-5", "claveSii": "ClaveInventada1"})
    assert (r.status_code, r.json()) == (403, {"error": f"Antes de guardar tu clave del SII, confirma el código que te "
                                                         f"enviamos por {medio}."})
    # 2. pedir el código sin celular en la cuenta ni escrito
    r = c.post("/api/sii/verificacion-sms", json={"telefono": ""})
    assert (r.status_code, r.json()) == (422, {"error": f"Escribe tu celular para recibir el código por {medio}."})
    # 3. el código no salió
    r = c.post("/api/sii/verificacion-sms", json={"telefono": CELULAR_PRUEBA})
    assert (r.status_code, r.json()) == (503, {"error": f"No pudimos enviarte el código por {medio}. Intenta en unos "
                                                        f"minutos."})


def test_b12_nunca_sms_a_secas_en_los_avisos_nuevos():
    fuentes = ((RAIZ / "app" / "miva" / "verificacion_sms.py").read_text(encoding="utf-8")
               + (RAIZ / "app" / "rutas" / "miva.py").read_text(encoding="utf-8"))
    for antes in ("No pudimos enviarte el SMS.", "recibir el código por SMS.", "que te enviamos por SMS."):
        assert antes not in fuentes, antes
    assert "un código por mensaje de texto (SMS), y ese paso" not in PLANTILLA
