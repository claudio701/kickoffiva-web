"""Textos de la portada, la revisión gratis y la copia de Cloudflare (barrido de textos del 26-11-2026; el dueño
delegó la elección): A1-A3 dicen que la conexión con el SII está en preparación mientras ninguna vía funcione, B2
ya no promete un correo inmediato, B14 quita la fecha vencida del sitio puente, y armar.py / armar_previa.py arman
la copia estática y /2 con la conexión como está hoy en producción (nota 3).

Los dos estados se prueban cambiando la configuración en memoria (nunca el .env)."""

import ast
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import replace
from urllib.parse import unquote

import pytest

from app import claves_sii
from app.config import RAIZ
from app.miva import verificacion_sms
from app.rutas import paginas

CLOUDFLARE = RAIZ / "deploy" / "cloudflare-estatico"
RUT_VALIDO = "22.222.222-2"
MENSAJE_WA = "Hola, quiero conectar mi empresa con el SII. ¿Me ayudan?"

# Textos aprobados por el dueño el 03-12-2026 (flujo con clave, sin Mandatario Digital). Lo que cambia con la conexión en
# la portada: el lead del hero, la línea bajo el botón, el tercer camino y el destino de «Quiero mi revisión gratis».
# Con la conexión lista (hoy en el entorno de pruebas)
LEAD_HOY = "Crea tu cuenta, ingresa tú tu clave del SII y pide tu revisión gratis. Evaluamos cada caso."
FINE_HOY = ("Te llega un código y, con otro código, ingresas tú tu clave del SII dentro de tu cuenta. Nadie del equipo la "
            "ve. El sistema la usa solo para traer tus compras y ventas del SII.")
CAMINO3_HOY = ("Mi IVA trae tus compras y ventas del SII", "Mira cómo funciona.")
DESTINO_HOY = "/mi-iva#registro"
HOY = (LEAD_HOY, FINE_HOY, CAMINO3_HOY, DESTINO_HOY)
# Mientras la conexión esté en preparación (como hoy en producción)
LEAD_PREP = "Pide tu revisión gratis. Evaluamos cada caso y, si lo tomamos, te escribimos por correo."
FINE_PREP = ("Por ahora no necesitas ingresar tu clave del SII: dejas tus datos y, si tomamos tu caso, te escribimos por "
             "correo.")
CAMINO3_PREP = ("Mi IVA aún no está disponible", "Mira cómo será.")
DESTINO_PREP = "/revision-gratis"
MIVA_PREP = "Mi IVA está en preparación. Hoy no está conectado al SII y no calcula tu IVA. Aún no tenemos fecha de lanzamiento."
# (el 06-12-2026 el «día 28» salió también del og:image:alt de base.html y de la imagen para compartir)
VIEJOS = ("Quiero saber mi IVA", "Conectas tu SII una vez", "Mandatario Digital")

# /revision-gratis mientras la conexión esté en preparación: el mensaje al enviar (revision.js) y el título del paso 2
B2_MENSAJE = ("✔ Recibimos tu solicitud. Si tomamos tu caso, te enviamos por correo el nombre y RUT del profesional a "
              "cargo. Por ahora no necesitas ingresar tu clave del SII.")
B2_PASO = "2. Tu clave del SII: hoy no hay dónde ingresarla"
FAQ_CLAVE_PREP = "No. Hoy no hay dónde ingresarla: la conexión con el SII está en preparación y no tiene fecha."

B14_CHAT = ("Hola, soy Kiko, el asistente con IA de Kickoff. Por ahora no puedo responderte aquí. Escríbele al equipo de Kickoff "
            "por WhatsApp: https://wa.me/56990014371")
B14_AVISO = "Por ahora esto no está disponible. Escríbenos por WhatsApp al +56 9 9001 4371."

con_node = pytest.mark.skipif(shutil.which("node") is None, reason="sin node")


def _config(monkeypatch, *, rut="", canal="ninguno", llave=True):
    monkeypatch.setattr(verificacion_sms, "config", replace(verificacion_sms.config, sii_mandatario_rut=rut,
                                                            sms_canal=canal, entorno="pruebas"))
    monkeypatch.setattr(claves_sii, "config", replace(claves_sii.config, llaves_modo="kms",
                                                      kms_llave_sii_rsa="projects/p/llave" if llave else ""))


