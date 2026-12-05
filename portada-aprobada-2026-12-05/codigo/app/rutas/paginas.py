"""Páginas del sitio, renderizadas en el servidor (HTML completo: rápido y legible para Google)."""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from kiko import conocimiento

from .. import consentimientos, equipo, seguridad, testimonios
from ..config import RAIZ, config
from ..miva import cuentas, verificacion_sms
from .firmas import REGIONES

log = logging.getLogger("kickoffiva.paginas")
router = APIRouter()
plantillas = Jinja2Templates(directory=RAIZ / "templates")
VERSION = "2026-11-24"  # fecha del sitemap (24-11-2026: vuelve la página de la petición, voluntaria)

COMPARTIR = ("Firmé la petición «No más abusos» para que el SII respete los derechos de los contribuyentes. "
             "Firma tú también: https://www.kickoffiva.cl/firma")


def _version_estaticos() -> str:
    """Huella de CSS y JS: cambia sola con cada cambio, así el navegador nunca usa una versión vieja."""
    import hashlib
    h = hashlib.sha256()
    for f in sorted((RAIZ / "static").rglob("*")):
        if f.suffix in (".css", ".js"):
            h.update(f.read_bytes())
    return h.hexdigest()[:10]


def _kiko_ia_activa() -> bool:
    """Misma bandera que usa kiko/agente.py; se lee en cada render para que siempre coincida con el chat."""
    from kiko import config as kiko_config
    return kiko_config.IA_ACTIVA


def _regla_sii(nombre: str):
    """Global de Jinja para la regla común de conexión con el SII (app/miva/verificacion_sms.py): busca la función
    al llamarla, así se lee en cada render con la configuración de ese momento, igual que _kiko_ia_activa."""
    return lambda: getattr(verificacion_sms, nombre)()


plantillas.env.globals.update(
    sitio=config.sitio, wa_humano=config.whatsapp_humano, ga4_id=config.ga4_id, version=_version_estaticos(),
    kiko_ia_activa=_kiko_ia_activa,
    conexion_sii_lista=_regla_sii("conexion_sii_lista"), mandatario_listo=_regla_sii("mandatario_listo"),
    clave_lista=_regla_sii("clave_lista"),
)

FAQ = conocimiento.FAQ  # fuente única: kiko/conocimiento.py

LD_ORGANIZACION = {
    "@context": "https://schema.org",
    "@type": "ProfessionalService",
    "name": "KickoffIVA — Consultora Kickoff",
    "url": "https://www.kickoffiva.cl/",
    "areaServed": "CL",
    "address": {"@type": "PostalAddress", "streetAddress": "Santa Beatriz 111, of. 607-608",
                "addressLocality": "Providencia", "addressRegion": "Región Metropolitana", "addressCountry": "CL"},
    "telephone": "+56990014371",
}

SERVICIOS = ["levantamiento-anotaciones", "rebaja-multas", "regularizacion-f29", "convenio-tesoreria"]


def _faq_vigente() -> list[dict]:
    """Las preguntas frecuentes tal como se publican hoy. Mientras ninguna vía para conectar la empresa con el SII
    funcione, las que están en conocimiento.FAQ_PREPARACION llevan esa respuesta (la lista FAQ no se toca)."""
    if verificacion_sms.conexion_sii_lista():
        return FAQ
    return [{**p, "respuesta": conocimiento.FAQ_PREPARACION.get(p["pregunta"], p["respuesta"])} for p in FAQ]


@router.get("/")
def inicio(request: Request):
    faq = _faq_vigente()  # la misma lista para lo que se ve y para lo que lee Google
    ld_faq = {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": p["pregunta"], "acceptedAnswer": {"@type": "Answer", "text": p["respuesta"]}}
        for p in faq]}
    voces = testimonios.listar()
    # casos de éxito del mes más reciente (máx. 5), con consentimiento; o 5 de EJEMPLO con CASOS_MAQUETA=1 fuera de
    # producción (app/testimonios.py, maqueta_activa)
    casos = testimonios.casos_portada()
    return plantillas.TemplateResponse(request, "inicio.html", {
        "faq": faq, "ld_faq": ld_faq, "ld_organizacion": LD_ORGANIZACION, "testimonios": voces, "casos": casos,
        "equipo": equipo.listar(),  # sección «El equipo» (app/equipo.py); la foto aparece sola si existe el archivo
        # sin casos ni testimonios reales todavía: fotos referenciales por rubro, sin nombres ni frases
        "referenciales": [] if (voces or casos) else testimonios.referenciales()})


