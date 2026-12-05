"""Cálculo de prescripción de deudas: Tesorería, multas de Juzgado de Policía Local y deudas de consumo.

Todas las normas se citaron desde la biblioteca local (texto oficial BCN, biblioteca/codigos):
  - Código Tributario (ctrib) arts. 10, 24, 63, 177, 192, 200 y 201.
  - Código Civil (cc) arts. 48, 2492, 2493, 2494, 2497, 2503, 2514, 2515, 2518, 2520.
  - Código de Comercio (ccom) art. 822. Ley 18.092 (l18092) arts. 98 y 100.
  - Código de Procedimiento Civil (cpc) arts. 3, 254, 310, 442, 464 N° 17. COT (cot) arts. 48 y 134.
  - Ley de Tránsito (ltransito) art. 114.
Dos normas NO están en la biblioteca y se verificaron en BCN (LeyChile, 08-11-2026):
  - Ley 18.287 (idNorma 29705), art. 24 (Registro de Multas de Tránsito No Pagadas: 3 años desde la anotación)
    y art. 43 ter (nueva inscripción tras convenio incumplido).
  - Ley 15.231, texto refundido DS 307 de 1978 de Justicia (idNorma 12193), art. 54 (acción: 6 meses desde la
    infracción, se interrumpe por la denuncia y sigue corriendo si el proceso se paraliza más de un año;
    sanción: 1 año desde que la sentencia condenatoria quedó a firme).
  - Ley de Concesiones de Obras Públicas, DS MOP 900 de 1996 (idNorma 16121), arts. 42 y 43: cobro judicial del peaje
    ante el JPL, multa de 5 veces lo adeudado, anotación en el Registro de Multas; sin plazo especial de prescripción.
  - Ley 19.628 (idNorma 141599), arts. 17 y 18: no pueden comunicarse deudas con concesionarios de autopistas ni, en
    general, datos de obligaciones con más de 5 años desde que se hicieron exigibles.
Ley 19.496 (l19496) arts. 2, 26, 37, 39 B y 50 A sí están en la biblioteca local.

Reglas de cómputo: plazos de años y meses de fecha a fecha (CC art. 48): el último día tiene el mismo número que el
primero y, si ese mes no lo tiene, es el último día del mes. El plazo corre hasta la medianoche del último día, así que
la deuda queda prescrita desde el día siguiente. Cuando hay dudas de interpretación se usa la lectura prudente
(la que da la fecha más tardía), para no prometerle a nadie una prescripción que el tribunal podría negar.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date, timedelta

TESORERIA, JPL, CONSUMO, AUTOPISTA = "tesoreria", "jpl", "consumo", "autopista"


def fmt(d: date | None) -> str:
    return d.strftime("%d-%m-%Y") if d else "—"


def sumar_meses(d: date, meses: int) -> date:
    """CC art. 48: mismo número de día; si el mes de término es más corto, su último día."""
    total = d.month - 1 + meses
    anio, mes = d.year + total // 12, total % 12 + 1
    return date(anio, mes, min(d.day, calendar.monthrange(anio, mes)[1]))


def sumar_anios(d: date, anios: int) -> date:
    return sumar_meses(d, 12 * anios)


# Feriados nacionales de fecha fija (los móviles, como Viernes Santo o los que se trasladan a lunes, no están:
# por eso el resultado lo advierte cuando el plazo cae cerca de un fin de semana largo).
_FERIADOS_FIJOS = {(1, 1), (5, 1), (5, 21), (7, 16), (8, 15), (9, 18), (9, 19), (11, 1), (12, 8), (12, 25)}


def es_habil(d: date) -> bool:
    return d.weekday() < 5 and (d.month, d.day) not in _FERIADOS_FIJOS


def habil_siguiente(d: date) -> date:
    while not es_habil(d):
        d += timedelta(days=1)
    return d


@dataclass
class Periodo:
    desde: date
    hasta: date


@dataclass
class Resultado:
    categoria: str
    titulo: str
    estado: str = "no_prescrita"  # prescrita | no_prescrita | en_juicio | parcial
    fecha_prescripcion: date | None = None  # último día del plazo: prescrita desde el día siguiente
    fecha_secundaria: date | None = None  # p. ej. prescripción de la acción ejecutiva o de la pena
    etiqueta_secundaria: str = ""
    pasos: list[str] = field(default_factory=list)
    causales: list[str] = field(default_factory=list)  # lo que podría cambiar el resultado
    advertencias: list[str] = field(default_factory=list)
    normas: list[str] = field(default_factory=list)
    via: str = ""  # qué escrito corresponde

    @property
    def prescrita(self) -> bool:
        return self.estado == "prescrita"

    def cerrar(self, hoy: date) -> "Resultado":
        if self.estado == "en_juicio" or self.fecha_prescripcion is None:
            self.estado = "en_juicio"
        elif hoy > self.fecha_prescripcion:
            self.estado = "prescrita"
            self.pasos.append(f"Hoy es {fmt(hoy)}: el plazo terminó el {fmt(self.fecha_prescripcion)} a medianoche "
                              f"(CC art. 48). La acción está prescrita desde el {fmt(self.fecha_prescripcion + timedelta(days=1))}.")
        else:
            if self.estado != "parcial":
                self.estado = "no_prescrita"
            faltan = (self.fecha_prescripcion - hoy).days
            self.pasos.append(f"Hoy es {fmt(hoy)}: faltan {faltan} días. Prescribe al terminar el {fmt(self.fecha_prescripcion)} "
                              "si antes no ocurre ninguna de las causales de interrupción que se indican.")
        return self

    def json(self) -> dict:
        return {
            "categoria": self.categoria, "titulo": self.titulo, "estado": self.estado, "prescrita": self.prescrita,
            "fechaPrescripcion": self.fecha_prescripcion.isoformat() if self.fecha_prescripcion else None,
            "prescritaDesde": (self.fecha_prescripcion + timedelta(days=1)).isoformat() if self.fecha_prescripcion else None,
            "fechaSecundaria": self.fecha_secundaria.isoformat() if self.fecha_secundaria else None,
            "etiquetaSecundaria": self.etiqueta_secundaria, "pasos": self.pasos, "causales": self.causales,
            "advertencias": self.advertencias, "normas": self.normas, "via": self.via,
        }


def _suspender(r: Resultado, inicio: date, vence: date, periodos: list[Periodo], motivo: str) -> date:
    """Mientras dura una suspensión el plazo no corre: se agregan esos días al término (sin repetir días)."""
    contados_hasta = inicio - timedelta(days=1)
    for p in sorted(periodos, key=lambda x: x.desde):
        if p.hasta < p.desde or p.hasta < inicio or p.desde > vence:
            continue
        desde = max(p.desde, inicio, contados_hasta + timedelta(days=1))
        if desde > p.hasta:
            continue
        dias = (p.hasta - desde).days + 1
        contados_hasta = p.hasta
        vence = vence + timedelta(days=dias)
        r.pasos.append(f"Suspensión del {fmt(desde)} al {fmt(p.hasta)} ({motivo}): el plazo no corrió {dias} días. "
                       f"Nuevo término: {fmt(vence)}.")
    return vence


# ---------------------------------------------------------------- 1. Tesorería (Código Tributario)

@dataclass
class DeudaFiscal:
    periodo: str
    tipo_impuesto: str
    fecha_vencimiento: date  # expiración del plazo legal en que debió pagarse
    folio: str = ""  # giro, formulario o folio del certificado de deuda
    monto: int = 0
    sin_declaracion: bool = False  # no se declaró o la declaración fue maliciosamente falsa: 6 años
    citacion: date | None = None  # citación del art. 63: el plazo aumenta 3 meses
    notificacion_giro: date | None = None  # notificación administrativa de un giro o liquidación
    reconocimientos: list[date] = field(default_factory=list)  # convenio de pago, obligación escrita
    requerimiento_judicial: date | None = None  # requerimiento de pago en el juicio de cobro de Tesorería
    suspensiones: list[Periodo] = field(default_factory=list)  # reclamo tributario que impidió girar (art. 24 inc. 2)


def calcular_tesoreria(d: DeudaFiscal, hoy: date) -> Resultado:
    r = Resultado(TESORERIA, f"{d.tipo_impuesto} · período {d.periodo}" + (f" · folio {d.folio}" if d.folio else ""))
    r.normas = ["Código Tributario, arts. 200 y 201", "Código Tributario, art. 10 inc. 4", "Código Civil, arts. 48, 2497 y 2515"]
    plazo = 6 if d.sin_declaracion else 3
    vence = sumar_anios(d.fecha_vencimiento, plazo)
    r.pasos.append(
        f"El impuesto debió pagarse a más tardar el {fmt(d.fecha_vencimiento)}. La acción de cobro del Fisco prescribe en "
        f"{plazo} años desde esa fecha (CT arts. 200 inc. {2 if plazo == 6 else 1} y 201 inc. 1"
        + ("; 6 años porque el impuesto estaba sujeto a declaración y ésta no se presentó o fue maliciosamente falsa" if plazo == 6 else "")
        + f"). Término inicial: {fmt(vence)}.")
    if d.citacion and d.fecha_vencimiento <= d.citacion <= vence:
        vence = sumar_meses(vence, 3)
        r.pasos.append(f"Hubo citación el {fmt(d.citacion)}: el plazo aumenta en 3 meses (CT art. 200 inc. 4). Nuevo término: {fmt(vence)}.")
    vence = _suspender(r, d.fecha_vencimiento, vence, d.suspensiones, "reclamo tributario, CT art. 201 inc. final y art. 24 inc. 2")

    eventos = [(f, "giro") for f in [d.notificacion_giro] if f] + [(f, "reconocimiento") for f in d.reconocimientos] \
        + [(f, "requerimiento") for f in [d.requerimiento_judicial] if f]
    regimen = "inicial"
    for fecha, tipo in sorted(eventos, key=lambda x: x[0]):
        if regimen == "juicio":
            break
        if fecha > habil_siguiente(vence):  # CT art. 10 inc. 4: el plazo se extiende al día hábil siguiente
            if tipo == "reconocimiento":
                r.advertencias.append(
                    f"El reconocimiento o convenio del {fmt(fecha)} fue DESPUÉS de cumplida la prescripción ({fmt(vence)}): no la "
                    "interrumpe, pero Tesorería podría alegar que renunciaste tácitamente a ella (CC art. 2494). El abogado debe revisarlo.")
            elif tipo == "requerimiento":
                r.via = "excepcion"
                r.pasos.append(f"El requerimiento judicial del {fmt(fecha)} llegó cuando la acción ya estaba prescrita: no la interrumpe. "
                               "Corresponde oponer la excepción de prescripción (CT arts. 176 y 177 N° 2).")
            else:
                r.pasos.append(f"La notificación del giro o liquidación del {fmt(fecha)} llegó con la acción ya prescrita: no la revive.")
            continue
        if tipo == "giro":
            if regimen != "inicial":
                r.pasos.append(f"La notificación del {fmt(fecha)} no interrumpe: el nuevo plazo de 3 años sólo se interrumpe por "
                               "reconocimiento u obligación escrita o por requerimiento judicial (CT art. 201 inc. 3).")
                continue
            vence = sumar_anios(fecha, 3)
            regimen = "giro"
            r.pasos.append(f"El {fmt(fecha)} te notificaron un giro o liquidación: se interrumpe la prescripción y empieza un nuevo "
                           f"plazo de 3 años (CT art. 201 N° 2 e inc. 3). Nuevo término: {fmt(vence)}.")
        elif tipo == "reconocimiento":
            ejecutiva = sumar_anios(fecha, 3)
            vence = sumar_anios(fecha, 5)
            regimen = "reconocimiento"
            r.fecha_secundaria, r.etiqueta_secundaria = ejecutiva, "Prescripción de la acción ejecutiva (3 años)"
            r.pasos.append(
                f"El {fmt(fecha)} hubo reconocimiento u obligación escrita (por ejemplo, un convenio de pago): se interrumpe y "
                "sucede la prescripción de largo tiempo del art. 2515 del Código Civil (CT art. 201 N° 1 e inc. 3): 3 años la "
                f"acción ejecutiva ({fmt(ejecutiva)}) y 2 más como ordinaria. Usamos el total de 5 años, que es la lectura "
                f"prudente. Nuevo término: {fmt(vence)}.")
        else:
            regimen, vence = "juicio", None
            r.pasos.append(f"El {fmt(fecha)} se notificó el requerimiento judicial de pago: la prescripción se interrumpió "
                           "(CT art. 201 N° 3). Mientras el juicio de cobro siga vivo no corre plazo.")
            r.advertencias.append("Hay un juicio de cobro en curso. El abogado debe revisar si estuvo paralizado y si procede alguna "
                                  "defensa; el sistema no puede dar una fecha de prescripción mientras el juicio siga.")
        if vence is not None:
            vence = _suspender(r, fecha, vence, d.suspensiones, "reclamo tributario, CT art. 201 inc. final y art. 24 inc. 2")

    if vence is not None and not es_habil(vence):
        original, vence = vence, habil_siguiente(vence)
        r.pasos.append(f"El último día ({fmt(original)}) es inhábil: se prorroga al primer día hábil siguiente, {fmt(vence)} "
                       "(CT art. 10 inc. 4, lectura prudente).")
    r.fecha_prescripcion = vence
    if regimen == "juicio":
        r.estado = "en_juicio"
    r.causales = [
        ("✔ considerado: " if d.reconocimientos else "") + "Si firmaste un convenio de pago con Tesorería (CT art. 192), pagaste "
        "una parte o reconociste la deuda por escrito, el plazo se reinicia y pasa a ser de hasta 5 años (CT art. 201 N° 1).",
        ("✔ considerado: " if d.notificacion_giro else "") + "Si te notificaron un giro o una liquidación del SII, empieza un plazo "
        "nuevo de 3 años desde esa notificación (CT art. 201 N° 2).",
        ("✔ considerado: " if d.requerimiento_judicial else "") + "Si un recaudador de Tesorería te notificó un requerimiento de "
        "pago (juicio de cobro), la prescripción se interrumpe (CT art. 201 N° 3).",
        ("✔ considerado: " if d.suspensiones else "") + "Si reclamaste la liquidación ante el Tribunal Tributario y Aduanero, el "
        "plazo se suspende mientras el SII estuvo impedido de girar (CT art. 201 inc. final y art. 24 inc. 2).",
        ("✔ considerado: " if d.citacion else "") + "Si el SII te citó (CT art. 63), el plazo aumenta 3 meses (CT art. 200 inc. 4).",
    ]
    if not r.via:
        r.via = "administrativa"
        r.normas.insert(1, "Código Tributario, art. 197 bis")
        r.advertencias.append(
            "La solicitud administrativa de prescripción a Tesorería (CT art. 197 bis) sólo procede si todavía no se inició la "
            "cobranza administrativa ni judicial. Tesorería tiene 120 días para notificar su resolución: si no lo hace, la "
            "solicitud se entiende rechazada y queda la vía judicial.")
    return r.cerrar(hoy)


# ---------------------------------------------------------------- 2. Multas de Juzgado de Policía Local

TIPOS_MULTA = {"transito": "Multa de tránsito", "tag": "Multa por circular sin TAG (Ley de Tránsito art. 114)",
               "peaje": "Multa por no pagar el peaje (Ley de Concesiones, DS MOP 900, art. 42)",
               "otra": "Multa de Juzgado de Policía Local"}


@dataclass
class MultaJPL:
    tipo: str  # transito | tag | otra
    fecha_infraccion: date
    juzgado: str = ""
    rol: str = ""
    patente: str = ""
    fecha_denuncia: date | None = None  # denuncia o ingreso al juzgado
    fecha_ultima_actuacion: date | None = None  # última resolución o diligencia en la causa
    fecha_sentencia_firme: date | None = None
    fecha_anotacion: date | None = None  # anotación en el Registro de Multas de Tránsito No Pagadas
    fecha_reinscripcion: date | None = None  # nueva inscripción por convenio municipal incumplido (Ley 18.287 art. 43 ter)


def calcular_jpl(m: MultaJPL, hoy: date) -> Resultado:
    r = Resultado(JPL, TIPOS_MULTA.get(m.tipo, TIPOS_MULTA["otra"]) + (f" · rol {m.rol}" if m.rol else "")
                  + (f" · patente {m.patente}" if m.patente else ""))
    r.normas = ["Ley 15.231 (texto refundido DS 307 de 1978), art. 54", "Ley 18.287, art. 24", "Código Civil, art. 48"]
    if m.tipo == "tag":
        r.normas.insert(0, "Ley de Tránsito (DFL 1 de 2007), art. 114")
        r.normas.append("Ley 18.287, art. 43 ter")
    if m.tipo == "peaje":
        r.normas.insert(0, "Ley de Concesiones de Obras Públicas (DS MOP 900 de 1996), art. 42")
        r.normas.append("Ley 18.287, art. 43 ter")
    base_anot = m.fecha_reinscripcion or m.fecha_anotacion
    if base_anot:
        vence = sumar_anios(base_anot, 3)
        if m.fecha_reinscripcion:
            r.pasos.append(f"La multa se volvió a inscribir el {fmt(m.fecha_reinscripcion)} por un convenio municipal incumplido: "
                           "el plazo se cuenta desde la nueva inscripción (Ley 18.287 art. 43 ter).")
        r.pasos.append(f"La multa quedó anotada en el Registro de Multas de Tránsito No Pagadas el {fmt(base_anot)}. "
                       f"El plazo de prescripción es de 3 años desde la anotación (Ley 18.287 art. 24 inc. 1"
                       + ("; se aplica a la infracción del art. 114 de la Ley de Tránsito por remisión de su inciso 3" if m.tipo == "tag" else "")
                       + ("; el art. 42 de la Ley de Concesiones manda anotar estas multas «en la forma, plazos y para todos "
                          "los efectos» de la Ley 18.287" if m.tipo == "peaje" else "")
                       + f"). Término: {fmt(vence)}.")
        if m.fecha_sentencia_firme:
            pena = sumar_anios(m.fecha_sentencia_firme, 1)
            r.fecha_secundaria, r.etiqueta_secundaria = pena, "Prescripción de la sanción (1 año desde la sentencia firme)"
            r.pasos.append(f"Como argumento adicional: la sanción impuesta prescribe en 1 año desde que la sentencia quedó a firme "
                           f"(DS 307 art. 54 inc. 1), es decir el {fmt(pena)}. El sistema usa el plazo más largo del Registro.")
        r.via = "jpl_anotacion"
    elif m.fecha_sentencia_firme:
        vence = sumar_anios(m.fecha_sentencia_firme, 1)
        r.pasos.append(f"La sentencia condenatoria quedó a firme el {fmt(m.fecha_sentencia_firme)}. La sanción prescribe en 1 año "
                       f"desde esa fecha (Ley 15.231, texto refundido DS 307, art. 54 inc. 1). Término: {fmt(vence)}.")
        r.via = "jpl_pena"
    else:
        vence = sumar_meses(m.fecha_infraccion, 6)
        r.via = "jpl_accion"
        r.pasos.append(f"La infracción fue el {fmt(m.fecha_infraccion)}. La acción para perseguirla prescribe en 6 meses desde esa "
                       f"fecha (DS 307 art. 54 inc. 2). Término inicial: {fmt(vence)}.")
        if m.fecha_denuncia and m.fecha_denuncia <= vence:
            restante = (vence - m.fecha_denuncia).days
            ultima = max(m.fecha_ultima_actuacion or m.fecha_denuncia, m.fecha_denuncia)
            reanuda = sumar_anios(ultima, 1)
            vence = reanuda + timedelta(days=restante)
            r.pasos.append(f"La denuncia del {fmt(m.fecha_denuncia)} interrumpió la prescripción (DS 307 art. 54 inc. 4). Quedaban "
                           f"{restante} días de plazo.")
            r.pasos.append(f"Si el proceso se paraliza por más de un año, el plazo sigue corriendo (DS 307 art. 54 inc. 4). La última "
                           f"actuación conocida es del {fmt(ultima)}: la paralización cumple un año el {fmt(reanuda)} y desde ahí "
                           f"corren los {restante} días que quedaban (lectura prudente). Término: {fmt(vence)}.")
            r.causales.append("Cualquier resolución o diligencia nueva en la causa corta la paralización y corre esta fecha.")
        elif m.fecha_denuncia:
            r.pasos.append(f"La denuncia ({fmt(m.fecha_denuncia)}) se presentó después de vencidos los 6 meses: no interrumpe.")
    r.fecha_prescripcion = vence
    r.causales += [
        "Si pagaste la multa o firmaste un convenio con la municipalidad, la anotación puede haberse borrado y reinscrito: el "
        "plazo se cuenta desde la nueva inscripción (Ley 18.287 art. 43 ter).",
        "La denuncia ante el juzgado interrumpe la prescripción de la acción (DS 307 art. 54 inc. 4).",
        "Si la multa no está anotada a tu nombre porque el vehículo cambió de dueño, el plazo corre desde que el Registro Civil "
        "informó al juzgado que no pudo anotarla (Ley 18.287 art. 24 inc. 1).",
    ]
    r.advertencias.append("Revisa la fecha exacta de la anotación en el certificado de multas impagas del Registro Civil: el "
                          "cálculo depende de ella.")
    return r.cerrar(hoy)


# ---------------------------------------------------------------- 3. Deudas de consumo y cobranzas

TITULOS = {
    "ejecutivo": "Deuda con título ejecutivo (pagaré autorizado ante notario, sentencia, escritura)",
    "pagare_letra": "Pagaré, letra de cambio o cheque: acción cambiaria",
    "mercantil": "Deuda comercial (tarjeta de casa comercial, crédito de consumo sin título ejecutivo)",
    "ordinaria": "Deuda civil sin título ejecutivo (préstamo, servicio, cuenta impaga)",
}


@dataclass
class DeudaConsumo:
    tipo_titulo: str
    fecha_exigibilidad: date  # vencimiento de la cuota impaga o fecha de aceleración
    acreedor: str = ""
    monto: int = 0
    reconocimientos: list[date] = field(default_factory=list)  # pagos, abonos, repactaciones, reconocimiento escrito
    fecha_notificacion_demanda: date | None = None
    demanda_sin_efecto: bool = False  # notificación ilegal, desistimiento, abandono o sentencia absolutoria (CC art. 2503)
    suspensiones: list[Periodo] = field(default_factory=list)  # menor de edad, interdicción (CC arts. 2509 y 2520)


def calcular_consumo(d: DeudaConsumo, hoy: date) -> Resultado:
    tipo = d.tipo_titulo if d.tipo_titulo in TITULOS else "ordinaria"
    r = Resultado(CONSUMO, TITULOS[tipo] + (f" · {d.acreedor}" if d.acreedor else ""))
    r.normas = ["Código Civil, arts. 48, 2492, 2493, 2514, 2515 y 2518"]
    if tipo == "ejecutivo":
        anios, cita = 5, "CC art. 2515: 3 años como acción ejecutiva y otros 2 como ordinaria"
        r.normas += ["Código de Procedimiento Civil, arts. 442 y 464 N° 17"]
    elif tipo == "pagare_letra":
        anios, cita = 1, "Ley 18.092 art. 98: acción cambiaria, 1 año desde el vencimiento"
        r.normas += ["Ley 18.092, arts. 98 y 100"]
    elif tipo == "mercantil":
        anios, cita = 4, "Código de Comercio art. 822: 4 años"
        r.normas += ["Código de Comercio, art. 822"]
    else:
        anios, cita = 5, "CC art. 2515: 5 años para la acción ordinaria"
    inicio = d.fecha_exigibilidad
    vence = sumar_anios(inicio, anios)
    r.pasos.append(f"La deuda se hizo exigible el {fmt(inicio)}; desde ahí se cuenta el plazo (CC art. 2514 inc. 2). Plazo: "
                   f"{anios} año{'s' if anios > 1 else ''} ({cita}). Término inicial: {fmt(vence)}.")

    def suspender(desde: date, v: date) -> date:
        if tipo in ("mercantil", "pagare_letra") or not d.suspensiones:
            if d.suspensiones:
                r.pasos.append("Las suspensiones no se aplican: esta prescripción corre contra toda clase de personas "
                               "(Código de Comercio art. 822 inc. 2).")
            return v
        v2 = _suspender(r, desde, v, d.suspensiones, "CC arts. 2509 N° 1 y 2520")
        tope = max(v, sumar_anios(d.fecha_exigibilidad, 10))
        if v2 > tope:
            r.pasos.append(f"Transcurridos 10 años no se toman en cuenta las suspensiones (CC art. 2520 inc. 2): término {fmt(tope)}.")
            return tope
        return v2

    vence = suspender(inicio, vence)
    en_juicio = False
    eventos = [(f, "reconocimiento") for f in d.reconocimientos] + \
        [(f, "demanda") for f in [d.fecha_notificacion_demanda] if f]
    for fecha, ev in sorted(eventos, key=lambda x: x[0]):
        if en_juicio:
            break
        if fecha > vence:
            if ev == "reconocimiento":
                r.advertencias.append(
                    f"El pago, abono o repactación del {fmt(fecha)} fue DESPUÉS de cumplida la prescripción ({fmt(vence)}): no la "
                    "interrumpe, pero el acreedor podría alegar renuncia tácita (CC art. 2494: el que paga intereses o pide plazo). "
                    "El abogado debe revisarlo.")
            else:
                r.via = "excepcion"
                r.pasos.append(f"La demanda se notificó el {fmt(fecha)}, con la acción ya prescrita: no interrumpe. Corresponde "
                               "oponer la excepción de prescripción (CPC art. 464 N° 17; en cualquier estado, CPC art. 310).")
            continue
        if ev == "reconocimiento":
            vence = sumar_anios(fecha, anios)
            r.pasos.append(f"El {fmt(fecha)} reconociste la deuda (pago, abono o repactación): interrupción natural "
                           + ("(Ley 18.092 art. 100 inc. 3)" if tipo == "pagare_letra" else "(CC art. 2518 inc. 2)")
                           + f". El plazo vuelve a empezar: nuevo término {fmt(vence)}.")
            vence = suspender(fecha, vence)
        elif d.demanda_sin_efecto:
            r.pasos.append(f"La demanda notificada el {fmt(fecha)} no interrumpió: la notificación fue ilegal, hubo desistimiento, "
                           "abandono del procedimiento o sentencia absolutoria (CC arts. 2503 y 2518 inc. 3).")
        else:
            en_juicio, vence = True, None
            r.pasos.append(f"La demanda se notificó el {fmt(fecha)}, antes de vencer el plazo: interrupción civil "
                           + ("(Ley 18.092 art. 100 inc. 1)" if tipo == "pagare_letra" else "(CC art. 2518 inc. 3)")
                           + ". Mientras ese juicio siga, no corre plazo.")
            r.advertencias.append("Hay un juicio en curso: revisa con el abogado si procede el abandono del procedimiento.")
    r.fecha_prescripcion = vence
    if en_juicio:
        r.estado = "en_juicio"
    elif tipo == "ejecutivo" and vence:
        ejecutiva = sumar_anios(vence, -2)
        r.fecha_secundaria, r.etiqueta_secundaria = ejecutiva, "Prescripción de la acción ejecutiva (3 años)"
        if ejecutiva < hoy <= vence:
            r.estado = "parcial"
            r.pasos.append(f"La acción ejecutiva ya prescribió (terminó el {fmt(ejecutiva)}): no pueden embargarte con este título "
                           "(CPC art. 442). Queda la acción ordinaria hasta el término indicado.")
    if tipo == "pagare_letra":
        r.advertencias.append("Prescrita la acción cambiaria, el acreedor aún podría cobrar en juicio ordinario la obligación que "
                              "originó el documento (por ejemplo, el crédito), con los plazos generales (CC art. 2515 o Código de "
                              "Comercio art. 822).")
    r.causales = [
        ("✔ considerado: " if d.reconocimientos else "") + "Cualquier pago, abono, repactación o reconocimiento escrito de la "
        "deuda reinicia el plazo completo (CC art. 2518 inc. 2).",
        ("✔ considerado: " if d.fecha_notificacion_demanda else "") + "Si te notificaron una demanda o una gestión preparatoria "
        "de cobro antes del término, la prescripción se interrumpe (CC art. 2518 inc. 3).",
        "Si la deuda es en cuotas, cada cuota se hace exigible en su vencimiento, salvo que el acreedor haya hecho efectiva la "
        "cláusula de aceleración: revisa el contrato.",
    ]
    if tipo in ("ejecutivo", "ordinaria"):
        r.causales.append(("✔ considerado: " if d.suspensiones else "") + "Si eras menor de edad o estabas bajo interdicción, el "
                          "plazo se suspende (CC arts. 2509 N° 1 y 2520).")
    if not r.via:
        r.via = "demanda"
    return r.cerrar(hoy)


# ---------------------------------------------------------------- 4. Autopistas: peaje o tarifa impaga

@dataclass
class DeudaPeaje:
    """Cobro del peaje o tarifa por la concesionaria (o por su empresa de cobranza externa).

    La Ley de Concesiones (DS MOP 900 de 1996, art. 42, verificado en BCN, idNorma 16121) permite cobrarlo
    judicialmente ante el Juzgado de Policía Local del domicilio del usuario, con el procedimiento de la Ley 18.287,
    pero no fija un plazo especial de prescripción; tampoco la Ley de Tránsito. Rigen las reglas generales.
    """
    fecha_vencimiento: date  # vencimiento de la boleta o factura impaga
    concesionaria: str = ""
    cobranza: str = ""  # empresa de cobranza externa que cobra a nombre de la concesionaria
    monto: int = 0
    reconocimientos: list[date] = field(default_factory=list)  # pagos, abonos, convenio de pago
    fecha_notificacion_demanda: date | None = None  # demanda de cobro ante el JPL (DS 900 art. 42)
    demanda_sin_efecto: bool = False
    suspensiones: list[Periodo] = field(default_factory=list)  # menor de edad o bajo interdicción (CC arts. 2509 y 2520)


def calcular_peaje(d: DeudaPeaje, hoy: date) -> Resultado:
    quien = " · ".join(x for x in [d.concesionaria, f"cobra {d.cobranza}" if d.cobranza else ""] if x)
    r = Resultado(AUTOPISTA, "Peaje o tarifa de autopista impaga" + (f" · {quien}" if quien else ""))
    r.normas = ["Ley de Concesiones de Obras Públicas (DS MOP 900 de 1996), arts. 42 y 43",
                "Código Civil, arts. 48, 2514, 2515 y 2518", "Código de Comercio, art. 822",
                "Ley 19.496, arts. 2 letra a), 37 y 39 B", "Ley 19.628, arts. 17 y 18"]
    inicio = d.fecha_vencimiento
    vence = sumar_anios(inicio, 5)
    r.pasos.append(
        f"La boleta venció el {fmt(inicio)}; desde ahí la deuda es exigible (CC art. 2514 inc. 2). La Ley de Concesiones "
        "permite cobrar el peaje ante el Juzgado de Policía Local (DS 900 art. 42), pero ni esa ley ni la Ley de Tránsito "
        "fijan un plazo especial de prescripción, así que rige la regla general: 5 años para la acción ordinaria, porque las "
        f"boletas de peaje no son título ejecutivo (CC art. 2515). Término inicial: {fmt(vence)}.")
    vence = _suspender(r, inicio, vence, d.suspensiones, "CC arts. 2509 N° 1 y 2520")
    en_juicio = False
    eventos = [(f, "reconocimiento") for f in d.reconocimientos] + [(f, "demanda") for f in [d.fecha_notificacion_demanda] if f]
    for fecha, ev in sorted(eventos, key=lambda x: x[0]):
        if en_juicio:
            break
        if fecha > vence:
            if ev == "reconocimiento":
                r.advertencias.append(
                    f"El pago o convenio del {fmt(fecha)} fue DESPUÉS de cumplida la prescripción ({fmt(vence)}): no la interrumpe, "
                    "pero la concesionaria podría alegar renuncia tácita (CC art. 2494). El abogado debe revisarlo.")
            else:
                r.via = "excepcion"
                r.pasos.append(f"La demanda de cobro se notificó el {fmt(fecha)}, con la acción ya prescrita: no interrumpe. "
                               "Corresponde oponer la prescripción en ese juicio ante el Juzgado de Policía Local.")
            continue
        if ev == "reconocimiento":
            vence = sumar_anios(fecha, 5)
            r.pasos.append(f"El {fmt(fecha)} pagaste una parte o firmaste un convenio: interrupción natural (CC art. 2518 inc. 2). "
                           f"El plazo vuelve a empezar: nuevo término {fmt(vence)}.")
            vence = _suspender(r, fecha, vence, d.suspensiones, "CC arts. 2509 N° 1 y 2520")
        elif d.demanda_sin_efecto:
            r.pasos.append(f"La demanda notificada el {fmt(fecha)} no interrumpió: hubo notificación ilegal, desistimiento, "
                           "abandono o sentencia absolutoria (CC arts. 2503 y 2518 inc. 3).")
        else:
            en_juicio, vence = True, None
            r.pasos.append(f"La demanda de cobro se notificó el {fmt(fecha)}, dentro de plazo: interrupción civil (CC art. 2518 "
                           "inc. 3). Mientras el juicio siga, no corre plazo.")
            r.advertencias.append("Hay un juicio de cobro de peajes en curso ante el Juzgado de Policía Local: si te condenan, el "
                                  "juez agrega una multa de 5 veces lo adeudado (DS 900 art. 42). Habla con el abogado de Kickoff.")
    r.fecha_prescripcion = vence
    if en_juicio:
        r.estado = "en_juicio"
    elif vence:
        r.fecha_secundaria = sumar_anios(vence, -1)
        r.etiqueta_secundaria = ("Argumento adicional: 4 años si se aplica el Código de Comercio (art. 822), porque el peaje es "
                                 "un acto mercantil para la concesionaria")
        r.pasos.append(f"Usamos 5 años, la lectura prudente. El abogado puede sostener que bastan 4 años (Código de Comercio "
                       f"art. 822), lo que adelantaría la fecha al {fmt(r.fecha_secundaria)}.")
    cinco = sumar_anios(d.fecha_vencimiento, 5)
    if hoy > cinco:
        r.pasos.append(f"Además, como ya pasaron 5 años desde el vencimiento ({fmt(cinco)}), esta boleta no cuenta como mora con "
                       "las concesionarias para pedir la rebaja de multas de la Ley 18.287 (DS 900 art. 43 inc. 4).")
    r.causales = [
        ("✔ considerado: " if d.reconocimientos else "") + "Si pagaste una parte, firmaste un convenio o repactaste con la "
        "autopista o con la empresa de cobranza, el plazo vuelve a empezar (CC art. 2518 inc. 2).",
        ("✔ considerado: " if d.fecha_notificacion_demanda else "") + "Si te notificaron una demanda de cobro de peajes en un "
        "Juzgado de Policía Local antes del término, la prescripción se interrumpe (CC art. 2518 inc. 3).",
        "Las llamadas, cartas o correos de la empresa de cobranza NO interrumpen la prescripción: sólo la demanda judicial "
        "notificada o tu reconocimiento de la deuda.",
        "Cada boleta tiene su propio vencimiento: revisa una por una.",
    ]
    r.advertencias.append("Las deudas con autopistas no pueden informarse en DICOM ni en otros registros comerciales (Ley "
                          "19.628 art. 17). Si aparecen, pide que se eliminen.")
    if not r.via:
        r.via = "carta"
    return r.cerrar(hoy)
