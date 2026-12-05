"""Traspaso de los datos que ya existen al formato de sobres v2 («cifrado total»). No es una migración: usa las
llaves, así que corre con la cuenta de la aplicación (nunca con la del migrador) y solo sobre una base que ya
tiene aplicada la migración 0014.

    python -m app.admin cifrado-total ejecutar     llena sello, sobres v2 y huellas; no borra nada antiguo; se repite
    python -m app.admin cifrado-total verificar    compara fila por fila lo nuevo con lo antiguo; error si algo difiere
    python -m app.admin cifrado-total limpiar      vacía lo antiguo y borra lineas_asiento (antes vuelve a verificar)
    python -m app.admin cifrado-total revertir     deja la base como recién aplicada la 0014 (solo antes de la 0015)

Reglas:
- Lo antiguo se lee y se escribe con tablas reflejadas desde la base, no con los modelos (los modelos ya no conocen
  esas columnas). Lo que se sella pasa por `sobre.sellar_suelto`, así que aplica la validación de cada modelo.
- Lotes de 500 filas por llave primaria, una transacción por lote. Todo se puede repetir.
- Antes de «limpiar», lo antiguo manda: si una fila ya tiene sobre y sus columnas antiguas dicen otra cosa, se
  vuelve a sellar desde lo antiguo.
- Las columnas que ya venían cifradas (v1) no se convierten a ciegas: en la misma transacción se copia el valor v1
  a su columna de resguardo (`*_v1`), se escribe el v2 y se vuelve a abrir para compararlo.
- Una fila que no se puede convertir (su v1 no abre, su asiento no cuadra) no se salta en silencio: se cuenta por
  tabla, queda intacta, la orden termina con error y «limpiar» queda bloqueado.
- Nada de lo que se imprime o se audita trae contenido: solo nombres de tabla y de campo, números internos de fila
  y conteos.
"""

from __future__ import annotations

import json
import time
import warnings
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal

import sqlalchemy as sa

from . import cifrado, modelos, sobre  # noqa: F401 - `modelos` deja completo sobre.REGISTRO
from .seguridad import detalle_auditoria
from .supresiones import actor_ejecucion

LOTE = 500
MUESTRA_LLAVES = 20  # filas por tabla con que se comprueba, antes de escribir, que las llaves son las de esta base
MAX_FILAS_LISTADAS = 10  # números internos que se nombran por tabla cuando algo difiere
CONTEXTO_CONTRAPARTE = "documentos.contraparte"  # contexto v1 de documentos.contraparte_cifrada
ORIGENES_DOCUMENTO = ("sii", "rcv_csv", "migrado")

# Frases que el programa antiguo guardaba en sincronizaciones_sii.mensaje, con su clave (las mismas de la 0014:
# una prueba lo comprueba). Sirven para volver a traducir si el programa antiguo corrió otra vez, y para reponer el
# texto al revertir.
FRASES_ANTIGUAS = {
    "pendiente": "Estamos trayendo tus datos del SII. Toma un par de minutos.",
    "sin_conector": "Recibimos tu conexión. Estamos activando la lectura automática de tu empresa: no tienes que "
                    "hacer nada.",
    "por_verificar": "Recibimos tu aviso. Antes de leer tus datos con el mandato confirmamos contigo que la empresa "
                     "es tuya; te contactamos por WhatsApp. Si prefieres, conéctate con tu clave del SII.",
    "clave_invalida": "El SII no aceptó tu clave. Si la cambiaste, escríbela de nuevo.",
    "sin_permiso": "Aún no vemos tu autorización en el SII, o venció. Revisa que Kickoff aparezca como tu Mandatario "
                   "Digital.",
    "sii_caido": "El SII no respondió. Lo intentamos de nuevo solos más tarde.",
    "archivo_raro": "El SII entregó un archivo que no pudimos leer. Ya estamos revisando.",
    "interno": "Tuvimos un problema al traer tus datos. Ya estamos revisando.",
}
_CLAVE_DE_FRASE = {frase: clave for clave, frase in FRASES_ANTIGUAS.items()}


class ErrorTraspaso(RuntimeError):
    """La orden no puede seguir. El mensaje no trae contenido de ninguna fila."""


class _FilaMala(Exception):
    """Una fila que no se puede convertir. `motivo` es un código corto, nunca contenido."""

    def __init__(self, motivo: str):
        super().__init__(motivo)
        self.motivo = motivo


# ---------------------------------------------------------------- qué trae cada tabla

@dataclass(frozen=True)
class Esp:
    """Lo antiguo de una tabla con sobre.
    claros: columnas antiguas en claro que entran al sobre con su mismo nombre.
    en_v1: de esas, las que además ya venían dentro del JSON v1 (no se quitan al rehacer el v1).
    contexto: contexto del formato antiguo, si la columna del sobre ya existía cifrada (v1).
    resguardo: columna que guarda el valor v1 original mientras dura el traspaso.
    marcadoras: columnas antiguas que dicen si la fila «tiene lo antiguo» (basta una con valor). Son las que el
        programa antiguo siempre llenaba (eran obligatorias); en feedback_chat, la única que hay.
    otras: columnas antiguas que no entran tal cual, pero también se vacían.
    huellas: columnas de huella nuevas."""

    tabla: str
    pk: str = "id"
    claros: tuple[str, ...] = ()
    en_v1: tuple[str, ...] = ()
    contexto: str | None = None
    resguardo: str | None = None
    marcadoras: tuple[str, ...] = ()
    otras: tuple[str, ...] = ()
    huellas: tuple[str, ...] = ()

    @property
    def modelo(self) -> type:
        return _MODELOS[self.tabla]

    @property
    def sobre(self) -> str:
        return self.modelo.__sobre__

    @property
    def antiguas(self) -> tuple[str, ...]:
        """Todas las columnas que «limpiar» deja vacías (sin el resguardo)."""
        return tuple(dict.fromkeys((*self.claros, *self.otras)))

    @property
    def agregados(self) -> frozenset[str]:
        """Claves que el traspaso agregó al JSON v1 (salen al rehacer el v1)."""
        return frozenset(self.claros) - frozenset(self.en_v1)


_MODELOS = {m.__tablename__: m for m in sobre.REGISTRO}