def _sin_conexion(monkeypatch):
    _config(monkeypatch, llave=False)  # como hoy en producción: sin RUT del mandatario, sin canal y sin llave


def _texto(html: str) -> str:
    return re.sub(r"<[^>]+>", "", html)


def _textos(html: str) -> tuple:
    """(lead del hero, línea bajo el botón, (título, texto) del tercer camino, destino de «Quiero mi revisión gratis»)."""
    (lead,) = re.findall(r'<p class="lead">(.*?) <em>Y un equipo que te ayuda a estar al día\.</em></p>', html)
    (fine,) = re.findall(r'<div class="kp-hero__accion"[^>]*>.*?<p class="fine">(.*?)</p>', html, re.S)
    (camino3,) = re.findall(r'<b>(Mi IVA[^<]*)</b>.*?<span>(.*?)</span></a></li>', html, re.S)
    (destino,) = re.findall(r'<div class="kp-hero__accion".*?class="btn btn-primary" href="([^"]+)">Quiero mi revisión gratis',
                            html, re.S)
    return lead, fine, camino3, destino


def _verifica_sin_conexion(html: str) -> None:
    lead, fine, camino3, destino = _textos(html)
    assert (lead, fine, camino3) == (LEAD_PREP, FINE_PREP, CAMINO3_PREP) and destino.endswith(DESTINO_PREP)
    assert MIVA_PREP in html and "Hoy no hay dónde ingresarla" in html  # el bloque Mi IVA y «Tu clave del SII»
    for viejo in (LEAD_HOY, *VIEJOS):
        assert viejo not in html, viejo


# ---------- A1, A2 y A3 en la portada ----------

def test_portada_sin_conexion(cliente, monkeypatch):
    _sin_conexion(monkeypatch)
    assert verificacion_sms.conexion_sii_lista() is False
    html = cliente.get("/").text
    _verifica_sin_conexion(html)
    # lo que no cambia: el cierre de la línea del hero, el primer camino y los pasos de la primera versión
    assert "<em>Y un equipo que te ayuda a estar al día.</em>" in html
    assert '<a class="camino principal" href="/revision-gratis">' in html and "<h3>Dejas tus datos</h3>" in html
    # el mensaje del botón de WhatsApp de la tarjeta «Paso 1» de Mi IVA sigue en el guion
    assert f"'{MENSAJE_WA}'" in (RAIZ / "static" / "js" / "mi-iva.js").read_text(encoding="utf-8")


@pytest.mark.parametrize("como", ["clave", "mandatario"])
def test_portada_con_conexion_vuelven_los_textos_de_hoy(cliente, monkeypatch, como):
    if como == "clave":
        _config(monkeypatch, canal="simulado")
    else:
        _config(monkeypatch, rut=RUT_VALIDO, llave=False)
    assert verificacion_sms.conexion_sii_lista() is True
    html = cliente.get("/").text
    assert _textos(html) == HOY and "<h3>Ingresas tú tu clave del SII</h3>" in html
    assert "todavía está en preparación" not in html and MIVA_PREP not in html and "Mandatario" not in html


def test_la_portada_cambia_sin_reiniciar(cliente, monkeypatch):
    """Cada visita lee la configuración de ese momento: el día que haya conexión, cambian solos los textos."""
    _sin_conexion(monkeypatch)
    _verifica_sin_conexion(cliente.get("/").text)
    monkeypatch.setattr(verificacion_sms, "config", replace(verificacion_sms.config, sii_mandatario_rut=RUT_VALIDO))
    assert _textos(cliente.get("/").text) == HOY
    monkeypatch.setattr(verificacion_sms, "config", replace(verificacion_sms.config, sii_mandatario_rut=""))
    _verifica_sin_conexion(cliente.get("/").text)


# ---------- B2: revisión gratis ----------

