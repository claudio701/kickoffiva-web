"""Liquidación de sueldo mensual (comprobante del art. 54 del Código del Trabajo: monto pagado, cómo se determinó y
deducciones efectuadas). Sale de la misma liquidación guardada que alimenta el archivo de Previred, así que las
cotizaciones del documento son exactamente las de la planilla del mes.

Cada haber y cada descuento va con su nombre (bono de producción, cuota sindical, préstamo…), con los días
trabajados, las horas extra, los indicadores del mes y el líquido en palabras."""

from __future__ import annotations

from .. import rut as rutmod
from . import previred
from .documentos import en_palabras, fecha_corta, periodo_largo, pesos


def _num(x) -> str:
    return f"{x:g}".replace(".", ",")


def datos(f: dict, l: dict, emp: dict, periodo: str, parametros: dict) -> dict:
    """Estructura de la liquidación. El PDF se dibuja solo desde aquí."""
    tasa_afp = parametros["afp"][f["afp"]]["trabajador"] if f.get("tipo_trabajador", "0") in ("0", "1") else 0
    extras = l.get("haberes_extra") or []
    he = l.get("horas_extra_cantidad") or 0
    imponibles = [("Sueldo base (" + str(l["dias"]) + " días)", l["sueldo"]),
                  ((f"Horas extra ({_num(he)} h, recargo 50 %)" if he else "Horas extra"), l["horas_extra"]),
                  ("Bonos y comisiones", l["bonos"])]
    imponibles += [(h["nombre"], h["monto"]) for h in extras if h["imponible"]]
    imponibles.append(("Gratificación (art. 50)", l["gratificacion"]))
    otros_no_imp = l["otros_no_imponibles"] - sum(h["monto"] for h in extras if not h["imponible"])
    no_imponibles = [("Colación", l["colacion"]), ("Movilización", l["movilizacion"])]
    no_imponibles += [(h["nombre"], h["monto"]) for h in extras if not h["imponible"]]
    no_imponibles += [("Otros no imponibles", otros_no_imp),
                      (f"Asignación familiar ({l['cargas']} carga{'s' if l['cargas'] != 1 else ''}, tramo {l['tramo']})",
                       l["asignacion_familiar"])]
    salud = "Fonasa 7 %" if f["salud"] == "07" else f"{previred.SALUD[f['salud']]} 7 % legal"
    legales = [(f"AFP {previred.AFP[f['afp']]} ({str(tasa_afp).replace('.', ',')} %)", l["afp_trabajador"]),
               (salud, l["salud_legal"])]
    if l["salud_adicional"]:
        legales.append(("Adicional plan de isapre", l["salud_adicional"]))
    legales += [("Seguro de cesantía", l["cesantia_trabajador"]), ("Impuesto único de segunda categoría", l["impuesto_unico"])]
    otros = []
    if l.get("apv"):
        inst = previred.APV_INSTITUCION.get(f.get("apv_institucion", ""), "")
        otros.append((f"Ahorro previsional voluntario (APV régimen {l['apv_regimen']}, {inst})", l["apv"]))
    otros.append(("Crédito caja de compensación", l.get("credito_ccaf", 0)))
    otros += [(x["nombre"], x["monto"]) for x in l.get("descuentos_extra") or []]
    otros.append(("Anticipo", l["anticipo"]))
    aportes = [("Aporte empleador AFP (0,1 %)", l["afp_empleador"]), ("Seguro de invalidez y sobrevivencia (SIS)", l["sis"]),
               ("Expectativa de vida", l["expectativa_vida"]), ("Rentabilidad protegida", l["rentabilidad_protegida"]),
               ("Seguro de cesantía empleador", l["cesantia_empleador"]),
               ("Accidentes del trabajo (mutual o ISL)", l["accidentes"])]
    total_imp = sum(v for _, v in imponibles)
    total_no_imp = sum(v for _, v in no_imponibles)
    total_legales = sum(v for _, v in legales)
    total_otros = sum(v for _, v in otros)
    liquido = total_imp + total_no_imp - total_legales - total_otros
    return {
        "periodo": periodo,
        "empleador": {"nombre": emp["nombre"], "rut": rutmod.formatear(emp["rut"]), "domicilio": emp.get("domicilio", "")},
        "trabajador": {"nombre": " ".join(x for x in (f["nombres"], f["apellido_paterno"], f.get("apellido_materno")) if x),
                       "rut": rutmod.formatear(f["rut"]), "cargo": f.get("cargo", ""), "ingreso": f["fecha_ingreso"],
                       "afp": previred.AFP[f["afp"]], "salud": previred.SALUD[f["salud"]],
                       "contrato": {"indefinido": "Indefinido", "plazo_fijo": "Plazo fijo", "obra": "Obra o faena"}
                       .get(f.get("contrato"), ""),
                       "jornada": f"{f.get('horas_semanales') or parametros['jornada_semanal']} horas semanales"},
        "dias": l["dias"], "uf": parametros["uf"], "utm": parametros["utm"],
        "imponibles": imponibles, "total_imponible": total_imp,
        "no_imponibles": no_imponibles, "total_no_imponible": total_no_imp,
        "total_haberes": total_imp + total_no_imp,
        "legales": legales, "total_legales": total_legales, "otros": otros, "total_otros": total_otros,
        "total_descuentos": total_legales + total_otros,
        "liquido": liquido, "liquido_palabras": en_palabras(liquido) + " pesos",
        "aportes": aportes, "total_aportes": sum(v for _, v in aportes),
        "renta_afp": l["renta_afp"], "base_impuesto": l["base_impuesto"], "apv_rebaja": l.get("apv_rebaja", 0),
    }


