"""Reglas de negocio de remuneraciones: validación campo por campo, guardado cifrado, cálculo del mes y asiento.

Todo lo que describe a un trabajador o a su sueldo vive dentro de un sobre (app/sobre.py): la ficha en
`trabajadores`, la configuración del empleador en `remu_empresas` y, en `remuneraciones_mes`, el período, lo
variable del mes y la liquidación. En SQL solo se filtra por columnas en claro (`empresa_id`, `trabajador_id`,
`activo`) y por huellas (`rut_hash`, `periodo_hash`); lo demás se compara en Python con el sobre abierto.
Toda consulta lleva `empresa_id`."""

from __future__ import annotations

import logging
import re
from datetime import date

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import contabilidad, rut as rutmod, sobre
from ..cifrado import cifrador
from ..modelos import ConfigRemuneraciones, Empresa, RemuneracionMes, Trabajador
from . import calculo, parametros, previred

log = logging.getLogger("kickoffiva.remuneraciones")

CTX_RUT = "rut_trabajador"  # huella del RUT del trabajador por empresa (no cambia: las filas existentes la conservan)
CTX_PERIODO = "remuneraciones_mes.periodo"  # huella de (empresa, período): columna remuneraciones_mes.periodo_hash
ORIGEN = "remu"
LETRAS = re.compile(r"^[A-Za-zÁÉÍÓÚÑÜáéíóúñü' .-]+$")


class Invalido(ValueError):
    """Error de un campo: `campo` es la clave del dato para marcarlo en rojo en la pantalla."""

    def __init__(self, campo: str, mensaje: str):
        super().__init__(mensaje)
        self.campo = campo


class MesInconsistente(RuntimeError):
    """Una fila de `remuneraciones_mes` cuya huella de período no calza con el período que guarda su sobre. No se
    lee ni se pisa: se corta ahí. El mensaje nunca lleva contenido."""


# ---------------------------------------------------------------- huellas (para buscar sin ver el contenido)

def huella_periodo(empresa_id: int, periodo: str) -> str:
    """Huella de (empresa, período AAAA-MM) de un mes de remuneraciones: columna `remuneraciones_mes.periodo_hash`.
    Contexto `remuneraciones_mes.periodo`, partes `(empresa_id, periodo)`."""
    return sobre.huella(CTX_PERIODO, empresa_id, periodo)


def huella_rut(empresa_id: int, rut: str) -> str:
    """Huella del RUT (ya normalizado) de un trabajador dentro de su empresa: columna `trabajadores.rut_hash`."""
    return cifrador().indice(f"{empresa_id}|{rut}", CTX_RUT)


def _entero(d: dict, k: str, minimo: int, maximo: int, mensaje: str, defecto: int = 0) -> int:
    v = d.get(k, defecto)
    if v in ("", None):
        v = defecto
    try:
        n = int(str(v).replace(".", "").strip()) if not isinstance(v, int) else v
    except ValueError:
        raise Invalido(k, mensaje) from None
    if not minimo <= n <= maximo:
        raise Invalido(k, mensaje)
    return n


def _fecha(d: dict, k: str, obligatorio: bool, mensaje: str) -> str:
    v = (d.get(k) or "").strip()
    if not v:
        if obligatorio:
            raise Invalido(k, mensaje)
        return ""
    try:
        f = date.fromisoformat(v)
    except ValueError:
        raise Invalido(k, mensaje) from None
    if not 1950 <= f.year <= 2100:
        raise Invalido(k, mensaje)
    return f.isoformat()


def _nombre(d: dict, k: str, obligatorio: bool, mensaje: str) -> str:
    v = re.sub(r"\s+", " ", d.get(k) or "").strip()
    if not v and not obligatorio:
        return ""
    if len(v) < 2 or len(v) > 30 or not LETRAS.match(v) or not re.search(r"[A-Za-zÁÉÍÓÚÑÜáéíóúñü]", v):
        raise Invalido(k, mensaje)
    return v