def test_b2_revision_gratis_no_promete_un_correo_inmediato(cliente):
    js = (RAIZ / "static" / "js" / "revision.js").read_text(encoding="utf-8")
    # decisión del dueño 03-12-2026: sin Mandatario Digital en la primera versión. Antes el mensaje con mandato (B2_MENSAJE)
    # y el paso 2 del mandato; ahora dos mensajes según la conexión (data-sii-conectable), ninguno promete un correo
    # inmediato ni nombra el mandato
    assert ("'✔ Recibimos tu solicitud. Si tomamos tu caso, te enviamos por correo el nombre y RUT del profesional a "
            "cargo. Por ahora no necesitas ingresar tu clave del SII.'") in js
    assert "Ahora crea tu cuenta en Mi IVA: te llega un código y, con otro código, puedes ingresar tú tu clave del SII." in js
    assert "✔ Listo. Te enviamos por correo" not in js and "Mandatario" not in js
    assert cliente.get("/static/js/revision.js").content == (RAIZ / "static" / "js" / "revision.js").read_bytes()
    html = cliente.get("/revision-gratis").text
    assert 'data-sii-conectable="' in html and "Por ley, el mandato digital" not in html
    assert "apenas recibimos tu solicitud" not in html


# ---------- B14: sitio puente de Cloudflare ----------

def _aviso_html_de_armar() -> str:
    """AVISO_HTML de armar.py, leído sin importar el guion (importarlo cambia el entorno de este proceso)."""
    arbol = ast.parse((CLOUDFLARE / "armar.py").read_text(encoding="utf-8"))
    (nodo,) = [n for n in arbol.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "AVISO_HTML"]
    return ast.literal_eval(nodo.value)


def test_b14_textos_sin_fecha_vencida():
    aviso = _aviso_html_de_armar()
    assert aviso == ('<p class="aviso-pronto" role="note"><b>Por ahora esto no está disponible.</b> Escríbenos por '
                     'WhatsApp al <a href="https://wa.me/56990014371">+56 9 9001 4371</a>.</p>')
    assert _texto(aviso) == B14_AVISO  # el mismo texto que AVISO_MIVA del Worker, con el número como enlace
    worker = (CLOUDFLARE / "worker" / "index.js").read_text(encoding="utf-8")
    assert f'const AVISO_MIVA = "{B14_AVISO}";' in worker
    for archivo in ("estatico.js", "worker/index.js", "armar.py"):
        fuente = (CLOUDFLARE / archivo).read_text(encoding="utf-8")
        for viejo in ("11 de noviembre", "Se activa el", "te atendemos al tiro", "Desde el miércoles"):
            assert viejo not in fuente, (archivo, viejo)
    # AVISO_FIRMAS no se tocó
    assert ('const AVISO_FIRMAS = "Por ahora esta página no puede recibir ni confirmar firmas. Intenta de nuevo más '
            'tarde o " +\n  "escríbenos por WhatsApp al +56 9 9001 4371.";') in worker


ESTATICO_PRUEBA = r"""
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
const llamadas = [];
const window = { fetch: async (e) => { llamadas.push(String(e)); return new Response('servidor'); } };
const ctx = vm.createContext({ window, location: { href: 'https://www.kickoffiva.cl/', origin: 'https://www.kickoffiva.cl' },
                               URL, Response, Promise, setTimeout, JSON });
vm.runInContext(readFileSync(process.argv[2], 'utf8'), ctx);
const chat = await (await ctx.window.fetch('/api/chat', { method: 'POST' })).json();
const otra = await (await ctx.window.fetch('/api/revision', { method: 'POST' })).text();
console.log(JSON.stringify({ chat, otra, llamadas }));
"""

WORKER_PRUEBA = r"""
import { pathToFileURL } from 'node:url';
const worker = (await import(pathToFileURL(process.argv[2]).href)).default;
const env = { ASSETS: { fetch: async () => new Response('pagina') } };
const r = await worker.fetch(new Request('https://www.kickoffiva.cl/api/miva/estado'), env);
console.log(JSON.stringify({ estado: r.status, cuerpo: await r.json() }));
"""


