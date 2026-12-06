"""Cierre mensual de IVA (referencial) y libros en CSV.

IVA a pagar = débito fiscal (ventas) − crédito fiscal (compras) − remanente del mes anterior reajustado; si da
negativo, la diferencia es el remanente de crédito fiscal que pasa al mes siguiente. PPM = tasa × (neto + exento de
ventas).

Remanente (art. 27 del DL 825): no se pierde ni tiene tope de meses. Se arrastra desde el primer período con
documentos cargados hasta el período pedido, también por los meses sin documentos, y en cada mes se reajusta como lo
pide el SII (preguntas frecuentes 001.130.0790 y 001.130.1926): el remanente al cierre del período P se convierte en
UTM, con dos decimales, a la UTM del mes en que se presenta la declaración de P (P+1); en el período P+1 esas UTM
vuelven a pesos, al entero más cercano, a la UTM del mes en que se presenta la declaración de P+1 (P+2). Ese es el
«remanente del mes anterior, reajustado» (código 504 del F29). Los dos redondeos son mitad hacia arriba. Ejemplo del
SII: 2.500.000 / 43.000 = 58,14 UTM; 58,14 × 43.198 = 2.511.531,72 → 2.511.532.

UTM: la tabla del SII de utm_sii.json (con su fuente) y, para los meses que no trae, los indicadores mensuales que
carga la administración (parametros_mensuales, app/remuneraciones/parametros.py). Si las dos tienen el mes y difieren,
manda la tabla del SII y queda un error en el registro. Si falta la UTM de un mes necesario, ese paso se arrastra sin
reajuste (en pesos) y la respuesta lo dice en `mesesSinUtm`: nunca se inventa un valor.

No incluye el remanente que venga de antes del primer período cargado (está en el F29 del SII y el sistema no lo
tiene), ni otros créditos (por ejemplo, el de la Ley 20.780), ni las devoluciones del remanente que haya pedido la
empresa (art. 27 bis del DL 825): el sistema no las conoce.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import select

from .. import sobre
from ..db import sesion
from ..modelos import Documento, Empresa, ParametroMensual
from .carga import huella_particion

log = logging.getLogger("kickoffiva.cierre")

# Contexto con que el formato antiguo (v1) cifraba la contraparte de un documento. Aquí ya no se usa: queda solo
# como nombre para el traspaso de los datos existentes (app/cifrado_total.py).
CONTEXTO_CONTRAPARTE = "documentos.contraparte"
LIBROS = ("ventas", "compras")
ARCHIVO_UTM = Path(__file__).with_name("utm_sii.json")
_PERIODO = re.compile(r"\d{4}-(0[1-9]|1[0-2])")


def periodo_actual() -> str:
    return f"{datetime.now(ZoneInfo('America/Santiago')):%Y-%m}"


def normalizar_periodo(p: str) -> str:
    p = (p or "").strip()
    m = re.fullmatch(r"(\d{4})-?(\d{2})", p)
    if not m or not 1 <= int(m.group(2)) <= 12 or not 1990 <= int(m.group(1)) <= 2100:
        raise ValueError("El período debe ser AAAA-MM (entre 1990 y 2100).")
    return f"{m.group(1)}-{m.group(2)}"


def _anterior(p: str) -> str:
    a, m = int(p[:4]), int(p[5:])
    return f"{a - 1}-12" if m == 1 else f"{a}-{m - 1:02d}"


def _indice(p: str) -> int:
    return int(p[:-3]) * 12 + int(p[-2:]) - 1  # «AAAA-MM» (y «10000-01», el mes que sigue a 9999-12)


def _de_indice(i: int) -> str:
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


def _siguiente(p: str) -> str:
    return _de_indice(_indice(p) + 1)


def _meses(desde: str, hasta: str) -> list[str]:
    """Los meses AAAA-MM de `desde` a `hasta`, ambos incluidos (vacía si `desde` es posterior). Cuenta con números y
    no comparando textos: después de 9999-12 viene «10000-01», que como texto es menor."""
    return [_de_indice(i) for i in range(_indice(desde), _indice(hasta) + 1)]


def _documentos_abiertos(s, empresa_id: int, periodos: list[str], libros=LIBROS):
    """Documentos de la empresa en esos períodos y libros: (id, contenido del sobre). Una sola consulta por huella
    de partición; lee solo el sello y el sobre (sin crear instancias) y decide por el período y el libro de adentro."""
    periodos = list(dict.fromkeys(periodos))
    if not periodos:
        return
    huellas = [huella_particion(empresa_id, p, libro) for p in periodos for libro in libros]
    filas = s.execute(select(Documento.id, Documento.sello, Documento.datos_cifrados)
                      .where(Documento.empresa_id == empresa_id, Documento.particion_hash.in_(huellas)))
    for doc_id, sello, valor in filas:
        d = sobre.abrir_suelto(Documento, empresa_id, sello, valor)
        if d.get("periodo") in periodos and d.get("libro") in libros:
            yield doc_id, d


def _sumas_hasta(s, empresa_id: int, hasta: str) -> dict[str, dict]:
    """{período: {debito, credito, base_ppm, documentos}} de cada período con documentos hasta `hasta` (incluido).
    Una sola consulta, filtrada solo por empresa_id: el período y el libro van dentro del sobre, así que no se puede
    filtrar, ordenar ni agrupar por ellos en SQL. Se lee el sello y el sobre (sin crear instancias), se abre cada uno
    y se suma aquí por el período y el libro de adentro. Un documento sin período o libro legible no se salta: lanza
    (perderlo daría un cierre equivocado sin aviso)."""
    r: dict[str, dict] = {}
    filas = s.execute(select(Documento.id, Documento.sello, Documento.datos_cifrados)
                      .where(Documento.empresa_id == empresa_id))
    for doc_id, sello, valor in filas:
        d = sobre.abrir_suelto(Documento, empresa_id, sello, valor)
        periodo, libro = d.get("periodo"), d.get("libro")
        if libro not in LIBROS or not isinstance(periodo, str) or not _PERIODO.fullmatch(periodo):
            raise RuntimeError(f"Documento {doc_id}: el sobre no trae un período o un libro válido.")
        if periodo > hasta:
            continue
        x = r.get(periodo)
        if x is None:
            x = r[periodo] = {"debito": 0, "credito": 0, "base_ppm": 0, "documentos": 0}
        x["documentos"] += 1
        if libro == "ventas":
            x["debito"] += d.get("iva") or 0
            x["base_ppm"] += (d.get("neto") or 0) + (d.get("exento") or 0)
        else:
            x["credito"] += d.get("iva") or 0
    return r


def _sumas_periodos(s, empresa_id: int, periodos: list[str]) -> dict[str, dict]:
    """{período: sumas} de cada período pedido (con ceros si no tiene documentos), con la misma consulta única."""
    todas = _sumas_hasta(s, empresa_id, max(periodos)) if periodos else {}
    return {p: todas.get(p) or {"debito": 0, "credito": 0, "base_ppm": 0, "documentos": 0} for p in periodos}


# ---------------------------------------------------------------- UTM y reajuste del remanente

@lru_cache(maxsize=1)
def tabla_utm() -> dict[str, int]:
    """La tabla del SII de utm_sii.json: {AAAA-MM: pesos}. Una entrada con otra forma es un error del programa:
    lanza al cargar en vez de usar un valor dudoso."""
    tabla = {}
    for mes, valor in json.loads(ARCHIVO_UTM.read_text(encoding="utf-8")).items():
        if mes.startswith("_"):
            continue  # _fuente
        if not _PERIODO.fullmatch(mes) or type(valor) is not int or valor <= 0:
            raise RuntimeError(f"{ARCHIVO_UTM.name}: entrada inválida ({mes}).")
        tabla[mes] = valor
    return tabla


def _utm_valida(valor) -> int | None:
    """La UTM de parametros_mensuales como entero positivo, o None si no lo es."""
    if isinstance(valor, bool) or not isinstance(valor, (int, float, str)):
        return None
    try:
        d = Decimal(str(valor).strip())
    except ArithmeticError:
        return None
    if not d.is_finite() or d <= 0 or d != d.to_integral_value():
        return None
    return int(d)


def utm_meses(s, meses: list[str]) -> dict[str, int]:
    """UTM conocida de cada mes pedido: {AAAA-MM: pesos}. Manda la tabla del SII (utm_sii.json); los meses que no
    trae se leen de parametros_mensuales (indicadores que la administración carga cada mes; una consulta por rango
    de períodos, columna en claro). Si las dos tienen el mes y difieren, se usa la del SII y queda un error en el
    registro; lo mismo si parametros_mensuales trae una UTM que no es un entero positivo (no se usa). El registro
    solo dice cuántos meses: ni la empresa, ni los meses (los meses que recorre un cierre dicen desde cuándo tiene
    documentos la empresa, y el canario del cifrado los trata como dato del cliente), ni los valores (cada UTM
    delata su mes). Para encontrarlos: comparar parametros_mensuales con utm_sii.json. Un mes que no está en
    ninguna no aparece en el resultado: quien llama lo informa, nunca se inventa."""
    if not meses:
        return {}
    tabla = tabla_utm()
    r = {m: tabla[m] for m in meses if m in tabla}
    pedidos = set(meses)
    distintas = invalidas = 0
    filas = s.execute(select(ParametroMensual.periodo, ParametroMensual.datos)
                      .where(ParametroMensual.periodo >= min(meses), ParametroMensual.periodo <= max(meses)))
    for mes, datos in filas:
        if mes not in pedidos:
            continue
        valor = _utm_valida(datos.get("utm") if isinstance(datos, dict) else None)
        if valor is None:
            invalidas += 1
        elif mes not in r:
            r[mes] = valor
        elif r[mes] != valor:
            distintas += 1
    if distintas:
        log.error("UTM distinta en la tabla del SII (utm_sii.json) y en parametros_mensuales en %s mes(es): se usa "
                  "la del SII. Hay que corregir parametros_mensuales.", distintas)
    if invalidas:
        log.error("parametros_mensuales trae una UTM que no es un entero positivo en %s mes(es): no se usa.", invalidas)
    return r


def reajustar(remanente: int, utm_conversion: int, utm_imputacion: int) -> tuple[Decimal, int]:
    """Remanente en pesos → (UTM con dos decimales a `utm_conversion`, pesos al entero a `utm_imputacion`), con
    redondeo mitad hacia arriba en los dos pasos (SII, pregunta frecuente 001.130.1926). Aritmética entera exacta:
    centésimos de UTM = (200·R + U₁) // (2·U₁); pesos = (2·c·U₂ + 100) // 200."""
    if remanente < 0 or utm_conversion <= 0 or utm_imputacion <= 0:
        raise ValueError("Remanente negativo o UTM no positiva.")
    centesimos = (200 * remanente + utm_conversion) // (2 * utm_conversion)
    pesos = (2 * centesimos * utm_imputacion + 100) // 200
    return Decimal(centesimos) / 100, pesos