ESPECIFICACIONES: tuple[Esp, ...] = (
    Esp("usuarios", claros=("rol", "password_hash"), contexto="usuarios.datos", resguardo="datos_v1",
        marcadoras=("password_hash",)),
    Esp("empresas", claros=("tasa_ppm",), contexto="empresas.datos", resguardo="datos_v1", marcadoras=("tasa_ppm",)),
    Esp("sincronizaciones_sii", claros=("documentos", "huellas", "alertas", "situacion"),
        marcadoras=("documentos", "huellas"), otras=("mensaje",)),
    Esp("documentos", claros=("periodo", "libro", "tipo_dte", "folio", "fecha", "exento", "neto", "iva", "total",
                              "cuenta_codigo"),
        marcadoras=("periodo", "libro", "tipo_dte", "folio", "contraparte_cifrada", "exento", "neto", "iva", "total"),
        otras=("contraparte_cifrada",), huellas=("particion_hash",)),
    Esp("cuentas", claros=("nombre",), marcadoras=("nombre",)),
    Esp("asientos", claros=("fecha", "periodo", "glosa", "origen", "estado"),
        marcadoras=("fecha", "periodo", "glosa", "origen", "estado"), huellas=("periodo_hash", "grupo_hash")),
    Esp("remu_empresas", pk="empresa_id", marcadoras=("datos",), otras=("datos",)),
    Esp("trabajadores", contexto="trabajadores.datos", resguardo="datos_v1"),
    Esp("remuneraciones_mes", claros=("periodo",), contexto="remuneraciones_mes.datos", resguardo="datos_v1",
        marcadoras=("periodo",), huellas=("periodo_hash",)),
    Esp("diagnosticos_prescripcion", claros=("categoria", "total", "prescritas"), en_v1=("categoria",),
        contexto="prescripcion.datos", resguardo="datos_v1", marcadoras=("categoria", "total", "prescritas")),
    Esp("causas_prescripcion", claros=("categoria", "documento", "plazo", "plazo_motivo", "urgente", "pauta",
                                       "historial", "presentada"),
        contexto="prescripcion.causa", resguardo="datos_v1",
        marcadoras=("categoria", "documento", "plazo_motivo", "urgente", "pauta", "historial")),
    Esp("firmas", claros=("region", "revisar_caso", "noticias", "ref"), contexto="firmas.datos", resguardo="datos_v1",
        marcadoras=("region", "revisar_caso", "noticias")),
    Esp("contactos", contexto="contactos.datos", resguardo="datos_v1", marcadoras=("categoria",),
        otras=("categoria", "urgencia")),
    Esp("conversaciones", contexto="conversaciones.historial", resguardo="historial_v1"),
    # motivo es opcional: sin comentario la fila no trae nada antiguo y se sella un sobre vacío
    Esp("feedback_chat", claros=("motivo",), marcadoras=("motivo",)),
)
_POR_TABLA = {e.tabla: e for e in ESPECIFICACIONES}
# Tablas cuyas páginas y estadísticas quedan con restos después de «limpiar» y de la 0015 (las usa «compactar»)
TABLAS_TOCADAS: tuple[str, ...] = (*_POR_TABLA, "lineas_asiento", "sesiones")


# ---------------------------------------------------------------- resultado de una orden

@dataclass
class Resultado:
    orden: str
    ok: bool = True
    tablas: dict[str, Counter] = field(default_factory=dict)
    segundos: dict[str, float] = field(default_factory=dict)
    notas: list[str] = field(default_factory=list)  # información, sin contenido de filas
    problemas: list[str] = field(default_factory=list)  # lo que hace terminar con error

    def cuenta(self, tabla: str) -> Counter:
        return self.tablas.setdefault(tabla, Counter())

    def problema(self, texto: str) -> None:
        self.ok = False
        self.problemas.append(texto)

    def total(self, clave: str) -> int:
        return sum(c[clave] for c in self.tablas.values())

    def lineas(self) -> list[str]:
        """Texto para la persona que corre la orden. Solo conteos, tiempos y nombres del esquema."""
        salida = [f"cifrado-total {self.orden}:"]
        for tabla, c in self.tablas.items():
            partes = ", ".join(f"{k}={v}" for k, v in c.items() if v or k == "filas")
            seg = f" ({self.segundos[tabla]:.2f} s)" if tabla in self.segundos else ""
            salida.append(f"  {tabla}: {partes or 'sin filas'}{seg}")
        if self.segundos:
            salida.append(f"  tiempo total: {sum(self.segundos.values()):.2f} s")
        salida += [f"  {n}" for n in self.notas]
        salida += [f"  PROBLEMA: {p}" for p in self.problemas]
        salida.append(f"cifrado-total {self.orden}: " + ("terminó bien." if self.ok else "TERMINÓ CON ERROR."))
        return salida


# ---------------------------------------------------------------- utilidades

def _motor(motor):
    if motor is not None:
        return motor
    from .db import motor as motor_de_la_app

    return motor_de_la_app()


def _reflejar(motor) -> dict[str, sa.Table]:
    """Las tablas tal como están hoy en la base (con las columnas antiguas, que los modelos ya no conocen)."""
    meta = sa.MetaData()
    with warnings.catch_warnings():
        # Al reflejar una restricción CHECK «NOT VALID» de PostgreSQL (las deja la 0014), SQLAlchemy avisa que no
        # reconoce un argumento suyo. No afecta a las columnas, que es lo único que se usa aquí.
        warnings.filterwarnings("ignore", message="Can't validate argument 'dialect_options'", category=sa.exc.SAWarning)
        meta.reflect(bind=motor)
    return dict(meta.tables)


def fase(T: dict[str, sa.Table]) -> str:
    """«anterior» (sin la 0014), «traspaso» (0014 aplicada, 0015 no) o «contraida» (0015 aplicada)."""
    if "llaves_testigo" not in T or "usuarios" not in T or "sello" not in T["usuarios"].c:
        return "anterior"
    if "lineas_asiento" in T and "datos_v1" in T["usuarios"].c:
        return "traspaso"
    return "contraida"


def _exigir_traspaso(T: dict[str, sa.Table], orden: str) -> None:
    f = fase(T)
    if f == "anterior":
        # No «admin migrar»: sube hasta la 0015, que con datos antiguos se niega y deja la base donde estaba
        raise ErrorTraspaso(f"«{orden}» necesita la migración 0014 aplicada («python -m alembic upgrade 0014» con la "
                            "cuenta del migrador). Esta base todavía no la tiene.")
    if f == "contraida":
        raise ErrorTraspaso(f"«{orden}» ya no corresponde: la base tiene aplicada la 0015 (las columnas antiguas "
                            "no existen). Después de la 0015 solo queda restaurar un respaldo.")


def _es_v2(valor) -> bool:
    """Forma de un sobre v2: la misma condición que la CHECK de la 0015 (formato, largo mínimo y largo rellenado)."""
    return sobre.forma_de_sobre(valor)


def _sello_vale(valor) -> bool:
    return isinstance(valor, str) and sobre.FORMATO_SELLO.fullmatch(valor) is not None


def _a_json(valor):
    if isinstance(valor, date):
        return valor.isoformat()
    if isinstance(valor, Decimal):
        return str(valor)
    raise TypeError(type(valor).__name__)


def _json(valor):
    """El valor tal como queda dentro de un sobre (fechas en ISO, decimales como texto)."""
    return json.loads(json.dumps(valor, ensure_ascii=False, allow_nan=False, default=_a_json))


def _sin_vacios(d: dict) -> dict:
    return {k: v for k, v in d.items() if v is not None}


def _dueno(esp: Esp, fila) -> int | None:
    return None if esp.modelo.__dueno__ is None else fila[esp.modelo.__dueno__[1]]


def _abrir_v1(texto, contexto: str) -> dict:
    """Lee un valor del formato antiguo con las funciones antiguas. Vacío o texto vacío = {}."""
    if texto is None or texto == "":
        return {}
    try:
        d = cifrado.cifrador().descifrar_json(texto, contexto)
    except Exception:  # noqa: BLE001 - llave, contexto, formato o contenido: nunca se copia el mensaje
        raise _FilaMala("v1_no_abre") from None
    if not isinstance(d, dict):
        raise _FilaMala("v1_no_es_diccionario")
    return d


def _fila_id(esp: Esp, fila) -> int | None:
    """El id de la fila para los modelos cuyo sobre lo lleva adentro (`__atar_id__`: usuarios); None en los demás."""
    return fila[esp.pk] if esp.modelo.__atar_id__ else None


def _abrir_v2(esp: Esp, fila, valor) -> dict:
    try:
        # En usuarios el sobre tiene que llevar el id de ESTA fila: uno sin id o de otra fila cuenta como que no abre
        return sobre.abrir_suelto(esp.modelo, _dueno(esp, fila), fila["sello"], valor, fila_id=_fila_id(esp, fila))
    except Exception:  # noqa: BLE001 - sobre de otra fila, alterado, llave que no está: sin detalle
        raise _FilaMala("v2_no_abre") from None


def _resguardo(esp: Esp, fila):
    return fila.get(esp.resguardo) if esp.resguardo else None