def _node(guion: str, nombre: str, carpeta, *args) -> dict:
    archivo = carpeta / nombre
    archivo.write_text(guion, encoding="utf-8")
    r = subprocess.run(["node", str(archivo), *map(str, args)], capture_output=True, text=True, encoding="utf-8",
                       timeout=60, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


@con_node
def test_b14_el_chat_y_mi_iva_del_sitio_puente_responden_sin_fecha(tmp_path):
    r = _node(ESTATICO_PRUEBA, "estatico_prueba.mjs", tmp_path, CLOUDFLARE / "estatico.js")
    assert r["chat"] == {"respuesta": B14_CHAT}
    assert r["otra"] == "servidor" and r["llamadas"] == ["/api/revision"]  # la revisión gratis sigue al Worker
    copia = tmp_path / "worker.mjs"
    fuente = (CLOUDFLARE / "worker" / "index.js").read_text(encoding="utf-8")
    copia.write_text(fuente.replace('import TEXTOS from "./textos.json";', "const TEXTOS = {};"), encoding="utf-8")
    assert _node(WORKER_PRUEBA, "worker_prueba.mjs", tmp_path, copia) == {"estado": 503, "cuerpo": {"error": B14_AVISO}}


# ---------- nota 3: la copia estática y /2 con la conexión de producción ----------

def test_los_guiones_fijan_la_conexion_de_produccion_antes_de_cargar_la_app():
    for guion in ("armar.py", "armar_previa.py"):
        fuente = (CLOUDFLARE / guion).read_text(encoding="utf-8")
        carga = fuente.index("from app.main import app")
        for linea in ('os.environ["SMS_CANAL"] = "ninguno"', 'os.environ["SII_MANDATARIO_RUT"] = ""'):
            assert fuente.count(linea) == 1 and fuente.index(linea) < carga, (guion, linea)


def test_la_copia_estatica_y_la_vista_previa_dicen_en_preparacion(tmp_path):
    """Con un entorno local que SÍ tiene conexión (canal simulado y RUT del mandatario, como un .env de desarrollo),
    los dos guiones arman igual las páginas con la conexión de producción: «en preparación». Se arma en una carpeta
    temporal; dist/ no se toca."""
    entorno = dict(os.environ, PYTHON_DOTENV_DISABLED="1", PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1",
                   SMS_CANAL="simulado", SII_MANDATARIO_RUT=RUT_VALIDO)
    opciones = dict(cwd=RAIZ, env=entorno, capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=300, stdin=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    # control: sin los guiones, ese entorno sí da conexión
    control = subprocess.run([sys.executable, "-B", "-c", "from app.miva import verificacion_sms as v; "
                              "print(v.mandatario_listo(), v.clave_lista())"], **opciones)
    assert control.returncode == 0 and control.stdout.split() == ["True", "True"], control.stderr[-2000:]
    destino = tmp_path / "dist"
    for guion in ("armar.py", "armar_previa.py"):
        r = subprocess.run([sys.executable, "-B", str(CLOUDFLARE / guion), str(destino)], **opciones)
        assert r.returncode == 0, (guion, r.stderr[-2000:])
    leer = lambda *partes: destino.joinpath(*partes).read_text(encoding="utf-8")  # noqa: E731
    for portada in (leer("index.html"), leer("2", "index.html")):
        _verifica_sin_conexion(portada)
        ld = next(d for d in (json.loads(b) for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>',
                                                                portada, re.S)) if d.get("@type") == "FAQPage")
        respuestas = " ".join(q["acceptedAnswer"]["text"] for q in ld["mainEntity"])
        assert FAQ_CLAVE_PREP in respuestas  # textos aprobados por el dueño el 03-12-2026
    assert 'href="/2/mi-iva#registro"' in leer("2", "index.html")
    # B2 y B14 también quedan en la copia
    for revision in (leer("revision-gratis.html"), leer("2", "revision-gratis.html")):
        assert B2_PASO in revision
    for js in (leer("static", "js", "revision.js"), leer("2", "static", "js", "revision.js")):
        assert B2_MENSAJE in js
    assert _aviso_html_de_armar() in leer("mi-iva.html")
    assert leer("static", "estatico.js") == (CLOUDFLARE / "estatico.js").read_text(encoding="utf-8")
    for archivo in destino.rglob("*"):
        if archivo.suffix in (".html", ".js"):
            assert "11 de noviembre" not in archivo.read_text(encoding="utf-8"), archivo