@router.get("/portada-v4", include_in_schema=False)
def portada_v4(request: Request):
    """Vista previa de la portada con el diseño v4 (29-11-2026, para revisión del dueño). Mismos datos que «/»
    (preguntas frecuentes vigentes y equipo); fuera del sitemap y sin indexar."""
    r = plantillas.TemplateResponse(request, "portada-v4.html", {"faq": _faq_vigente(), "equipo": equipo.listar()})
    r.headers["X-Robots-Tag"] = "noindex, nofollow"
    return r


@router.get("/casos")
def casos(request: Request):
    """Casos de éxito publicados, agrupados por mes (el más nuevo primero). Sin casos: aviso y vuelta al inicio."""
    meses = testimonios.casos_por_mes()
    r = plantillas.TemplateResponse(request, "casos.html", {"meses": meses})
    if not meses:
        r.headers["X-Robots-Tag"] = "noindex"
    return r


# La petición «No más abusos» es voluntaria (reabierta el 24-11-2026 por decisión de Claudio; había estado cerrada
# desde el 21-11). Se llega por el menú y el pie, nunca desde el titular de la portada. El número de firmas no se
# publica.
@router.get("/firma")
def firma(request: Request):
    textos = {t: consentimientos.texto(t) for t in consentimientos.TEXTOS}
    antes, _, despues = textos["privacidad"].partition("política de privacidad")
    return plantillas.TemplateResponse(request, "firma.html", {
        "regiones": REGIONES, "textos": textos, "privacidad_partes": (antes, despues),
        "compartir": COMPARTIR})


@router.get("/firma/confirmar")
def firma_confirmar(request: Request, t: str = ""):
    r = plantillas.TemplateResponse(request, "firma_confirmar.html", {"token": t[:64]})
    # el token no debe filtrarse: "strict-origin" (igual que el meta de la plantilla) manda como procedencia solo el
    # origen del sitio, sin ruta ni token. No "no-referrer": con esa el botón enviaría "Origin: null" y exigir_origen
    # (el control anti-CSRF) rechazaría la confirmación
    r.headers["Referrer-Policy"] = "strict-origin"
    r.headers["Cache-Control"] = "no-store"
    r.headers["X-Robots-Tag"] = "noindex, nofollow"
    return r


@router.get("/curso")
def curso(request: Request):
    from ..curso import LECCIONES
    return plantillas.TemplateResponse(request, "curso.html", {"lecciones": LECCIONES})


@router.get("/mi-iva")
def mi_iva(request: Request):
    r = plantillas.TemplateResponse(request, "mi-iva.html", {
        "texto_whatsapp": consentimientos.texto("whatsapp_miva"),
        # ingreso principal («celular», «correo» o «clave») y cuáles otros se ofrecen con un enlace
        "canal": config.canal_acceso, "acceso_celular": config.acceso_celular, "acceso_correo": config.acceso_correo,
        # «el cliente no sube nada»: la pantalla no ofrece el control de una carga apagada (CARGAS_CLIENTE)
        "cargas": seguridad.cargas_encendidas(),
        # lo que se lee en vez de los formularios de Prescripción si su grupo está apagado
        "pausa_prescripcion": seguridad.MENSAJES_CARGA["prescripcion"]})
    r.headers["Cache-Control"] = "no-store"
    return r


