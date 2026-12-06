"""Documentos (contratos, liquidaciones y finiquitos) en PDF y Word desde una sola estructura de bloques.

Un documento es una lista de bloques; cada generador (PDF con reportlab, Word con python-docx) los dibuja igual:
    ("titulo", texto) · ("subtitulo", texto) · ("parrafo", texto) · ("clausula", titulo, texto)
    ("tabla", filas, {"anchos": [...], "negritas": {i, ...}, "derecha": {col, ...}}) · ("aviso", texto)
    ("firmas", [rotulo, rotulo]) · ("nota", texto) · ("salto",)
"""

from __future__ import annotations

import io
from datetime import date
from xml.sax.saxutils import escape

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]
AVISO_REVISION = ("BORRADOR PARA REVISIÓN. Este documento lo generó KickoffIVA con los datos que ingresaste. "
                  "Antes de firmarlo debe revisarlo un abogado o el equipo de Kickoff. No reemplaza asesoría legal.")


def pesos(n) -> str:
    n = int(round(n or 0))
    return ("-$" if n < 0 else "$") + f"{abs(n):,}".replace(",", ".")


_UNIDADES = ["", "un", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve", "diez", "once", "doce",
             "trece", "catorce", "quince", "dieciséis", "diecisiete", "dieciocho", "diecinueve", "veinte", "veintiún",
             "veintidós", "veintitrés", "veinticuatro", "veinticinco", "veintiséis", "veintisiete", "veintiocho",
             "veintinueve"]
_DECENAS = ["", "", "", "treinta", "cuarenta", "cincuenta", "sesenta", "setenta", "ochenta", "noventa"]
_CENTENAS = ["", "ciento", "doscientos", "trescientos", "cuatrocientos", "quinientos", "seiscientos", "setecientos",
             "ochocientos", "novecientos"]


def _menor_mil(n: int) -> str:
    if n == 100:
        return "cien"
    c, resto = divmod(n, 100)
    partes = [_CENTENAS[c]] if c else []
    if resto < 30:
        partes.append(_UNIDADES[resto])
    else:
        d, u = divmod(resto, 10)
        partes.append(_DECENAS[d] + (" y " + _UNIDADES[u] if u else ""))
    return " ".join(p for p in partes if p)


def en_palabras(n: int) -> str:
    """Monto en palabras para «Son: … pesos» (hasta 999.999.999). 21 → «veintiún», 1.000.000 → «un millón»."""
    n = int(n)
    if n == 0:
        return "cero"
    millones, resto = divmod(n, 1_000_000)
    miles, unidades = divmod(resto, 1000)
    partes = []
    if millones:
        partes.append("un millón" if millones == 1 else _menor_mil(millones) + " millones")
    if miles:
        partes.append("mil" if miles == 1 else _menor_mil(miles) + " mil")
    if unidades:
        partes.append(_menor_mil(unidades))
    texto = " ".join(partes)
    # «un millón de pesos», «dos millones de pesos»: «de» cuando termina en millón/millones
    return texto + (" de" if not resto and millones else "")


def fecha_larga(iso: str | date) -> str:
    f = date.fromisoformat(iso) if isinstance(iso, str) else iso
    return f"{f.day} de {MESES[f.month - 1]} de {f.year}"


def fecha_corta(iso: str | date | None) -> str:
    if not iso:
        return ""
    f = date.fromisoformat(iso) if isinstance(iso, str) else iso
    return f.strftime("%d-%m-%Y")


def periodo_largo(periodo: str) -> str:
    return f"{MESES[int(periodo[5:]) - 1]} de {periodo[:4]}"


# ---------------------------------------------------------------- PDF