def validar_ficha(d: dict, ingreso_minimo: int | None) -> dict:
    """Revisa la ficha del trabajador y la devuelve limpia. Lanza Invalido con el primer campo malo."""
    if not rutmod.valido(d.get("rut") or ""):
        raise Invalido("rut", "Este RUT no existe: revisa los números y el dígito verificador (ej: 12.345.678-5).")
    f = {"rut": rutmod.normalizar(d["rut"])}
    f["nombres"] = _nombre(d, "nombres", True, "Escribe los nombres (solo letras).")
    f["apellido_paterno"] = _nombre(d, "apellido_paterno", True, "Escribe el primer apellido (solo letras).")
    f["apellido_materno"] = _nombre(d, "apellido_materno", False, "Revisa el segundo apellido (solo letras).")
    if d.get("sexo") not in ("M", "F"):
        raise Invalido("sexo", "Elige el sexo que figura en su carnet.")
    f["sexo"] = d["sexo"]
    if str(d.get("nacionalidad", "0")) not in ("0", "1"):
        raise Invalido("nacionalidad", "Elige si es chileno o extranjero.")
    f["nacionalidad"] = str(d.get("nacionalidad", "0"))
    f["fecha_ingreso"] = _fecha(d, "fecha_ingreso", True, "Escribe la fecha en que entró a trabajar.")
    f["fecha_termino"] = _fecha(d, "fecha_termino", False, "Revisa la fecha de término.")
    if f["fecha_termino"] and f["fecha_termino"] < f["fecha_ingreso"]:
        raise Invalido("fecha_termino", "La fecha de término no puede ser anterior a la de ingreso.")
    if d.get("contrato") not in ("indefinido", "plazo_fijo", "obra"):
        raise Invalido("contrato", "Elige el tipo de contrato.")
    f["contrato"] = d["contrato"]
    if str(d.get("tipo_trabajador", "0")) not in ("0", "1", "2"):
        raise Invalido("tipo_trabajador", "Elige si está activo o pensionado.")
    f["tipo_trabajador"] = str(d.get("tipo_trabajador", "0"))
    if d.get("afp") not in previred.AFP:
        raise Invalido("afp", "Elige la AFP del trabajador.")
    f["afp"] = d["afp"]
    if d.get("salud") not in previred.SALUD:
        raise Invalido("salud", "Elige Fonasa o la isapre del trabajador.")
    f["salud"] = d["salud"]
    if f["salud"] != "07":
        if str(d.get("plan_moneda")) not in ("1", "2"):
            raise Invalido("plan_moneda", "Elige si el plan de la isapre está en UF o en pesos.")
        f["plan_moneda"] = str(d["plan_moneda"])
        try:
            monto = float(str(d.get("plan_monto") or "").replace(",", "."))
        except ValueError:
            monto = 0
        if monto <= 0 or (f["plan_moneda"] == "2" and monto > 100) or (f["plan_moneda"] == "1" and monto != int(monto)):
            raise Invalido("plan_monto", "Escribe el valor del plan: en UF con decimales (ej: 3,75) o en pesos sin puntos.")
        f["plan_monto"] = round(monto, 4) if f["plan_moneda"] == "2" else int(monto)
        fun = re.sub(r"[^0-9A-Za-z]", "", d.get("fun") or "")
        if len(fun) > 16:
            raise Invalido("fun", "El N° de contrato (FUN) tiene máximo 16 caracteres.")
        f["fun"] = fun
    if str(d.get("jornada", "1")) not in ("1", "2"):
        raise Invalido("jornada", "Elige jornada completa o parcial.")
    f["jornada"] = str(d.get("jornada", "1"))
    f["horas_semanales"] = _entero(d, "horas_semanales", 1, 45, "Escribe las horas semanales del contrato (entre 1 y 45).", 42)
    if f["jornada"] == "2" and f["horas_semanales"] > 30:
        raise Invalido("horas_semanales", "La jornada parcial es de hasta 30 horas a la semana (Código del Trabajo art. 40 bis).")
    f["sueldo_base"] = _entero(d, "sueldo_base", 1, 100_000_000, "Escribe el sueldo base mensual en pesos, sin puntos.")
    if ingreso_minimo and f["jornada"] == "1" and f["sueldo_base"] < ingreso_minimo:
        raise Invalido("sueldo_base", f"Con jornada completa el sueldo base no puede ser menor al ingreso mínimo "
                                      f"(${ingreso_minimo:,}".replace(",", ".") + ", Código del Trabajo art. 42).")
    if d.get("gratificacion", "legal") not in ("legal", "ninguna"):
        raise Invalido("gratificacion", "Elige cómo pagas la gratificación.")
    f["gratificacion"] = d.get("gratificacion", "legal")
    f["colacion"] = _entero(d, "colacion", 0, 10_000_000, "Escribe la colación en pesos (0 si no tiene).")
    f["movilizacion"] = _entero(d, "movilizacion", 0, 10_000_000, "Escribe la movilización en pesos (0 si no tiene).")
    f["cargas_simples"] = _entero(d, "cargas_simples", 0, 13, "Cargas simples: entre 0 y 13.")
    f["cargas_maternales"] = _entero(d, "cargas_maternales", 0, 1, "Cargas maternales: 0 o 1.")
    f["cargas_invalidas"] = _entero(d, "cargas_invalidas", 0, 1, "Cargas por invalidez: 0 o 1.")
    if (d.get("tramo") or "") not in ("", "A", "B", "C", "D"):
        raise Invalido("tramo", "El tramo de asignación familiar es A, B, C o D.")
    f["tramo"] = d.get("tramo") or ""
    # ---- ahorro previsional voluntario que descuenta el empleador (opcional)
    f["apv_institucion"] = str(d.get("apv_institucion") or "")
    if f["apv_institucion"] and f["apv_institucion"] not in previred.APV_INSTITUCION:
        raise Invalido("apv_institucion", "Elige la AFP donde ahorra el APV.")
    f["apv_regimen"] = f["apv_monto"] = f["apv_contrato"] = ""
    if f["apv_institucion"]:
        if d.get("apv_regimen") not in ("A", "B"):
            raise Invalido("apv_regimen", "Elige el régimen del APV: A o B (lo dice el contrato de ahorro).")
        f["apv_regimen"] = d["apv_regimen"]
        f["apv_monto"] = _entero(d, "apv_monto", 1, 50_000_000, "Escribe cuánto ahorra al mes en pesos, sin puntos.")
        contrato_apv = re.sub(r"[^0-9A-Za-z-]", "", d.get("apv_contrato") or "")
        if len(contrato_apv) > 20:
            raise Invalido("apv_contrato", "El N° de contrato del APV tiene máximo 20 caracteres.")
        f["apv_contrato"] = contrato_apv
    # ---- datos para el contrato (art. 10): opcionales para calcular sueldos, exigidos al generar el contrato
    f["fecha_nacimiento"] = _fecha(d, "fecha_nacimiento", False, "Revisa la fecha de nacimiento.")
    if f["fecha_nacimiento"] and f["fecha_nacimiento"] >= f["fecha_ingreso"]:
        raise Invalido("fecha_nacimiento", "La fecha de nacimiento debe ser anterior al ingreso.")
    for k, largo, msg in (("domicilio", 150, "El domicilio tiene máximo 150 caracteres."),
                          ("cargo", 80, "El cargo tiene máximo 80 caracteres."),
                          ("funciones", 500, "Las funciones tienen máximo 500 caracteres."),
                          ("lugar_trabajo", 150, "El lugar de trabajo tiene máximo 150 caracteres."),
                          ("distribucion_jornada", 300, "Los horarios tienen máximo 300 caracteres."),
                          ("obra", 300, "La obra o faena tiene máximo 300 caracteres."),
                          ("otros_pactos", 1000, "Los otros pactos tienen máximo 1.000 caracteres.")):
        v = re.sub(r"[\x00-\x1f\x7f]+", " ", str(d.get(k) or "")).strip()
        if len(v) > largo:
            raise Invalido(k, msg)
        f[k] = re.sub(r"\s+", " ", v)
    email = (d.get("email") or "").strip().lower()
    if email and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]{2,}", email):
        raise Invalido("email", "Revisa el correo (ej: nombre@gmail.com).")
    f["email"] = email[:160]
    if (d.get("forma_pago") or "transferencia") not in ("transferencia", "efectivo", "cheque"):
        raise Invalido("forma_pago", "Elige la forma de pago.")
    f["forma_pago"] = d.get("forma_pago") or "transferencia"
    f["profesional"] = bool(d.get("profesional"))
    return f


