"""Escritos en PDF y Word sin dependencias externas.

Un escrito es una lista de bloques (tipo, texto):
  suma     -> la «suma» del escrito (EN LO PRINCIPAL: ...), en negrita
  titulo   -> encabezado centrado en negrita
  h        -> subtítulo en negrita
  p        -> párrafo justificado
  item     -> párrafo con sangría
  aviso    -> recuadro de revisión por el abogado (negrita)
  firma    -> línea de firma centrada
El PDF usa Helvetica con codificación WinAnsi (cubre todas las letras del español); el Word es un .docx mínimo válido.
"""

from __future__ import annotations

import io
import zipfile
from xml.sax.saxutils import escape

Bloque = tuple[str, str]

# Anchos de Helvetica (milésimas del cuerpo), tabla estándar AFM para ASCII; las vocales con tilde usan la base.
_ANCHOS = {
    " ": 278, "!": 278, '"': 355, "#": 556, "$": 556, "%": 889, "&": 667, "'": 191, "(": 333, ")": 333, "*": 389, "+": 584,
    ",": 278, "-": 333, ".": 278, "/": 278, ":": 278, ";": 278, "<": 584, "=": 584, ">": 584, "?": 556, "@": 1015,
    "[": 278, "\\": 278, "]": 278, "^": 469, "_": 556, "`": 333, "{": 334, "|": 260, "}": 334, "~": 584,
    "A": 667, "B": 667, "C": 722, "D": 722, "E": 667, "F": 611, "G": 778, "H": 722, "I": 278, "J": 500, "K": 667, "L": 556,
    "M": 833, "N": 722, "O": 778, "P": 667, "Q": 778, "R": 722, "S": 667, "T": 611, "U": 722, "V": 667, "W": 944, "X": 667,
    "Y": 667, "Z": 611, "a": 556, "b": 556, "c": 500, "d": 556, "e": 556, "f": 278, "g": 556, "h": 556, "i": 222, "j": 222,
    "k": 500, "l": 222, "m": 833, "n": 556, "o": 556, "p": 556, "q": 556, "r": 333, "s": 500, "t": 278, "u": 556, "v": 500,
    "w": 722, "x": 500, "y": 500, "z": 500, "°": 400, "º": 365, "ª": 370, "«": 556, "»": 556, "—": 1000, "–": 556,
    "“": 333, "”": 333, "•": 350, "¿": 611, "¡": 333, "·": 278, "§": 556,
}
_BASE = str.maketrans("áéíóúüñÁÉÍÓÚÜÑ", "aeiouunAEIOUUN")


def _ancho(texto: str, cuerpo: float, negrita: bool) -> float:
    w = sum(_ANCHOS.get(c, _ANCHOS.get(c.translate(_BASE), 600)) for c in texto)
    return w * cuerpo / 1000 * (1.07 if negrita else 1.0)


def _limpiar(t: str) -> str:
    return t.replace("✔", "*").replace("→", "->").replace("●", "•").replace(" ", " ")


def _partir(texto: str, ancho_max: float, cuerpo: float, negrita: bool) -> list[str]:
    lineas, actual = [], ""
    for palabra in texto.split():
        prueba = f"{actual} {palabra}" if actual else palabra
        if _ancho(prueba, cuerpo, negrita) <= ancho_max or not actual:
            actual = prueba
        else:
            lineas.append(actual)
            actual = palabra
    if actual:
        lineas.append(actual)
    return lineas or [""]


def _pdf_texto(t: str) -> str:
    b = t.encode("cp1252", errors="replace").decode("latin-1")
    return b.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _preparar(bloques: list[Bloque], final: bool) -> list[Bloque]:
    """final=True es la versión que se presenta: sin el aviso de borrador ni las notas internas para el abogado."""
    return [("aviso" if t == "interno" else t, x) for t, x in bloques if not (final and t in ("aviso", "interno"))]


