"""Arma la versión estática del sitio para Cloudflare Pages (puente hasta el servidor en Google Cloud).

Uso (desde kickoffiva-gcp/):  .venv\\Scripts\\python.exe deploy\\cloudflare-estatico\\armar.py [CARPETA]
Genera deploy/cloudflare-estatico/dist/ (o CARPETA, para probar sin tocar el repositorio; ahí queda también
worker-textos.json en vez de worker/textos.json) con las mismas páginas que renderiza la app, más:
  - estatico.js: responde con un aviso las funciones que necesitan servidor (cuenta, Mi IVA, chat);
  - _headers: las mismas cabeceras de seguridad que pone la app (CSP sin nonce: no hay scripts en línea).
"""
from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
AQUI = Path(__file__).resolve().parent
DIST = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else AQUI / "dist"
TEXTOS_WORKER = DIST / "worker-textos.json" if len(sys.argv) > 1 else AQUI / "worker" / "textos.json"
sys.path.insert(0, str(RAIZ))
os.chdir(RAIZ)
os.environ["GA4_ID"] = ""            # sin Google Analytics en el puente
os.environ["SITIO"] = "https://www.kickoffiva.cl"
# La conexión con el SII como está hoy en producción (deploy/env-produccion.yaml: SMS_CANAL=ninguno y sin
# SII_MANDATARIO_RUT). Sin esto, el .env de este computador (canal «simulado») haría que la copia dijera que ya se
# puede conectar la empresa (regla conexion_sii_lista de app/miva/verificacion_sms.py). load_dotenv no pisa lo que ya
# está en el entorno. El día que producción tenga una de las dos vías, cambiarlo aquí y en armar_previa.py.
os.environ["SMS_CANAL"] = "ninguno"
os.environ["SII_MANDATARIO_RUT"] = ""

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.rutas import paginas  # noqa: E402

paginas.plantillas.env.globals["ga4_id"] = ""

PAGINAS = {
    "/": "index.html", "/firma": "firma.html", "/firma/confirmar": "firma/confirmar.html",
    "/revision-gratis": "revision-gratis.html", "/curso": "curso.html", "/mi-iva": "mi-iva.html",
    "/offline": "offline.html", "/privacidad/": "privacidad/index.html", "/terminos/": "terminos/index.html",
    **{f"/servicios/{s}/": f"servicios/{s}/index.html" for s in paginas.SERVICIOS},
    "/no-existe-esta-pagina": "404.html",
    "/robots.txt": "robots.txt", "/sitemap.xml": "sitemap.xml", "/manifest.webmanifest": "manifest.webmanifest",
    "/sw.js": "sw.js",
}
# La petición «No más abusos» es voluntaria y está abierta (24-11-2026): /firma y /firma/confirmar son páginas
# normales (200), con el formulario y el botón. En esta copia estática no hay aplicación que reciba las firmas
# (solo se sirve en el modo puente, sin el servidor de Google Cloud): las dos páginas llevan arriba un aviso
# visible, antes de que la persona escriba nada, y si igual envía, worker/index.js responde 503 con el mismo texto
# (firmasSinServidor). Nunca dice que la petición está cerrada.

# El mismo texto que AVISO_MIVA de worker/index.js, con el número como enlace (sin fecha: la del 11-11 ya pasó)
AVISO_HTML = ('<p class="aviso-pronto" role="note"><b>Por ahora esto no está disponible.</b> Escríbenos por WhatsApp al '
              '<a href="https://wa.me/56990014371">+56 9 9001 4371</a>.</p>')
# El mismo texto que AVISO_FIRMAS de worker/index.js, con el número como enlace
AVISO_FIRMAS_HTML = ('<p class="aviso-pronto" role="note">Por ahora esta página no puede recibir ni confirmar firmas. '
                     'Intenta de nuevo más tarde o escríbenos por WhatsApp al '
                     '<a href="https://wa.me/56990014371">+56 9 9001 4371</a>.</p>')
# Dónde va ese aviso: encima de los campos del formulario y encima del botón de confirmar
ANCLAS_AVISO_FIRMAS = {"/firma": '<div id="firma-campos">',
                       "/firma/confirmar": '<form method="post" action="/api/firmas/confirmar">'}