MAX_ITEMS = 10
NOMBRE_ITEM = re.compile(r"^[0-9A-Za-zÁÉÍÓÚÑÜáéíóúñü%°.,()/ -]+$")


def _lista(d: dict, k: str, prefijo: str, con_tipo: bool) -> list[dict]:
    """Haberes o descuentos con nombre. El campo con error es «haber_2_monto», «descuento_1_nombre», etc."""
    crudo = d.get(k) or []
    if not isinstance(crudo, list):
        raise Invalido(k, "Revisa los datos del formulario.")
    if len(crudo) > MAX_ITEMS:
        raise Invalido(f"{prefijo}_{MAX_ITEMS}_nombre", f"Máximo {MAX_ITEMS} por trabajador.")
    salida = []
    for i, x in enumerate(crudo):
        x = x if isinstance(x, dict) else {}
        nombre = re.sub(r"\s+", " ", str(x.get("nombre") or "")).strip()
        monto = x.get("monto")
        if not nombre and monto in (None, "", 0, "0"):
            continue  # fila vacía: se ignora
        if not 2 <= len(nombre) <= 40 or not NOMBRE_ITEM.match(nombre):
            raise Invalido(f"{prefijo}_{i}_nombre", "Escribe el nombre (ej: " + ("Bono de producción" if con_tipo else "Cuota sindical")
                           + "), hasta 40 letras.")
        try:
            n = monto if isinstance(monto, int) and not isinstance(monto, bool) else int(str(monto).replace(".", "").strip())
        except ValueError:
            n = 0
        if not 1 <= n <= 100_000_000:
            raise Invalido(f"{prefijo}_{i}_monto", "Escribe el monto en pesos, sin puntos.")
        item = {"nombre": nombre, "monto": n}
        if con_tipo:
            item["imponible"] = bool(x.get("imponible"))
        salida.append(item)
    return salida


