"""Libro de remuneraciones del mes: una fila por trabajador con haberes, descuentos y líquido, y la fila de totales.

Código del Trabajo art. 62 (biblioteca local): el empleador con cinco o más trabajadores lleva un libro auxiliar de
remuneraciones, y solo las remuneraciones que figuran en él se aceptan como gasto en la contabilidad. Se entrega en PDF
(para imprimir o archivar) y en planilla CSV que abre Excel. No es el archivo del «Libro de Remuneraciones
Electrónico» de la Dirección del Trabajo, que tiene su propio formato.

Las cifras son las mismas de las liquidaciones guardadas: total haberes − total descuentos = líquido en cada fila."""

from __future__ import annotations

import csv
import io

from .. import rut as rutmod
from .documentos import periodo_largo, pesos

COLUMNAS = [
    ("Trabajador", None), ("RUT", None), ("Días", "dias"), ("Sueldo", "sueldo"), ("Horas extra", "horas_extra"),
    ("Bonos y otros imponibles", "otros_imponibles"), ("Gratificación", "gratificacion"), ("Total imponible", "imponible"),
    ("No imponibles", "no_imponibles"), ("Asig. familiar", "asignacion_familiar"), ("Total haberes", "total_haberes"),
    ("AFP", "afp_trabajador"), ("Salud", "salud"), ("Cesantía", "cesantia_trabajador"), ("Impuesto único", "impuesto_unico"),
    ("Otros descuentos", "otros"), ("Anticipo", "anticipo"), ("Total descuentos", "total_descuentos"), ("Líquido", "liquido"),
    ("Aportes empleador", "costo_empleador"),
]
NUMERICAS = [k for _, k in COLUMNAS if k]
# encabezados cortos para que el PDF apaisado no corte las cifras
CORTOS = ["Trabajador", "RUT", "Días", "Sueldo", "Horas extra", "Bonos y otros imp.", "Gratif.", "Total imp.",
          "No imp.", "Asig. fam.", "Total haberes", "AFP", "Salud", "Cesantía", "Impuesto", "Otros desc.", "Anticipo",
          "Total desc.", "Líquido", "Aportes empresa"]


def _n(x: int) -> str:
    return f"{x:,}".replace(",", ".")


def fila(f: dict, l: dict) -> dict:
    extra_imp = sum(h["monto"] for h in l.get("haberes_extra") or [] if h["imponible"])
    return {
        "nombre": f"{f['apellido_paterno']} {f.get('apellido_materno') or ''} {f['nombres']}".replace("  ", " ").strip(),
        "rut": rutmod.formatear(f["rut"]), "dias": l["dias"], "sueldo": l["sueldo"], "horas_extra": l["horas_extra"],
        "otros_imponibles": l["bonos"] + extra_imp, "gratificacion": l["gratificacion"], "imponible": l["imponible"],
        "no_imponibles": l["colacion"] + l["movilizacion"] + l["otros_no_imponibles"],
        "asignacion_familiar": l["asignacion_familiar"], "total_haberes": l["total_haberes"],
        "afp_trabajador": l["afp_trabajador"], "salud": l["salud_legal"] + l["salud_adicional"],
        "cesantia_trabajador": l["cesantia_trabajador"], "impuesto_unico": l["impuesto_unico"],
        "otros": l.get("apv", 0) + l.get("credito_ccaf", 0) + l.get("otros_descuentos", 0), "anticipo": l["anticipo"],
        "total_descuentos": l["total_descuentos"], "liquido": l["liquido"], "costo_empleador": l["costo_empleador"],
    }


def filas(items: list[tuple[dict, dict]]) -> tuple[list[dict], dict]:
    fs = [fila(f, l) for f, l in items]
    tot = {k: sum(x[k] for x in fs) for k in NUMERICAS}
    return fs, tot


def bloques(items: list[tuple[dict, dict]], emp: dict, periodo: str) -> list[tuple]:
    fs, tot = filas(items)
    cuerpo = [[x["nombre"], x["rut"]] + [str(x["dias"])] + [_n(x[k]) for k in NUMERICAS[1:]] for x in fs]
    total = ["TOTALES", f"{len(fs)} trab.", ""] + [_n(tot[k]) for k in NUMERICAS[1:]]
    anchos = [0.115, 0.066, 0.027] + [0.792 / (len(COLUMNAS) - 3)] * (len(COLUMNAS) - 3)
    return [
        ("titulo", f"LIBRO DE REMUNERACIONES · {periodo_largo(periodo).upper()}"),
        ("parrafo", f"Empleador: {emp['nombre']} · RUT {rutmod.formatear(emp['rut'])}"
                    + (f" · {emp['domicilio']}" if emp.get("domicilio") else "") + ". Montos en pesos."),
        ("tabla", [CORTOS] + cuerpo + [total],
         {"anchos": anchos, "negritas": {0, len(cuerpo) + 1}, "encabezado": True, "letra": 6.5,
          "derecha": set(range(2, len(COLUMNAS)))}),
        ("nota", f"Total líquido del mes: {pesos(tot['liquido'])}. Total haberes − total descuentos = líquido. "
                 "«Otros desc.» incluye APV, crédito de la caja de "
                 "compensación y descuentos pactados por escrito (art. 58). Los aportes del empleador no se descuentan "
                 "al trabajador. Libro auxiliar del art. 62 del Código del Trabajo; generado con KickoffIVA."),
    ]


def planilla(items: list[tuple[dict, dict]]) -> bytes:
    """CSV con «;» y BOM UTF-8 para que Excel en español lo abra directo con tildes y columnas."""
    fs, tot = filas(items)
    salida = io.StringIO()
    w = csv.writer(salida, delimiter=";", lineterminator="\r\n")
    w.writerow([c for c, _ in COLUMNAS])

    def seguro(x: str) -> str:  # neutraliza fórmulas de planilla
        return "'" + x if x[:1] in "=+-@\t\r" else x
    for x in fs:
        w.writerow([seguro(x["nombre"]), x["rut"]] + [x[k] for k in NUMERICAS])
    w.writerow(["TOTALES", "", ""] + [tot[k] for k in NUMERICAS[1:]])
    return ("﻿" + salida.getvalue()).encode("utf-8")
