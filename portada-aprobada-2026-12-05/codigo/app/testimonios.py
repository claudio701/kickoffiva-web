"""Clientes contentos en la portada: fotos o videos reales, con su frase y su nombre.

Cómo agregar uno:

1. Copia la foto (.jpg, .png, .webp) o el video (.mp4, .webm) a `static/testimonios/`.
2. Agrega una entrada en `static/testimonios/testimonios.json`:

       {"nombre": "Nombre Apellido", "negocio": "Panadería tal, Ñuñoa",
        "frase": "Lo que dijo, con sus palabras.",
        "foto": "nombre-apellido.jpg", "video": "nombre-apellido.mp4",
        "autorizado": true}

   `foto` y `video` son opcionales (con video, la foto se usa de portada del video).
   `autorizado` debe ser true: significa que la persona autorizó por escrito usar su imagen y su nombre.

Cuando hay al menos un testimonio válido, la portada muestra los testimonios reales. Mientras no haya ninguno,
muestra fotos referenciales por rubro (ver REFERENCIALES), sin nombres ni frases: nunca se publican testimonios
inventados. Las entradas sin `autorizado`, sin nombre o sin frase, o cuyo archivo no existe, se saltan y quedan
anotadas en el registro.

Casos de éxito del mes (pedido del dueño, 22-11-2026): una entrada con el campo "mes" es un CASO, no un
testimonio. Van en el mismo archivo:

       {"mes": "2026-12", "nombre": "Nombre Apellido", "negocio": "Panadería tal", "rubro": "Panadería",
        "comuna": "Ñuñoa", "foto": "nombre-apellido.jpg",
        "problema": "Tenía 8 meses de F29 sin declarar.", "resultado": "Quedó al día con el SII en 3 semanas.",
        "cita": "Lo que dijo, con sus palabras.", "consentimiento": "2026-12-03"}

   Obligatorios: mes (AAAA-MM), nombre, negocio, rubro, comuna, problema, resultado y consentimiento (fecha
   AAAA-MM-DD en que la persona firmó la autorización; no puede ser futura). Sin consentimiento NO se publica.
   Opcionales: foto (en static/testimonios/; si no hay, se muestran las iniciales) y cita.
   La portada muestra los casos del mes más reciente que tenga casos válidos, máximo 5, en el orden del archivo.
   /casos muestra todos los meses, el más nuevo primero. Si no hay casos válidos, todo sigue como antes.
"""

from __future__ import annotations

import json
import logging
import re

from .config import RAIZ

log = logging.getLogger("kickoffiva.testimonios")

CARPETA = RAIZ / "static" / "testimonios"
ARCHIVO = CARPETA / "testimonios.json"
FOTOS = {".jpg", ".jpeg", ".png", ".webp"}
VIDEOS = {".mp4": "video/mp4", ".webm": "video/webm"}
_NOMBRE_ARCHIVO = re.compile(r"^[\w][\w .-]*$", re.UNICODE)
_cache: dict = {"mtime": None, "valor": []}

# Mientras no haya testimonios reales, la portada muestra fotos de banco (Pexels, licencia de uso comercial) de
# rubros que atendemos. Van marcadas como «fotos referenciales», sin nombre ni frase: no son clientes y no se
# presentan como tales (la licencia de Pexels tampoco permite insinuar que esas personas nos recomiendan).
REFERENCIALES = [
    {"rubro": "Almacenes y minimarkets", "foto": "referenciales/almacen.jpg", "alt": "Dueña de un almacén, de brazos cruzados frente a su mostrador",
     "texto": "Tus facturas y compras, leídas todos los días. Tú sigues atendiendo."},
    {"rubro": "Panaderías", "foto": "referenciales/panaderia.jpg", "alt": "Panadero sacando pan recién horneado",
     "texto": "Tu IVA calculado el día 28, antes de que llegue la propuesta del SII."},
    {"rubro": "Talleres", "foto": "referenciales/taller.jpg", "alt": "Mecánico sonriendo en su taller con un mate en la mano",
     "texto": "Si llega una multa o una anotación, la toma nuestro equipo."},
    {"rubro": "Peluquerías y salones", "foto": "referenciales/peluqueria.jpg", "alt": "Peluquera sonriendo con sus tijeras",
     "texto": "Precios cerrados y publicados: sabes cuánto pagas antes de partir."},
]