def pdf(bloques: list[tuple], titulo: str, compacto: bool = False, horizontal: bool = False) -> bytes:
    """compacto: letra y espacios menores para que la liquidación quepa en una sola hoja.
    horizontal: hoja carta apaisada (libro de remuneraciones)."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY
    from reportlab.lib.pagesizes import landscape, letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from reportlab.platypus import PageBreak

    base = getSampleStyleSheet()
    est = {
        "titulo": ParagraphStyle("t", parent=base["Title"], fontName="Helvetica-Bold", fontSize=15, leading=19, spaceAfter=8),
        "subtitulo": ParagraphStyle("s", parent=base["Heading2"], fontName="Helvetica-Bold", fontSize=11.5, leading=15,
                                    spaceBefore=8, spaceAfter=4),
        "parrafo": ParagraphStyle("p", parent=base["BodyText"], fontName="Helvetica", fontSize=10, leading=14,
                                  alignment=TA_JUSTIFY, spaceAfter=6),
        "nota": ParagraphStyle("n", parent=base["BodyText"], fontName="Helvetica", fontSize=8, leading=10.5,
                               textColor=colors.HexColor("#444444"), spaceAfter=4),
        "aviso": ParagraphStyle("a", parent=base["BodyText"], fontName="Helvetica-Bold", fontSize=10, leading=13.5),
        "celda": ParagraphStyle("c", parent=base["BodyText"], fontName="Helvetica", fontSize=8.5 if compacto else 9,
                                leading=9.6 if compacto else 10.5),
        "firma": ParagraphStyle("f", parent=base["BodyText"], fontName="Helvetica", fontSize=9.5, leading=12, alignment=TA_CENTER),
    }
    hoja = landscape(letter) if horizontal else letter
    margen = (1.2 if horizontal else 2) * cm
    ancho = hoja[0] - 2 * margen
    historia = []
    for b in bloques:
        tipo = b[0]
        if tipo in ("titulo", "subtitulo", "parrafo", "nota"):
            historia.append(Paragraph(escape(b[1]), est[tipo]))
        elif tipo == "clausula":
            historia.append(Paragraph(f"<b>{escape(b[1])}.</b> {escape(b[2])}", est["parrafo"]))
        elif tipo == "aviso":
            t = Table([[Paragraph(escape(b[1]), est["aviso"])]], colWidths=[ancho])
            t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 2, colors.black),
                                   ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#EFFFD6")),
                                   ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                                   ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
            historia += [t, Spacer(1, 8)]
        elif tipo == "tabla":
            filas, op = b[1], (b[2] if len(b) > 2 else {})
            negritas, derecha = op.get("negritas", set()), op.get("derecha", {1})
            celda = est["celda"]
            if op.get("letra"):  # tablas anchas (libro de remuneraciones)
                celda = ParagraphStyle("cl", parent=celda, fontSize=op["letra"], leading=op["letra"] + 1.6)
            der = ParagraphStyle("cd", parent=celda, alignment=2)
            datos = [[Paragraph(("<b>%s</b>" if i in negritas else "%s") % escape(str(c)), der if j in derecha else celda)
                      for j, c in enumerate(f)] for i, f in enumerate(filas)]
            anchos = [ancho * x for x in op.get("anchos", [0.7, 0.3])]
            t = Table(datos, colWidths=anchos, repeatRows=1 if op.get("encabezado") else 0)
            estilo = [("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#999999")),
                      ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                      ("TOPPADDING", (0, 0), (-1, -1), 1 if compacto else 2),
                      ("BOTTOMPADDING", (0, 0), (-1, -1), 2 if compacto else 3)]
            if op.get("letra"):
                estilo += [("LEFTPADDING", (0, 0), (-1, -1), 2), ("RIGHTPADDING", (0, 0), (-1, -1), 2)]
            for c in derecha:
                estilo.append(("ALIGN", (c, 0), (c, -1), "RIGHT"))
            for i in negritas:
                estilo.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#F0F0F0")))
            t.setStyle(TableStyle(estilo))
            historia += [t, Spacer(1, 3 if compacto else 5)]
        elif tipo == "firmas":
            raya = "_" * (30 if len(b[1]) < 3 else 20)
            celdas = [Paragraph(raya + "<br/>" + escape(r).replace("\n", "<br/>"), est["firma"]) for r in b[1]]
            t = Table([celdas], colWidths=[ancho / len(celdas)] * len(celdas))
            historia.append(KeepTogether([Spacer(1, 26 if compacto else 34), t]))
        elif tipo == "salto":
            historia.append(PageBreak())

    def pie(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#555555"))
        canvas.drawString(margen, 1.2 * cm, f"{titulo} · generado con KickoffIVA")
        canvas.drawRightString(hoja[0] - margen, 1.2 * cm, f"Página {doc.page}")
        canvas.restoreState()

    salida = io.BytesIO()
    doc = SimpleDocTemplate(salida, pagesize=hoja, leftMargin=margen, rightMargin=margen,
                            topMargin=(1.2 if compacto else 1.8) * cm, bottomMargin=(1.7 if compacto else 2) * cm,
                            title=titulo, author="KickoffIVA", invariant=1)
    doc.build(historia, onFirstPage=pie, onLaterPages=pie)
    return salida.getvalue()


# ---------------------------------------------------------------- Word

def docx(bloques: list[tuple], titulo: str) -> bytes:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    d = Document()
    d.core_properties.title, d.core_properties.author = titulo, "KickoffIVA"
    normal = d.styles["Normal"]
    normal.font.name, normal.font.size = "Arial", Pt(10.5)
    for b in bloques:
        tipo = b[0]
        if tipo == "titulo":
            p = d.add_paragraph()
            r = p.add_run(b[1]); r.bold = True; r.font.size = Pt(15)
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        elif tipo == "subtitulo":
            p = d.add_paragraph(); r = p.add_run(b[1]); r.bold = True; r.font.size = Pt(12)
        elif tipo == "parrafo":
            d.add_paragraph(b[1]).alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        elif tipo == "nota":
            r = d.add_paragraph().add_run(b[1]); r.font.size = Pt(8); r.font.color.rgb = RGBColor(0x44, 0x44, 0x44)
        elif tipo == "clausula":
            p = d.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            p.add_run(b[1] + ". ").bold = True
            p.add_run(b[2])
        elif tipo == "aviso":
            t = d.add_table(rows=1, cols=1); t.style = "Table Grid"
            celda = t.cell(0, 0)
            sombra = OxmlElement("w:shd")
            sombra.set(qn("w:val"), "clear"); sombra.set(qn("w:color"), "auto"); sombra.set(qn("w:fill"), "EFFFD6")
            celda._tc.get_or_add_tcPr().append(sombra)
            r = celda.paragraphs[0].add_run(b[1]); r.bold = True
            d.add_paragraph()
        elif tipo == "tabla":
            filas, op = b[1], (b[2] if len(b) > 2 else {})
            negritas, derecha = op.get("negritas", set()), op.get("derecha", {1})
            t = d.add_table(rows=len(filas), cols=len(filas[0])); t.style = "Table Grid"
            for i, f in enumerate(filas):
                for j, v in enumerate(f):
                    par = t.cell(i, j).paragraphs[0]
                    run = par.add_run(str(v)); run.bold = i in negritas
                    if j in derecha:
                        par.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            d.add_paragraph()
        elif tipo == "firmas":
            for _ in range(3):
                d.add_paragraph()
            t = d.add_table(rows=1, cols=len(b[1]))
            for j, rotulo in enumerate(b[1]):
                par = t.cell(0, j).paragraphs[0]
                par.add_run("_______________________________\n" + rotulo)
                par.alignment = WD_ALIGN_PARAGRAPH.CENTER
        elif tipo == "salto":
            d.add_page_break()
    salida = io.BytesIO()
    d.save(salida)
    return salida.getvalue()


def generar(bloques: list[tuple], titulo: str, formato: str, compacto: bool = False,
            horizontal: bool = False) -> tuple[bytes, str, str]:
    """Devuelve (contenido, tipo MIME, extensión)."""
    if formato == "docx":
        return (docx(bloques, titulo), "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx")
    return pdf(bloques, titulo, compacto, horizontal), "application/pdf", "pdf"
