"""Cálculo y documento de finiquito (Código del Trabajo, texto vigente de la biblioteca local).

  - Causales: art. 159 (mutuo acuerdo, renuncia, muerte, vencimiento del plazo, conclusión de la obra, caso fortuito),
    art. 160 (despido sin indemnización) y art. 161 (necesidades de la empresa; desahucio).
  - Indemnización por años de servicio (art. 163 inc. 2): 30 días de la última remuneración mensual por cada año y
    fracción superior a seis meses, con tope de 330 días; procede si el contrato estuvo vigente un año o más y el
    empleador invocó el art. 161.
  - Indemnización sustitutiva del aviso previo (art. 162 inc. 4 y 161 inc. 2): una remuneración mensual si no se avisó
    con 30 días de anticipación.
  - Obra o faena (art. 163 inc. 3): 2,5 días de remuneración por cada mes trabajado y fracción superior a 15 días, si el
    contrato duró un mes o más y terminó por el art. 159 N° 5.
  - Base de cálculo (art. 172): todo lo que percibía por sus servicios al terminar, con exclusión de la asignación
    familiar, sobretiempo y beneficios esporádicos o anuales; tope 90 UF del último día del mes anterior al pago.
  - Feriado (art. 73): el no usado se compensa (inc. 2) y el proporcional desde la última anualidad (inc. 3), en días
    hábiles a razón de 15 por año (art. 67), sábados inhábiles (art. 69), convertidos a días corridos y pagados con la
    remuneración íntegra (art. 71: el sueldo, si la remuneración es fija).
  - Plazo: el finiquito se otorga y paga dentro de 10 días hábiles desde la separación (art. 177).
Las indemnizaciones legales por término no constituyen renta (LIR art. 17 N° 13), por eso aquí no se retiene impuesto.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from .. import rut as rutmod
from .calculo import D, r
from .documentos import AVISO_REVISION, fecha_larga, pesos
from .servicio import Invalido

CAUSALES = {
    "159-1": ("art. 159 N° 1", "mutuo acuerdo de las partes"),
    "159-2": ("art. 159 N° 2", "renuncia del trabajador"),
    "159-3": ("art. 159 N° 3", "muerte del trabajador"),
    "159-4": ("art. 159 N° 4", "vencimiento del plazo convenido en el contrato"),
    "159-5": ("art. 159 N° 5", "conclusión del trabajo o servicio que dio origen al contrato"),
    "159-6": ("art. 159 N° 6", "caso fortuito o fuerza mayor"),
    "160": ("art. 160", "causal de despido sin derecho a indemnización"),
    "161-1": ("art. 161 inciso primero", "necesidades de la empresa, establecimiento o servicio"),
    "161-2": ("art. 161 inciso segundo", "desahucio escrito del empleador"),
}


def _sumar_meses(f: date, n: int) -> date:
    m = f.month - 1 + n
    a, m = f.year + m // 12, m % 12 + 1
    for d in (f.day, 30, 29, 28):
        try:
            return date(a, m, d)
        except ValueError:
            continue
    raise ValueError


def antiguedad(desde: date, hasta_exclusive: date) -> tuple[int, int]:
    """(meses completos, días restantes) entre dos fechas."""
    meses = (hasta_exclusive.year - desde.year) * 12 + hasta_exclusive.month - desde.month
    if _sumar_meses(desde, meses) > hasta_exclusive:
        meses -= 1
    return meses, (hasta_exclusive - _sumar_meses(desde, meses)).days


def dias_corridos(habiles: Decimal, desde: date, festivos: int = 0) -> Decimal:
    """Convierte días hábiles de feriado a corridos contando desde el día siguiente al término: se suman los
    sábados y domingos (art. 69) que caen antes del último día hábil completo, y los festivos que indique la persona."""
    entero = int(habiles)
    fraccion = habiles - entero
    corridos, d, usados = 0, desde, 0
    while usados < entero:
        corridos += 1
        if d.weekday() < 5:
            usados += 1
        d += timedelta(days=1)
    return D(corridos) + fraccion + D(festivos)


@dataclass
class Finiquito:
    causal: str
    fecha_ingreso: str
    fecha_termino: str
    anios: int
    meses_obra: int
    base_172: int
    tope_172: int
    base_feriado: int
    indemnizacion_anios: int
    aviso_previo: int
    indemnizacion_obra: int
    feriado_habiles: str
    feriado_corridos: str
    feriado: int
    remuneraciones_pendientes: int
    descuento_afc: int
    otros_descuentos: int
    total: int
    detalle: list = field(default_factory=list)

    def a_dict(self) -> dict:
        return asdict(self)


def validar(d: dict, f: dict) -> dict:
    causal = d.get("causal") or ""
    if causal not in CAUSALES:
        raise Invalido("f_causal", "Elige la causal de término.")
    if causal == "161-2" and f["contrato"] == "obra":
        raise Invalido("f_causal", "El desahucio no aplica a un contrato por obra.")
    if causal == "159-5" and f["contrato"] != "obra":
        raise Invalido("f_causal", "La conclusión de la obra (art. 159 N° 5) es solo para contratos por obra o faena.")
    try:
        termino = date.fromisoformat(d.get("fecha_termino") or "")
    except ValueError:
        raise Invalido("f_fecha_termino", "Escribe el último día trabajado.") from None
    if termino < date.fromisoformat(f["fecha_ingreso"]):
        raise Invalido("f_fecha_termino", "El término no puede ser anterior al ingreso.")
    def num(k, maximo, msg, decimal=False):
        v = str(d.get(k) if d.get(k) is not None else 0).replace(",", ".").strip() or "0"
        try:
            x = D(v) if decimal else D(int(v))
        except Exception:
            raise Invalido("f_" + k, msg) from None
        if not 0 <= x <= maximo:
            raise Invalido("f_" + k, msg)
        return x
    return {"causal": causal, "fecha_termino": termino.isoformat(), "aviso_dado": bool(d.get("aviso_dado")),
            "feriado_pendiente": num("feriado_pendiente", 200, "Días de vacaciones pendientes: entre 0 y 200.", True),
            "festivos": int(num("festivos", 30, "Festivos: entre 0 y 30.")),
            "base_172": int(num("base_172", 100_000_000, "Revisa la última remuneración mensual.")),
            "remuneraciones_pendientes": int(num("remuneraciones_pendientes", 100_000_000, "Revisa el monto.")),
            "descuento_afc": int(num("descuento_afc", 100_000_000, "Revisa el monto.")),
            "otros_descuentos": int(num("otros_descuentos", 100_000_000, "Revisa el monto."))}


def ultima_remuneracion(f: dict, parametros: dict) -> int:
    """Base del art. 172 para remuneración fija: sueldo base + gratificación mensual + colación y movilización
    (lo que percibía todos los meses). Sin horas extra, asignación familiar ni bonos esporádicos."""
    sueldo = int(f["sueldo_base"])
    grat = min(r(D(sueldo) * D("0.25")), r(D("4.75") * D(parametros["ingreso_minimo"]) / 12)) \
        if f.get("gratificacion") == "legal" else 0
    return sueldo + grat + int(f.get("colacion") or 0) + int(f.get("movilizacion") or 0)


def calcular(f: dict, d: dict, parametros_mes_anterior: dict) -> Finiquito:
    """d: datos validados. parametros_mes_anterior: indicadores del mes anterior al pago (su UF es la del último día
    de ese mes, que es la que fija el tope del art. 172)."""
    ingreso, termino = date.fromisoformat(f["fecha_ingreso"]), date.fromisoformat(d["fecha_termino"])
    fin = termino + timedelta(days=1)
    causal = d["causal"]
    meses, dias = antiguedad(ingreso, fin)
    anios = meses // 12 + (1 if meses % 12 > 6 or (meses % 12 == 6 and dias > 0) else 0)
    tope = r(D(90) * D(parametros_mes_anterior["uf"]))
    base = d["base_172"] or ultima_remuneracion(f, parametros_mes_anterior)
    base_tope = min(base, tope)
    detalle = []

    ias = aviso = obra = 0
    meses_obra = 0
    if causal in ("161-1", "161-2") and meses >= 12:
        dias_ias = min(30 * anios, 330)
        ias = r(D(base_tope) / 30 * dias_ias)
        detalle.append(f"Años de servicio (art. 163 inc. 2): {meses // 12} años y {meses % 12} meses → {anios} "
                       f"año(s), {dias_ias} días{' (tope 330)' if 30 * anios > 330 else ''} × {pesos(base_tope)} / 30.")
    if causal in ("161-1", "161-2") and not d["aviso_dado"]:
        aviso = base_tope
        detalle.append(f"Sin aviso con 30 días de anticipación: una remuneración mensual (arts. 161 y 162) = {pesos(base_tope)}.")
    if causal == "159-5" and f["contrato"] == "obra" and (meses >= 1):
        meses_obra = meses + (1 if dias > 15 else 0)
        obra = r(D(base_tope) / 30 * D("2.5") * meses_obra)
        detalle.append(f"Obra o faena (art. 163 inc. 3): {meses} meses y {dias} días → {meses_obra} meses × 2,5 días "
                       f"× {pesos(base_tope)} / 30.")
    if base > tope:
        detalle.append(f"La base del art. 172 se limita a 90 UF: {pesos(tope)}.")

    # feriado proporcional desde la última anualidad + feriado pendiente
    ultima = ingreso
    while _sumar_meses(ultima, 12) <= fin:
        ultima = _sumar_meses(ultima, 12)
    m_fer, d_fer = antiguedad(ultima, fin)
    proporcional = D("1.25") * m_fer + D("1.25") * d_fer / 30
    habiles = proporcional + d["feriado_pendiente"]
    corridos = dias_corridos(habiles, fin, d["festivos"]) if habiles else D(0)
    base_fer = int(f["sueldo_base"])  # art. 71: remuneración fija = sueldo
    feriado = r(corridos * D(base_fer) / 30)
    coma = lambda x: f"{x:.2f}".replace(".", ",")  # noqa: E731
    detalle.append(f"Feriado (art. 73): proporcional desde {fecha_larga(ultima)} = {m_fer} meses y {d_fer} días × 1,25 = "
                   f"{coma(proporcional)} días hábiles"
                   + (f" + {coma(d['feriado_pendiente'])} pendientes" if d["feriado_pendiente"] else "")
                   + f"; en días corridos (sábados y domingos incluidos, art. 69) {coma(corridos)} × {pesos(base_fer)} / 30.")

    total = (ias + aviso + obra + feriado + d["remuneraciones_pendientes"] - d["descuento_afc"] - d["otros_descuentos"])
    return Finiquito(causal=causal, fecha_ingreso=f["fecha_ingreso"], fecha_termino=d["fecha_termino"], anios=anios,
                     meses_obra=meses_obra, base_172=base, tope_172=tope, base_feriado=base_fer, indemnizacion_anios=ias,
                     aviso_previo=aviso, indemnizacion_obra=obra, feriado_habiles=f"{habiles:.4f}",
                     feriado_corridos=f"{corridos:.4f}", feriado=feriado,
                     remuneraciones_pendientes=d["remuneraciones_pendientes"], descuento_afc=d["descuento_afc"],
                     otros_descuentos=d["otros_descuentos"], total=total, detalle=detalle)


def bloques(f: dict, emp: dict, fin: Finiquito, lugar: str, fecha_doc: str) -> list[tuple]:
    nombre = " ".join(x for x in (f["nombres"], f["apellido_paterno"], f.get("apellido_materno")) if x)
    trat = "doña" if f["sexo"] == "F" else "don"
    art, glosa = CAUSALES[fin.causal]
    filas = [["Concepto", "Monto"]]
    for rot, v in (("Indemnización por años de servicio (art. 163)", fin.indemnizacion_anios),
                   ("Indemnización sustitutiva del aviso previo (arts. 161 y 162)", fin.aviso_previo),
                   ("Indemnización por obra o faena (art. 163 inc. 3)", fin.indemnizacion_obra),
                   ("Feriado proporcional y pendiente (art. 73)", fin.feriado),
                   ("Remuneraciones pendientes", fin.remuneraciones_pendientes)):
        if v:
            filas.append([rot, pesos(v)])
    for rot, v in (("Menos: aporte del empleador al seguro de cesantía (Ley 19.728 art. 13)", fin.descuento_afc),
                   ("Menos: otros descuentos", fin.otros_descuentos)):
        if v:
            filas.append([rot, pesos(-v)])
    filas.append(["TOTAL A PAGAR", pesos(fin.total)])
    representante = emp.get("representante_nombre") or "su representante legal"
    return [
        ("aviso", AVISO_REVISION),
        ("titulo", "FINIQUITO DE CONTRATO DE TRABAJO"),
        ("parrafo", f"En {lugar}, a {fecha_larga(fecha_doc)}, entre {emp['nombre']}, RUT {rutmod.formatear(emp['rut'])}, "
                    f"representada por {representante}"
                    + (f", con domicilio en {emp['domicilio']}" if emp.get("domicilio") else "")
                    + f", en adelante «el empleador», y {trat} {nombre}, RUT {rutmod.formatear(f['rut'])}, en adelante "
                    "«el trabajador», se deja constancia del siguiente finiquito:"),
        ("clausula", "PRIMERO",
         f"El trabajador prestó servicios al empleador desde el {fecha_larga(fin.fecha_ingreso)} hasta el "
         f"{fecha_larga(fin.fecha_termino)}"
         + (f" como {f['cargo']}" if f.get("cargo") else "")
         + f". El contrato terminó por la causal del {art} del Código del Trabajo: {glosa}."),
        ("clausula", "SEGUNDO", "El empleador paga en este acto al trabajador las siguientes sumas:"),
        ("tabla", filas, {"anchos": [0.72, 0.28], "negritas": {0, len(filas) - 1}, "encabezado": True}),
        ("clausula", "TERCERO",
         "El empleador declara haber pagado íntegramente las cotizaciones previsionales, de salud y del seguro de "
         "cesantía hasta el último día del mes anterior al término, lo que acredita con los certificados o planillas "
         "correspondientes (arts. 162 inc. 5 y 177 del Código del Trabajo)."),
        ("clausula", "CUARTO",
         "Con el pago anterior, el trabajador declara recibir a su entera satisfacción las sumas indicadas. El poder "
         "liberatorio de este finiquito se restringe a lo que las partes acuerdan expresamente (art. 177). Reserva de "
         "derechos del trabajador: ______________________________________________."),
        ("clausula", "QUINTO",
         "Este finiquito debe ser ratificado por el trabajador ante un ministro de fe (inspector del trabajo, notario, "
         "oficial del registro civil o secretario municipal) o firmado electrónicamente en el sitio de la Dirección del "
         "Trabajo, y su pago puesto a disposición dentro de 10 días hábiles desde la separación (art. 177)."),
        ("firmas", [f"{representante}\npp. {emp['nombre']}\nEmpleador", f"{nombre}\nRUT {rutmod.formatear(f['rut'])}\nTrabajador",
                    "Ministro de fe"]),
        ("salto",),
        ("subtitulo", "Anexo: cómo se calculó (para la revisión)"),
        *[("parrafo", x) for x in fin.detalle],
        ("nota", "Base del art. 172 calculada con el sueldo, la gratificación mensual, la colación y la movilización de la "
                 "ficha; cámbiala si la última remuneración fue distinta o variable. La conversión a días corridos no "
                 "descuenta festivos salvo los que indicaste. Las indemnizaciones legales no constituyen renta "
                 "(LIR art. 17 N° 13). Textos legales consultados en la versión vigente publicada por la BCN."),
        ("aviso", AVISO_REVISION),
    ]