def _tiene_antiguo(esp: Esp, fila) -> bool:
    """¿La fila conserva lo que escribió el programa antiguo? (si no: ya se limpió, o la creó el programa nuevo)"""
    if esp.contexto and (_resguardo(esp, fila) is not None or not _es_v2(fila[esp.sobre])):
        return True
    return any(fila.get(m) is not None for m in esp.marcadoras)


def _restos_antiguos(esp: Esp, fila) -> bool:
    """¿Queda algún valor en una columna antigua? (más amplio que _tiene_antiguo: incluye las opcionales)"""
    return _resguardo(esp, fila) is not None or any(fila.get(c) is not None for c in esp.antiguas)


def _categoria_contacto(datos: dict) -> str:
    """Como la calculaba el programa antiguo al guardar un contacto (kiko/registro.py)."""
    return str(datos.get("interes") or datos.get("motivo") or "otro")[:40]


class _Auxiliar:
    """Lo que hace falta de otras tablas para un lote de asientos: sus líneas, los códigos de cuenta y el libro
    del documento enlazado."""

    def __init__(self, con, T, filas):
        self.lineas_de: dict[int, list] = defaultdict(list)
        self.codigos: dict[int, str] = {}
        self.documentos: dict[int, object] = {}
        ids = [f["id"] for f in filas]
        if not ids:
            return
        if "lineas_asiento" in T:
            L = T["lineas_asiento"]
            for l in con.execute(sa.select(L.c.asiento_id, L.c.cuenta_id, L.c.debe, L.c.haber)
                                 .where(L.c.asiento_id.in_(ids)).order_by(L.c.asiento_id, L.c.id)):
                self.lineas_de[l.asiento_id].append(l)
            cuentas = {l.cuenta_id for ls in self.lineas_de.values() for l in ls}
            if cuentas:
                C = T["cuentas"]
                self.codigos = dict(con.execute(sa.select(C.c.id, C.c.codigo).where(C.c.id.in_(cuentas))).all())
        docs = {f["documento_id"] for f in filas if f.get("documento_id") is not None}
        if docs:
            D = T["documentos"]
            cols = [D.c.id, D.c.empresa_id, D.c.sello, D.c.datos_cifrados]
            if "libro" in D.c:
                cols.append(D.c.libro)
            self.documentos = {d["id"]: d for d in con.execute(sa.select(*cols).where(D.c.id.in_(docs))).mappings()}

    def tiene_lineas(self, fila) -> bool:
        return bool(self.lineas_de.get(fila["id"]))

    def lineas(self, fila) -> list[list]:
        salida = []
        for l in self.lineas_de.get(fila["id"], ()):
            codigo = self.codigos.get(l.cuenta_id)
            if codigo is None:
                raise _FilaMala("linea_sin_cuenta")
            salida.append([codigo, l.debe, l.haber])
        return salida

    def libro(self, fila, contenido: dict) -> str:
        """Libro del grupo del asiento: solo los de origen «rcv» tienen libro; sale del documento enlazado y, si
        no hay, del comienzo de la glosa (la misma regla con que el programa antiguo los reemplazaba)."""
        if contenido.get("origen") != "rcv":
            return "-"
        doc = self.documentos.get(fila.get("documento_id"))
        if doc is not None:
            libro = doc.get("libro")
            if libro is None and _es_v2(doc["datos_cifrados"]) and doc["sello"]:
                try:
                    libro = sobre.abrir_suelto(_MODELOS["documentos"], doc["empresa_id"], doc["sello"],
                                               doc["datos_cifrados"]).get("libro")
                except Exception:  # noqa: BLE001
                    libro = None
            if libro in ("ventas", "compras"):
                return libro
        glosa = contenido.get("glosa") or ""
        return "ventas" if glosa.startswith("Venta") else "compras" if glosa.startswith("Compra") else "-"


def _dictado(esp: Esp, fila, aux: _Auxiliar | None) -> dict:
    """Lo que el sobre debe decir según lo antiguo de la fila (valores de Python; None = sin valor)."""
    d: dict = {}
    if esp.contexto:
        r = _resguardo(esp, fila)
        if r is not None:
            d = dict(_abrir_v1(r, esp.contexto))
        elif not _es_v2(fila[esp.sobre]):
            d = dict(_abrir_v1(fila[esp.sobre], esp.contexto))
        else:  # ya no hay v1: la parte que venía cifrada es la que dice el sobre
            d = {k: v for k, v in _abrir_v2(esp, fila, fila[esp.sobre]).items() if k not in esp.agregados}
    elif esp.tabla == "remu_empresas":
        datos = fila.get("datos")
        if not isinstance(datos, dict):
            raise _FilaMala("datos_no_es_diccionario")
        d = dict(datos)
    for k in esp.claros:
        v = fila.get(k)
        if v is not None:
            d[k] = v
    if esp.tabla == "documentos":
        for k, v in _abrir_v1(fila.get("contraparte_cifrada"), CONTEXTO_CONTRAPARTE).items():
            d.setdefault(k, v)  # rut y razon_social
    elif esp.tabla == "asientos":
        d["lineas"] = aux.lineas(fila)
    elif esp.tabla == "sincronizaciones_sii":
        d["verificado"] = fila.get("mandatario_verificado") is not None
    return d


def _huellas(esp: Esp, fila, contenido: dict, aux: _Auxiliar | None) -> dict[str, str]:
    e = fila.get("empresa_id")
    try:
        if esp.tabla == "documentos":
            return {"particion_hash": sobre.huella("documentos.particion", e, contenido.get("periodo"),
                                                   contenido.get("libro"))}
        if esp.tabla == "asientos":
            p = contenido.get("periodo")
            return {"periodo_hash": sobre.huella("asientos.periodo", e, p),
                    "grupo_hash": sobre.huella("asientos.grupo", e, p, contenido.get("origen"),
                                               aux.libro(fila, contenido))}
        if esp.tabla == "remuneraciones_mes":
            return {"periodo_hash": sobre.huella("remuneraciones_mes.periodo", e, contenido.get("periodo"))}
    except ValueError:  # falta el período, el libro o el origen
        raise _FilaMala("sin_dato_para_la_huella") from None
    return {}


def _diferencias(esp: Esp, dictado: dict, actual: dict, solo_lo_dictado: bool = False) -> list[str]:
    """Nombres de los campos en que el sobre no dice lo que dicta lo antiguo. Sin valor = ausente. Con
    `solo_lo_dictado` no se exige que el sobre no traiga nada más."""
    a, b = _sin_vacios(_json(dictado)), _sin_vacios(actual)
    difs = []
    for k in sorted(a if solo_lo_dictado else set(a) | set(b)):
        x, y = a.get(k), b.get(k)
        if x == y and type(x) is type(y):
            continue
        campo = esp.modelo.__campos__.get(k)
        if campo is not None and campo.tipo is Decimal and x is not None and y is not None:
            try:
                if Decimal(str(x)) == Decimal(str(y)):
                    continue
            except ArithmeticError:
                pass
        if x == y and {type(x), type(y)} <= {int, float}:
            continue
        difs.append(k)
    return difs


def _sellar(esp: Esp, fila, sello: str, contenido: dict) -> str:
    try:
        return sobre.sellar_suelto(esp.modelo, _dueno(esp, fila), sello, _sin_vacios(contenido),
                                   fila_id=_fila_id(esp, fila))
    except Exception:  # noqa: BLE001 - validación del modelo (asiento que no cuadra), dueño vacío, valor no JSON
        raise _FilaMala("no_valida") from None


