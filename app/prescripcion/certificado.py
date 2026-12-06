"""Lectura del certificado de deuda de la Tesorería (PDF o texto copiado).

Es una ayuda: saca el texto del PDF y propone una fila por cada línea que tenga período y fecha de vencimiento.
La persona revisa y corrige las filas en pantalla antes de calcular. Si el PDF es una imagen escaneada no hay texto
que leer y se le pide ingresar las deudas a mano.
"""

from __future__ import annotations

import re
import zlib
from datetime import date

_FECHA = re.compile(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})\b")
_PERIODO = re.compile(r"\b(?:(0?[1-9]|1[0-2])[-/](20\d{2}|19\d{2})|(20\d{2}|19\d{2})[-/]?(0[1-9]|1[0-2]))\b")
_FORMULARIO = re.compile(r"\b(?:F(?:ORM(?:ULARIO)?)?\.?\s*)(\d{2,3})\b", re.I)
_FOLIO = re.compile(r"\bfolio\s*(?:n[°º.]?\s*)?(\d{4,15})\b", re.I)
_MONTO = re.compile(r"\$\s*([\d.]{1,15})")

TIPOS_FORMULARIO = {"29": "IVA (F29)", "22": "Renta (F22)", "50": "Impuestos varios (F50)", "21": "Giro (F21)",
                    "10": "Contribuciones", "30": "Contribuciones", "45": "Liquidación de giro"}


def _cadenas_pdf(flujo: bytes) -> str:
    """Texto de los operadores Tj/TJ de un flujo de contenido (suficiente para certificados generados por sistema)."""
    partes = []
    for linea in re.split(rb"(?:\bT\*|\bTd|\bTD|\bET)\b", flujo):
        trozos = re.findall(rb"\((?:\\.|[^\\)])*\)", linea)
        if trozos:
            texto = b"".join(t[1:-1] for t in trozos)
            texto = re.sub(rb"\\([()\\])", rb"\1", texto)
            texto = re.sub(rb"\\(\d{3})", lambda m: bytes([int(m.group(1), 8)]), texto)
            partes.append(texto.decode("cp1252", errors="replace"))
    return "\n".join(partes)


# Topes de lectura. El archivo lo sube cualquiera (la ruta no pide sesión): el costo debe ser lineal y acotado.
MAX_FLUJOS = 2000                      # flujos que se leen de un PDF
MAX_FLUJO = 4 * 1024 * 1024            # bytes descomprimidos por flujo
MAX_TEXTO = 16 * 1024 * 1024           # bytes descomprimidos en total
_FIN = b"endstream"


def _descomprimir(crudo: bytes, tope: int) -> bytes:
    """Como zlib.decompress, pero nunca entrega más de `tope` bytes (una «bomba» de 5 MB puede inflarse a 5 GB)."""
    try:
        return zlib.decompressobj().decompress(crudo, tope)
    except zlib.error:
        return crudo[:tope]


def _flujos(contenido: bytes):
    """Cada «stream … endstream», buscando con bytes.find: un solo recorrido del archivo (la expresión regular
    anterior volvía a recorrer el resto del archivo por cada «stream» sin cierre: costo cuadrático)."""
    pos, n = 0, 0
    while n < MAX_FLUJOS:
        i = contenido.find(b"stream", pos)
        if i < 0:
            return
        ini = i + 6
        if contenido[ini:ini + 2] == b"\r\n":
            ini += 2
        elif contenido[ini:ini + 1] == b"\n":
            ini += 1
        else:  # «endstream» u otra palabra: no abre un flujo
            pos = ini
            continue
        fin = contenido.find(_FIN, ini)
        if fin < 0:
            return  # sin cierre no hay nada más que leer
        cuerpo = contenido[ini:fin]
        if cuerpo.endswith(b"\r\n"):
            cuerpo = cuerpo[:-2]
        elif cuerpo.endswith(b"\n"):
            cuerpo = cuerpo[:-1]
        else:
            pos = fin + len(_FIN)
            continue
        yield cuerpo
        n += 1
        pos = fin + len(_FIN)


def texto_de_pdf(contenido: bytes) -> str:
    textos, total = [], 0
    for crudo in _flujos(contenido):
        if total >= MAX_TEXTO:
            break
        crudo = _descomprimir(crudo, min(MAX_FLUJO, MAX_TEXTO - total))
        total += len(crudo)
        textos.append(_cadenas_pdf(crudo))
    return "\n".join(t for t in textos if t.strip())


def _fecha(m: re.Match) -> date | None:
    try:
        return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None


def leer(contenido: bytes) -> list[dict]:
    texto = texto_de_pdf(contenido) if contenido[:5] == b"%PDF-" else contenido.decode("utf-8", errors="replace")
    filas = []
    for linea in texto.splitlines():
        fechas = [f for f in (_fecha(m) for m in _FECHA.finditer(linea)) if f]
        sin_fechas = _FECHA.sub(" ", linea)
        p = _PERIODO.search(sin_fechas)
        if not p or not fechas:
            continue
        mes, anio = (p.group(1), p.group(2)) if p.group(1) else (p.group(4), p.group(3))
        form = _FORMULARIO.search(linea)
        folio = _FOLIO.search(linea)
        monto = _MONTO.search(linea)
        codigo = form.group(1) if form else ""
        filas.append({
            "periodo": f"{int(anio):04d}-{int(mes):02d}",
            "tipoImpuesto": TIPOS_FORMULARIO.get(codigo, f"Formulario {codigo}" if codigo else "Impuesto"),
            "folio": folio.group(1) if folio else "",
            "fechaVencimiento": fechas[0].isoformat(),
            "monto": int(monto.group(1).replace(".", "")) if monto else 0,
        })
    return filas[:60]
