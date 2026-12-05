"""Cálculos tributarios puros (sin red ni estado), para que se puedan probar solos."""

from __future__ import annotations

import re
from datetime import date, timedelta

# Misma fórmula que la calculadora de kickoffiva.cl (static/js/sitio.js). Si cambias una, cambia la otra.
TASA_INTERES_ANUAL_REFERENCIAL = 7.7  # % anual SII, vigente 01-07 a 31-12-2026; art. 53


def multa_porcentaje(meses: int, situacion: str) -> int:
    """% de multa sobre el impuesto adeudado.
    no_pague (art. 97 N° 11): 10% + 2% por cada mes o fracción, tope 30%.
    no_declare (art. 97 N° 2): 10% hasta 5 meses; luego 2% más por mes o fracción, tope 30%."""
    if situacion == "no_pague":
        return min(30, 10 + 2 * meses)
    if situacion == "no_declare":
        return 10 if meses <= 5 else min(30, 10 + 2 * (meses - 5))
    raise ValueError("situacion debe ser no_pague o no_declare")


def estimar_costo_atraso(iva_mes: float, meses: int, situacion: str = "no_pague",
                         tasa_anual: float = TASA_INTERES_ANUAL_REFERENCIAL) -> dict:
    """Multa e interés estimados por el atraso de un F29 (sin el impuesto, sin IPC ni condonaciones)."""
    if iva_mes < 0 or meses < 0 or tasa_anual < 0:
        raise ValueError("Los montos, meses y tasa no pueden ser negativos.")
    pct = multa_porcentaje(meses, situacion) if meses else 0
    multa = iva_mes * pct / 100
    interes = iva_mes * (tasa_anual / 100) * (meses * 30 / 360)
    return {
        "multa_porcentaje": pct,
        "multa": round(multa),
        "interes": round(interes),
        "total_por_atraso": round(multa + interes),
    }


def _siguiente_dia_habil(d: date, feriados: set[date]) -> date:
    while d.weekday() >= 5 or d in feriados:
        d += timedelta(days=1)
    return d


def vencimiento_f29(periodo: str, facturador_electronico: bool, feriados: set[date] | None = None) -> date:
    """Vencimiento del F29 de un período "AAAA-MM": día 12 del mes siguiente,
    o día 20 para quien factura electrónicamente. Si cae en fin de semana o
    feriado, corre al siguiente día hábil."""
    m = re.fullmatch(r"(\d{4})-(\d{1,2})", periodo.strip())
    if not m:
        raise ValueError("El período debe tener formato AAAA-MM, por ejemplo 2026-10.")
    anio, mes = int(m.group(1)), int(m.group(2))
    if not 1 <= mes <= 12:
        raise ValueError("Mes fuera de rango.")
    anio, mes = (anio + 1, 1) if mes == 12 else (anio, mes + 1)
    dia = 20 if facturador_electronico else 12
    return _siguiente_dia_habil(date(anio, mes, dia), feriados or set())


def normalizar_rut(rut: str) -> str | None:
    """Devuelve el RUT como "12345678-K" si el dígito verificador es correcto; si no, None."""
    limpio = re.sub(r"[^0-9kK]", "", rut).upper()
    if len(limpio) < 2 or not limpio[:-1].isdigit():
        return None
    cuerpo, dv = limpio[:-1], limpio[-1]
    suma, factor = 0, 2
    for digito in reversed(cuerpo):
        suma += int(digito) * factor
        factor = 2 if factor == 7 else factor + 1
    esperado = 11 - suma % 11
    dv_esperado = {11: "0", 10: "K"}.get(esperado, str(esperado))
    return f"{int(cuerpo)}-{dv}" if dv == dv_esperado else None


def formatear_pesos(monto: float) -> str:
    return "$" + f"{round(monto):,}".replace(",", ".")