def _por_lotes(motor, t: sa.Table, pk: str, lote: int, trabajo, bloquear: bool, condicion=None,
               tope: int | None = None) -> int:
    """Recorre la tabla por llave primaria y llama `trabajo(conexión, filas)` una vez por lote, cada uno en su
    propia transacción: si `trabajo` lanza, ese lote se deshace entero y la excepción sigue. En PostgreSQL las filas
    del lote quedan tomadas hasta confirmar (FOR UPDATE). Devuelve cuántos lotes hizo; `tope` corta antes."""
    ultimo, hechos = None, 0
    while tope is None or hechos < tope:
        with motor.begin() as con:
            q = sa.select(t).order_by(t.c[pk]).limit(lote)
            if ultimo is not None:
                q = q.where(t.c[pk] > ultimo)
            if condicion is not None:
                q = q.where(condicion)
            if bloquear:
                q = q.with_for_update()
            filas = con.execute(q).mappings().all()
            if not filas:
                break
            trabajo(con, filas)
        ultimo, hechos = filas[-1][pk], hechos + 1
    return hechos


def _auditar(motor, T, evento: str, **conteos) -> None:
    """Evento de auditoría con conteos por tabla (catálogo de seguridad.detalle_auditoria)."""
    detalle = detalle_auditoria(evento, **conteos)
    with motor.begin() as con:
        con.execute(T["auditoria"].insert().values(
            evento=evento, actor=actor_ejecucion("consola"), detalle=detalle,
            creado=datetime.now(timezone.utc)))


def _nombrar(lista: list, total: int) -> str:
    return ", ".join(str(x) for x in lista) + (" …" if total > len(lista) else "")


# ---------------------------------------------------------------- antes de escribir: ¿son las llaves de esta base?

def _comprobar_llaves(motor, T) -> None:
    """Con la tabla testigo todavía vacía, cualquier llave de 32 bytes pasa la autoprueba. Antes de escribir nada se
    comprueba contra los datos que ya existen: la llave de datos tiene que abrir valores antiguos y la de huellas
    tiene que reproducir huellas guardadas. Si no, no se toca nada."""
    c = cifrado.cifrador()
    abren = no_abren = calzan = no_calzan = 0
    huella_de = {"usuarios": ("email_hash", "email", "email"), "empresas": ("rut_hash", "rut", "rut_empresa"),
                 "firmas": ("rut_hash", "rut", "rut")}
    with motor.connect() as con:
        for esp in ESPECIFICACIONES:
            t = T[esp.tabla]
            columnas = [(esp.sobre, esp.contexto)] if esp.contexto else []
            if esp.tabla == "documentos" and "contraparte_cifrada" in t.c:
                columnas = [("contraparte_cifrada", CONTEXTO_CONTRAPARTE)]
            if not columnas:
                continue
            for f in con.execute(sa.select(t).order_by(t.c[esp.pk]).limit(MUESTRA_LLAVES)).mappings():
                columna, contexto = columnas[0]
                texto = _resguardo(esp, f) if _resguardo(esp, f) else f.get(columna)
                if not isinstance(texto, str) or not texto.startswith("v1."):
                    continue
                try:
                    datos = _abrir_v1(texto, contexto)
                except _FilaMala:
                    no_abren += 1
                    continue
                abren += 1
                if esp.tabla in huella_de:
                    col_hash, clave, ctx = huella_de[esp.tabla]
                    if f.get(col_hash) and isinstance(datos.get(clave), str) and datos[clave]:
                        if c.indice(datos[clave], ctx) == f[col_hash]:
                            calzan += 1
                        else:
                            no_calzan += 1
        # Lo que ya está en formato nuevo: el sobre tiene que abrir y su huella tiene que calzar
        for esp in ESPECIFICACIONES:
            t = T[esp.tabla]
            filas = con.execute(sa.select(t).where(t.c[esp.sobre].like("v2.%")).order_by(t.c[esp.pk])
                                .limit(MUESTRA_LLAVES)).mappings().all()
            aux = _Auxiliar(con, T, filas) if esp.tabla == "asientos" else None
            for f in filas:
                try:
                    datos = _abrir_v2(esp, f, f[esp.sobre])
                except _FilaMala:
                    no_abren += 1
                    continue
                abren += 1
                try:
                    for columna, valor in _huellas(esp, f, datos, aux).items():
                        if f.get(columna) == valor:
                            calzan += 1
                        else:
                            no_calzan += 1
                except _FilaMala:
                    pass
    if no_abren and not abren:
        raise ErrorTraspaso("La llave de datos cargada no abre ningún valor de esta base (¿versión equivocada del "
                            "secreto LLAVE_DATOS, o falta la anterior en LLAVES_DATOS_ANTERIORES?). No se cambió nada.")
    if no_calzan and not calzan:
        raise ErrorTraspaso("La llave de huellas cargada no reproduce ninguna huella guardada en esta base (¿versión "
                            "equivocada del secreto LLAVE_HMAC?). No se cambió nada.")


# ---------------------------------------------------------------- ejecutar

def _plan_ejecutar(esp: Esp, fila, aux: _Auxiliar | None):
    """Qué hacer con una fila: ("limpia" | "igual", None, None) o ("convertida" | "resellada", cambios, contenido)."""
    col, valor = esp.sobre, fila[esp.sobre]
    con_sobre = _es_v2(valor) and _sello_vale(fila["sello"])
    if _tiene_antiguo(esp, fila) or (esp.tabla == "asientos" and aux.tiene_lineas(fila)):
        contenido = _dictado(esp, fila, aux)
    elif con_sobre:
        return "limpia", None, None  # ya se limpió, o la creó el programa nuevo: manda el sobre
    elif esp.tabla == "feedback_chat":
        contenido = {}  # voto sin comentario: se sella igual
    else:
        raise _FilaMala("sin_datos")
    huellas = _huellas(esp, fila, contenido, aux)
    cambios = dict(huellas)
    if esp.tabla == "sincronizaciones_sii" and fila.get("mensaje") is not None:
        cambios["mensaje_codigo"] = _CLAVE_DE_FRASE.get(fila["mensaje"])
    accion = "convertida"
    if con_sobre:
        try:
            actual = _abrir_v2(esp, fila, valor)
        except _FilaMala:
            actual = None  # no abre (otra llave, otra fila): lo antiguo manda y se vuelve a sellar
        if (actual is not None and not _diferencias(esp, contenido, actual)
                and all(fila.get(k) == v for k, v in cambios.items())):
            return "igual", None, None
        accion = "resellada"
    sello = fila["sello"] if _sello_vale(fila["sello"]) else sobre.nuevo_sello()
    cambios |= {"sello": sello, col: _sellar(esp, fila, sello, contenido)}
    if esp.resguardo:
        r = _resguardo(esp, fila)
        # El valor v1 original se guarda una sola vez, tal cual (también el texto vacío de una causa sin datos)
        cambios[esp.resguardo] = r if r is not None else (None if _es_v2(valor) else (valor or ""))
    return accion, cambios, contenido


def _aplicar(con, esp: Esp, t: sa.Table, pendientes: list[tuple]) -> None:
    """Escribe un lote y, en la misma transacción, vuelve a leer cada sobre de la base y lo abre: tiene que decir
    exactamente lo que se quiso sellar. Si no, lanza y el lote entero se deshace."""
    if not pendientes:
        return
    por_columnas = defaultdict(list)
    for fila, cambios, _ in pendientes:
        por_columnas[tuple(sorted(cambios))].append({"_pk": fila[esp.pk], **{f"v_{k}": v for k, v in cambios.items()}})
    for columnas, parametros in por_columnas.items():
        con.execute(t.update().where(t.c[esp.pk] == sa.bindparam("_pk"))
                    .values({k: sa.bindparam(f"v_{k}") for k in columnas}), parametros)
    escritos = {f[esp.pk]: f for f in con.execute(
        sa.select(t).where(t.c[esp.pk].in_([fila[esp.pk] for fila, _, _ in pendientes]))).mappings()}
    for fila, cambios, contenido in pendientes:
        ahora = escritos.get(fila[esp.pk])
        try:
            abierto = None if ahora is None else _abrir_v2(esp, ahora, ahora[esp.sobre])
        except _FilaMala:
            abierto = None
        if abierto is None or _diferencias(esp, contenido, abierto) or any(ahora[k] != v for k, v in cambios.items()):
            raise ErrorTraspaso(f"{esp.tabla}: un sobre recién escrito no devolvió lo sellado (fila "
                                f"{fila[esp.pk]}). El lote se deshizo; no se siguió.")


