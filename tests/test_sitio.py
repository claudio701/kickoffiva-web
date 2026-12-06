"""Pruebas del sitio, la petición «No más abusos» (voluntaria: se firma en /firma), el cifrado y la seguridad. Sin red.

    .venv\\Scripts\\python -m pytest -q
"""

import dataclasses
import hashlib
import html as htmlmod
import re
from pathlib import Path

import pytest
from sqlalchemy import delete, func, select, text

from app import consentimientos, correo, rut, seguridad
from app.cifrado import cifrador
from app.db import sesion
from app.modelos import Consentimiento, Contacto, Firma
from app.rutas import firmas as rf

RAIZ = Path(__file__).resolve().parent.parent
SERVICIOS = ["/servicios/rebaja-multas/", "/servicios/levantamiento-anotaciones/", "/servicios/regularizacion-f29/",
             "/servicios/convenio-tesoreria/"]
# La petición «No más abusos» volvió el 24-11-2026 como algo voluntario (estuvo cerrada desde el 21-11): su página es
# una más del sitio. La de confirmar (/firma/confirmar) no va en el mapa: se llega solo por el enlace del correo.
PAGINAS = ["/", "/firma", "/curso", "/mi-iva", "/revision-gratis", "/privacidad/", "/terminos/", *SERVICIOS]


def _entre(html: str, desde: str, hasta: str) -> str:
    return html.split(desde)[1].split(hasta)[0]


def _contenido(html: str) -> str:
    """Lo propio de cada página: lo que va dentro de <main>, sin el menú ni el pie (que son de la plantilla base)."""
    return _entre(html, '<main id="contenido">', "</main>")


# ---------- páginas ----------

@pytest.mark.parametrize("ruta", [*PAGINAS, "/firma/confirmar", "/robots.txt", "/sitemap.xml", "/salud"])
def test_paginas(cliente, ruta):
    r = cliente.get(ruta)
    assert r.status_code == 200, ruta


def test_sin_frases_politicas(cliente):
    """Sin consignas políticas (pedido de Claudio, 13-11-2026); tampoco en las páginas de la petición."""
    for ruta in ["/", "/firma", "/firma/confirmar"]:
        html = cliente.get(ruta).text
        for prohibida in ["el pueblo tendrá voz", "será escuchado", "no se hace cumplir la Constitución",
                          "del pueblo, por el pueblo", "sacaremos la voz"]:
            assert prohibida not in html, (ruta, prohibida)


def test_portada_sin_campana_y_textos_corregidos(cliente):
    """El bloque de la campaña de firmas salió de la portada el 21-11-2026 y no vuelve: la petición es voluntaria y
    tiene su propia página. En la portada queda solo el enlace del menú y el del pie (plantilla base)."""
    html = cliente.get("/").text
    assert 'id="campana"' not in html and "Una pyme sola no se escucha" not in html
    assert 'href="/firma' not in _contenido(html) and "No más abusos" not in _contenido(html)
    assert 'class="casos-gratis"' in html and "cada mes tomamos 5 casos gratis" in html
    for prohibida in ["nadie puede leerla", "El SII es de todos los chilenos", "redujo los requisitos",
                      "El SII solo responde en 15 días", "99%"]:
        assert prohibida not in html, prohibida
    assert '"@type": "FAQPage"' in html or '"@type":"FAQPage"' in html


def test_el_titular_de_la_portada_no_enlaza_ni_nombra_la_peticion(cliente):
    """Decisión del dueño (24-11-2026): firmar es voluntario. La petición no va en el titular de la portada, ni en
    ninguna otra parte de su contenido, ni en lo que la portada muestra al compartirla; tampoco en el contenido de
    las demás páginas (no es condición de nada). Solo el menú y el pie la enlazan."""
    html = cliente.get("/").text
    peticion = re.compile(r"/firma|no m[aá]s abusos|petici[oó]n|\bfirm(?:a|as|ar|aron|antes|é|ó)\b|adher", re.I)
    titular = _entre(html, '<header class="hero hero-portada">', "</header>")
    assert "<h1" in titular and len(re.findall(r"<a [^>]*href=", titular)) >= 2  # el titular y sus botones están ahí
    assert not peticion.search(titular), peticion.search(titular)
    assert not peticion.search(_contenido(html)), peticion.search(_contenido(html))
    # lo que se ve en Google y al compartir la portada: título, descripción y dirección
    cabeza = html.split("</head>")[0]
    metas = re.findall(r'<title>.*?</title>|<meta (?:name|property)="[^"]+" content="[^"]*">|<link rel="canonical"[^>]*>', cabeza)
    assert len(metas) >= 8 and not [m for m in metas if peticion.search(m)]
    # y en las demás páginas tampoco: ninguna pide firmar ni lleva a firmar desde su contenido
    for ruta in ["/mi-iva", "/revision-gratis", "/curso", "/terminos/", *SERVICIOS, "/casos", "/offline"]:
        cuerpo = _contenido(cliente.get(ruta).text)
        assert "/firma" not in cuerpo and "No más abusos" not in cuerpo and "petición" not in cuerpo.lower(), ruta


def test_boton_registrate_sin_gratis(cliente):
    html = cliente.get("/").text
    assert 'href="/mi-iva#registro"' in html and ">Regístrate<" in html
    assert "Regístrate gratis" not in html


def test_app_instalable(cliente):
    import json
    m = cliente.get("/manifest.webmanifest")
    assert m.status_code == 200 and m.headers["content-type"].startswith("application/manifest+json")
    datos = json.loads(m.content)
    assert datos["display"] == "standalone" and datos["start_url"]
    tamanos = {i["sizes"] for i in datos["icons"]}
    assert {"192x192", "512x512"} <= tamanos
    for i in datos["icons"]:
        assert cliente.get(i["src"]).status_code == 200, i["src"]
    sw = cliente.get("/sw.js")
    assert sw.status_code == 200 and "javascript" in sw.headers["content-type"]
    assert sw.headers["service-worker-allowed"] == "/"
    assert cliente.get("/offline").status_code == 200
    portada = cliente.get("/").text
    assert 'rel="manifest"' in portada and "apple-touch-icon" in portada


