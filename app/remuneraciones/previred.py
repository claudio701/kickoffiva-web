"""Archivo de carga masiva de Previred: «Formato estándar largo variable, por separador» (105 campos).

Fuente: documento público de Previred «Descripción del Formato de Archivo TXT de Largo Variable para envíos de
Nóminas de Trabajadores a PREVIRED» (versión 58, abril 2022) y sus cambios por la reforma de pensiones
(Previred, «Reforma Previsional Etapa 2 — Nómina Electrónica 105 campos», julio 2026), que reutilizan:
  campo 92 = Renta imponible del mes anterior a la licencia (RIMA), campo 93 = Tipo de jornada (1 completa,
  2 parcial), campo 94 = Cotización Expectativa de Vida, campo 95 = Cotización Rentabilidad Protegida;
  campo 28 = 10 % + comisión AFP + 0,1 % del empleador; campo 29 = SIS.

Reglas del formato que se cumplen aquí:
  * separador «;», un trabajador por línea, extensión .txt;
  * los 105 campos siempre presentes: numéricos sin decimales y sin relleno («0» si no aplica), alfanuméricos sin
    espacios junto al separador (vacío si no aplica); tasas con coma («00,00»); fechas dd-mm-aaaa; período mmaaaa;
  * un segundo movimiento de personal va en una línea adicional (tipo de línea 01) justo después de la principal.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date

from .. import rut as rutmod

SEPARADOR = ";"
CAMPOS = 105
CODIFICACION = "latin-1"

# Tablas de equivalencia del formato (códigos fijos de Previred, no tasas)
AFP = {"03": "Cuprum", "05": "Habitat", "08": "Provida", "29": "PlanVital", "33": "Capital", "34": "Modelo", "35": "Uno"}
SALUD = {"07": "Fonasa", "01": "Banmédica", "02": "Consalud", "03": "Vida Tres", "04": "Colmena",
         "05": "Isapre Cruz Blanca S.A.", "10": "Nueva Masvida", "11": "Isapre de Codelco Ltda.",
         "12": "Isapre Banco Estado", "25": "Cruz del Norte"}
CCAF = {"00": "Sin caja de compensación", "01": "Los Andes", "02": "La Araucana", "03": "Los Héroes", "06": "18 de Septiembre"}
# Tabla N° 11 (APVI-APVC), sección AFP: el código de la AFP con 3 dígitos
APV_INSTITUCION = {"003": "AFP Cuprum", "005": "AFP Habitat", "008": "AFP Provida", "029": "AFP PlanVital",
                   "033": "AFP Capital", "034": "AFP Modelo", "035": "AFP Uno"}
MUTUAL = {"00": "Sin mutual (ISL)", "01": "Asociación Chilena de Seguridad (ACHS)", "02": "Mutual de Seguridad CCHC",
          "03": "Instituto de Seguridad del Trabajo (IST)"}
# Tabla N° 20: RUT de las entidades pagadoras de subsidio (licencias médicas)
PAGADORA_SUBSIDIO = {"01": "96572800-7", "02": "96856780-2", "03": "96502530-8", "04": "76296619-0", "05": "96501450-0",
                     "07": "61603000-0", "10": "96504160-5", "11": "76334370-7", "12": "71235700-2", "25": "79906120-1"}


class DatoInvalido(ValueError):
    pass


def texto(valor: str, largo: int = 30) -> str:
    """Mayúsculas, sin tildes (se conserva la Ñ), solo letras y espacios simples, sin el separador."""
    s = (valor or "").upper().replace("Ñ", "\0")
    s = "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn").replace("\0", "Ñ")
    s = re.sub(r"[^A-ZÑ ]", " ", s)
    return re.sub(r"\s+", " ", s).strip()[:largo]


def fecha(iso: str | None) -> str:
    return date.fromisoformat(iso).strftime("%d-%m-%Y") if iso else ""


def tasa(valor: float) -> str:
    return f"{valor:05.2f}".replace(".", ",")


def uf(valor) -> str:
    s = f"{float(valor):.4f}".rstrip("0")
    entero, dec = s.split(".")
    return f"{entero},{dec.ljust(2, '0')}"


def _rut(r: str) -> tuple[str, str]:
    cuerpo, dv = rutmod.normalizar(r).split("-")
    return cuerpo, dv


def lineas_trabajador(t: dict, liq: dict, periodo: str, empresa: dict) -> list[list[str]]:
    """Devuelve la línea principal y, si hay más de un movimiento de personal, las líneas adicionales."""
    cuerpo, dv = _rut(t["rut"])
    mmaaaa = periodo[5:] + periodo[:4]
    tipo = str(t.get("tipo_trabajador", "0"))
    isapre = t["salud"] != "07"
    ccaf = empresa.get("ccaf", "00")
    mutual = empresa.get("mutual", "00")
    movs = liq["movimientos"] or [{"codigo": 0, "desde": "", "hasta": ""}]
    m0 = movs[0]
    licencia = any(m["codigo"] == 3 for m in movs)

    c = [""] * (CAMPOS + 1)  # índice 1..105, igual que la numeración de Previred
    # 1- Datos del trabajador
    c[1], c[2] = cuerpo, dv
    c[3], c[4], c[5] = texto(t["apellido_paterno"]), texto(t.get("apellido_materno", "")), texto(t["nombres"])
    c[6], c[7], c[8] = t["sexo"], str(t.get("nacionalidad", "0")), "01"
    c[9] = c[10] = mmaaaa
    c[11], c[12], c[13], c[14] = "AFP", tipo, str(liq["dias"]), "00"
    c[15], c[16], c[17] = str(m0["codigo"]), fecha(m0["desde"]), fecha(m0["hasta"])
    c[18] = liq["tramo"]
    c[19], c[20], c[21] = str(t.get("cargas_simples") or 0), str(t.get("cargas_maternales") or 0), str(t.get("cargas_invalidas") or 0)
    c[22], c[23], c[24], c[25] = str(liq["asignacion_familiar"]), "0", "0", "N"
    # 2- AFP
    c[26], c[27], c[28], c[29] = t["afp"], str(liq["renta_afp"]), str(liq["cotizacion_afp"]), str(liq["sis"])
    c[30], c[31], c[32], c[33], c[34], c[35], c[36] = "0", "0", "00,00", "0", "00", "", ""
    c[37], c[38], c[39] = "", "00,00", "0"
    # 3- APVI (Tabla N° 11: AFP con 3 dígitos; Tabla N° 12: forma de pago 1 directa) / 4- APVC (no se informa)
    if liq.get("apv"):
        c[40], c[41], c[42] = t["apv_institucion"], re.sub(r"[^0-9A-Za-z-]", "", t.get("apv_contrato") or "")[:20], "1"
        c[43], c[44] = str(liq["apv"]), "0"
    else:
        c[40], c[41], c[42], c[43], c[44] = "000", "", "0", "0", "0"
    c[45], c[46], c[47], c[48], c[49] = "000", "", "0", "0", "0"
    # 5- Afiliado voluntario (no se informa)
    c[50], c[51], c[52], c[53], c[54], c[55], c[56], c[57], c[58], c[59], c[60], c[61] = \
        "0", "", "", "", "", "0", "", "", "0", "0", "0", "0"
    # 6- IPS - ISL - Fonasa
    c[62], c[63], c[64], c[65] = "0000", "00,00", "0", "0"
    c[66], c[67], c[68], c[69] = "0", "0000", "00,00", "0"
    c[70] = str(liq["fonasa"])
    c[71] = str(liq["accidentes"]) if mutual == "00" else "0"
    c[72] = "0"
    c[73] = str(liq["asignacion_familiar"]) if ccaf == "00" else "0"
    c[74] = "0"
    # 7- Salud
    c[75] = t["salud"]
    c[76] = re.sub(r"[^0-9A-Za-z]", "", t.get("fun") or "")[:16] if isapre else ""
    c[77] = str(liq["renta_afp"]) if isapre else "0"
    if isapre:
        c[78] = str(t.get("plan_moneda") or "1")
        c[79] = uf(t.get("plan_monto") or 0) if c[78] == "2" else str(liq["isapre_pactada"])
    else:
        c[78], c[79] = "1", "0"  # «Si código institución de salud = 07, moneda plan pactado = 1»
    c[80] = str(liq["salud_legal"]) if isapre else "0"
    c[81] = str(liq["salud_adicional"]) if isapre else "0"
    c[82] = "0"
    # 8- Caja de compensación
    c[83] = ccaf
    c[84] = str(liq["renta_afp"]) if ccaf != "00" else "0"
    c[85] = str(liq.get("credito_ccaf") or 0) if ccaf != "00" else "0"  # créditos personales CCAF
    c[86] = c[87] = c[88] = c[89] = "0"
    c[90] = str(liq["ccaf_salud"])
    c[91] = str(liq["asignacion_familiar"]) if ccaf != "00" else "0"
    # Campos 92-95 redefinidos por la reforma de pensiones
    c[92] = str(liq["rima"]) if licencia else "0"
    c[93] = str(t.get("jornada") or "1")
    c[94] = str(liq["expectativa_vida"])
    c[95] = str(liq["rentabilidad_protegida"])
    # 9- Mutualidad
    c[96] = mutual
    c[97] = str(liq["renta_afp"]) if mutual != "00" else "0"
    c[98] = str(liq["accidentes"]) if mutual != "00" else "0"
    c[99] = str(empresa.get("sucursal_mutual") or "0") if mutual != "00" else "0"
    # 10- Seguro de cesantía
    c[100], c[101], c[102] = str(liq["renta_cesantia"]), str(liq["cesantia_trabajador"]), str(liq["cesantia_empleador"])
    # 11- Pagador de subsidios (solo con licencia médica)
    if licencia and t["salud"] in PAGADORA_SUBSIDIO:
        c[103], c[104] = PAGADORA_SUBSIDIO[t["salud"]].split("-")
    else:
        c[103], c[104] = "0", ""
    # 12- Centro de costos
    c[105] = ""
    lineas = [c[1:]]

    # Líneas adicionales «Nuevo movimiento de personal» (tipo de línea 01): solo identificación y el movimiento
    for m in movs[1:]:
        a = list(c)
        for i in range(18, CAMPOS + 1):
            a[i] = "0"
        a[13], a[14] = "0", "01"
        a[15], a[16], a[17] = str(m["codigo"]), fecha(m["desde"]), fecha(m["hasta"])
        a[18], a[25] = "", ""
        a[26] = t["afp"]
        a[32] = a[38] = a[63] = a[68] = "00,00"
        a[34], a[40], a[45], a[62], a[67] = "00", "000", "000", "0000", "0000"
        a[35] = a[36] = a[37] = a[41] = a[46] = a[51] = a[52] = a[53] = a[54] = a[56] = a[57] = ""
        # según «Especificación Líneas Especiales», columna «Nuevo Mov de Personal»
        a[75] = t["salud"] if isapre else "00"
        a[76] = c[76]
        a[77] = c[77]
        a[83], a[84] = ccaf, c[84]
        a[93] = c[93]
        a[96], a[97], a[99] = mutual, c[97], c[99]
        a[104], a[105] = "", ""
        lineas.append(a[1:])
    return lineas


def validar_linea(campos: list[str]) -> None:
    if len(campos) != CAMPOS:
        raise DatoInvalido(f"La línea tiene {len(campos)} campos y deben ser {CAMPOS}.")
    for i, v in enumerate(campos, 1):
        if SEPARADOR in v or "\n" in v or "\r" in v:
            raise DatoInvalido(f"El campo {i} contiene un separador o salto de línea.")
        if v != v.strip():
            raise DatoInvalido(f"El campo {i} tiene espacios junto al separador.")


def archivo(items: list[tuple[dict, dict]], periodo: str, empresa: dict) -> bytes:
    """items: [(ficha del trabajador, liquidación)]. Devuelve el .txt listo para subir a Previred."""
    filas = []
    for t, liq in items:
        for campos in lineas_trabajador(t, liq, periodo, empresa):
            validar_linea(campos)
            filas.append(SEPARADOR.join(campos))
    return ("\r\n".join(filas) + "\r\n").encode(CODIFICACION)