def validar_mes(d: dict, periodo: str) -> dict:
    m = {"dias": _entero(d, "dias", 0, 30, "Los días trabajados van de 0 a 30.", 30)}
    try:
        he = float(str(d.get("horas_extra") or 0).replace(",", "."))
    except ValueError:
        he = -1
    if not 0 <= he <= 100:
        raise Invalido("horas_extra", "Las horas extra van de 0 a 100.")
    m["horas_extra"] = he
    m["bonos"] = _entero(d, "bonos", 0, 100_000_000, "Escribe los bonos en pesos (0 si no hay).")
    m["otros_no_imponibles"] = _entero(d, "otros_no_imponibles", 0, 100_000_000, "Escribe el monto en pesos (0 si no hay).")
    m["anticipo"] = _entero(d, "anticipo", 0, 100_000_000, "Escribe el anticipo en pesos (0 si no hubo).")
    m["credito_ccaf"] = _entero(d, "credito_ccaf", 0, 100_000_000, "Escribe la cuota del crédito de la caja en pesos (0 si no tiene).")
    m["haberes_extra"] = _lista(d, "haberes_extra", "haber", True)
    m["descuentos_extra"] = _lista(d, "descuentos_extra", "descuento", False)
    aus = d.get("ausencia") or ""
    if aus not in calculo.AUSENCIAS:
        raise Invalido("ausencia", "Elige el motivo de los días no trabajados.")
    m["ausencia"] = aus
    m["ausencia_desde"] = m["ausencia_hasta"] = ""
    m["rima"] = 0
    if aus:
        inicio, fin = f"{periodo}-01", calculo.ultimo_dia(periodo).isoformat()
        m["ausencia_desde"] = _fecha(d, "ausencia_desde", True, "Escribe desde qué día faltó.")
        m["ausencia_hasta"] = _fecha(d, "ausencia_hasta", True, "Escribe hasta qué día faltó.")
        if not inicio <= m["ausencia_desde"] <= fin:
            raise Invalido("ausencia_desde", "La fecha «desde» debe estar dentro del mes que estás pagando.")
        if m["ausencia_hasta"] < m["ausencia_desde"]:
            raise Invalido("ausencia_hasta", "La fecha «hasta» no puede ser anterior a «desde».")
        if aus == "licencia":
            m["rima"] = _entero(d, "rima", 0, 100_000_000, "Escribe la renta imponible del mes anterior a la licencia.")
    return m


# ---------------------------------------------------------------- guardado

def ficha(t: Trabajador) -> dict:
    """La ficha completa del trabajador (copia del contenido de su sobre: cambiarla no cambia nada)."""
    return t.abrir()


def trabajador_de(s: Session, empresa_id: int, trabajador_id: int, solo_activo: bool = True) -> Trabajador | None:
    """El trabajador, solo si es de esa empresa (y está vigente, salvo que se pida también a los dados de baja)."""
    q = select(Trabajador).where(Trabajador.id == trabajador_id, Trabajador.empresa_id == empresa_id)
    if solo_activo:
        q = q.where(Trabajador.activo.is_(True))
    return s.scalar(q)