def _uf(x) -> str:
    entero, _, dec = f"{float(x):.2f}".partition(".")
    return f"{int(entero):,}".replace(",", ".") + "," + dec


def bloques(d: dict) -> list[tuple]:
    t, e = d["trabajador"], d["empleador"]

    def tabla(titulo, filas, total_rotulo, total):
        visibles = [[n, pesos(v)] for n, v in filas if v]
        return ("tabla", [[titulo, "Monto"]] + (visibles or [["—", pesos(0)]]) + [[total_rotulo, pesos(total)]],
                {"anchos": [0.7, 0.3], "negritas": {0, len(visibles or [1]) + 1}, "encabezado": True})
    nota = (f"Renta imponible para AFP y salud (con tope): {pesos(d['renta_afp'])}. Base del impuesto único: "
            f"{pesos(d['base_impuesto'])}")
    if d["apv_rebaja"]:
        nota += f" (ya rebajado el APV régimen B por {pesos(d['apv_rebaja'])}, LIR art. 42 bis)"
    nota += (f". UF {_uf(d['uf'])} · UTM {pesos(d['utm'])}. Descuentos según arts. 54 y 58 del Código del Trabajo.")
    return [
        ("titulo", f"LIQUIDACIÓN DE SUELDO · {periodo_largo(d['periodo']).upper()}"),
        ("tabla", [["Empleador", f"{e['nombre']} · RUT {e['rut']}" + (f" · {e['domicilio']}" if e["domicilio"] else "")],
                   ["Trabajador", f"{t['nombre']} · RUT {t['rut']}"],
                   ["Cargo", t["cargo"] or "—"],
                   ["Ingreso · contrato", f"{fecha_corta(t['ingreso'])} · {t['contrato']} · {t['jornada']}"],
                   ["Días trabajados", str(d["dias"])],
                   ["Previsión", f"AFP {t['afp']} · {t['salud']}"]],
         {"anchos": [0.28, 0.72], "derecha": set()}),
        tabla("Haberes imponibles", d["imponibles"], "Total imponible", d["total_imponible"]),
        tabla("Haberes no imponibles", d["no_imponibles"], "Total no imponible", d["total_no_imponible"]),
        ("tabla", [["Total haberes", pesos(d["total_haberes"])]], {"anchos": [0.7, 0.3], "negritas": {0}}),
        tabla("Descuentos legales", d["legales"], "Total descuentos legales", d["total_legales"]),
        tabla("Otros descuentos", d["otros"], "Total otros descuentos", d["total_otros"]),
        ("tabla", [["LÍQUIDO A PAGAR", pesos(d["liquido"])]], {"anchos": [0.7, 0.3], "negritas": {0}}),
        ("parrafo", f"Son: {d['liquido_palabras']}."),
        ("nota", nota),
        tabla("Aportes de cargo del empleador (no se descuentan al trabajador)", d["aportes"], "Total aportes",
              d["total_aportes"]),
        ("parrafo", "Recibí conforme el monto líquido indicado y copia de esta liquidación."),
        ("firmas", [f"{e['nombre']}\nEmpleador", f"{t['nombre']}\nRUT {t['rut']}"]),
    ]


def lote(fichas_liqs: list[tuple[dict, dict]], emp: dict, periodo: str, parametros: dict) -> list[tuple]:
    """Todas las liquidaciones del mes en un solo documento, una por hoja."""
    salida = []
    for i, (f, l) in enumerate(fichas_liqs):
        if i:
            salida.append(("salto",))
        salida += bloques(datos(f, l, emp, periodo, parametros))
    return salida