def ejecutar(motor=None, lote: int = LOTE, tope_lotes: int | None = None) -> Resultado:
    """Llena sello, sobres v2 y huellas de todas las filas existentes. No borra nada antiguo (salvo las sesiones
    abiertas, al final, si traspasó algo). Se puede repetir: lo ya convertido y sin cambios no se toca.

    `tope_lotes` (solo para ensayos y pruebas) corta cada tabla después de esa cantidad de lotes, como si la orden se
    hubiera interrumpido."""
    motor = _motor(motor)
    T = _reflejar(motor)
    r = Resultado("ejecutar")
    if fase(T) == "anterior":
        _exigir_traspaso(T, "ejecutar")
    with motor.connect() as con:
        # Con testigo: tiene que abrir y calzar. Sin testigo no hay nada contra qué probar (y con sobres v2 la
        # autoprueba con sesión lanzaría): las llaves se comprueban contra los datos guardados, aquí abajo, y recién
        # después se crea el testigo, antes de sellar la primera fila.
        vacio = con.execute(sa.select(sa.func.count()).select_from(T["llaves_testigo"])).scalar_one() == 0
        cifrado.cifrador().autoprueba(None if vacio else _SesionMinima(con))
    _comprobar_llaves(motor, T)
    with motor.begin() as con:
        testigo = T["llaves_testigo"]
        if con.execute(sa.select(sa.func.count()).select_from(testigo)).scalar_one() == 0:
            con.execute(testigo.insert().values(**cifrado.testigo_nuevo()))
            r.cuenta("llaves_testigo")["filas"] = 1
            r.notas.append("Fila testigo de las llaves: creada.")
    if fase(T) == "contraida":
        # Base sin nada antiguo (instalación nueva, o después de la 0015): lo único que puede faltar es la fila testigo
        r.notas.append("La base ya tiene la 0015: no queda nada antiguo que traspasar.")
        return r

    for esp in ESPECIFICACIONES:
        t, c, t0 = T[esp.tabla], r.cuenta(esp.tabla), time.perf_counter()
        malas: Counter = Counter()

        def lote_ejecutar(con, filas, esp=esp, t=t, c=c, malas=malas):
            aux = _Auxiliar(con, T, filas) if esp.tabla == "asientos" else None
            pendientes = []
            for fila in filas:
                c["filas"] += 1
                try:
                    accion, cambios, contenido = _plan_ejecutar(esp, fila, aux)
                except _FilaMala as x:
                    c["no_convertidas"] += 1
                    malas[x.motivo] += 1
                    continue
                c[{"convertida": "convertidas", "resellada": "reselladas", "igual": "iguales",
                   "limpia": "sin_antiguo"}[accion]] += 1
                if cambios is not None:
                    pendientes.append((fila, cambios, contenido))
            _aplicar(con, esp, t, pendientes)

        hechos = _por_lotes(motor, t, esp.pk, lote, lote_ejecutar, bloquear=True, tope=tope_lotes)
        if tope_lotes is not None and hechos >= tope_lotes:
            r.notas.append(f"{esp.tabla}: cortada después de {hechos} lote(s) (ensayo).")
        r.segundos[esp.tabla] = time.perf_counter() - t0
        if malas:
            r.problema(f"{esp.tabla}: {sum(malas.values())} filas no se pudieron convertir ("
                       + ", ".join(f"{k}={v}" for k, v in sorted(malas.items())) + "). Quedaron intactas.")
    if not r.ok:
        r.problemas.append("Mientras queden filas sin convertir, «verificar» falla y «limpiar» no corre.")
    # Las sesiones abiertas antes del cambio dejan de servir (la huella del token pasa a llevar llave): se borran
    # todas y cada persona vuelve a entrar. Solo si esta pasada traspasó algo: repetir la orden con el sitio ya
    # abierto (nada que convertir) no saca a nadie de su sesión.
    if r.total("convertidas") + r.total("reselladas") or r.cuenta("llaves_testigo")["filas"]:
        with motor.begin() as con:
            r.cuenta("sesiones")["borradas"] = con.execute(T["sesiones"].delete()).rowcount
        r.notas.append("Sesiones abiertas: borradas (todas las personas vuelven a entrar).")
    _auditar(motor, T, "cifrado_total_ejecutar", estado="ok" if r.ok else "con_errores", filas=r.total("filas"),
             sesiones=r.cuenta("sesiones")["borradas"],
             **{e.tabla: r.cuenta(e.tabla)["convertidas"] + r.cuenta(e.tabla)["reselladas"] for e in ESPECIFICACIONES})
    if not r.ok:
        _auditar(motor, T, "cifrado_total_ejecutar_error",
                 **{e.tabla: r.cuenta(e.tabla)["no_convertidas"] for e in ESPECIFICACIONES})
    return r


class _SesionMinima:
    """Lo justo de una sesión para cifrado.autoprueba(sesion): `connection()` y `execute()` sobre una conexión."""

    def __init__(self, con):
        self._con = con

    def connection(self):
        return self._con

    def execute(self, sentencia):
        return self._con.execute(sentencia)


# ---------------------------------------------------------------- verificar

def _revisar_fila(esp: Esp, fila, aux: _Auxiliar | None) -> tuple[list[str], dict | None, bool]:
    """Compara una fila. Devuelve (problemas, contenido del sobre o None, ¿tenía lo antiguo?). Un problema es un
    código corto: «sin_sello», «sin_sobre», «no_abre», «antiguo_ilegible», «difiere:<campo>», «huella:<columna>»."""
    if not _sello_vale(fila["sello"]):
        return ["sin_sello"], None, _tiene_antiguo(esp, fila)
    if not _es_v2(fila[esp.sobre]):
        return ["sin_sobre"], None, _tiene_antiguo(esp, fila)
    try:
        actual = _abrir_v2(esp, fila, fila[esp.sobre])
    except _FilaMala:
        return ["no_abre"], None, _tiene_antiguo(esp, fila)
    problemas: list[str] = []
    antiguo = _tiene_antiguo(esp, fila) or (esp.tabla == "asientos" and aux.tiene_lineas(fila))
    if antiguo or _restos_antiguos(esp, fila):
        try:
            dictado = _dictado(esp, fila, aux)
        except _FilaMala as x:
            return [f"antiguo_ilegible:{x.motivo}"], actual, antiguo
        # Con todo lo antiguo presente el sobre debe decir exactamente eso; si solo quedan restos sueltos, basta
        # con que el sobre los traiga (nada que se vaya a vaciar puede faltar en el sobre).
        problemas += [f"difiere:{k}" for k in _diferencias(esp, dictado, actual, solo_lo_dictado=not antiguo)]
        if esp.tabla == "sincronizaciones_sii" and fila.get("mensaje") is not None:
            if _CLAVE_DE_FRASE.get(fila["mensaje"]) != fila.get("mensaje_codigo"):
                problemas.append("difiere:mensaje_codigo")
        if esp.tabla == "contactos":
            if fila.get("categoria") is not None and fila["categoria"] != _categoria_contacto(actual):
                problemas.append("difiere:categoria")
            if fila.get("urgencia") is not None and fila["urgencia"] != actual.get("urgencia"):
                problemas.append("difiere:urgencia")
    try:
        for columna, valor in _huellas(esp, fila, actual, aux).items():
            if fila.get(columna) != valor:
                problemas.append(f"huella:{columna}")
    except _FilaMala:
        problemas += [f"huella:{h}" for h in esp.huellas]
    return problemas, actual, antiguo