def config_empresa(s: Session, empresa_id: int) -> dict:
    c = s.get(ConfigRemuneraciones, empresa_id)
    return {"mutual": "00", "tasa_mutual": None, "sucursal_mutual": "0", "ccaf": "00", **(c.abrir() if c else {})}


def guardar_config(s: Session, empresa_id: int, datos: dict) -> None:
    """Configuración del empleador para Previred (mutual, tasa, sucursal y caja): reemplaza el sobre completo."""
    c = s.get(ConfigRemuneraciones, empresa_id)
    if c is None:
        c = ConfigRemuneraciones(empresa_id=empresa_id)
        s.add(c)
    c.sellar(datos)


def guardar_trabajador(s: Session, empresa_id: int, datos: dict, trabajador_id: int | None = None) -> Trabajador:
    rut_hash = huella_rut(empresa_id, datos["rut"])
    otro = s.scalar(select(Trabajador).where(Trabajador.empresa_id == empresa_id, Trabajador.rut_hash == rut_hash))
    if otro is not None and otro.id != trabajador_id:
        if otro.activo or trabajador_id is not None:
            raise Invalido("rut", "Ya registraste un trabajador con ese RUT en esta empresa.")
        # vuelve a contratar a alguien dado de baja: se reactiva su misma ficha. Borrarla se llevaría (ON DELETE
        # CASCADE) sus liquidaciones pasadas.
        trabajador_id = otro.id
    if trabajador_id is None:
        t = Trabajador(empresa_id=empresa_id, rut_hash=rut_hash)
        s.add(t)
    else:
        t = trabajador_de(s, empresa_id, trabajador_id, solo_activo=False)
        if t is None:  # las rutas lo comprueban antes; aquí no se escribe nunca en la fila de otra empresa
            raise LookupError("El trabajador no es de esta empresa.")
        t.rut_hash, t.activo = rut_hash, True
    t.sellar(datos)  # la ficha completa va en el sobre: nada de ella queda en una columna
    s.flush()
    return t


def vigentes(s: Session, empresa_id: int, periodo: str) -> list[tuple[Trabajador, dict]]:
    """Trabajadores activos con contrato vigente en algún día del período, ordenados por apellido."""
    inicio, fin = f"{periodo}-01", calculo.ultimo_dia(periodo).isoformat()
    salida = []
    for t in s.scalars(select(Trabajador).where(Trabajador.empresa_id == empresa_id, Trabajador.activo.is_(True))):
        f = ficha(t)
        if f["fecha_ingreso"] <= fin and (not f.get("fecha_termino") or f["fecha_termino"] >= inicio):
            salida.append((t, f))
    return sorted(salida, key=lambda x: (x[1]["apellido_paterno"], x[1]["nombres"]))


def _filas_del_mes(s: Session, empresa_id: int, periodo: str) -> dict[int, RemuneracionMes]:
    """{trabajador_id: fila} de un período de la empresa, buscadas por huella. Manda lo de adentro del sobre: una
    fila cuya huella dice un período y su contenido otro no se lee ni se pisa; queda un registro crítico (solo
    números internos) y se lanza MesInconsistente."""
    filas = {}
    for m in s.scalars(select(RemuneracionMes).where(RemuneracionMes.empresa_id == empresa_id,
                                                     RemuneracionMes.periodo_hash == huella_periodo(empresa_id, periodo))):
        if m.periodo != periodo:
            log.critical("remuneraciones_mes: la huella de período no calza con el sobre (empresa %s, fila %s)",
                         empresa_id, m.id)
            raise MesInconsistente("Un mes de remuneraciones guardado no calza con su período.")
        filas[m.trabajador_id] = m
    return filas


def meses_guardados(s: Session, empresa_id: int, periodo: str) -> dict[int, dict]:
    """{trabajador_id: {"periodo", "mes", "liquidacion"}} de un período de la empresa (copias del contenido)."""
    return {trabajador_id: m.abrir() for trabajador_id, m in _filas_del_mes(s, empresa_id, periodo).items()}


def _periodo_anterior(p: str) -> str:
    a, m = int(p[:4]), int(p[5:])
    return f"{a - 1}-12" if m == 1 else f"{a}-{m - 1:02d}"