@router.get("/mi-iva/verificar-celular", include_in_schema=False)
def mi_iva_verificar_celular(request: Request):
    publica = verificacion_sms.config_publica_identity()
    if publica is None or not verificacion_sms.clave_lista():
        return RedirectResponse("/mi-iva", status_code=303)
    # La sesión se lee aquí y no como dependencia: es una página, no la API. Sin sesión válida (nunca entró, se
    # cerró o venció) vuelve a Mi IVA, que muestra el ingreso, en vez de un 401 en JSON.
    try:
        u = cuentas.usuario_actual(request)
    except HTTPException:
        return RedirectResponse("/mi-iva", status_code=303)
    r = plantillas.TemplateResponse(request, "mi-iva-identity.html", {
        "config_publica": publica, "tiene_celular": verificacion_sms.tiene_celular(u),
    })
    # Los scripts de Firebase y reCAPTCHA viven en este documento, separado del formulario de clave.
    r.headers["Content-Security-Policy"] = seguridad.politica_csp(
        request.state.nonce, dominio_identity=publica["authDomain"])
    r.headers["Cache-Control"] = "no-store"
    r.headers["X-Robots-Tag"] = "noindex, nofollow"
    return r


@router.get("/revision-gratis")
def revision_gratis(request: Request):
    return plantillas.TemplateResponse(request, "revision.html", {"texto_revision": consentimientos.texto("revision_gratis")})


@router.get("/privacidad/")
def privacidad(request: Request):
    return plantillas.TemplateResponse(request, "privacidad.html", {})


@router.get("/terminos/")
def terminos(request: Request):
    return plantillas.TemplateResponse(request, "terminos.html", {})


@router.get("/servicios/{slug}/")
def servicio(request: Request, slug: str):
    if slug not in SERVICIOS:
        return no_encontrado(request)
    return plantillas.TemplateResponse(request, f"servicios/{slug}.html", {})


# Rutas sin barra final (y antiguas) -> la versión canónica
@router.get("/privacidad")
@router.get("/terminos")
def _con_barra(request: Request):
    return RedirectResponse(str(request.url.path) + "/", status_code=301)


@router.get("/servicios/{slug}")
def _servicio_con_barra(slug: str):
    return RedirectResponse(f"/servicios/{slug}/", status_code=301)


# Con barra final de más -> sin barra, permanente (FastAPI por sí solo responde 307, que es temporal)
@router.get("/curso/", include_in_schema=False)
@router.get("/mi-iva/", include_in_schema=False)
@router.get("/revision-gratis/", include_in_schema=False)
def _sin_barra(request: Request):
    consulta = f"?{request.url.query}" if request.url.query else ""
    return RedirectResponse(request.url.path.rstrip("/") + consulta, status_code=301)


@router.get("/manifest.webmanifest")
def manifiesto():
    return Response((RAIZ / "static" / "manifest.webmanifest").read_bytes(), media_type="application/manifest+json",
                    headers={"Cache-Control": "public, max-age=3600"})


@router.get("/sw.js")
def service_worker():
    # en la raíz para que controle todo el sitio; sin caché para que las actualizaciones lleguen al tiro
    return Response((RAIZ / "static" / "js" / "sw.js").read_bytes(), media_type="text/javascript",
                    headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@router.get("/offline")
def offline(request: Request):
    return plantillas.TemplateResponse(request, "offline.html", {})


@router.get("/robots.txt")
def robots():
    return PlainTextResponse(f"User-agent: *\nAllow: /\nDisallow: /api/\nDisallow: /firma/confirmar\n\nSitemap: {config.sitio}/sitemap.xml\n")


@router.get("/sitemap.xml")
def sitemap():
    rutas = ["/", "/firma", "/revision-gratis", "/curso", "/mi-iva", "/privacidad/", "/terminos/"] + [f"/servicios/{s}/" for s in SERVICIOS]
    urls = "".join(f"<url><loc>{config.sitio}{r}</loc><lastmod>{VERSION}</lastmod></url>" for r in rutas)
    xml = f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>'
    return Response(xml, media_type="application/xml")


def no_encontrado(request: Request):
    return plantillas.TemplateResponse(request, "404.html", {}, status_code=404)


@router.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response((RAIZ / "static" / "icons" / "icono-192.png").read_bytes(), media_type="image/png",
                    headers={"Cache-Control": "public, max-age=86400"})


@router.get("/servicios", include_in_schema=False)
@router.get("/servicios/", include_in_schema=False)
def servicios_indice():
    return RedirectResponse("/#precios", status_code=301)