def calcular(empresa_id: int, periodo: str) -> dict:
    periodo = normalizar_periodo(periodo)
    with sesion() as s:
        empresa = s.get(Empresa, empresa_id)
        tasa = Decimal(str(empresa.tasa_ppm or 0))
        sumas = _sumas_hasta(s, empresa_id, periodo)  # todos los períodos hasta el pedido, de una vez
        primero = min(sumas) if sumas else periodo
        meses = _meses(primero, periodo)
        # paso de P a P+1: UTM de P+1 (conversión) y de P+2 (imputación); P va del primer mes al anterior al pedido
        utm = utm_meses(s, _meses(_siguiente(primero), _siguiente(periodo))) if len(meses) > 1 else {}
    vacio = {"debito": 0, "credito": 0, "base_ppm": 0, "documentos": 0}
    remanente = 0  # al cierre del mes recorrido, en pesos
    nominal = reajustado = 0  # remanente que entra al mes recorrido: sin reajuste y reajustado
    sin_utm: set[str] = set()
    for i, p in enumerate(meses):
        if i:
            nominal, conversion, imputacion = remanente, p, _siguiente(p)
            if nominal and conversion in utm and imputacion in utm:
                reajustado = reajustar(nominal, utm[conversion], utm[imputacion])[1]
            else:  # sin remanente no hay nada que reajustar; sin UTM se arrastra en pesos y se informa
                reajustado = nominal
                if nominal:
                    sin_utm.update(m for m in (conversion, imputacion) if m not in utm)
        x = sumas.get(p, vacio)
        saldo = x["debito"] - x["credito"] - reajustado
        remanente = -saldo if saldo < 0 else 0
    x = sumas.get(periodo, vacio)
    iva_a_pagar = max(0, saldo)
    # Un mes en que las notas de crédito superan a las ventas deja la base negativa: el PPM del mes es 0, no un monto
    # negativo que rebaje el total a pagar (revisión de Codex de lo integrado, hallazgo 8). Este cálculo no arrastra esa
    # base negativa a los meses siguientes.
    ppm = max(0, int((Decimal(x["base_ppm"]) * tasa / 100).quantize(Decimal(1), rounding=ROUND_HALF_UP)))
    nota = ("Cálculo referencial con los documentos cargados" + (f" desde {primero}" if sumas else "") + ". El "
            "remanente del mes anterior va reajustado en UTM (art. 27 del DL 825). No incluye el remanente anterior "
            "al primer período cargado ni otros créditos.")
    faltan = sorted(sin_utm, key=_indice)
    if faltan:
        lista = ", ".join(faltan) if len(faltan) <= 6 else f"{len(faltan)} meses, de {faltan[0]} a {faltan[-1]}"
        nota += f" Falta la UTM de {lista}: en los meses que la necesitaban, el remanente se arrastró sin reajuste."
    return {
        "periodo": periodo,
        "documentos": x["documentos"],
        "debitoFiscal": x["debito"],
        "creditoFiscal": x["credito"],
        "remanenteAnterior": reajustado,  # reajustado: código 504 del F29
        "remanenteAnteriorSinReajuste": nominal,
        "reajusteRemanente": reajustado - nominal,
        "mesesSinUtm": faltan,
        "ivaAPagar": iva_a_pagar,
        "tasaPpm": float(tasa),
        "ppm": ppm,
        "totalAPagar": iva_a_pagar + ppm,
        "creditoArrastrable": -saldo if saldo < 0 else None,
        "nota": nota,
    }