def pendientes_0015(con, T) -> list[str]:
    """Lo que la migración 0015 exige y todavía no se cumple (las mismas cuentas que hace la migración, sin leer
    contenido). Lista vacía = la 0015 puede correr."""
    def contar(tabla: str, condicion) -> int:
        return con.execute(sa.select(sa.func.count()).select_from(T[tabla]).where(condicion)).scalar_one()

    p = []
    for esp in ESPECIFICACIONES:
        t = T[esp.tabla]
        n = contar(esp.tabla, sa.or_(t.c.sello.is_(sa.null()), t.c[esp.sobre].is_(sa.null()),
                                     t.c[esp.sobre].not_like("v2.%")))
        if n:
            p.append(f"{esp.tabla}: {n} filas sin sello o sin sobre v2")
        for h in esp.huellas:
            n = contar(esp.tabla, t.c[h].is_(sa.null()))
            if n:
                p.append(f"{esp.tabla}.{h}: {n} filas sin huella")
        for columna in (*([esp.resguardo] if esp.resguardo else []), *esp.antiguas):
            if columna in t.c:
                n = contar(esp.tabla, t.c[columna].is_not(sa.null()))
                if n:
                    p.append(f"{esp.tabla}.{columna}: {n} valores antiguos sin vaciar")
    if "lineas_asiento" in T:
        n = con.execute(sa.select(sa.func.count()).select_from(T["lineas_asiento"])).scalar_one()
        if n:
            p.append(f"lineas_asiento: {n} filas")
    n = contar("documentos", T["documentos"].c.origen.not_in(ORIGENES_DOCUMENTO))
    if n:
        p.append(f"documentos.origen: {n} filas con procedencia fuera del catálogo")
    return p


def verificar(motor=None, lote: int = LOTE) -> Resultado:
    """Compara fila por fila lo nuevo con lo antiguo y, aparte, las sumas por empresa calculadas desde los sobres con
    las que calcula la base sobre las columnas antiguas. No escribe nada (salvo su evento de auditoría). Termina con
    error si algo difiere o si queda una fila sin sello, sin sobre que abra o sin huella correcta."""
    motor = _motor(motor)
    T = _reflejar(motor)
    r = Resultado("verificar")
    if fase(T) == "anterior":
        _exigir_traspaso(T, "verificar")
    sumas_docs: dict[tuple, list[int]] = defaultdict(lambda: [0, 0, 0, 0])
    sumas_lineas: dict[tuple, list[int]] = defaultdict(lambda: [0, 0])
    for esp in ESPECIFICACIONES:
        t, c, t0 = T[esp.tabla], r.cuenta(esp.tabla), time.perf_counter()
        listadas: list[str] = []

        def lote_verificar(con, filas, esp=esp, c=c, listadas=listadas):
            aux = _Auxiliar(con, T, filas) if esp.tabla == "asientos" else None
            for fila in filas:
                c["filas"] += 1
                problemas, actual, antiguo = _revisar_fila(esp, fila, aux)
                if problemas:
                    c["con_problemas"] += 1
                    for p in problemas:
                        c[p.split(":")[0]] += 1
                    if len(listadas) < MAX_FILAS_LISTADAS:
                        listadas.append(f"{fila[esp.pk]} ({', '.join(problemas)})")
                else:
                    c["conformes" if antiguo else "sin_antiguo"] += 1
                if actual is None:
                    continue
                if esp.tabla == "documentos" and fila.get("periodo") is not None:
                    s = sumas_docs[(fila["empresa_id"], actual.get("periodo"), actual.get("libro"))]
                    for i, k in enumerate(("iva", "neto", "exento")):
                        s[i] += actual.get(k) or 0
                    s[3] += 1
                if esp.tabla == "asientos" and aux.tiene_lineas(fila):
                    for linea in actual.get("lineas") or []:
                        s = sumas_lineas[(fila["empresa_id"], linea[0])]
                        s[0], s[1] = s[0] + linea[1], s[1] + linea[2]

        _por_lotes(motor, t, esp.pk, lote, lote_verificar, bloquear=False)
        r.segundos[esp.tabla] = time.perf_counter() - t0
        if c["con_problemas"]:
            r.problema(f"{esp.tabla}: {c['con_problemas']} filas con diferencias. Números internos: "
                       f"{_nombrar(listadas, c['con_problemas'])}")

    t0 = time.perf_counter()
    with motor.connect() as con:
        D = T["documentos"]
        if "periodo" in D.c:
            base = {(e, p, l): [int(i or 0), int(n or 0), int(x or 0), k] for e, p, l, i, n, x, k in con.execute(
                sa.select(D.c.empresa_id, D.c.periodo, D.c.libro, sa.func.sum(D.c.iva), sa.func.sum(D.c.neto),
                          sa.func.sum(D.c.exento), sa.func.count())
                .where(D.c.periodo.is_not(None)).group_by(D.c.empresa_id, D.c.periodo, D.c.libro))}
            distintos = sorted({k[0] for k in set(base) | set(sumas_docs) if base.get(k) != sumas_docs.get(k)})
            r.cuenta("sumas")["grupos_de_documentos"] = len(base)
            if distintos:
                r.problema("documentos: la suma de IVA, neto y exento por período y libro calculada desde los sobres "
                           f"no coincide con la de las columnas antiguas en {len(distintos)} empresas. Números "
                           f"internos: {_nombrar(distintos[:MAX_FILAS_LISTADAS], len(distintos))}")
        if "lineas_asiento" in T:
            L, A, C = T["lineas_asiento"], T["asientos"], T["cuentas"]
            base = {(e, cod): [int(d or 0), int(h or 0)] for e, cod, d, h in con.execute(
                sa.select(A.c.empresa_id, C.c.codigo, sa.func.sum(L.c.debe), sa.func.sum(L.c.haber))
                .select_from(L.join(A, A.c.id == L.c.asiento_id).join(C, C.c.id == L.c.cuenta_id))
                .group_by(A.c.empresa_id, C.c.codigo))}
            distintos = sorted({k[0] for k in set(base) | set(sumas_lineas) if base.get(k) != sumas_lineas.get(k)})
            r.cuenta("sumas")["cuentas_con_movimiento"] = len(base)
            if distintos:
                r.problema("asientos: el debe y el haber por cuenta calculados desde los sobres no coinciden con los "
                           f"de lineas_asiento en {len(distintos)} empresas. Números internos: "
                           f"{_nombrar(distintos[:MAX_FILAS_LISTADAS], len(distintos))}")
        r.segundos["sumas"] = time.perf_counter() - t0
        origenes = con.execute(sa.select(sa.func.count()).select_from(D)
                               .where(D.c.origen.not_in(ORIGENES_DOCUMENTO))).scalar_one()
        if origenes:
            r.problema(f"documentos.origen: {origenes} filas con procedencia fuera del catálogo ("
                       + ", ".join(ORIGENES_DOCUMENTO) + "). La 0015 no corre con ellas: hay que resolverlas antes.")
        falta = pendientes_0015(con, T) if fase(T) == "traspaso" else []
    if fase(T) == "contraida":
        r.notas.append("La base ya tiene la 0015: se comprobó que cada sobre abre y que cada huella calza.")
    elif falta:
        r.notas.append(f"Para la 0015 falta ({len(falta)}): " + "; ".join(falta[:12]) + (" …" if len(falta) > 12 else ""))
    else:
        r.notas.append("La base cumple todo lo que exige la 0015.")
    _auditar(motor, T, "cifrado_total_verificar", estado="ok" if r.ok else "con_diferencias", filas=r.total("filas"),
             **{e.tabla: r.cuenta(e.tabla)["con_problemas"] for e in ESPECIFICACIONES})
    return r


