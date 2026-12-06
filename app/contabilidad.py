"""Contabilidad de partida doble: plan de cuentas, asientos automáticos desde el RCV y estados financieros.

Reglas de los asientos automáticos (por documento del Registro de Compras y Ventas):
  Venta:   Clientes (D) = neto + exento + IVA   |  Ventas (H) neto, Ventas exentas (H) exento, IVA débito fiscal (H)
  Compra:  Gasto o costo (D) neto + exento, IVA crédito fiscal (D)   |  Proveedores (H)
  Las notas de crédito vienen con montos negativos y el asiento se invierte solo.

Estados (referenciales, en pesos):
  Balance de 8 columnas (balance tributario), estado de resultados y balance general (clasificado simple).
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, object_session

from . import sobre
from .modelos import Asiento, AsientoDescuadrado, Cuenta, Documento

log = logging.getLogger("kickoffiva.contabilidad")

# código, nombre, tipo
PLAN_BASE = [
    ("1.1.01", "Caja", "activo"),
    ("1.1.02", "Banco", "activo"),
    ("1.1.03", "Clientes", "activo"),
    ("1.1.04", "IVA crédito fiscal", "activo"),
    ("1.1.05", "PPM por recuperar", "activo"),
    ("1.1.06", "Mercaderías", "activo"),
    ("1.1.07", "Anticipos al personal", "activo"),
    ("1.2.01", "Activo fijo", "activo"),
    ("1.2.02", "Depreciación acumulada", "activo"),
    ("2.1.01", "Proveedores", "pasivo"),
    ("2.1.02", "IVA débito fiscal", "pasivo"),
    ("2.1.03", "PPM por pagar", "pasivo"),
    ("2.1.04", "Impuestos por pagar", "pasivo"),
    ("2.1.05", "Remuneraciones por pagar", "pasivo"),
    ("2.1.06", "Retenciones por pagar", "pasivo"),
    ("2.1.07", "Cotizaciones previsionales por pagar", "pasivo"),
    ("2.2.01", "Préstamos de largo plazo", "pasivo"),
    ("3.1.01", "Capital", "patrimonio"),
    ("3.1.02", "Resultados acumulados", "patrimonio"),
    ("4.1.01", "Ventas", "ingreso"),
    ("4.1.02", "Ventas exentas", "ingreso"),
    ("4.2.01", "Otros ingresos", "ingreso"),
    ("5.1.01", "Costo de ventas", "gasto"),
    ("5.2.01", "Gastos generales", "gasto"),
    ("5.2.02", "Remuneraciones", "gasto"),
    ("5.2.03", "Arriendos", "gasto"),
    ("5.2.04", "Servicios básicos", "gasto"),
    ("5.2.05", "Honorarios", "gasto"),
    ("5.2.06", "Combustibles y transporte", "gasto"),
    ("5.2.07", "Leyes sociales (aportes del empleador)", "gasto"),
    ("5.3.01", "Gastos financieros", "gasto"),
    ("5.4.01", "Impuesto a la renta", "gasto"),
]
GASTO_POR_DEFECTO = "5.2.01"
CUENTAS_GASTO_COMPRA = {c for c, _, t in PLAN_BASE if t == "gasto" or c in ("1.1.06", "1.2.01")}


MAX_MESES_EN_CONSULTA = 60  # sobre esto se leen todos los asientos de la empresa y se filtra por el período de adentro
_LOTE = 500


# ---------------------------------------------------------------- huellas (para buscar sin ver el contenido)

def huella_periodo(empresa_id: int, periodo: str) -> str:
    """Huella de (empresa, período) de un asiento: columna `asientos.periodo_hash`. Contexto `asientos.periodo`."""
    return sobre.huella("asientos.periodo", empresa_id, periodo)


def huella_grupo(empresa_id: int, periodo: str, origen: str, libro: str) -> str:
    """Huella de (empresa, período, origen, libro) de un asiento: columna `asientos.grupo_hash`. Contexto
    `asientos.grupo`. `libro` es «ventas» o «compras» en los asientos del RCV y «-» en los demás."""
    return sobre.huella("asientos.grupo", empresa_id, periodo, origen, libro)


# ---------------------------------------------------------------- plan de cuentas

def _codigos(s: Session, empresa_id: int) -> set[str]:
    return set(s.scalars(select(Cuenta.codigo).where(Cuenta.empresa_id == empresa_id)))


def _cuentas(s: Session, empresa_id: int) -> dict[str, tuple[str, str]]:
    """{código: (nombre, tipo)} del plan de la empresa. Los nombres salen de su sobre, sin crear instancias."""
    filas = s.execute(select(Cuenta.codigo, Cuenta.tipo, Cuenta.sello, Cuenta.nombre_cifrado)
                      .where(Cuenta.empresa_id == empresa_id))
    return {codigo: (sobre.abrir_suelto(Cuenta, empresa_id, sello, valor).get("nombre") or "", tipo)
            for codigo, tipo, sello, valor in filas}


def asegurar_plan(s: Session, empresa_id: int) -> dict[str, str]:
    """Crea el plan base si la empresa no lo tiene. Devuelve {código: código} con todas las cuentas de la empresa:
    las líneas de un asiento guardan el código de la cuenta, no su número interno."""
    existentes = _codigos(s, empresa_id)
    nuevas = [Cuenta(empresa_id=empresa_id, codigo=codigo, tipo=tipo, nombre=nombre)
              for codigo, nombre, tipo in PLAN_BASE if codigo not in existentes]
    if nuevas:
        s.add_all(nuevas)
        s.flush()
        existentes.update(c.codigo for c in nuevas)
    return {codigo: codigo for codigo in existentes}


# ---------------------------------------------------------------- asientos

def crear_asiento(s: Session, empresa_id: int, fecha: date, glosa: str, lineas: list[tuple[str, int, int]],
                  origen: str, documento_id: int | None = None, estado: str = "confirmado", libro: str = "-",
                  *, _plan: dict[str, str] | None = None, _guardar: bool = True) -> Asiento:
    """lineas: (código de cuenta, debe, haber). Se rechaza si no cuadra o si nombra una cuenta que la empresa no
    tiene. Montos negativos cambian de lado. `libro`: «ventas» o «compras» en los asientos del RCV; «-» en los demás.
    Deja el asiento guardado (flush) y con su número interno.

    Es el único lugar que arma el sobre de un asiento (las líneas van adentro: no hay tabla de líneas).
    `_plan` y `_guardar` son internos, para quien crea muchos asientos seguidos (asientos_desde_documentos): el
    plan ya leído, para no consultarlo cada vez, y `_guardar=False` para guardarlos todos juntos al final."""
    normal: list[list] = []
    for codigo, debe, haber in lineas:
        neto = debe - haber
        if neto:
            normal.append([codigo, neto if neto > 0 else 0, -neto if neto < 0 else 0])
    if not normal:
        raise AsientoDescuadrado("El asiento no tiene montos.")
    if sum(d for _, d, _ in normal) != sum(h for _, _, h in normal):
        raise AsientoDescuadrado("El debe y el haber no cuadran.")
    conocidas = _plan if _plan is not None else _codigos(s, empresa_id)
    if any(not isinstance(codigo, str) or codigo not in conocidas for codigo, _, _ in normal):
        raise AsientoDescuadrado("El asiento nombra una cuenta que no está en el plan de la empresa.")
    periodo = f"{fecha:%Y-%m}"
    a = Asiento(empresa_id=empresa_id, documento_id=documento_id,
                periodo_hash=huella_periodo(empresa_id, periodo),
                grupo_hash=huella_grupo(empresa_id, periodo, origen, libro),
                fecha=fecha, periodo=periodo, glosa=glosa[:200], origen=origen, estado=estado, lineas=normal)
    s.add(a)
    if _guardar:
        s.flush()
    return a


def borrar_grupo(s: Session, empresa_id: int, periodo: str, origen: str, libro: str = "-") -> None:
    """Borra los asientos de un período, origen y libro de la empresa (los automáticos se rehacen completos)."""
    s.execute(delete(Asiento).where(Asiento.empresa_id == empresa_id,
                                    Asiento.grupo_hash == huella_grupo(empresa_id, periodo, origen, libro)))


def asientos_desde_documentos(s: Session, empresa_id: int, periodo: str, libro: str) -> int:
    """Rehace los asientos automáticos de un período y libro a partir de los documentos cargados."""
    from .miva.carga import huella_particion  # import tardío: miva.carga importa este módulo

    plan = asegurar_plan(s, empresa_id)
    borrar_grupo(s, empresa_id, periodo, "rcv", libro)
    s.flush()  # los documentos pendientes de la sesión quedan escritos antes de leerlos sin instancias
    primero = date(int(periodo[:4]), int(periodo[5:]), 1)
    documentos = []
    for doc_id, sello, valor in s.execute(
            select(Documento.id, Documento.sello, Documento.datos_cifrados)
            .where(Documento.empresa_id == empresa_id,
                   Documento.particion_hash == huella_particion(empresa_id, periodo, libro))
            .order_by(Documento.id)):
        d = sobre.abrir_suelto(Documento, empresa_id, sello, valor)
        if d.get("periodo") == periodo and d.get("libro") == libro:  # manda lo de adentro, no la huella
            documentos.append((doc_id, d))
    # un documento tiene a lo más un asiento: si quedó alguno fuera del grupo (datos traspasados), se va también
    ids = [doc_id for doc_id, _ in documentos]
    for i in range(0, len(ids), _LOTE):
        s.execute(delete(Asiento).where(Asiento.empresa_id == empresa_id, Asiento.documento_id.in_(ids[i:i + _LOTE]))
                  .execution_options(synchronize_session=False))
    n = 0
    for doc_id, d in documentos:
        neto, exento, iva = d.get("neto") or 0, d.get("exento") or 0, d.get("iva") or 0
        fecha = date.fromisoformat(d["fecha"]) if d.get("fecha") else None
        fecha = fecha if fecha and f"{fecha:%Y-%m}" == periodo else primero
        if libro == "ventas":
            lineas = [(plan["1.1.03"], neto + exento + iva, 0), (plan["4.1.01"], 0, neto),
                      (plan["4.1.02"], 0, exento), (plan["2.1.02"], 0, iva)]
            glosa = f"Venta DTE {d.get('tipo_dte')} N° {d.get('folio')}"
        else:
            gasto = d.get("cuenta_codigo") if d.get("cuenta_codigo") in plan else GASTO_POR_DEFECTO
            # Lo que se debe al proveedor es el total de la factura. `iva` es solo el crédito (el IVA recuperable más
            # su parte del uso común): el IVA que no se recupera (no recuperable, la parte del uso común que no da
            # crédito) y otros impuestos del total son costo de la compra (revisión de Codex de lo integrado,
            # hallazgo 9). Solo si el total es mayor y del mismo signo; si no, como antes.
            base, total = neto + exento + iva, d.get("total") or 0
            sin_credito = total - base if total * base >= 0 and abs(total) > abs(base) else 0
            lineas = [(plan[gasto], neto + exento + sin_credito, 0), (plan["1.1.04"], iva, 0),
                      (plan["2.1.01"], 0, base + sin_credito)]
            glosa = f"Compra DTE {d.get('tipo_dte')} N° {d.get('folio')}"
        if any(x or y for _, x, y in lineas):
            crear_asiento(s, empresa_id, fecha, glosa, lineas, "rcv", doc_id, libro=libro, _plan=plan, _guardar=False)
            n += 1
    s.flush()  # todos los asientos del libro en una sola pasada (se sellan y se validan aquí)
    return n


def _lineas(a, codigos=None) -> list[tuple[str, int, int]]:
    """Líneas (código, debe, haber) de un asiento, comprobadas al leer: partida doble, montos enteros no negativos
    y cada código presente en `cuentas` de la empresa. Reemplaza al disparador de la base: si algo no calza, deja
    un registro crítico (sin montos ni glosa) y lanza AsientoDescuadrado. Nunca se omite una línea.

    `a`: un Asiento, o el contenido ya abierto de su sobre (diccionario). `codigos`: los códigos del plan de la
    empresa; si no vienen y `a` es un Asiento de una sesión, se leen de la base."""
    if isinstance(a, Asiento):
        datos, asiento_id, empresa_id = a.abrir(), a.id, a.empresa_id
        if codigos is None:
            s = object_session(a)
            if s is None:
                raise ValueError("_lineas necesita los códigos del plan o un asiento de una sesión.")
            codigos = _codigos(s, a.empresa_id)
    else:
        datos, asiento_id, empresa_id = a, None, None
        if codigos is None:
            raise ValueError("_lineas necesita los códigos del plan de la empresa.")
    return _lineas_comprobadas(datos, codigos, empresa_id, asiento_id)


def _lineas_comprobadas(datos: dict, codigos, empresa_id, asiento_id) -> list[tuple[str, int, int]]:
    motivo = None
    try:
        Asiento.validar_sobre(datos)
    except AsientoDescuadrado:
        motivo = "partida_doble"
    else:
        if any(codigo not in codigos for codigo, _, _ in datos["lineas"]):
            motivo = "cuenta_inexistente"
    if motivo:
        log.critical("Asiento inválido al leer (%s): empresa %s, asiento %s", motivo, empresa_id, asiento_id)
        raise AsientoDescuadrado("Hay un asiento que no cuadra o nombra una cuenta inexistente. No se puede calcular.")
    return [(codigo, debe, haber) for codigo, debe, haber in datos["lineas"]]


# ---------------------------------------------------------------- reportes

@dataclass
class FilaBalance:
    codigo: str
    nombre: str
    tipo: str
    debe: int
    haber: int

    @property
    def deudor(self) -> int:
        return max(0, self.debe - self.haber)

    @property
    def acreedor(self) -> int:
        return max(0, self.haber - self.debe)


def _meses(desde: str, hasta: str) -> list[str] | None:
    """Períodos AAAA-MM entre `desde` y `hasta`, o None si el rango no tiene principio (balance general: «0000-00»)
    o pasa de MAX_MESES_EN_CONSULTA: en esos casos se leen todos los asientos de la empresa."""
    try:
        a1, m1, a2, m2 = int(desde[:4]), int(desde[5:7]), int(hasta[:4]), int(hasta[5:7])
    except ValueError:
        return None
    if not (1 <= m1 <= 12 and 1 <= m2 <= 12 and a1 >= 1):
        return None
    cantidad = (a2 - a1) * 12 + (m2 - m1) + 1
    if cantidad > MAX_MESES_EN_CONSULTA:
        return None
    return [f"{a1 + (m1 - 1 + i) // 12:04d}-{(m1 - 1 + i) % 12 + 1:02d}" for i in range(max(0, cantidad))]


def _asientos_abiertos(s: Session, empresa_id: int, desde: str, hasta: str):
    """Asientos de la empresa con período entre `desde` y `hasta`: (id, contenido del sobre). Lee solo el sello y el
    sobre (sin crear instancias), busca por huella de período y decide por el período de adentro."""
    q = select(Asiento.id, Asiento.sello, Asiento.datos_cifrados).where(Asiento.empresa_id == empresa_id)
    meses = _meses(desde, hasta)
    if meses is not None:
        if not meses:
            return
        q = q.where(Asiento.periodo_hash.in_([huella_periodo(empresa_id, p) for p in meses]))
    for asiento_id, sello, valor in s.execute(q):
        datos = sobre.abrir_suelto(Asiento, empresa_id, sello, valor)
        if desde <= (datos.get("periodo") or "") <= hasta:
            yield asiento_id, datos


def _movimientos(s: Session, empresa_id: int, desde: str, hasta: str) -> list[FilaBalance]:
    cuentas = _cuentas(s, empresa_id)
    sumas: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for asiento_id, datos in _asientos_abiertos(s, empresa_id, desde, hasta):
        for codigo, debe, haber in _lineas_comprobadas(datos, cuentas, empresa_id, asiento_id):
            sumas[codigo][0] += debe
            sumas[codigo][1] += haber
    return [FilaBalance(codigo, cuentas[codigo][0], cuentas[codigo][1], sumas[codigo][0], sumas[codigo][1])
            for codigo in sorted(sumas)]


def balance_ocho_columnas(s: Session, empresa_id: int, desde: str, hasta: str) -> dict:
    filas = _movimientos(s, empresa_id, desde, hasta)
    salida, tot = [], defaultdict(int)
    for f in filas:
        balance = f.tipo in ("activo", "pasivo", "patrimonio")
        r = {"codigo": f.codigo, "cuenta": f.nombre, "debe": f.debe, "haber": f.haber, "deudor": f.deudor,
             "acreedor": f.acreedor,
             "activo": f.deudor if balance else 0, "pasivo": f.acreedor if balance else 0,
             "perdida": f.deudor if not balance else 0, "ganancia": f.acreedor if not balance else 0}
        salida.append(r)
        for k in ("debe", "haber", "deudor", "acreedor", "activo", "pasivo", "perdida", "ganancia"):
            tot[k] += r[k]
    resultado = tot["ganancia"] - tot["perdida"]
    return {
        "desde": desde, "hasta": hasta, "cuentas": salida, "sumas": dict(tot), "resultado": resultado,
        # la línea de resultado cuadra el inventario con los resultados, como en el balance tributario
        "cuadra": tot["debe"] == tot["haber"] and tot["deudor"] == tot["acreedor"]
                  and tot["activo"] - tot["pasivo"] == resultado,
    }


def estado_resultados(s: Session, empresa_id: int, desde: str, hasta: str) -> dict:
    por = {f.codigo: f for f in _movimientos(s, empresa_id, desde, hasta)}
    def saldo(prefijo, acreedor=True):
        return sum((f.haber - f.debe) if acreedor else (f.debe - f.haber) for c, f in por.items() if c.startswith(prefijo))
    ingresos = saldo("4.1")
    costo = saldo("5.1", acreedor=False)
    gastos = saldo("5.2", acreedor=False)
    otros = saldo("4.2") - saldo("5.3", acreedor=False)
    antes = ingresos - costo - gastos + otros
    impuesto = saldo("5.4", acreedor=False)
    return {"desde": desde, "hasta": hasta, "ingresos": ingresos, "costoVentas": costo, "margenBruto": ingresos - costo,
            "gastosOperacion": gastos, "otrosResultados": otros, "resultadoAntesImpuesto": antes,
            "impuestoRenta": impuesto, "resultadoNeto": antes - impuesto}


def balance_general(s: Session, empresa_id: int, hasta: str) -> dict:
    """Saldos acumulados desde el inicio hasta el período indicado."""
    filas = _movimientos(s, empresa_id, "0000-00", hasta)
    def suma(tipo, deudor=True):
        return sum((f.debe - f.haber) if deudor else (f.haber - f.debe) for f in filas if f.tipo == tipo)
    activos, pasivos, patrimonio = suma("activo"), suma("pasivo", False), suma("patrimonio", False)
    resultado = sum(f.haber - f.debe for f in filas if f.tipo in ("ingreso", "gasto"))
    return {"hasta": hasta, "activos": activos, "pasivos": pasivos, "patrimonio": patrimonio,
            "resultadoEjercicio": resultado, "cuadra": activos == pasivos + patrimonio + resultado,
            "detalle": [{"codigo": f.codigo, "cuenta": f.nombre, "tipo": f.tipo, "saldo": f.debe - f.haber}
                        for f in filas if f.tipo in ("activo", "pasivo", "patrimonio")]}


def libro_diario(s: Session, empresa_id: int, periodo: str) -> list[dict]:
    cuentas = _cuentas(s, empresa_id)
    asientos = sorted(_asientos_abiertos(s, empresa_id, periodo, periodo), key=lambda x: (x[1].get("fecha") or "", x[0]))
    return [{"id": asiento_id, "fecha": datos.get("fecha"), "glosa": datos.get("glosa"), "origen": datos.get("origen"),
             "estado": datos.get("estado") or "confirmado",
             "lineas": [{"codigo": codigo, "cuenta": cuentas[codigo][0], "debe": debe, "haber": haber}
                        for codigo, debe, haber in _lineas_comprobadas(datos, cuentas, empresa_id, asiento_id)]}
            for asiento_id, datos in asientos]
