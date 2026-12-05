"""Arma la VISTA PREVIA de la versión nueva del sitio, que se publica en www.kickoffiva.cl/2.

Uso (desde kickoffiva-gcp/):  .venv\\Scripts\\python.exe deploy\\cloudflare-estatico\\armar_previa.py [CARPETA]
(con CARPETA genera en CARPETA/2, para probar sin tocar el repositorio)
Después, desde deploy/cloudflare-estatico/:  npx wrangler@4 deploy

Qué hace:
  - Genera deploy/cloudflare-estatico/dist/2/ con las páginas que renderiza la app de este computador, con todas
    las direcciones internas bajo /2 (enlaces, archivos y llamadas a /api/).
  - NO toca el resto de dist/ ni el sitio oficial: www.kickoffiva.cl sigue saliendo del servidor de Google Cloud
    (ver worker/index.js: solo las direcciones que empiezan con /2 se sirven desde aquí).
  - Las llamadas a /2/api/... las atiende el servidor oficial (worker/index.js): el registro con correo, el ingreso
    y los formularios funcionan de verdad y quedan guardados en el sistema oficial. Lo que solo existe en la
    versión nueva (conexión con el SII, código al celular o al correo) responde con un aviso hasta que se publique.
    La petición «No más abusos» es voluntaria y está abierta: /2/firma trae el formulario y las firmas llegan al
    servidor oficial como los demás formularios (/2/api/firmas y /2/api/firmas/confirmar).
  - Lleva «noindex» para que Google no la muestre.

Para sacar la vista previa: borrar dist/2 y publicar de nuevo (o quitar el bloque «vista previa» del Worker).
"""
from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
AQUI = Path(__file__).resolve().parent
PREFIJO = "/2"
DESTINO = (Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else AQUI / "dist") / PREFIJO.strip("/")
sys.path.insert(0, str(RAIZ))
os.chdir(RAIZ)
os.environ["GA4_ID"] = ""            # sin Google Analytics en la vista previa
os.environ["ACCESO_CELULAR"] = "0"   # como en producción hoy: correo y contraseña (el servidor oficial no envía códigos)
os.environ["ACCESO_CORREO"] = "0"    # ídem: el código por correo llega cuando la versión nueva sea la oficial
os.environ["SMS_CANAL"] = "ninguno"  # la conexión con el SII como en producción hoy (deploy/env-produccion.yaml):
os.environ["SII_MANDATARIO_RUT"] = ""  # sin canal para el código ni RUT del mandatario, así /2 dice «en preparación»
os.environ["SITIO"] = "https://www.kickoffiva.cl"   # las direcciones canónicas apuntan al sitio oficial

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.rutas import paginas  # noqa: E402

paginas.plantillas.env.globals["ga4_id"] = ""

PAGINAS = {
    "/": "index.html", "/firma": "firma.html", "/revision-gratis": "revision-gratis.html", "/curso": "curso.html",
    "/mi-iva": "mi-iva.html", "/privacidad/": "privacidad/index.html", "/terminos/": "terminos/index.html",
    **{f"/servicios/{s}/": f"servicios/{s}/index.html" for s in paginas.SERVICIOS},
    "/no-existe-esta-pagina": "404.html",
}
# /firma es una página normal (200): la petición «No más abusos» es voluntaria y está abierta (24-11-2026)

AVISO = ('<div class="previa-aviso" role="note"><b>Vista previa de la versión nueva.</b> El registro y los formularios '
         'funcionan de verdad. <a href="https://www.kickoffiva.cl/">Página oficial</a></div>')
CSS_AVISO = ("\n/* Solo en la vista previa (/2) */\n"
             ".previa-aviso{background:#FFD24D;color:#000;font:600 .875rem/1.35 var(--sans);text-align:center;padding:6px 12px}\n"
             ".previa-aviso a{color:#000;text-decoration:underline;font-weight:800;white-space:nowrap}\n")


def html_previa(html: str) -> str:
    # enlaces, archivos y formularios internos: /algo -> /2/algo (los https://... y los #ancla no cambian)
    html = re.sub(r'="/(?!/)', f'="{PREFIJO}/', html)
    # la imagen para compartir (og:image, twitter:image) va con dirección completa: también bajo /2
    html = html.replace(f'content="{os.environ["SITIO"]}/static/', f'content="{os.environ["SITIO"]}{PREFIJO}/static/')
    # sin «instalar como app» desde la vista previa
    html = re.sub(r'[ \t]*<link rel="manifest"[^>]*>\r?\n?', "", html)
    if 'name="robots"' not in html:
        html = html.replace("</title>", '</title>\n<meta name="robots" content="noindex, nofollow">', 1)
    html, n = re.subn(r"(<body[^>]*>)", lambda m: m.group(1) + "\n" + AVISO, html, count=1)
    assert n == 1, "no se encontró <body>"
    return html


def js_previa(js: str) -> str:
    # llamadas al servidor y enlaces que arma el JavaScript: /api/... y /servicios/... -> /2/...
    js = re.sub(r"""(['"`])/(api|servicios)/""", lambda m: f"{m.group(1)}{PREFIJO}/{m.group(2)}/", js)
    # la vista previa no instala el service worker
    return js.replace("navigator.serviceWorker.register('/sw.js').catch(() => {});",
                      "/* la vista previa no instala el service worker */")


def main() -> None:
    c = TestClient(app, raise_server_exceptions=True)
    # Primero se piden y se comprueban todas las páginas; recién después se borra la vista previa anterior
    paginas_html = {}
    for ruta, archivo in PAGINAS.items():
        r = c.get(ruta)
        esperado = 404 if archivo == "404.html" else 200
        assert r.status_code == esperado, (ruta, r.status_code)
        paginas_html[archivo] = html_previa(r.text)
    if DESTINO.exists():
        shutil.rmtree(DESTINO)
    DESTINO.mkdir(parents=True)
    for archivo, html in paginas_html.items():
        destino = DESTINO / archivo
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(html, encoding="utf-8")
    shutil.copytree(RAIZ / "static", DESTINO / "static", ignore=shutil.ignore_patterns("sw.js", "manifest.webmanifest"))
    for f in (DESTINO / "static" / "js").glob("*.js"):
        f.write_text(js_previa(f.read_text(encoding="utf-8")), encoding="utf-8")
    with open(DESTINO / "static" / "css" / "landing.css", "a", encoding="utf-8") as f:
        f.write(CSS_AVISO)
    # comprobación: no debe quedar ninguna dirección interna fuera de /2
    for f in DESTINO.rglob("*.html"):
        fuera = re.findall(r'(?:href|src|action|poster|data-avatar)="/(?!2/)[^"]*"', f.read_text(encoding="utf-8"))
        assert not fuera, (f.name, fuera[:3])
    for f in (DESTINO / "static" / "js").glob("*.js"):
        fuera = re.findall(r"""['"`]/api/""", f.read_text(encoding="utf-8"))
        assert not fuera, (f.name, "quedó una llamada a /api/ sin prefijo")
    n = sum(1 for p in DESTINO.rglob("*") if p.is_file())
    print(f"Listo: {n} archivos en {DESTINO}")


if __name__ == "__main__":
    main()