def mes_por_defecto(s: Session, empresa_id: int, trabajador_id: int, f: dict, periodo: str,
                    anteriores: dict[int, dict] | None = None) -> dict:
    """Días sugeridos según ingreso o término dentro del mes; RIMA desde la liquidación del mes anterior.
    `anteriores`: los meses guardados del período anterior (meses_guardados), si quien llama ya los leyó; así una
    empresa con muchos trabajadores no vuelve a leer el mes anterior por cada uno."""
    inicio, fin = date(int(periodo[:4]), int(periodo[5:]), 1), calculo.ultimo_dia(periodo)
    desde = max(inicio, date.fromisoformat(f["fecha_ingreso"]))
    hasta = min(fin, date.fromisoformat(f["fecha_termino"])) if f.get("fecha_termino") else fin
    dias = 30 if (desde == inicio and hasta == fin) else min(30, max(0, (hasta - desde).days + 1))
    if anteriores is None:
        anteriores = meses_guardados(s, empresa_id, _periodo_anterior(periodo))
    anterior = anteriores.get(trabajador_id)
    rima = anterior["liquidacion"]["imponible"] if anterior and anterior.get("liquidacion") else 0
    # los haberes y descuentos con nombre se repiten del mes anterior (bono fijo, cuota sindical, préstamo en cuotas)
    previo = anterior["mes"] if anterior else {}
    return {"dias": dias, "horas_extra": 0, "bonos": 0, "otros_no_imponibles": 0, "anticipo": 0, "ausencia": "",
            "ausencia_desde": "", "ausencia_hasta": "", "rima": rima, "credito_ccaf": previo.get("credito_ccaf", 0),
            "haberes_extra": previo.get("haberes_extra", []), "descuentos_extra": previo.get("descuentos_extra", [])}


def _turno(s: Session, empresa_id: int) -> None:
    """Un cálculo de sueldos a la vez por empresa: toma la fila de la empresa hasta que termine la transacción
    (PostgreSQL: FOR NO KEY UPDATE, que no estorba a quien inserta filas de esa empresa; SQLite no lo necesita).
    Sin esto, dos cálculos simultáneos del mismo mes para trabajadores distintos no se ven entre sí: cada uno borra
    el asiento anterior y crea el suyo, y el mes queda con dos asientos. Con el turno, el segundo lee lo que dejó
    el primero y rehace un solo asiento con todos."""
    s.execute(select(Empresa.id).where(Empresa.id == empresa_id).with_for_update(key_share=True))


def calcular_mes(s: Session, empresa_id: int, periodo: str, entradas: dict[int, dict]) -> dict:
    """Valida lo variable de cada trabajador, calcula su liquidación, guarda todo cifrado y rehace el asiento."""
    _turno(s, empresa_id)
    p = parametros.obtener(s, periodo)
    emp = config_empresa(s, empresa_id)
    periodo_hash = huella_periodo(empresa_id, periodo)
    filas = _filas_del_mes(s, empresa_id, periodo)  # una fila por (trabajador, período): se actualiza, no se duplica
    for t, f in vigentes(s, empresa_id, periodo):
        crudo = entradas.get(t.id)
        if crudo is None:
            continue
        try:
            mes = validar_mes(crudo, periodo)
        except Invalido as e:
            e.trabajador_id = t.id
            raise
        liq = calculo.liquidar(f, mes, p, emp, periodo)
        if mes["dias"] == 0 and not liq.movimientos:
            e = Invalido("ausencia", "Si no trabajó ningún día, indica el motivo (licencia, permiso o ausentismo).")
            e.trabajador_id = t.id
            raise e
        # CT art. 58 inc. 4: los descuentos pactados (y los préstamos) no pueden pasar del 45 % de la remuneración total
        voluntarios = liq.credito_ccaf + liq.otros_descuentos
        remuneracion_total = liq.total_haberes - liq.asignacion_familiar
        if voluntarios and voluntarios > remuneracion_total * 45 / 100:
            campo = f"descuento_{len(mes['descuentos_extra']) - 1}_monto" if mes["descuentos_extra"] else "credito_ccaf"
            e = Invalido(campo, "Los descuentos pactados y créditos suman más del 45 % del sueldo del mes "
                                f"(máximo {calculo.r(remuneracion_total * 0.45):,}".replace(",", ".")
                         + " pesos; Código del Trabajo art. 58).")
            e.trabajador_id = t.id
            raise e
        if liq.liquido < 0:
            campo = "anticipo" if mes["anticipo"] else ("descuento_0_monto" if mes["descuentos_extra"] else "anticipo")
            e = Invalido(campo, "Los descuentos son mayores que lo que le corresponde recibir este mes.")
            e.trabajador_id = t.id
            raise e
        fila = filas.get(t.id)
        if fila is None:
            fila = RemuneracionMes(empresa_id=empresa_id, trabajador_id=t.id, periodo_hash=periodo_hash)
            s.add(fila)
        fila.sellar({"periodo": periodo, "mes": mes, "liquidacion": liq.a_dict()})
    s.flush()
    asiento_del_mes(s, empresa_id, periodo)
    return resumen(s, empresa_id, periodo)


