"""Liquidación mensual de un trabajador y sus cotizaciones (régimen AFP).

Normas (biblioteca local, texto BCN):
  - Código del Trabajo art. 42 (qué es remuneración), art. 32 (horas extra con 50 % de recargo), art. 50
    (gratificación del 25 % con tope de 4,75 ingresos mínimos al año, aquí anticipada en 1/12 cada mes) y art. 58
    (el empleador descuenta impuestos y cotizaciones). Jornada máxima: art. 22 y transitorio de la Ley 21.561
    (42 horas desde el 26-04-2026); el valor está en los parámetros del mes.
  - LIR art. 42 N° 1: la base del impuesto único descuenta las cotizaciones obligatorias de pensión y salud y la
    cotización del trabajador al seguro de cesantía, calculadas con el tope imponible. Art. 43 N° 1: escala en UTM.
    Art. 42 bis N° 1: el APV del régimen B descontado por el empleador rebaja esa base hasta 50 UF al mes.
  - Código del Trabajo art. 58: otros descuentos solo con acuerdo escrito; los de «cualquier naturaleza» hasta 15 %
    y todos juntos nunca más del 45 % de la remuneración total.
  - DL 3.500 (arts. 16 y 17) y Ley 21.735 (reforma de pensiones): 10 % + comisión de la AFP con tope de 90 UF;
    aporte del empleador (0,1 % cuenta individual, expectativa de vida, rentabilidad protegida y SIS) según las tasas
    que publica Previred. Ley 19.728: seguro de cesantía. Ley 16.744: accidentes del trabajo (mutual o ISL).
    Ley 18.987 / DFL 150: asignación familiar por tramos.

Todas las tasas, topes y montos salen de `parametros` (tabla parametros_mensuales). Montos en pesos enteros,
redondeados al peso (mitad hacia arriba), como los exige Previred.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

AUSENCIAS = {"": 0, "licencia": 3, "permiso": 4, "ausentismo": 11}


def r(x) -> int:
    """Redondea al peso, mitad hacia arriba (no el redondeo bancario de Python)."""
    return int(Decimal(str(x)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def D(x) -> Decimal:
    return Decimal(str(x))


def pct(monto, tasa) -> int:
    return r(D(monto) * D(tasa) / 100)


def ultimo_dia(periodo: str) -> date:
    a, m = int(periodo[:4]), int(periodo[5:])
    sig = date(a + (m == 12), 1 if m == 12 else m + 1, 1)
    return date.fromordinal(sig.toordinal() - 1)


def anios_servicio(ingreso: date, periodo: str) -> int:
    fin = ultimo_dia(periodo)
    return fin.year - ingreso.year - ((fin.month, fin.day) < (ingreso.month, ingreso.day))


@dataclass
class Liquidacion:
    dias: int
    sueldo: int
    horas_extra: int
    bonos: int
    gratificacion: int
    imponible: int
    colacion: int
    movilizacion: int
    otros_no_imponibles: int
    asignacion_familiar: int
    total_haberes: int
    # imponibles con tope
    renta_afp: int
    renta_cesantia: int
    rima: int
    # trabajador
    afp_trabajador: int
    salud_legal: int
    salud_adicional: int
    cesantia_trabajador: int
    base_impuesto: int
    impuesto_unico: int
    anticipo: int
    total_descuentos: int
    liquido: int
    # empleador
    afp_empleador: int
    sis: int
    expectativa_vida: int
    rentabilidad_protegida: int
    cesantia_empleador: int
    accidentes: int
    costo_empleador: int
    # para el archivo de Previred
    cotizacion_afp: int  # campo 28: trabajador + 0,1 % del empleador
    fonasa: int  # campo 70
    ccaf_salud: int  # campo 90
    isapre_pactada: int  # en pesos
    tramo: str
    cargas: int
    movimientos: list = field(default_factory=list)  # [{codigo, desde, hasta}]
    total_previred: int = 0
    # detalle «tipo contador»: cada haber y descuento con su nombre (liquidaciones antiguas no los traen)
    haberes_extra: list = field(default_factory=list)  # [{nombre, monto, imponible}]
    descuentos_extra: list = field(default_factory=list)  # [{nombre, monto}] descuentos pactados por escrito (art. 58)
    otros_descuentos: int = 0  # suma de descuentos_extra
    apv: int = 0  # ahorro previsional voluntario descontado (Previred campos 40-44)
    apv_regimen: str = ""
    apv_rebaja: int = 0  # lo que rebaja la base del impuesto único (régimen B, LIR art. 42 bis N° 1)
    credito_ccaf: int = 0  # crédito social de la caja de compensación (Previred campo 85)
    horas_extra_cantidad: float = 0

    def a_dict(self) -> dict:
        return asdict(self)


def tramo_asignacion(parametros: dict, renta: int) -> tuple[str, int]:
    for t in parametros["asignacion_familiar"]:
        if t["hasta"] is None or renta <= t["hasta"]:
            return t["tramo"], int(t["monto"])
    return "D", 0


def impuesto_unico(parametros: dict, base: int) -> int:
    """LIR art. 43 N° 1: escala progresiva por tramos de UTM sobre la base mensual."""
    utm, base_d, total = D(parametros["utm"]), D(max(base, 0)), Decimal(0)
    for t in parametros["impuesto_unico"]:
        desde = D(t["desde_utm"]) * utm
        hasta = D(t["hasta_utm"]) * utm if t["hasta_utm"] is not None else None
        if base_d <= desde:
            break
        tramo = (min(base_d, hasta) if hasta is not None else base_d) - desde
        total += tramo * D(t["tasa"]) / 100
    return r(total)


def _fecha(texto: str | None) -> date | None:
    return date.fromisoformat(texto) if texto else None


def movimientos(trabajador: dict, mes: dict, periodo: str) -> list[dict]:
    """Movimientos de personal del mes (Tabla N° 7 de Previred). El primero va en la línea principal."""
    inicio, fin = date(int(periodo[:4]), int(periodo[5:]), 1), ultimo_dia(periodo)
    salida = []
    ingreso, termino = _fecha(trabajador.get("fecha_ingreso")), _fecha(trabajador.get("fecha_termino"))
    if ingreso and inicio <= ingreso <= fin:
        salida.append({"codigo": 1 if trabajador.get("contrato") == "indefinido" else 7, "desde": ingreso.isoformat(), "hasta": ""})
    codigo = AUSENCIAS.get(mes.get("ausencia") or "", 0)
    if codigo:
        salida.append({"codigo": codigo, "desde": mes["ausencia_desde"], "hasta": mes["ausencia_hasta"]})
    if termino and inicio <= termino <= fin:
        salida.append({"codigo": 2, "desde": termino.isoformat(), "hasta": termino.isoformat()})
    return salida


def dias_licencia(mes: dict, periodo: str) -> int:
    if (mes.get("ausencia") or "") != "licencia":
        return 0
    inicio, fin = date(int(periodo[:4]), int(periodo[5:]), 1), ultimo_dia(periodo)
    d, h = max(_fecha(mes["ausencia_desde"]), inicio), min(_fecha(mes["ausencia_hasta"]), fin)
    return min(30, max(0, (h - d).days + 1))


def liquidar(trabajador: dict, mes: dict, parametros: dict, empresa: dict, periodo: str) -> Liquidacion:
    """trabajador: ficha; mes: lo variable del mes; empresa: {mutual, tasa_mutual, ccaf}."""
    p, t = parametros, trabajador
    dias = int(mes.get("dias", 30))
    tipo = str(t.get("tipo_trabajador", "0"))  # 0 activo · 1 pensionado que cotiza · 2 pensionado que no cotiza
    activo = tipo == "0"
    base = D(t["sueldo_base"])

    # ---- haberes
    sueldo = r(base * dias / 30)
    horas_sem = D(t.get("horas_semanales") or p["jornada_semanal"])
    # valor hora = sueldo mensual / 30 × 28 / (4 × horas semanales); recargo 50 % (CT art. 32)
    valor_hora = base / 30 * 28 / (4 * horas_sem) * D("1.5")
    horas_extra = r(valor_hora * D(mes.get("horas_extra") or 0))
    bonos = int(mes.get("bonos") or 0)
    extras = [{"nombre": h["nombre"], "monto": int(h["monto"]), "imponible": bool(h["imponible"])}
              for h in mes.get("haberes_extra") or []]
    extra_imp = sum(h["monto"] for h in extras if h["imponible"])
    gratificacion = 0
    if t.get("gratificacion") == "legal":
        tope_grat = r(D("4.75") * D(p["ingreso_minimo"]) / 12)  # CT art. 50, anticipo mensual
        gratificacion = min(pct(sueldo + horas_extra + bonos + extra_imp, 25), tope_grat)
    imponible = sueldo + horas_extra + bonos + extra_imp + gratificacion
    colacion = r(D(t.get("colacion") or 0) * dias / 30)
    movilizacion = r(D(t.get("movilizacion") or 0) * dias / 30)
    otros_no_imp = int(mes.get("otros_no_imponibles") or 0) + sum(h["monto"] for h in extras if not h["imponible"])

    # ---- topes (UF del último día del mes de remuneraciones)
    tope_afp = r(D(p["tope_afp_uf"]) * D(p["uf"]))
    tope_ces = r(D(p["tope_cesantia_uf"]) * D(p["uf"]))
    renta_afp = min(imponible, tope_afp)

    # ---- licencia médica: renta imponible del mes anterior proporcional a los días (campo 92)
    rima = 0
    dl = dias_licencia(mes, periodo)
    if dl and activo:
        rima = min(r(D(mes.get("rima") or 0) / 30 * dl), max(0, tope_afp - renta_afp))

    # ---- AFP (campo 28 = trabajador + 0,1 % del empleador; DL 3.500 art. 17 y Ley 21.735)
    tasa_afp = D(p["afp"][t["afp"]]["trabajador"])
    afp_trabajador = cotizacion_afp = afp_empleador = 0
    if tipo in ("0", "1"):
        afp_trabajador = pct(renta_afp, tasa_afp)
        cotizacion_afp = pct(renta_afp, tasa_afp + (D(p["aporte_empleador_afp"]) if activo else 0))
        afp_empleador = cotizacion_afp - afp_trabajador
    sis = pct(renta_afp + rima, p["sis"]) if activo else 0
    expectativa = pct(renta_afp + rima, p["expectativa_vida"]) if activo else 0
    rentabilidad = pct(renta_afp, p["rentabilidad_protegida"]) if activo else 0

    # ---- salud (7 % con el mismo tope; con CCAF una parte va a la caja)
    salud_legal = pct(renta_afp, p["salud_legal"])
    fonasa = ccaf_salud = salud_adicional = pactada = 0
    if t["salud"] == "07":
        ccaf_salud = pct(renta_afp, p["ccaf_salud"]) if empresa.get("ccaf", "00") != "00" else 0
        fonasa = salud_legal - ccaf_salud
    else:
        monto = D(t.get("plan_monto") or 0)
        pactada = r(monto * D(p["uf"])) if str(t.get("plan_moneda")) == "2" else r(monto)
        if dias == 0:
            pactada = 0
        salud_adicional = max(0, pactada - salud_legal)

    # ---- seguro de cesantía (Ley 19.728): solo trabajadores activos
    renta_ces = cesantia_trab = cesantia_emp = 0
    if activo:
        renta_ces = min(imponible, tope_ces)
        if t.get("contrato") == "indefinido":
            ingreso = _fecha(t.get("fecha_ingreso"))
            clave = "indefinido_11" if ingreso and anios_servicio(ingreso, periodo) >= 11 else "indefinido"
        else:
            clave = "plazo_fijo"
        cesantia_trab = pct(renta_ces, p["cesantia"][clave]["trabajador"])
        cesantia_emp = pct(renta_ces, p["cesantia"][clave]["empleador"])

    # ---- accidentes del trabajo (Ley 16.744): mutual con su tasa, o ISL con la tasa base
    con_mutual = empresa.get("mutual", "00") != "00"
    accidentes = pct(renta_afp, empresa.get("tasa_mutual") or p["accidentes_base"]) if con_mutual \
        else pct(renta_afp, p["accidentes_base"])

    # ---- asignación familiar (tramo según renta; proporcional si trabajó menos de 25 días)
    cargas = int(t.get("cargas_simples") or 0) + int(t.get("cargas_maternales") or 0) + 2 * int(t.get("cargas_invalidas") or 0)
    tramo, monto_carga = tramo_asignacion(p, imponible)
    if t.get("tramo"):
        tramo = t["tramo"]
        monto_carga = next((int(x["monto"]) for x in p["asignacion_familiar"] if x["tramo"] == tramo), 0)
    asignacion = monto_carga * cargas
    if asignacion and dias < 25:
        asignacion = r(D(asignacion) / 30 * dias)
    if not cargas:
        tramo = "D"

    # ---- ahorro previsional voluntario descontado por el empleador (DL 3.500 Título III; se paga en Previred)
    apv = int(t.get("apv_monto") or 0) if t.get("apv_institucion") and dias > 0 else 0
    regimen = (t.get("apv_regimen") or "A") if apv else ""
    # régimen B: rebaja la base del impuesto único hasta 50 UF al mes (UF del último día del mes; LIR art. 42 bis N° 1)
    apv_rebaja = min(apv, r(50 * D(p["uf"]))) if regimen == "B" else 0

    # ---- impuesto único (LIR arts. 42 N° 1, 42 bis y 43 N° 1)
    base_impuesto = max(0, imponible - afp_trabajador - salud_legal - cesantia_trab - apv_rebaja)
    impuesto = impuesto_unico(p, base_impuesto)

    # ---- otros descuentos: crédito de la caja (solo con CCAF) y los pactados por escrito (CT art. 58)
    credito_ccaf = int(mes.get("credito_ccaf") or 0) if empresa.get("ccaf", "00") != "00" else 0
    descuentos = [{"nombre": x["nombre"], "monto": int(x["monto"])} for x in mes.get("descuentos_extra") or []]
    otros_desc = sum(x["monto"] for x in descuentos)

    anticipo = int(mes.get("anticipo") or 0)
    total_haberes = imponible + colacion + movilizacion + otros_no_imp + asignacion
    salud_trab = salud_legal + salud_adicional
    total_descuentos = (afp_trabajador + salud_trab + cesantia_trab + impuesto + apv + credito_ccaf + otros_desc
                        + anticipo)
    costo_empleador = afp_empleador + sis + expectativa + rentabilidad + cesantia_emp + accidentes
    total_previred = (cotizacion_afp + sis + expectativa + rentabilidad + salud_trab + cesantia_trab + cesantia_emp
                      + accidentes - asignacion + apv + credito_ccaf)

    return Liquidacion(
        dias=dias, sueldo=sueldo, horas_extra=horas_extra, bonos=bonos, gratificacion=gratificacion,
        imponible=imponible, colacion=colacion, movilizacion=movilizacion, otros_no_imponibles=otros_no_imp,
        asignacion_familiar=asignacion, total_haberes=total_haberes, renta_afp=renta_afp, renta_cesantia=renta_ces,
        rima=rima, afp_trabajador=afp_trabajador, salud_legal=salud_legal, salud_adicional=salud_adicional,
        cesantia_trabajador=cesantia_trab, base_impuesto=base_impuesto, impuesto_unico=impuesto, anticipo=anticipo,
        total_descuentos=total_descuentos, liquido=total_haberes - total_descuentos, afp_empleador=afp_empleador,
        sis=sis, expectativa_vida=expectativa, rentabilidad_protegida=rentabilidad, cesantia_empleador=cesantia_emp,
        accidentes=accidentes, costo_empleador=costo_empleador, cotizacion_afp=cotizacion_afp, fonasa=fonasa,
        ccaf_salud=ccaf_salud, isapre_pactada=pactada, tramo=tramo, cargas=cargas,
        movimientos=movimientos(t, mes, periodo), total_previred=total_previred, haberes_extra=extras,
        descuentos_extra=descuentos, otros_descuentos=otros_desc, apv=apv, apv_regimen=regimen, apv_rebaja=apv_rebaja,
        credito_ccaf=credito_ccaf, horas_extra_cantidad=float(mes.get("horas_extra") or 0))