def ajustar(ruta: str, html: str) -> str:
    # estatico.js va antes que todos los demás scripts
    html = html.replace('<script src="/static/js/sitio.js', '<script src="/static/estatico.js" defer></script>\n'
                                                            '<script src="/static/js/sitio.js', 1)
    # La revisión gratis funciona en Cloudflare (worker/index.js); Mi IVA no todavía. Las firmas de la petición
    # tampoco: sus dos páginas lo avisan antes de que la persona escriba nada.
    if ruta == "/mi-iva":
        html = html.replace('<p class="ok-msg" id="ok-acceso"', AVISO_HTML + '\n<p class="ok-msg" id="ok-acceso"', 1)
    ancla = ANCLAS_AVISO_FIRMAS.get(ruta)
    if ancla is not None:
        assert html.count(ancla) == 1, (ruta, "no se encontró dónde poner el aviso de las firmas")
        html = html.replace(ancla, AVISO_FIRMAS_HTML + "\n" + ancla, 1)
    return html


def main() -> None:
    c = TestClient(app, raise_server_exceptions=True)
    # Primero se piden y se comprueban todas las páginas; recién después se borra lo anterior. Así, si una página no
    # responde lo esperado, la carpeta ya armada (y la vista previa dist/2) queda como estaba.
    contenidos = {}  # archivo -> lo que se escribe (las páginas, ya ajustadas: también eso se comprueba antes)
    for ruta, archivo in PAGINAS.items():
        r = c.get(ruta)
        esperado = 404 if archivo == "404.html" else 200
        assert r.status_code == esperado, (ruta, r.status_code)
        contenidos[archivo] = ajustar(ruta, r.text).encode("utf-8") if archivo.endswith(".html") else r.content
    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir(parents=True)
    for archivo, contenido in contenidos.items():
        destino = DIST / archivo
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(contenido)
    shutil.copytree(RAIZ / "static", DIST / "static")
    shutil.copy(AQUI / "estatico.js", DIST / "static" / "estatico.js")
    with open(DIST / "static" / "css" / "landing.css", "a", encoding="utf-8") as f:
        f.write("\n.aviso-pronto{background:#0E1A04;border:2px solid var(--arrow);color:#fff;border-radius:12px;"
                "padding:12px 14px;margin:0 0 16px;font:600 1rem/1.45 var(--sans)}.aviso-pronto a{color:var(--arrow)}\n")
    csp = re.sub(r" 'nonce-[^']+'", "", paginas_csp())
    # Medición de visitas de Cloudflare (sin cookies), que la zona inyecta sola. La app ya la trae en su política
    # (app/seguridad.py, politica_csp): se agrega solo si falta, para no dejarla repetida.
    if "https://static.cloudflareinsights.com" not in csp:
        csp = csp.replace("script-src 'self'", "script-src 'self' https://static.cloudflareinsights.com")
    if "https://cloudflareinsights.com" not in csp:
        csp = csp.replace("connect-src 'self'", "connect-src 'self' https://cloudflareinsights.com")
    (DIST / "_headers").write_text(
        "/*\n"
        f"  Content-Security-Policy: {csp}\n"
        "  X-Content-Type-Options: nosniff\n"
        "  Referrer-Policy: strict-origin-when-cross-origin\n"
        "  Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), interest-cohort=()\n"
        "  Cross-Origin-Opener-Policy: same-origin\n"
        "  X-Frame-Options: DENY\n"
        "  Strict-Transport-Security: max-age=63072000; includeSubDomains\n"
        "/sw.js\n"
        "  Cache-Control: no-cache\n"
        "  Service-Worker-Allowed: /\n"
        "/manifest.webmanifest\n"
        "  Content-Type: application/manifest+json\n"
        "/mi-iva\n"
        "  Cache-Control: no-store\n",
        encoding="utf-8")
    # Textos de consentimiento (versión y huella) para el Worker: la misma prueba que guarda la app en Python
    import hashlib
    import json
    from app import consentimientos
    textos = {t: {"version": v, "hash": hashlib.sha256(txt.encode("utf-8")).hexdigest()}
              for t, (v, txt) in consentimientos.TEXTOS.items()}
    TEXTOS_WORKER.write_text(json.dumps(textos, ensure_ascii=False, indent=1), encoding="utf-8")
    n = sum(1 for p in DIST.rglob("*") if p.is_file())
    print(f"Listo: {n} archivos en {DIST}")


def paginas_csp() -> str:
    from app.seguridad import politica_csp
    return politica_csp("x")


if __name__ == "__main__":
    main()