def test_404_y_redirecciones(cliente):
    assert cliente.get("/no-existe").status_code == 404
    r = cliente.get("/privacidad", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/privacidad/"


def test_cabeceras_seguridad(cliente):
    h = cliente.get("/").headers
    assert "default-src 'self'" in h["content-security-policy"]
    assert "frame-ancestors 'none'" in h["content-security-policy"]
    assert h["x-content-type-options"] == "nosniff"
    assert h["x-frame-options"] == "DENY"


# ---------- cifrado ----------

def test_cifrado_con_contexto():
    c = cifrador()
    t = c.cifrar("secreto", "a")
    assert "secreto" not in t and c.descifrar(t, "a") == "secreto"
    with pytest.raises(Exception):
        c.descifrar(t, "b")  # un texto cifrado no sirve en otra columna
    assert c.cifrar("x", "a") != c.cifrar("x", "a")  # nonce aleatorio
    assert c.indice("x", "a") == c.indice("x", "a") != c.indice("x", "b")


def test_rut():
    assert rut.valido("11.111.111-1") and not rut.valido("11.111.111-2")
    assert rut.valido("10.000.013-k") and rut.normalizar("10.000.013-k") == "10000013-K"
    assert rut.formatear("11111111-1") == "11.111.111-1"


# ---------- petición «No más abusos»: voluntaria ----------
# Reabierta el 24-11-2026 (decisión del dueño): quien quiera lee la causa en /firma y firma. Aquí va la página, los
# enlaces y el recorrido completo; el detalle de la API (huellas, RUT repetido, vencimiento del enlace, correo
# caído) está en tests/test_revision.py.

PENDIENTE = {"ok": True, "pendiente": True,
             "mensaje": "Te enviamos un correo para confirmar tu firma. Revisa tu bandeja (y spam)."}
ENLACE_PETICION = '<a href="/firma">Petición «No más abusos»</a>'
IP_PRUEBA = "203.0.113.24"  # dirección reservada para ejemplos (RFC 5737)


def rut_de_ejemplo(n: int) -> str:
    """RUT válido del rango 45.000.xxx, que no está asignado a nadie (como los del canario). Uno por prueba: la base
    de las pruebas es una sola y un RUT repetido dentro de 10 minutos no vuelve a enviar correo."""
    cuerpo = f"45.000.{n:03d}"
    return next(f"{cuerpo}-{dv}" for dv in "0123456789K" if rut.valido(f"{cuerpo}-{dv}"))


def _firma(n: int, **cambios) -> dict:
    """Una firma bien llenada, con datos de ejemplo."""
    return {"nombre": "Ana Pérez Soto", "rut": rut_de_ejemplo(n), "region": "Ñuble", "email": f"ana{n}@example.com",
            "adhesion": True, "privacidad": True, "revisar_caso": True, "noticias": False} | cambios


def _token(texto: str) -> str:
    (token,) = re.findall(r"http://testserver/firma/confirmar\?t=([0-9a-f]{48})(?![0-9a-f])", texto)
    return token


def _estado_peticion() -> tuple[int, int, int]:
    """Firmas guardadas, firmas confirmadas y consentimientos registrados."""
    with sesion() as s:
        return (s.scalar(select(func.count()).select_from(Firma)) or 0,
                s.scalar(select(func.count()).select_from(Firma).where(Firma.confirmada.is_not(None))) or 0,
                s.scalar(select(func.count()).select_from(Consentimiento)) or 0)


def _fila(rut_escrito: str):
    """La fila de la firma de ese RUT tal como está en la base (SQL directo, sin pasar por el modelo), o None."""
    with sesion() as s:
        return s.execute(text("SELECT * FROM firmas WHERE rut_hash = :h"),
                         {"h": cifrador().indice(rut.normalizar(rut_escrito), "rut")}).mappings().one_or_none()


@pytest.fixture()
def correos(monkeypatch):
    """Los correos que la petición intenta enviar quedan en esta lista (nada sale). La prueba firma desde una
    dirección de ejemplo y parte con los límites (por conexión y por destinatario) en cero y sin pausa del correo;
    al terminar se borran las firmas que dejó y los contactos que nacieron de ellas (los consentimientos no: esa
    tabla solo admite agregar). Las respuestas no esperan el piso de 1,5 segundos (se prueba en
    tests/test_peticion_voluntaria.py)."""
    enviados = []
    monkeypatch.setattr(correo, "enviar", lambda para, asunto, texto, remitente=None: enviados.append((para, asunto, texto)))
    monkeypatch.setattr(rf, "ip_cliente", lambda request: IP_PRUEBA)
    monkeypatch.setattr(rf, "PISO_RESPUESTA_SEG", 0)
    rf._limite._marcas.clear()
    rf._limite_destinatario._marcas.clear()
    rf._pausa_correo.hasta = 0.0
    with sesion() as s:
        previas = set(s.scalars(select(Firma.id)))
        contactos = set(s.scalars(select(Contacto.id)))
    yield enviados
    rf._limite._marcas.clear()
    rf._limite_destinatario._marcas.clear()
    rf._pausa_correo.hasta = 0.0
    with sesion() as s:
        s.execute(delete(Firma).where(Firma.id.not_in(previas)))
        s.execute(delete(Contacto).where(Contacto.id.not_in(contactos)))


@pytest.fixture()
def nada_queda(correos):
    """Lo que pide la prueba no guarda una firma, no confirma una pendiente, no registra un consentimiento ni envía
    un correo. Se comprueba al terminar la prueba."""
    antes = _estado_peticion()
    yield
    assert correos == [] and _estado_peticion() == antes


def test_no_se_publica_el_numero_de_firmas(cliente, correos):
    """No se muestra cuántas firmas van: ni en las páginas, ni por la API, ni en lo que se responde al firmar o al
    confirmar, ni en el correo. La página de la petición es la misma, letra por letra, con una firma más."""
    assert cliente.get("/api/firmas/total").status_code == 404
    # la API de la petición solo recibe (POST): no tiene nada que se pueda leer
    assert sorted((r.path, sorted(r.methods)) for r in rf.router.routes) == [
        ("/api/firmas", ["POST"]), ("/api/firmas/confirmar", ["POST"])]
    for ruta in ("/api/firmas", "/api/firmas/confirmar", "/api/firmas/contador", "/api/firmas/hoy", "/api/firmas/1"):
        assert cliente.get(ruta).status_code in (404, 405), ruta
    rutas = ["/", "/firma", "/firma?estado=confirmada", "/firma?estado=invalida", "/firma/confirmar"]
    antes = {ruta: cliente.get(ruta).text for ruta in rutas}
    for ruta, html in antes.items():
        for prohibido in ["data-contador", "data-total", "data-hoy", "data-meta", "firmas confirmadas", "Próxima meta",
                          "Hoy: +", "Sé de los primeros en firmar", "ya firmaron", "han firmado", 'role="progressbar"']:
            assert prohibido not in html, (ruta, prohibido)
    # firmar y confirmar: las respuestas son fijas, sin «total» ni «hoy» ni número alguno
    r = cliente.post("/api/firmas", json=_firma(1))
    assert r.status_code == 201 and r.json() == PENDIENTE and not re.search(r"\d", r.text)
    ((_, asunto, cuerpo),) = correos
    r = cliente.post("/api/firmas/confirmar", data={"t": _token(cuerpo)}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/firma?estado=confirmada#firma-form" and r.text == ""
    for escrito in (asunto, cuerpo):
        assert not re.search(r"\d[\d.]*\s+(?:firmas|firmantes|personas|pymes)", escrito) and "contador" not in escrito
    # con una firma confirmada más, todo se ve igual
    assert _fila(rut_de_ejemplo(1))["confirmada"] is not None
    assert {ruta: cliente.get(ruta).text for ruta in rutas} == antes
    guiones = sorted((RAIZ / "static" / "js").glob("*.js"))
    assert len(guiones) >= 9 and cliente.get("/static/js/sitio.js").content == (RAIZ / "static" / "js" / "sitio.js").read_bytes()
    for guion in guiones:
        js = guion.read_text(encoding="utf-8")
        for prohibido in ("/api/firmas/total", "data-contador", "data-total", "data-hoy"):
            assert prohibido not in js, (guion.name, prohibido)


def test_la_pagina_de_la_peticion_trae_la_causa_y_el_formulario_completo(cliente):
    """/firma es una página normal del sitio (plantilla base, se puede indexar). El formulario pide lo mismo que
    recibe la API, muestra los textos de consentimiento desde app/consentimientos.py, no trae ninguna casilla
    marcada de antemano (firmar y cada autorización son voluntarias) y lleva el campo trampa para bots."""
    r = cliente.get("/firma")
    assert r.status_code == 200 and "x-robots-tag" not in r.headers
    html = r.text
    assert "No más abusos" in _entre(html, "<title>", "</title>") and '<meta name="robots"' not in html
    assert '<link rel="canonical" href="http://testserver/firma">' in html
    # plantilla base: hoja de estilos, menú y pie del sitio
    assert '<link rel="stylesheet" href="/static/css/landing.css?v=' in html and '<nav aria-label="Principal">' in html
    assert "<footer>" in html and "/static/js/sitio.js" in html
    cuerpo = _contenido(html)
    assert re.findall(r"<form[^>]*>", cuerpo) == [
        '<form class="firma-form" id="firma-form" method="post" action="/api/firmas" novalidate>']
    formulario = _entre(cuerpo, '<form class="firma-form"', "</form>")
    campos = re.findall(r'<(?:input|select)[^>]* name="([a-z_]+)"', formulario)
    assert sorted(campos) == sorted(set(rf.FirmaEntrada.model_fields) - {"ref"})  # «ref» viene en la dirección (?ref=)
    regiones = [htmlmod.unescape(o) for o in re.findall(r"<option>([^<]+)</option>", formulario)]
    assert regiones == rf.REGIONES and len(regiones) == 16
    # los textos de consentimiento son los de app/consentimientos.py, sin copiar a mano
    for tipo in ("adhesion_peticion", "revisar_caso", "noticias"):
        assert consentimientos.texto(tipo) in formulario, tipo
    antes, _, despues = consentimientos.texto("privacidad").partition("política de privacidad")
    assert f'{antes}<a href="/privacidad/" target="_blank">política de privacidad</a>{despues}' in formulario
    # obligatorias las dos de la firma; opcionales la revisión y las noticias; ninguna viene marcada
    casillas = dict(re.findall(r'<input type="checkbox" name="([a-z_]+)"( required)?>', formulario))
    assert casillas == {"adhesion": " required", "privacidad": " required", "revisar_caso": "", "noticias": ""}
    assert "checked" not in formulario and "selected" not in formulario
    # la revisión gratis se ofrece sin condicionarla a la firma
    assert "firmes o no" in formulario and 'href="/revision-gratis?origen=firma"' in formulario
    # campo trampa: fuera del teclado y de los lectores de pantalla, sin autocompletado del navegador ni de los
    # gestores de contraseñas (cada uno con su atributo), y la hoja de estilos lo saca de la pantalla. Su nombre no
    # dice «empresa», «nombre», «correo» ni nada que un navegador rellene solo (se llamaba «empresa_web»)
    assert ('<input type="text" name="comentario" tabindex="-1" autocomplete="off" aria-hidden="true" data-1p-ignore '
            'data-lpignore="true" data-bwignore data-form-type="other" class="hp">') in formulario
    assert "empresa_web" not in html
    css = (RAIZ / "static" / "css" / "landing.css").read_text(encoding="utf-8")
    assert re.search(r"\.hp\{[^}]*position:absolute;[^}]*left:-9999px", css)
    # cada clase que usan las dos páginas de la petición tiene su regla en la hoja de estilos (al cerrarla se habían
    # borrado; una página anterior quedó sin estilos). «pueblo» solo nombra la sección: nunca tuvo regla propia
    confirmar = _contenido(cliente.get("/firma/confirmar").text)
    clases = {c for lista in re.findall(r'class="([^"]+)"', cuerpo + confirmar) for c in lista.split()}
    assert len(clases) >= 40 and {"firma-form", "firma-sec", "hero-firma", "counter-card", "hp", "confirmar"} <= clases
    sin_regla = {c for c in clases if not re.search(r"\." + re.escape(c) + r"(?![\w-])", css)}
    assert sin_regla <= {"pueblo"}, sin_regla
    # lo que venga en la dirección no se escribe en la página
    assert cliente.get("/firma", params={"ref": '"><script>x()</script>', "estado": "<b>hola</b>"}).text == html
    assert cliente.post("/firma", follow_redirects=False).status_code == 405
    r = cliente.get("/firma/", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "http://testserver/firma"
    assert {"firma.html", "firma_confirmar.html"} <= {f.name for f in (RAIZ / "templates").glob("*.html")}


def test_la_pagina_de_la_peticion_envia_la_firma_y_muestra_el_resultado(cliente):
    """El formulario de /firma lo envía un guion (la API recibe JSON, no un formulario) y, al volver de confirmar,
    la página dice si la firma quedó confirmada o si el enlace no sirvió. (El guion se había quitado al cerrar la
    petición el 21-11-2026; volvió a static/js/sitio.js el 24-11-2026.)"""
    html = cliente.get("/firma").text
    guiones = [cliente.get(src.split("?")[0]).text for src in re.findall(r'<script src="(/static/js/[^"]+)"', html)]
    assert len(guiones) >= 2
    con_formulario = [g for g in guiones if "firma-form" in g]
    assert len(con_formulario) == 1, "ningún guion de /firma atiende el formulario #firma-form"
    (guion,) = con_formulario
    assert "/api/firmas" in guion and "application/json" in guion and "preventDefault" in guion
    assert re.search(r"""["']confirmada["']""", guion) and re.search(r"""["']invalida["']""", guion)  # /firma?estado=…


def test_la_pagina_de_confirmar_solo_trae_el_boton_y_no_deja_salir_el_token(cliente):
    """El enlace del correo lleva el token en la dirección: la página no se indexa, no se guarda en caché y no
    entrega la dirección a otros sitios. El token va solo en el campo oculto del botón."""
    token = "0123456789abcdef" * 3
    r = cliente.get(f"/firma/confirmar?t={token}")
    assert r.status_code == 200
    assert r.headers["x-robots-tag"] == "noindex, nofollow" and r.headers["cache-control"] == "no-store"
    # «strict-origin» en la cabecera y en una etiqueta de su <head>: como procedencia va solo el origen del sitio, sin
    # ruta ni token, tampoco hacia la página siguiente dentro del sitio (tests/test_peticion_voluntaria.py). No
    # «no-referrer»: con esa el navegador manda «Origin: null» al confirmar y el control contra CSRF lo rechaza
    assert r.headers["referrer-policy"] == "strict-origin"
    html = r.text
    assert '<meta name="referrer" content="strict-origin">' in html.split("</head>", 1)[0]
    assert '<meta name="robots" content="noindex">' in html and '<link rel="canonical" href="http://testserver/firma">' in html
    assert html.count(token) == 1  # ni en la dirección canónica ni en lo que se muestra al compartir
    cuerpo = _contenido(html)
    assert re.findall(r"<form[^>]*>", cuerpo) == ['<form method="post" action="/api/firmas/confirmar">']
    assert re.findall(r"<input[^>]*>", cuerpo) == [f'<input type="hidden" name="t" value="{token}">']
    assert "<a " not in cuerpo and "<script" not in cuerpo and "<img" not in cuerpo  # nada que lleve la dirección a otra parte
    # un token inventado se escribe escapado y recortado: no puede abrir una etiqueta
    raro = cliente.get("/firma/confirmar", params={"t": '"><script>alert(1)</script>' + "a" * 100}).text
    (campo,) = re.findall(r'<input type="hidden"[^>]*>', raro)
    assert "<script>alert" not in raro and campo.startswith('<input type="hidden" name="t" value="&#34;&gt;&lt;script&gt;')
    assert len(htmlmod.unescape(_entre(campo, 'value="', '">'))) == 64
    # sin token, la página igual responde (el botón no confirmará nada) y sigue fuera de los buscadores
    r = cliente.get("/firma/confirmar")
    assert r.status_code == 200 and r.headers["x-robots-tag"] == "noindex, nofollow"
    assert "Disallow: /firma/confirmar\n" in cliente.get("/robots.txt").text and "confirmar" not in cliente.get("/sitemap.xml").text


def test_la_politica_de_privacidad_dice_que_se_guarda_al_firmar_y_que_se_puede_pedir_que_se_borre(cliente):
    """La Política de privacidad ya no dice que la petición está cerrada: dice que firmar es voluntario, qué se guarda
    (cifrado) y que la firma se puede borrar a pedido. Las firmas sin confirmar se borran a los 30 días, que es lo que
    hace la orden de limpieza."""
    from app import admin

    html = _contenido(cliente.get("/privacidad/").text)
    assert "(cerrada)" not in html and "Ya no recibimos firmas" not in html and "si firmaste" not in html
    (linea,) = [x for x in html.split("\n") if "Petición «No más abusos»" in x]
    for parte in ("firmar es voluntario", "guardamos cifrados tu nombre, RUT, correo y región", "borremos tu firma"):
        assert parte in linea, parte
    assert "tu correo nunca se entrega" in html and "<strong>acceso, rectificación, supresión, oposición y portabilidad</strong>" in html
    assert "<strong>Firmas no confirmadas:</strong> se borran a los 30 días." in html and admin.RETENCION_FIRMA_PENDIENTE.days == 30
    assert not re.search(r"\d[\d.]*\s+firmas", html)  # tampoco aquí se dice cuántas van


def test_a_la_peticion_se_llega_solo_por_el_menu_y_el_pie(cliente):
    """Voluntaria y discreta (decisión del dueño, 24-11-2026): un enlace de texto al final del menú (escritorio y
    celular) y otro en el pie, en todas las páginas; ningún botón y nada en el contenido de las páginas ni en los
    guiones. El mapa del sitio la trae; robots.txt deja fuera la página de confirmar."""
    from app.rutas import paginas

    robots = cliente.get("/robots.txt").text
    assert robots == ("User-agent: *\nAllow: /\nDisallow: /api/\nDisallow: /firma/confirmar\n\n"
                      "Sitemap: http://testserver/sitemap.xml\n")
    mapa = cliente.get("/sitemap.xml").text
    assert sorted(re.findall(r"<loc>http://testserver([^<]*)</loc>", mapa)) == sorted(PAGINAS)
    assert paginas.VERSION == "2026-11-24" and mapa.count("<lastmod>2026-11-24</lastmod>") == len(PAGINAS)
    enlace = re.compile(r"""(href|action|src)=["'](https?://[^"'/]+)?/firma""")
    for ruta in [*PAGINAS, "/firma/confirmar", "/offline", "/abogado", "/casos", "/no-existe"]:
        html = cliente.get(ruta).text
        nav, pie = _entre(html, '<nav aria-label="Principal">', "</nav>"), _entre(html, "<footer>", "</footer>")
        # fuera del menú y del pie, nada lleva a /firma (ni en la propia página de la petición: ahí son anclas)
        assert not enlace.search(html.split("</head>")[1].replace(nav, "").replace(pie, "")), ruta
        # siempre el mismo enlace de texto, sin clase de botón: dos en el menú (escritorio y celular) y uno en el pie
        assert re.findall(r'<a [^>]*href="/firma[^"]*"[^>]*>.*?</a>', html, re.S) == [ENLACE_PETICION] * 3, ruta
        assert nav.count(ENLACE_PETICION) == 2 and pie.count(ENLACE_PETICION) == 1, ruta
    # en el menú va al final: después de los servicios (escritorio) y después de «Ingresar» (celular); no está
    # entre los botones del encabezado ni es una entrada de primer nivel
    nav = _entre(cliente.get("/").text, '<nav aria-label="Principal">', "</nav>")
    desplegable = _entre(nav, 'id="menu-servicios"', '<li><a href="/#precios">')
    # decisión del dueño 03-12-2026: fuera de la primera versión. Antes el penúltimo enlace era
    # '<a href="/mi-iva#remuneraciones">Sueldos y remuneraciones</a>'; ahora el desplegable termina en el grupo SII
    assert re.findall(r"<a [^>]*>.*?</a>", desplegable, re.S)[-2:] == [
        '<a href="/#diagnostico">Multas y anotaciones</a>', ENLACE_PETICION]
    assert re.findall(r"<a [^>]*>.*?</a>", nav.split('id="menu-movil"')[1], re.S)[-2:] == [
        '<a href="/mi-iva">Ingresar</a>', ENLACE_PETICION]
    assert "/firma" not in _entre(nav, 'class="nav-acciones"', 'id="menu-movil"')
    assert "/firma" not in _entre(nav, '<li><a href="/#precios">', 'class="nav-acciones"')
    # en las plantillas, el enlace existe solo en la base (menú y pie)
    plantillas = list((RAIZ / "templates").rglob("*.html"))
    assert len(plantillas) >= 16
    for plantilla in plantillas:
        veces = len(enlace.findall(plantilla.read_text(encoding="utf-8")))
        assert veces == (3 if plantilla.name == "base.html" else 0), plantilla.name
    guiones = sorted((RAIZ / "static" / "js").glob("*.js"))
    assert len(guiones) >= 9
    for guion in guiones:
        # como dirección dentro del código (entre comillas); un comentario puede nombrarla
        assert not re.search(r"""["'`]/firma""", guion.read_text(encoding="utf-8")), guion.name


def test_la_app_instalada_no_guarda_la_pagina_de_la_peticion(cliente):
    """El service worker instala guardando todas las páginas de BASICOS: si una no responde 200, la instalación
    falla entera. /firma quedó fuera de la lista cuando la petición se cerró y sigue fuera a propósito: es una página
    voluntaria, no parte de la aplicación instalada, y firmar necesita conexión. La versión de la caché subió a
    kio-v5 el 24-11-2026: la v4 guardaba cualquier página visitada, también la de confirmar con el token en la
    dirección; al cambiar la versión, cada teléfono borra esa copia (lo que la v5 nunca guarda se prueba en
    tests/test_peticion_voluntaria.py)."""
    sw = cliente.get("/sw.js").text
    assert sw.encode("utf-8") == (RAIZ / "static" / "js" / "sw.js").read_bytes()
    version = re.search(r"const VERSION = '([^']+)'", sw).group(1)
    assert version == "kio-v5"  # kio-v3 guardaba /firma al instalar; kio-v4 podía guardar /firma/confirmar?t=…
    assert "retirada" not in sw  # la página de la petición existe: ningún comentario dice ya que fue retirada
    basicos = re.findall(r"'([^']+)'", re.search(r"const BASICOS = \[(.*?)\];", sw, re.S).group(1))
    assert len(basicos) >= 9 and "/" in basicos and "/offline" in basicos and not [b for b in basicos if "firma" in b]
    for ruta in basicos:
        assert cliente.get(ruta, follow_redirects=False).status_code == 200, ruta


def test_firmar_y_confirmar_la_firma_cuenta_solo_despues_del_correo(cliente, correos):
    """El recorrido completo: firmar deja la firma pendiente y sellada (en la tabla no se lee nada de la persona) y
    envía un correo, sin anotar todavía ningún consentimiento; abrir el enlace no confirma (los antivirus de correo
    los abren solos); el botón de la página sí, una sola vez, y ahí quedan los cuatro consentimientos."""
    datos = _firma(2, nombre="  Ana   Pérez  Soto ", email=" Ana2@Example.com ", ref="whatsapp")
    rut_n = rut.normalizar(datos["rut"])
    antes = _estado_peticion()
    r = cliente.post("/api/firmas", json=datos)
    assert r.status_code == 201 and r.json() == PENDIENTE
    assert _estado_peticion() == (antes[0] + 1, antes[1], antes[2])
    # el correo: a la dirección que escribió, con un saludo sin nombre y el enlace; nada de lo que escribió
    ((para, asunto, cuerpo),) = correos
    assert para == "ana2@example.com" and asunto == "Confirma tu firma: No más abusos"
    token = _token(cuerpo)
    assert cuerpo.startswith("Hola:\n\n") and "72 horas" in cuerpo and "http://testserver/revision-gratis" in cuerpo
    for dato in ("Ana", "Pérez", "Soto", datos["rut"], rut_n, rut_n.replace("-", ""), "Ñuble", "whatsapp"):
        assert dato not in asunto + cuerpo, dato
    # en la base, por SQL directo: solo huellas, fechas y el sobre; nada de lo que escribió, ni el token
    fila = _fila(datos["rut"])
    assert set(fila) == {"id", "rut_hash", "sello", "version", "datos_cifrados", "version_peticion", "token_hash",
                         "ip_hash", "creada", "confirmada", "confirmada_dia"}
    todo = " ".join(str(v) for v in fila.values())
    for dato in ("Ana Pérez", "Pérez", datos["rut"], rut_n, rut_n.replace("-", ""), "45000002", "ana2@example.com",
                 "example.com", "Ñuble", "whatsapp", token, IP_PRUEBA):
        assert dato not in todo, dato
    assert fila["datos_cifrados"].startswith("v2.") and fila["version_peticion"] == "2026-11"
    assert (fila["confirmada"], fila["confirmada_dia"]) == (None, None)
    assert fila["token_hash"] == rf.huella_token(token) != hashlib.sha256(token.encode()).hexdigest()
    # el sobre abre con todo, ya ordenado: nombre sin espacios de más, RUT sin puntos, correo en minúsculas
    def consentimientos_del_rut():
        with sesion() as s:
            return list(s.scalars(select(Consentimiento).where(Consentimiento.titular_hash == fila["rut_hash"])
                                  .order_by(Consentimiento.id)))

    with sesion() as s:
        f = s.get(Firma, fila["id"])
        assert f.abrir() == {"nombre": "Ana Pérez Soto", "rut": rut_n, "email": "ana2@example.com", "region": "Ñuble",
                             "ref": "whatsapp", "revisar_caso": True, "noticias": False,
                             "textos": rf._textos_vigentes()}  # qué versión de cada texto se le mostró
    assert consentimientos_del_rut() == []  # la firma todavía no cuenta: nada anotado a nombre de ese RUT

    # abrir el enlace NO confirma (ni anota nada)
    pagina = cliente.get(f"/firma/confirmar?t={token}")
    assert pagina.status_code == 200 and f'name="t" value="{token}"' in pagina.text
    assert _estado_peticion() == (antes[0] + 1, antes[1], antes[2]) and _fila(datos["rut"])["confirmada"] is None
    # el botón (POST) sí
    r = cliente.post("/api/firmas/confirmar", data={"t": token}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/firma?estado=confirmada#firma-form"
    fila = _fila(datos["rut"])
    assert fila["confirmada"] is not None and str(fila["confirmada_dia"]) == rf.hoy_chile().isoformat()
    assert fila["token_hash"] is None and _estado_peticion() == (antes[0] + 1, antes[1] + 1, antes[2] + 4)
    registrados = consentimientos_del_rut()
    assert {c.tipo: c.otorgado for c in registrados} == {"adhesion_peticion": True, "privacidad": True,
                                                         "revisar_caso": True, "noticias": False}
    assert len(registrados) == 4
    for c in registrados:  # queda probado qué texto vio, por qué formulario y, como huella, desde dónde confirmó
        assert (c.origen, c.version_texto) == ("firma", consentimientos.TEXTOS[c.tipo][0])
        assert c.texto_hash == hashlib.sha256(consentimientos.texto(c.tipo).encode()).hexdigest()
        assert c.ip_hash == consentimientos.huella_ip(IP_PRUEBA) != fila["ip_hash"]
    # el token no sirve dos veces
    r = cliente.post("/api/firmas/confirmar", data={"t": token}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/firma?estado=invalida#firma-form"
    assert _estado_peticion() == (antes[0] + 1, antes[1] + 1, antes[2] + 4) and len(correos) == 1


def test_datos_malos_reciben_422_con_su_motivo_y_no_guardan_ni_envian_nada(cliente, nada_queda):
    """RUT con dígito verificador malo, nombre sin apellido o con números, región que no existe, correo mal escrito y
    falta de alguna de las dos autorizaciones obligatorias: 422 con el mensaje de ese campo, y nada queda."""
    bueno = rut_de_ejemplo(3)
    otro_dv = bueno[:-1] + ("1" if bueno[-1] != "1" else "2")
    malos = [
        (dict(rut=otro_dv), "Revisa tu RUT: el dígito verificador no coincide."),
        (dict(rut="123"), "Revisa tu RUT: el dígito verificador no coincide."),
        (dict(nombre="Ana"), "Escribe tu nombre y apellido (solo letras)."),
        (dict(nombre="Ana P3rez"), "Escribe tu nombre y apellido (solo letras)."),
        (dict(nombre="<b>Ana</b> Pérez"), "Escribe tu nombre y apellido (solo letras)."),
        (dict(nombre="Ana " + "a" * 120), "Escribe tu nombre y apellido (solo letras)."),
        (dict(region="Marte"), "Elige tu región."),
        (dict(region=""), "Elige tu región."),
        (dict(email="no-es-correo"), "Revisa tu correo."),
        (dict(email="ana @example.com"), "Revisa tu correo."),
        (dict(adhesion=False), "Para firmar debes aceptar la adhesión y la política de privacidad."),
        (dict(privacidad=False), "Para firmar debes aceptar la adhesión y la política de privacidad."),
    ]
    for cambio, mensaje in malos:
        r = cliente.post("/api/firmas", json=_firma(3, **cambio))
        assert (r.status_code, r.json()) == (422, {"error": mensaje}), cambio
    # lo que ni siquiera tiene la forma del formulario: mismo 422, sin detallar
    generico = {"error": "Revisa los datos del formulario."}
    sin_adhesion = {k: v for k, v in _firma(3).items() if k not in ("adhesion", "privacidad")}
    for cuerpo in ({}, {"nombre": "Ana Pérez Soto"}, _firma(3, nombre="x" * 201), _firma(3, ref="x" * 201),
                   _firma(3, adhesion="quizás"), [_firma(3)]):
        r = cliente.post("/api/firmas", json=cuerpo)
        assert (r.status_code, r.json()) == (422, generico), cuerpo
    # las casillas que no vienen cuentan como no marcadas: nadie firma sin aceptar
    r = cliente.post("/api/firmas", json=sin_adhesion)
    assert (r.status_code, r.json()["error"]) == (422, "Para firmar debes aceptar la adhesión y la política de privacidad.")
    r = cliente.post("/api/firmas", content=b"esto no es JSON", headers={"Content-Type": "application/json"})
    assert (r.status_code, r.json()) == (422, generico)
    # enviado como formulario corriente (sin guion): tampoco se registra
    assert cliente.post("/api/firmas", data={k: str(v) for k, v in _firma(3).items()}).status_code == 422
    assert _fila(rut_de_ejemplo(3)) is None


def test_la_trampa_para_bots_responde_como_una_firma_y_no_guarda_ni_envia_nada(cliente, nada_queda):
    """Una solicitud con el campo oculto lleno (lo llenan los bots, no las personas) recibe la misma respuesta que
    una firma de verdad, para que el bot no sepa que fue descartado, y no deja nada."""
    r = cliente.post("/api/firmas", json=_firma(4, comentario="https://spam.example"))
    assert r.status_code == 201 and r.json() == PENDIENTE
    assert _fila(rut_de_ejemplo(4)) is None
    # se descarta antes de mirar lo demás: con datos malos responde igual
    r = cliente.post("/api/firmas", json=_firma(4, comentario="x", rut="1-1", adhesion=False))
    assert r.status_code == 201 and r.json() == PENDIENTE


def test_firmar_o_confirmar_desde_otro_sitio_recibe_403(cliente, correos):
    """Defensa contra CSRF: la firma y la confirmación solo se aceptan desde el propio sitio. Desde otro origen, o
    sin la cabecera Origin, 403 sin guardar ni enviar nada; y el enlace de una firma pendiente sigue sirviendo."""
    from fastapi.testclient import TestClient

    from app.main import app

    sin_origen = TestClient(app)
    antes = _estado_peticion()
    for quien, cabeceras in ((cliente, {"Origin": "https://malo.example"}), (cliente, {"Origin": "null"}),
                             (cliente, {"Origin": "http://testserver.malo.example"}), (sin_origen, {})):
        r = quien.post("/api/firmas", json=_firma(5), headers=cabeceras)
        assert (r.status_code, r.json()) == (403, {"error": "Origen no permitido."}), cabeceras
    assert correos == [] and _estado_peticion() == antes and _fila(rut_de_ejemplo(5)) is None
    # una firma pendiente de verdad: otro sitio no puede confirmarla aunque tenga el token
    assert cliente.post("/api/firmas", json=_firma(5)).status_code == 201
    token = _token(correos[0][2])
    for quien, cabeceras in ((cliente, {"Origin": "https://malo.example"}), (cliente, {"Origin": "null"}), (sin_origen, {})):
        r = quien.post("/api/firmas/confirmar", data={"t": token}, headers=cabeceras, follow_redirects=False)
        assert r.status_code == 403 and "location" not in r.headers, cabeceras
    fila = _fila(rut_de_ejemplo(5))
    assert fila["confirmada"] is None and fila["token_hash"] == rf.huella_token(token)
    r = cliente.post("/api/firmas/confirmar", data={"t": token}, follow_redirects=False)
    assert r.headers["location"] == "/firma?estado=confirmada#firma-form"


def test_favicon_ico_sirve_un_icono(cliente):
    r = cliente.get("/favicon.ico")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.content[:4] == b"\x89PNG"


def test_servicios_redirige_a_precios(cliente):
    for ruta in ("/servicios", "/servicios/"):
        r = cliente.get(ruta, follow_redirects=False)
        assert r.status_code == 301
        assert r.headers["location"] == "/#precios"


# ---------- clientes contentos (testimonios) ----------

def test_testimonios_solo_reales_y_autorizados(cliente, monkeypatch, tmp_path):
    import json

    from app import testimonios as tm

    # sin testimonios reales: solo fotos referenciales por rubro, marcadas como tales, sin nombres ni frases
    portada = cliente.get("/").text
    assert 'id="clientes"' in portada and "Fotos de referencia: no son clientes de Kickoff" in portada and "<blockquote>«" not in portada
    for r in tm.referenciales():
        assert cliente.get("/static/testimonios/" + r["foto"]).status_code == 200
    assert len(tm.referenciales()) == 4

    monkeypatch.setattr(tm, "ARCHIVO", tmp_path / "testimonios.json")
    monkeypatch.setattr(tm, "CARPETA", tmp_path)
    assert 'id="clientes"' not in cliente.get("/").text  # sin fotos ni testimonios no hay sección

    (tmp_path / "ana.jpg").write_bytes(b"\xff\xd8\xff")
    (tmp_path / "testimonios.json").write_text(json.dumps([
        {"nombre": "Ana Pérez", "negocio": "Panadería La Espiga, Ñuñoa", "frase": "Me sacaron la anotación.",
         "foto": "ana.jpg", "autorizado": True},
        {"nombre": "Sin Permiso", "frase": "No autoricé nada.", "autorizado": False},
        {"nombre": "Ruta Rara", "frase": "Con archivo fuera de la carpeta.", "foto": "../secreto.jpg", "autorizado": True},
    ]), encoding="utf-8")
    tm._cache["mtime"] = None
    html = cliente.get("/").text
    assert 'id="clientes"' in html and "Ana Pérez" in html and "/static/testimonios/ana.jpg" in html
    assert "Fotos de referencia" not in html  # con testimonios reales ya no van las referenciales
    assert "Sin Permiso" not in html           # sin autorización escrita no se publica
    assert "Ruta Rara" in html and "secreto" not in html  # el archivo inválido se descarta, no la persona
    tm._cache["mtime"] = None


def test_tesoreria_y_remuneraciones_en_la_portada_sueldos_y_deudas_por_el_menu(cliente):
    """Desde el 21-11-2026 la portada vuelve a mostrar el convenio con Tesorería y las remuneraciones del plan.
    Sueldos/Previred y deudas prescritas se siguen entrando por el menú."""
    portada = cliente.get("/").text
    cuerpo = portada.split('<main id="contenido">')[1].split("</main>")[0]
    for dentro in ['<a href="/servicios/convenio-tesoreria/">Convenio con Tesorería</a>', "Tengo deuda con Tesorería",
                   "Remuneraciones de hasta 5 trabajadores"]:
        assert dentro in cuerpo, dentro
    # 25-11-2026 (diseño nuevo de la portada): los precios pasaron de «servicio · precio» en una línea a una fila por
    # servicio; el precio del convenio sigue en la misma fila que su nombre
    fila = cuerpo.split('<a href="/servicios/convenio-tesoreria/">Convenio con Tesorería</a>')[1].split("</li>")[0]
    assert "$249.000" in fila
    for fuera in ["Previred", "sueldo", "Sueldo", "prescrib"]:
        assert fuera not in cuerpo, fuera
    menu = portada.split('id="menu-movil"')[1].split("</nav>")[0]
    # 22-11-2026: menú por institución (pedido del dueño). El convenio con Tesorería se sigue entrando por la portada
    # (precios) y el pie; la prescripción, con el tipo ya elegido.
    # decisión del dueño 03-12-2026: fuera de la primera versión. Antes estos cuatro enlaces (sueldos y prescripción
    # de Tesorería, JPL y autopistas) tenían que estar en el menú; ahora no van en ninguna parte del menú
    for enlace in ['href="/mi-iva#remuneraciones"', 'href="/mi-iva?presc=tesoreria#prescripcion"',
                   'href="/mi-iva?presc=jpl#prescripcion"', 'href="/mi-iva?presc=autopista#prescripcion"']:
        assert enlace not in menu, enlace
    assert '<a href="/servicios/convenio-tesoreria/">Convenio Tesorería</a>' in portada.split("<footer>")[1]
    # el botón del menú también se ve en escritorio (ya no hay regla que lo esconda sobre 1040 px)
    css = cliente.get("/static/css/landing.css").text
    assert "nav .nav-acciones .btn-menu{ display:none; }" not in css and ".menu-movil{display:none!important}" not in css


def test_portada_con_secciones_claras_y_sin_huecos(cliente):
    """Pedido de Claudio (13-11-2026): fondos blancos también, y sin espacios muertos donde se sacó contenido."""
    portada = cliente.get("/").text
    assert portada.count('class="camino principal"') == 3          # la fila de «¿Qué necesitas hoy?» va completa
    for seccion in ['id="diagnostico" class="radar claro"', 'id="calculadora" class="claro"', 'id="precios" class="claro"',
                    'id="preguntas" class="claro"']:
        assert seccion in portada, seccion
    assert 'class="campana-pide"' not in portada and "Lo que pedimos" not in portada   # la campaña salió de la portada (21-11-2026)
    assert 'class="garantia-cifras"' in portada and 'class="empty-pasos"' in portada
    # 22-11-2026: «Conoce a Kidzalito» pasó a ser una invitación corta al curso. 25-11-2026 (decisión del dueño):
    # Kidzalito vuelve a esa sección como gestor de los cursos para niños (más en tests/test_kidzalito_y_portada.py)
    assert '<section id="educacion-financiera" class="educa"' in portada and "cofundador" not in portada
    pie = portada.split("<footer>")[1]
    assert '<a href="/servicios/convenio-tesoreria/">Convenio Tesorería</a>' in pie and "prescri" not in pie
    css = cliente.get("/static/css/landing.css").text
    assert ".claro{" in css


# ---------- «el cliente no sube nada»: la pantalla de Mi IVA no ofrece asientos a mano ----------

def test_mi_iva_no_dibuja_un_formulario_de_asientos_a_mano(cliente, monkeypatch):
    """Hoy la pantalla no tiene ningún control para escribir un asiento contable a mano, con el grupo «asientos»
    encendido o apagado (la ruta POST /api/contabilidad/asientos existe y va bajo ese grupo). Si algún día se agrega
    el formulario, tiene que ir dentro de {% if "asientos" in cargas %} y no dibujarse con el grupo apagado."""
    plantilla = (RAIZ / "templates" / "mi-iva.html").read_text(encoding="utf-8")
    guiones = {g.name: g.read_text(encoding="utf-8") for g in sorted((RAIZ / "static" / "js").glob("*.js"))}
    control = re.compile(r"""/api/contabilidad/asientos|(id|name|for|data-[a-z-]+)=["'][^"']*asiento""", re.I)

    def pantalla(encendidos):
        monkeypatch.setattr(seguridad, "config", dataclasses.replace(seguridad.config, cargas_cliente=frozenset(encendidos)))
        return cliente.get("/mi-iva").text

    # con el grupo apagado (como queda en producción) no hay ningún control de asientos en el documento
    apagado = pantalla({"prescripcion", "remuneraciones"})
    assert not control.search(apagado)
    assert apagado.count("<form") == plantilla.count("<form")  # ningún formulario depende hoy de un grupo de carga
    con_asientos = pantalla({"asientos", "prescripcion", "remuneraciones"})
    if control.search(con_asientos) or any("/api/contabilidad/asientos" in texto for texto in guiones.values()):
        # el día que exista: bajo su grupo, y el guion no puede suponer que el formulario está
        assert '{% if "asientos" in cargas %}' in plantilla
        assert control.search(con_asientos) and not control.search(apagado)
    else:
        # hoy: no existe en ninguna parte (ni en la plantilla, ni en los guiones)
        assert not control.search(plantilla) and con_asientos.count("<form") == apagado.count("<form")
        assert [n for n, texto in guiones.items() if "/api/contabilidad/asientos" in texto or "/api/rcv" in texto] == []
    # lo único contable que la pantalla envía son lecturas y la clasificación de compras ya traídas del SII
    llamadas = sorted(set(re.findall(r"/api/contabilidad/[a-z-]+", guiones["mi-iva.js"])))
    assert llamadas == ["/api/contabilidad/balance", "/api/contabilidad/balance-general", "/api/contabilidad/clasificar",
                        "/api/contabilidad/resultados"]