# ---------------------------------------------------------------- limpiar

def estadisticas_con_restos(con, T) -> dict[str, int]:
    """PostgreSQL: columnas antiguas (ya vacías) cuyas estadísticas del planificador todavía guardan valores de
    muestra. Tabla -> cantidad de columnas. Vacío en otros motores."""
    if con.dialect.name != "postgresql":
        return {}
    restos = {}
    for tabla, columnas in {**{e.tabla: [*e.antiguas, *([e.resguardo] if e.resguardo else [])]
                               for e in ESPECIFICACIONES}, "lineas_asiento": ["debe", "haber", "cuenta_id"]}.items():
        if tabla not in T:
            continue
        columnas = [c for c in columnas if c in T[tabla].c]
        if not columnas:
            continue
        n = con.execute(sa.text(
            "SELECT count(*) FROM pg_stats WHERE schemaname = current_schema() AND tablename = :t "
            "AND attname = ANY(:c) AND (most_common_vals IS NOT NULL OR histogram_bounds IS NOT NULL)"),
            {"t": tabla, "c": columnas}).scalar_one()
        if n:
            restos[tabla] = n
    return restos


def limpiar(motor=None, lote: int = LOTE) -> Resultado:
    """Vacía las columnas antiguas y los resguardos (NULL de SQL) y borra las filas de lineas_asiento, por asiento
    completo. Antes corre «verificar» entero y no toca nada si no pasa; además vuelve a comprobar cada lote en la
    misma transacción en que lo vacía. Deja la base como la exige la migración 0015."""
    motor = _motor(motor)
    T = _reflejar(motor)
    r = Resultado("limpiar")
    if fase(T) == "contraida":
        r.notas.append("La base ya tiene la 0015: no queda nada antiguo que limpiar.")
        return r
    _exigir_traspaso(T, "limpiar")
    previa = verificar(motor, lote)
    if not previa.ok:
        r.problema("«verificar» no pasó sobre el estado actual: no se limpió nada.")
        r.problemas += previa.problemas
        return r

    for esp in ESPECIFICACIONES:
        t, c, t0 = T[esp.tabla], r.cuenta(esp.tabla), time.perf_counter()
        vaciar = [k for k in (*esp.antiguas, *([esp.resguardo] if esp.resguardo else [])) if k in t.c]
        condicion = sa.or_(*[t.c[k].is_not(sa.null()) for k in vaciar])
        if esp.tabla == "asientos":
            L = T["lineas_asiento"]
            condicion = sa.or_(condicion, sa.exists().where(L.c.asiento_id == t.c.id))

        def lote_limpiar(con, filas, esp=esp, t=t, c=c, vaciar=vaciar):
            aux = _Auxiliar(con, T, filas) if esp.tabla == "asientos" else None
            for fila in filas:
                problemas, _, _ = _revisar_fila(esp, fila, aux)
                if problemas:
                    raise ErrorTraspaso(f"{esp.tabla}: la fila {fila[esp.pk]} cambió después de verificar ("
                                        f"{', '.join(problemas)}). Ese lote no se limpió; corre «verificar».")
            ids = [fila[esp.pk] for fila in filas]
            if esp.tabla == "asientos":
                # Por asiento completo, nunca por lote de líneas: el disparador de partida doble rechaza un asiento
                # al que le quede solo una parte de sus líneas.
                L = T["lineas_asiento"]
                r.cuenta("lineas_asiento")["borradas"] += con.execute(L.delete().where(L.c.asiento_id.in_(ids))).rowcount
            con.execute(t.update().where(t.c[esp.pk].in_(ids)).values({k: sa.null() for k in vaciar}))
            c["limpiadas"] += len(ids)

        _por_lotes(motor, t, esp.pk, lote, lote_limpiar, bloquear=True, condicion=condicion)
        r.segundos[esp.tabla] = time.perf_counter() - t0

    t0 = time.perf_counter()
    for tabla in TABLAS_TOCADAS:
        if tabla in T:
            with motor.begin() as con:
                con.exec_driver_sql(f'ANALYZE "{tabla}"')
    r.segundos["analyze"] = time.perf_counter() - t0
    with motor.connect() as con:
        falta = pendientes_0015(con, T)
        restos = estadisticas_con_restos(con, T)
    if falta:
        r.problema("La base no quedó como la exige la 0015: " + "; ".join(falta))
    else:
        r.notas.append("La base quedó como la exige la 0015.")
    solo_lineas = set(restos) <= {"lineas_asiento"}
    if restos and not solo_lineas:
        r.notas.append("PENDIENTE: las estadísticas de PostgreSQL todavía guardan valores de muestra de las columnas "
                       f"vaciadas ({', '.join(f'{k}: {v}' for k, v in restos.items())}). Esta cuenta no es dueña de "
                       "las tablas y su ANALYZE no tiene efecto: corre «python -m app.admin compactar» (o «compactar "
                       "--solo-analizar») con la cuenta del migrador.")
    if "lineas_asiento" in restos:
        r.notas.append("lineas_asiento quedó vacía y PostgreSQL no rehace las estadísticas de una tabla vacía: sus "
                       "valores de muestra (montos) siguen en el catálogo hasta que la 0015 elimine la tabla.")
    _auditar(motor, T, "cifrado_total_limpiar", estado="ok" if r.ok else "incompleto",
             lineas_asiento=r.cuenta("lineas_asiento")["borradas"],
             **{e.tabla: r.cuenta(e.tabla)["limpiadas"] for e in ESPECIFICACIONES})
    return r


# ---------------------------------------------------------------- revertir

def _a_columna(columna: sa.Column, valor):
    """Valor del sobre (JSON) → valor para una columna antigua reflejada. Lanza si no cabe."""
    if valor is None:
        return None
    tipo = columna.type
    if isinstance(tipo, sa.Date) and isinstance(valor, str):
        return date.fromisoformat(valor)
    if isinstance(tipo, sa.Numeric) and not isinstance(tipo, sa.Float):
        return Decimal(str(valor))
    if isinstance(tipo, sa.String) and tipo.length and isinstance(valor, str) and len(valor) > tipo.length:
        raise _FilaMala("no_cabe_en_la_columna_antigua")
    return valor


def _antiguas_desde_sobre(esp: Esp, t: sa.Table, fila, datos: dict) -> dict:
    """Columnas antiguas de una fila que ya no las tiene (se limpió o la creó el programa nuevo), desde su sobre."""
    cambios = {}
    for k in esp.claros:
        valor = datos.get(k)
        if valor is None and k in esp.modelo.__campos__:
            valor = esp.modelo.__campos__[k].defecto  # lo que leería el modelo
        cambios[k] = _a_columna(t.c[k], valor)
    c = cifrado.cifrador()
    if esp.tabla == "documentos":
        contraparte = {k: v for k, v in datos.items() if k not in esp.claros}
        cambios["contraparte_cifrada"] = c.cifrar_json(contraparte, CONTEXTO_CONTRAPARTE)
    elif esp.tabla == "remu_empresas":
        cambios["datos"] = dict(datos)
    elif esp.tabla == "contactos":
        cambios["categoria"] = _categoria_contacto(datos)
        cambios["urgencia"] = _a_columna(t.c.urgencia, datos.get("urgencia"))
    elif esp.tabla == "sincronizaciones_sii":
        cambios["mensaje"] = FRASES_ANTIGUAS.get(fila.get("mensaje_codigo"))
    return cambios