def referenciales() -> list[dict]:
    """Fotos referenciales cuyos archivos existen (se usan solo si no hay testimonios reales)."""
    return [r for r in REFERENCIALES if (CARPETA / r["foto"]).is_file()]


def _archivo(nombre: object, permitidas) -> str:
    """Nombre de archivo dentro de static/testimonios, o "" si no sirve (ruta rara, extensión no permitida, no existe)."""
    if not isinstance(nombre, str) or not nombre.strip():
        return ""
    nombre = nombre.strip()
    if not _NOMBRE_ARCHIVO.match(nombre) or ".." in nombre:
        return ""
    ruta = CARPETA / nombre
    return nombre if ruta.suffix.lower() in permitidas and ruta.is_file() else ""


def _limpiar(crudo: object) -> list[dict]:
    if not isinstance(crudo, list):
        log.error("testimonios.json debe ser una lista")
        return []
    salida = []
    for i, t in enumerate(crudo, 1):
        if not isinstance(t, dict) or "mes" in t:  # las entradas con «mes» son casos de éxito (ver casos())
            continue
        nombre, frase = str(t.get("nombre") or "").strip(), str(t.get("frase") or "").strip()
        if t.get("autorizado") is not True or not nombre or not frase:
            log.warning("Testimonio %s omitido: falta nombre, frase o la autorización escrita (autorizado: true)", i)
            continue
        foto, video = _archivo(t.get("foto"), FOTOS), _archivo(t.get("video"), VIDEOS)
        for campo, valor in (("foto", foto), ("video", video)):
            if t.get(campo) and not valor:
                log.warning("Testimonio %s: el archivo de %s «%s» no existe en static/testimonios o no es válido", i, campo, t.get(campo))
        salida.append({
            "nombre": nombre[:80], "negocio": str(t.get("negocio") or "").strip()[:100], "frase": frase[:400],
            "foto": foto, "video": video, "tipo_video": VIDEOS.get(video[video.rfind("."):].lower(), "") if video else "",
            "inicial": nombre[0].upper(),
        })
    return salida


def _leer() -> tuple[list[dict], list[dict]]:
    """(testimonios, casos) publicables. El archivo se relee solo cuando cambia (fecha de modificación)."""
    try:
        mtime = ARCHIVO.stat().st_mtime
    except OSError:
        return [], []
    if _cache["mtime"] != mtime:
        try:
            crudo = json.loads(ARCHIVO.read_text(encoding="utf-8"))
            valor, casos_ = _limpiar(crudo), _limpiar_casos(crudo)
        except (OSError, ValueError):
            log.exception("No se pudo leer testimonios.json")
            valor, casos_ = [], []
        _cache.update(mtime=mtime, valor=valor, casos=casos_)
    return _cache["valor"], _cache.get("casos", [])


def listar() -> list[dict]:
    """Testimonios publicables. Se relee solo cuando cambia el archivo."""
    return _leer()[0]


# ---------- casos de éxito del mes ----------

MAX_POR_MES = 5
_MES = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f​-‏ -‮⁦-⁩]")
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]
# campo: (largo máximo, obligatorio). Un texto más largo que el máximo hace que el caso NO se publique
# (no se recorta: un resultado cortado a la mitad podría decir algo distinto de lo autorizado).
CAMPOS_CASO = {"nombre": (80, True), "negocio": (100, True), "rubro": (60, True), "comuna": (60, True),
               "problema": (160, True), "resultado": (160, True), "cita": (300, False)}


def _texto(valor: object) -> str:
    """Una línea de texto: sin caracteres de control ni saltos, espacios simples."""
    if not isinstance(valor, str):
        return ""
    return re.sub(r"\s+", " ", _CONTROL.sub(" ", valor)).strip()


def _fecha_consentimiento(valor: object):
    from datetime import date, datetime
    from zoneinfo import ZoneInfo
    if not isinstance(valor, str):
        return None
    try:
        f = date.fromisoformat(valor.strip())
    except ValueError:
        return None
    return f if f <= datetime.now(ZoneInfo("America/Santiago")).date() else None