def pdf(bloques: list[Bloque], titulo: str = "Escrito", final: bool = False) -> bytes:
    bloques = _preparar(bloques, final)
    ANCHO, ALTO, MI, MD, MS, MB = 595.28, 841.89, 70, 60, 70, 70
    util = ANCHO - MI - MD
    paginas: list[list[str]] = [[]]
    y = ALTO - MS

    def nueva():
        nonlocal y
        paginas.append([])
        y = ALTO - MS

    for tipo, texto in bloques:
        texto = _limpiar(texto)
        negrita = tipo in ("suma", "titulo", "h", "aviso")
        cuerpo = 12 if tipo == "titulo" else 11
        sangria = 28 if tipo == "item" else (10 if tipo == "aviso" else 0)
        alto_linea = cuerpo * 1.4
        lineas = _partir(texto, util - 2 * sangria if tipo == "aviso" else util - sangria, cuerpo, negrita)
        if tipo == "aviso":
            alto = len(lineas) * alto_linea + 22
            if y - alto < MB:
                nueva()
            paginas[-1].append(f"0.66 1 0.1 rg {MI} {y - alto + 4:.2f} {util:.2f} {alto:.2f} re f 0 0 0 rg")
            y -= 10
        for i, linea in enumerate(lineas):
            if y - alto_linea < MB:
                nueva()
            y -= alto_linea
            w = _ancho(linea, cuerpo, negrita)
            x = MI + sangria
            if tipo in ("titulo", "firma"):
                x = MI + (util - w) / 2
            fuente = "F2" if negrita else "F1"
            tw = ""
            # justificado: reparte el espacio sobrante entre las palabras, menos en la última línea del párrafo
            if tipo in ("p", "item") and i < len(lineas) - 1 and linea.count(" "):
                extra = (util - sangria - w) / linea.count(" ")
                tw = f"{extra:.3f} Tw "
            paginas[-1].append(f"BT /{fuente} {cuerpo} Tf {tw}{x:.2f} {y:.2f} Td ({_pdf_texto(linea)}) Tj 0 Tw ET")
        y -= 14 if tipo == "aviso" else 8

    objetos: list[bytes] = []

    def agregar(cuerpo: str | bytes) -> int:
        objetos.append(cuerpo.encode("latin-1") if isinstance(cuerpo, str) else cuerpo)
        return len(objetos)

    catalogo = agregar("")  # se rellena después
    raiz_paginas = agregar("")
    f1 = agregar("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    f2 = agregar("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
    hijos = []
    total = len(paginas)
    for n, ops in enumerate(paginas, 1):
        leyenda = f"Página {n} de {total}" + ("" if final else " · Borrador KickoffIVA para revisión del abogado de Kickoff")
        pie = f"BT /F1 8 Tf {MI} 40 Td ({_pdf_texto(leyenda)}) Tj ET"
        flujo = "\n".join(ops + [pie]).encode("latin-1")
        c = agregar(b"<< /Length %d >>\nstream\n" % len(flujo) + flujo + b"\nendstream")
        hijos.append(agregar(f"<< /Type /Page /Parent {raiz_paginas} 0 R /MediaBox [0 0 {ANCHO} {ALTO}] "
                             f"/Resources << /Font << /F1 {f1} 0 R /F2 {f2} 0 R >> >> /Contents {c} 0 R >>"))
    objetos[catalogo - 1] = f"<< /Type /Catalog /Pages {raiz_paginas} 0 R >>".encode()
    objetos[raiz_paginas - 1] = f"<< /Type /Pages /Kids [{' '.join(f'{h} 0 R' for h in hijos)}] /Count {total} >>".encode()
    info = agregar(f"<< /Title ({_pdf_texto(titulo)}) /Producer (KickoffIVA) >>")

    salida = io.BytesIO()
    salida.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, o in enumerate(objetos, 1):
        offsets.append(salida.tell())
        salida.write(f"{i} 0 obj\n".encode() + o + b"\nendobj\n")
    xref = salida.tell()
    salida.write(f"xref\n0 {len(objetos) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        salida.write(f"{off:010d} 00000 n \n".encode())
    salida.write(f"trailer\n<< /Size {len(objetos) + 1} /Root {catalogo} 0 R /Info {info} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return salida.getvalue()


_CT = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
</Types>"""
_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
</Relationships>"""


def _parrafo(tipo: str, texto: str) -> str:
    negrita = tipo in ("suma", "titulo", "h", "aviso")
    alineacion = {"titulo": "center", "firma": "center", "suma": "left", "h": "left"}.get(tipo, "both")
    ppr = f'<w:jc w:val="{alineacion}"/><w:spacing w:after="160" w:line="300" w:lineRule="auto"/>'
    if tipo == "item":
        ppr += '<w:ind w:left="567"/>'
    if tipo == "aviso":
        ppr += ('<w:pBdr><w:top w:val="single" w:sz="12" w:space="4" w:color="A8FF1A"/><w:left w:val="single" w:sz="12" w:space="4" w:color="A8FF1A"/>'
                '<w:bottom w:val="single" w:sz="12" w:space="4" w:color="A8FF1A"/><w:right w:val="single" w:sz="12" w:space="4" w:color="A8FF1A"/></w:pBdr>'
                '<w:shd w:val="clear" w:color="auto" w:fill="EFFFD6"/>')
    rpr = '<w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial"/>' + ("<w:b/>" if negrita else "") + \
        f'<w:sz w:val="{26 if tipo == "titulo" else 24}"/>'
    return f'<w:p><w:pPr>{ppr}</w:pPr><w:r><w:rPr>{rpr}</w:rPr><w:t xml:space="preserve">{escape(texto)}</w:t></w:r></w:p>'


def docx(bloques: list[Bloque], titulo: str = "Escrito", final: bool = False) -> bytes:
    cuerpo = "".join(_parrafo(t, x) for t, x in _preparar(bloques, final))
    documento = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
                 f'{cuerpo}<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
                 '<w:pgMar w:top="1418" w:right="1134" w:bottom="1418" w:left="1418" w:header="709" w:footer="709" w:gutter="0"/>'
                 '</w:sectPr></w:body></w:document>')
    core = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>' + escape(titulo) + '</dc:title>'
            '<dc:creator>KickoffIVA</dc:creator></cp:coreProperties>')
    salida = io.BytesIO()
    with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CT)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("word/document.xml", documento)
        z.writestr("docProps/core.xml", core)
    return salida.getvalue()