def _plan_revertir(esp: Esp, t: sa.Table, fila, aux: _Auxiliar | None, cuentas: dict | None):
    """(cambios de la fila, líneas de asiento por insertar, comprobación del v1 rehecho)."""
    col, valor = esp.sobre, fila[esp.sobre]
    r = _resguardo(esp, fila)
    cambios: dict = {"sello": None, **{h: None for h in esp.huellas}}
    lineas: list[dict] = []
    v1_rehecho = None
    con_sobre = _es_v2(valor)
    sin_antiguo = con_sobre and r is None and not any(fila.get(m) is not None for m in esp.marcadoras)
    necesita_abrir = con_sobre and ((esp.contexto and r is None) or sin_antiguo
                                    or (esp.tabla == "asientos" and not aux.tiene_lineas(fila)))
    datos = _abrir_v2(esp, fila, valor) if necesita_abrir else None
    if esp.contexto:
        if r is not None:
            cambios[col], cambios[esp.resguardo] = r, None  # el valor original, tal cual
        elif con_sobre:
            v1_rehecho = {k: v for k, v in datos.items() if k not in esp.agregados}
            cambios[col] = cifrado.cifrador().cifrar_json(v1_rehecho, esp.contexto)
    elif con_sobre or valor is not None:
        cambios[col] = None
    if sin_antiguo:
        # Solo se rellena lo que está vacío: un valor antiguo que sigue ahí nunca se pisa
        cambios |= {k: v for k, v in _antiguas_desde_sobre(esp, t, fila, datos).items() if fila.get(k) is None}
    if esp.tabla == "asientos" and con_sobre and not aux.tiene_lineas(fila):
        for codigo, debe, haber in datos.get("lineas") or []:
            cuenta_id = cuentas.get((fila["empresa_id"], codigo))
            if cuenta_id is None:
                raise _FilaMala("cuenta_desconocida")
            lineas.append({"asiento_id": fila["id"], "cuenta_id": cuenta_id, "debe": debe, "haber": haber})
        if not lineas:
            raise _FilaMala("asiento_sin_lineas")
    return cambios, lineas, v1_rehecho


def pendientes_0013(con, T) -> list[str]:
    """Lo que impide volver a la migración 0013 (las mismas cuentas que hace la vuelta atrás de la 0014)."""
    p = []
    for esp in ESPECIFICACIONES:
        t = T[esp.tabla]
        n = con.execute(sa.select(sa.func.count()).select_from(t).where(t.c[esp.sobre].like("v2.%"))).scalar_one()
        if n:
            p.append(f"{esp.tabla}: {n} sobres v2")
        if esp.resguardo:
            n = con.execute(sa.select(sa.func.count()).select_from(t)
                            .where(t.c[esp.resguardo].is_not(sa.null()))).scalar_one()
            if n:
                p.append(f"{esp.tabla}.{esp.resguardo}: {n} resguardos")
    n = con.execute(sa.select(sa.func.count()).select_from(T["llaves_testigo"])).scalar_one()
    if n:
        p.append(f"llaves_testigo: {n} filas")
    return p


def revertir(motor=None, lote: int = LOTE) -> Resultado:
    """Deja la base como recién aplicada la 0014, para que el programa antiguo pueda leerla: cada valor v1 vuelve a
    su columna tal cual desde el resguardo (o se rehace desde el sobre si ya se limpió), las columnas antiguas
    vacías se rellenan desde los sobres, lineas_asiento se repone, y sobres nuevos, huellas, sellos y resguardos
    quedan vacíos. Funciona sobre una base a medio convertir. Las filas que conservan lo antiguo no necesitan abrir
    su sobre. Solo antes de la 0015."""
    motor = _motor(motor)
    T = _reflejar(motor)
    r = Resultado("revertir")
    _exigir_traspaso(T, "revertir")
    L = T["lineas_asiento"]
    for esp in ESPECIFICACIONES:
        t, c, t0 = T[esp.tabla], r.cuenta(esp.tabla), time.perf_counter()
        malas: Counter = Counter()

        def lote_revertir(con, filas, esp=esp, t=t, c=c, malas=malas):
            aux = cuentas = None
            if esp.tabla == "asientos":
                aux = _Auxiliar(con, T, filas)
                C = T["cuentas"]
                cuentas = {(e, cod): i for i, e, cod in con.execute(
                    sa.select(C.c.id, C.c.empresa_id, C.c.codigo)
                    .where(C.c.empresa_id.in_({f["empresa_id"] for f in filas})))}
            for fila in filas:
                c["filas"] += 1
                try:
                    cambios, lineas, v1_rehecho = _plan_revertir(esp, t, fila, aux, cuentas)
                except _FilaMala as x:
                    c["no_revertidas"] += 1
                    malas[x.motivo] += 1
                    continue
                cambios = {k: v for k, v in cambios.items() if k in t.c and fila.get(k) != v}
                if not cambios and not lineas:
                    c["sin_cambio"] += 1
                    continue
                if cambios:
                    # None en una columna JSON tiene que ser NULL de SQL, no «null» de JSON
                    con.execute(t.update().where(t.c[esp.pk] == fila[esp.pk]).values(
                        {k: sa.null() if v is None else v for k, v in cambios.items()}))
                if lineas:
                    con.execute(L.insert(), lineas)
                    r.cuenta("lineas_asiento")["repuestas"] += len(lineas)
                # Se vuelve a leer lo escrito antes de dar la fila por revertida
                ahora = con.execute(sa.select(t).where(t.c[esp.pk] == fila[esp.pk])).mappings().one()
                mal = [k for k, v in cambios.items()
                       if ahora[k] != v and not (k == esp.sobre and v1_rehecho is not None)]
                if v1_rehecho is not None and _abrir_v1(ahora[esp.sobre], esp.contexto) != v1_rehecho:
                    mal.append(esp.sobre)
                if mal:
                    raise ErrorTraspaso(f"{esp.tabla}: la fila {fila[esp.pk]} no quedó como se escribió ("
                                        f"{', '.join(sorted(mal))}). El lote se deshizo; no se siguió.")
                c["revertidas"] += 1

        _por_lotes(motor, t, esp.pk, lote, lote_revertir, bloquear=True)
        r.segundos[esp.tabla] = time.perf_counter() - t0
        if malas:
            r.problema(f"{esp.tabla}: {sum(malas.values())} filas no se pudieron revertir ("
                       + ", ".join(f"{k}={v}" for k, v in sorted(malas.items())) + "). Conservan su sobre.")
    # Las sesiones creadas por el programa nuevo no le sirven al antiguo (otra huella del token)
    if r.total("revertidas"):
        with motor.begin() as con:
            r.cuenta("sesiones")["borradas"] = con.execute(T["sesiones"].delete()).rowcount
    if r.ok:
        # Sin sobres v2 la fila testigo ya no dice nada. La cuenta de la aplicación no tiene permiso de borrado
        # sobre esa tabla en PostgreSQL: si no se puede, queda (no estorba al programa antiguo).
        try:
            with motor.begin() as con:
                r.cuenta("llaves_testigo")["borradas"] = con.execute(T["llaves_testigo"].delete()).rowcount
        except sa.exc.SQLAlchemyError:
            r.notas.append("La fila testigo de las llaves quedó en su tabla (esta cuenta no puede borrarla).")
    with motor.connect() as con:
        falta = pendientes_0013(con, T)
    if falta:
        r.notas.append("Para volver a la 0013 falta: " + "; ".join(falta)
                       + ". (Al programa antiguo le basta el esquema de la 0014.)")
    else:
        r.notas.append("La base quedó como recién aplicada la 0014.")
    _auditar(motor, T, "cifrado_total_revertir", estado="ok" if r.ok else "con_errores",
             lineas_asiento=r.cuenta("lineas_asiento")["repuestas"], sesiones=r.cuenta("sesiones")["borradas"],
             **{e.tabla: r.cuenta(e.tabla)["revertidas"] for e in ESPECIFICACIONES})
    return r


ORDENES = {"ejecutar": ejecutar, "verificar": verificar, "limpiar": limpiar, "revertir": revertir}