def _iniciales(nombre: str) -> str:
    partes = [p for p in re.split(r"\s+", nombre) if p and p[0].isalpha()]
    return "".join(p[0].upper() for p in partes[:2]) or "·"


def _limpiar_casos(crudo: object) -> list[dict]:
    if not isinstance(crudo, list):
        return []
    salida = []
    for i, t in enumerate(crudo, 1):
        if not isinstance(t, dict) or "mes" not in t:
            continue
        mes = t.get("mes") if isinstance(t.get("mes"), str) else ""
        if not _MES.match(mes.strip()):
            log.warning("Caso %s omitido: «mes» debe ser AAAA-MM", i)
            continue
        if _fecha_consentimiento(t.get("consentimiento")) is None:
            log.warning("Caso %s omitido: falta la fecha de consentimiento (AAAA-MM-DD, no futura)", i)
            continue
        caso, malo = {"mes": mes.strip()}, ""
        for campo, (largo, obligatorio) in CAMPOS_CASO.items():
            v = _texto(t.get(campo))
            if (obligatorio and not v) or len(v) > largo:
                malo = campo
                break
            caso[campo] = v
        if malo:
            log.warning("Caso %s omitido: «%s» falta o pasa el largo permitido", i, malo)
            continue
        foto = _archivo(t.get("foto"), FOTOS)
        if t.get("foto") and not foto:
            log.warning("Caso %s: la foto «%s» no existe en static/testimonios o no es válida", i, t.get("foto"))
        anio, m = _MES.match(caso["mes"]).groups()
        caso.update(foto=foto, iniciales=_iniciales(caso["nombre"]), mes_texto=f"{MESES[int(m) - 1]} de {anio}")
        salida.append(caso)
    return salida


def casos_por_mes() -> list[tuple[str, list[dict]]]:
    """[(mes, casos)] del más nuevo al más antiguo; cada mes con máximo 5 casos, en el orden del archivo."""
    grupos: dict[str, list[dict]] = {}
    for c in _leer()[1]:
        if len(grupos.setdefault(c["mes"], [])) < MAX_POR_MES:
            grupos[c["mes"]].append(c)
    return sorted(grupos.items(), key=lambda g: g[0], reverse=True)


def casos_del_mes() -> list[dict]:
    """Los casos del mes más reciente que tenga casos válidos (máximo 5), o [] si no hay ninguno."""
    meses = casos_por_mes()
    return meses[0][1] if meses else []


# ---------- modo maqueta (solo para ver el diseño de la sección antes de tener casos reales) ----------
# CASOS_MAQUETA=1 muestra 5 tarjetas de EJEMPLO cuando no hay casos reales. Nunca en producción: con
# ENTORNO=produccion (o dentro de Cloud Run, que solo arranca en producción) se ignora siempre. Las tarjetas no
# tienen nombres, negocios ni fotos de nadie: silueta gris y textos genéricos, con la etiqueta «EJEMPLO».
MAQUETA = [{"maqueta": True, "nombre": "Nombre del cliente", "negocio": "Negocio", "rubro": "Rubro", "comuna": "Comuna",
            "problema": "… una línea con lo que le pasaba con el SII.",
            "resultado": "… una línea con cómo quedó su situación.",
            "cita": "", "foto": "", "iniciales": "", "mes": "", "mes_texto": "ejemplo"} for _ in range(MAX_POR_MES)]


def maqueta_activa() -> bool:
    import os
    if os.environ.get("CASOS_MAQUETA", "").strip() != "1":
        return False
    if os.environ.get("ENTORNO", "").strip().lower() == "produccion" or os.environ.get("K_SERVICE") or os.environ.get("CLOUD_RUN_JOB"):
        return False
    from .config import config
    return not config.produccion


def casos_portada() -> list[dict]:
    """Lo que muestra la portada: casos reales del mes; si no hay y el modo maqueta está activo, 5 de EJEMPLO."""
    return casos_del_mes() or (list(MAQUETA) if maqueta_activa() else [])