def texto_csv(valor) -> str:
    """Texto para una celda del CSV: si una planilla lo leería como fórmula (parte con =, +, - o @, también
    después de espacios, o con tabulación o salto), va precedido de un apóstrofo y queda como texto."""
    t = "" if valor is None else str(valor)
    if t[:1] in ("\t", "\r", "\n") or t.lstrip(" \t\r\n")[:1] in ("=", "+", "-", "@"):
        return "'" + t
    return t


def libro_csv(empresa_id: int, libro: str, periodo: str) -> str:
    periodo = normalizar_periodo(periodo)
    salida = io.StringIO()
    w = csv.writer(salida, delimiter=";")
    w.writerow(["Tipo Doc", "Folio", "Fecha", "RUT " + ("Proveedor" if libro == "compras" else "Cliente"),
                "Razon Social", "Monto Exento", "Monto Neto", "Monto IVA", "Monto Total"])
    with sesion() as s:
        documentos = list(_documentos_abiertos(s, empresa_id, [periodo], (libro,)))
    # mismo orden de siempre: por fecha y folio (sin fecha van primero), y a igualdad, por orden de carga
    documentos.sort(key=lambda x: (x[1].get("fecha") or "", x[1].get("folio") or "", x[0]))
    for _, d in documentos:
        fecha = date.fromisoformat(d["fecha"]).strftime("%d/%m/%Y") if d.get("fecha") else ""
        # folio, RUT y razón social vienen del archivo cargado: todas las columnas de texto se neutralizan
        w.writerow([d.get("tipo_dte"), texto_csv(d.get("folio")), fecha, texto_csv(d.get("rut")),
                    texto_csv(d.get("razon_social")), d.get("exento") or 0, d.get("neto") or 0, d.get("iva") or 0,
                    d.get("total") or 0])
    return "\ufeff" + salida.getvalue()