def liquidaciones(s: Session, empresa_id: int, periodo: str) -> list[tuple[Trabajador, dict, dict]]:
    """Liquidaciones guardadas del mes, también las de quien después se dio de baja: un mes ya calculado (y pagado)
    no cambia porque la ficha deje de estar activa. Ordenadas por apellido."""
    guardados = meses_guardados(s, empresa_id, periodo)
    if not guardados:
        return []
    filas = s.scalars(select(Trabajador).where(Trabajador.empresa_id == empresa_id, Trabajador.id.in_(list(guardados))))
    salida = [(t, ficha(t), guardados[t.id]["liquidacion"]) for t in filas]
    return sorted(salida, key=lambda x: (x[1]["apellido_paterno"], x[1]["nombres"]))


TOTALES = ("total_haberes", "imponible", "afp_trabajador", "salud_legal", "salud_adicional", "cesantia_trabajador",
           "impuesto_unico", "anticipo", "liquido", "costo_empleador", "asignacion_familiar", "total_previred",
           "otros_descuentos", "apv", "credito_ccaf")


def totales(items) -> dict:
    return {k: sum(l.get(k, 0) for _, _, l in items) for k in TOTALES}


def resumen(s: Session, empresa_id: int, periodo: str) -> dict:
    items = liquidaciones(s, empresa_id, periodo)
    tot = totales(items)
    return {"periodo": periodo, "trabajadores": len(items), "totales": tot}


def asiento_del_mes(s: Session, empresa_id: int, periodo: str) -> None:
    """Asiento de remuneraciones del mes (se rehace cada vez que se recalcula):
      Remuneraciones (D) haberes sin asignación familiar · Leyes sociales (D) aportes del empleador
      Cotizaciones por pagar (H) lo que se paga en Previred (incluye APV y crédito de la caja)
      Retenciones (H) impuesto único (va al F29) y descuentos pactados por escrito
      Anticipos al personal (H) · Remuneraciones por pagar (H) líquido a pagar.
    La asignación familiar la paga el empleador al trabajador y la descuenta de las cotizaciones."""
    contabilidad.borrar_grupo(s, empresa_id, periodo, ORIGEN)  # por huella de grupo (empresa, período, origen, «-»)
    items = liquidaciones(s, empresa_id, periodo)
    if not items:
        return
    t = totales(items)
    gasto = t["total_haberes"] - t["asignacion_familiar"]
    plan = contabilidad.asegurar_plan(s, empresa_id)
    # los descuentos pactados (cuota sindical, préstamos, seguros) quedan retenidos hasta pagarlos a quien corresponda
    lineas = [(plan["5.2.02"], gasto, 0), (plan["5.2.07"], t["costo_empleador"], 0),
              (plan["2.1.07"], 0, t["total_previred"]), (plan["2.1.06"], 0, t["impuesto_unico"] + t["otros_descuentos"]),
              (plan["1.1.07"], 0, t["anticipo"]), (plan["2.1.05"], 0, t["liquido"])]
    if not any(debe or haber for _, debe, haber in lineas):
        return  # mes sin montos (todos con permiso sin goce el mes entero): no hay nada que contabilizar
    contabilidad.crear_asiento(s, empresa_id, calculo.ultimo_dia(periodo), f"Remuneraciones {periodo[5:]}-{periodo[:4]}",
                               lineas, ORIGEN)


def borrar_empresas(s: Session, ids: list[int]) -> None:
    s.execute(delete(RemuneracionMes).where(RemuneracionMes.empresa_id.in_(ids)))
    s.execute(delete(Trabajador).where(Trabajador.empresa_id.in_(ids)))
    s.execute(delete(ConfigRemuneraciones).where(ConfigRemuneraciones.empresa_id.in_(ids)))
