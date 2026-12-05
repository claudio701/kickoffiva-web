"""Buscador del canario. Recibe marcas (tests/canario/marcas.py) y las busca, en todas sus formas, en:

- un texto cualquiera (un registro, una respuesta, lo que se intentó enviar hacia afuera): `Buscador.en_texto`;
- una base de datos completa: `revisar_base(conexion, marcas)` recorre todas las tablas y todas las columnas que
  existan, descubiertas por reflexión (sin lista a mano), fila por fila, convirtiendo cada valor a texto (así
  cubre números, fechas, JSON y binarios); revisa además el texto del esquema (comentarios, valores por omisión,
  restricciones, índices, vistas y funciones);
- el volcado completo de PostgreSQL (`pg_dump`) y el archivo de SQLite, byte a byte: `revisar_volcado`,
  `revisar_archivo_sqlite`.

No importa la aplicación, no usa llaves y no descifra nada: ve lo mismo que quien se lleva la base, un respaldo o
los registros. Un sobre bien sellado es, para este buscador, texto al azar.

Uso desde otra prueba (por ejemplo, después de `cifrado-total limpiar` y de la migración 0015):

    from tests.canario import buscador, marcas
    lo_sembrado = marcas.inferir({"nombre": "Ana Pérez", "rut": "76.123.456-7", "neto": 918273641})
    revision = buscador.revisar_base(conexion, lo_sembrado)        # conexión o motor de SQLAlchemy
    assert not revision.hallazgos, revision.informe()
    # con el respaldo incluido (archivo de SQLite o pg_dump):
    revision = buscador.revisar_completo(motor, lo_sembrado, url_volcado=url_de_administracion)
"""

from __future__ import annotations

import datetime as _dt
import decimal
import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from glob import glob
from pathlib import Path
from typing import Iterable

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, Engine

from .marcas import Forma, Marca, formas

PREFIJO = 6  # largo mínimo de una forma; el índice de búsqueda usa sus primeros caracteres
_FRACCION_DE_SEGUNDO = re.compile(r"\d:\d{2}\.\d*\Z")  # «…08.5720» justo antes de la coincidencia
_HEX = frozenset("0123456789abcdef")
_HEX_BYTES = frozenset(b"0123456789abcdefABCDEF")
LARGO_HUELLA = 64


@dataclass(frozen=True)
class Hallazgo:
    marca: Marca
    forma: str
    donde: str  # «base: tabla.columna», «registro», «salida: destino», «volcado», «archivo»…
    detalle: str = ""  # fila, posición o nombre del registrador
    muestra: str = ""  # lo que rodea a la marca

    def __str__(self) -> str:
        lugar = f"{self.donde} [{self.detalle}]" if self.detalle else self.donde
        return f"{lugar}: {self.marca.nombre} ({self.forma}) … {self.muestra!r}"


def informe(hallazgos: Iterable[Hallazgo], tope: int = 60) -> str:
    """Texto para el mensaje de una prueba fallida: dónde apareció cada marca."""
    lista = list(hallazgos)
    if not lista:
        return "sin hallazgos"
    por_lugar: dict[str, list[Hallazgo]] = {}
    for h in lista:
        por_lugar.setdefault(h.donde, []).append(h)
    lineas = [f"{len(lista)} apariciones de marcas en {len(por_lugar)} lugares:"]
    for lugar, hs in sorted(por_lugar.items()):
        nombres = sorted({h.marca.nombre for h in hs})
        lineas.append(f"  {lugar}: {len(hs)} ({', '.join(nombres[:8])}{'…' if len(nombres) > 8 else ''})")
    lineas += [f"    {h}" for h in lista[:tope]]
    if len(lista) > tope:
        lineas.append(f"    … y {len(lista) - tope} más")
    return "\n".join(lineas)


class Buscador:
    """Índice de todas las formas de un conjunto de marcas. Buscar cuesta lo mismo con 10 marcas que con 300."""

    def __init__(self, marcas: Iterable[Marca]):
        self.marcas = list(marcas)
        self._sin_caja: dict[str, list[tuple[str, Marca, Forma]]] = {}
        self._exactas: dict[str, list[tuple[str, Marca, Forma]]] = {}
        self._bytes: dict[bytes, list[tuple[bytes, Marca, Forma]]] = {}
        self._vistos: dict[str, tuple] = {}
        for m in self.marcas:
            for f in formas(m):
                if f.exacta:
                    self._exactas.setdefault(f.aguja[:PREFIJO], []).append((f.aguja, m, f))
                    variantes = {f.aguja}
                else:
                    aguja = f.aguja.casefold()
                    self._sin_caja.setdefault(aguja[:PREFIJO], []).append((aguja, m, f))
                    variantes = {f.aguja, f.aguja.upper(), f.aguja.lower(), f.aguja.title()}
                for v in variantes:
                    for codificacion in ("utf-8", "latin-1", "utf-16-le", "utf-16-be"):
                        try:
                            b = v.encode(codificacion)
                        except UnicodeEncodeError:
                            continue
                        candidatos = self._bytes.setdefault(b[:PREFIJO], [])
                        if not any(c[0] == b for c in candidatos):
                            candidatos.append((b, m, f))

    # ---- texto

    @staticmethod
    def _en_huella(t: str, i: int, j: int) -> bool:
        """¿La coincidencia [i, j) cae dentro de una corrida de exactamente 64 hexadecimales (una huella)? Ahí un
        número de pocos dígitos aparece por azar; fuera de ahí no."""
        while i > 0 and t[i - 1] in _HEX:
            i -= 1
        while j < len(t) and t[j] in _HEX:
            j += 1
        return j - i == LARGO_HUELLA

    def _coincidencias(self, t: str) -> tuple:
        if len(t) < PREFIJO:
            return ()
        ya = self._vistos.get(t)
        if ya is not None:
            return ya
        salida = []
        for texto, indice, sin_caja in ((t.casefold(), self._sin_caja, True), (t, self._exactas, False)):
            pedir = indice.get
            for i in range(len(texto) - PREFIJO + 1):
                candidatos = pedir(texto[i:i + PREFIJO])
                if candidatos is None:
                    continue
                for aguja, m, f in candidatos:
                    if not texto.startswith(aguja, i) or (f.digitos and self._en_huella(texto, i, i + len(aguja))):
                        continue
                    if f.en_hora and _FRACCION_DE_SEGUNDO.search(texto[max(0, i - 16):i]):
                        continue  # microsegundos y desfase horario de una marca de tiempo, no un período
                    fuente = t if not sin_caja or len(t) == len(texto) else texto
                    salida.append((m, f, i, fuente[max(0, i - 24):i + len(aguja) + 24]))
        resultado = tuple(salida)
        if len(self._vistos) < 200_000:
            self._vistos[t] = resultado
        return resultado

    def en_texto(self, t: str, donde: str, detalle: str = "") -> list[Hallazgo]:
        return [Hallazgo(m, f.nombre, donde, detalle, muestra) for m, f, _, muestra in self._coincidencias(t or "")]

    # ---- bytes (archivo de la base, columnas binarias)

    def en_bytes(self, datos: bytes, donde: str, detalle: str = "") -> list[Hallazgo]:
        salida, pedir = [], self._bytes.get
        for i in range(len(datos) - PREFIJO + 1):
            candidatos = pedir(datos[i:i + PREFIJO])
            if candidatos is None:
                continue
            for aguja, m, f in candidatos:
                if not datos.startswith(aguja, i):
                    continue
                if f.digitos:
                    a, b = i, i + len(aguja)
                    while a > 0 and datos[a - 1] in _HEX_BYTES:
                        a -= 1
                    while b < len(datos) and datos[b] in _HEX_BYTES:
                        b += 1
                    if b - a == LARGO_HUELLA:
                        continue
                if f.en_hora and _FRACCION_DE_SEGUNDO.search(datos[max(0, i - 16):i].decode("latin-1")):
                    continue
                muestra = datos[max(0, i - 24):i + len(aguja) + 24].decode("latin-1")
                salida.append(Hallazgo(m, f.nombre, donde, f"{detalle} posición {i}".strip(), muestra))
        return salida

    # ---- un valor de cualquier tipo (una celda)

    def en_valor(self, valor, donde: str, detalle: str = "") -> list[Hallazgo]:
        if valor is None or isinstance(valor, bool):
            return []
        if isinstance(valor, (bytes, bytearray, memoryview)):
            return self.en_bytes(bytes(valor), donde, detalle)
        return self.en_texto(como_texto(valor), donde, detalle)


def como_texto(valor) -> str:
    """Todas las escrituras razonables de un valor, una por línea: como texto, como número y como JSON."""
    if isinstance(valor, str):
        return valor
    vistas = [str(valor)]
    if isinstance(valor, float):
        vistas += [repr(valor), f"{valor:.0f}", f"{valor:f}"]
    elif isinstance(valor, decimal.Decimal):
        vistas += [f"{valor:f}", str(valor.to_integral_value()) if valor == valor.to_integral_value() else ""]
    elif isinstance(valor, (_dt.datetime, _dt.date, _dt.time)):
        vistas.append(valor.isoformat())
    elif isinstance(valor, (dict, list, tuple)):
        for ascii_ in (True, False):
            try:
                vistas.append(json.dumps(valor, ensure_ascii=ascii_, default=str))
            except (TypeError, ValueError):
                pass
    return "\n".join(dict.fromkeys(v for v in vistas if v))


# ---------------------------------------------------------------- base de datos completa

@dataclass
class Revision:
    hallazgos: list[Hallazgo] = field(default_factory=list)
    tablas: dict[str, int] = field(default_factory=dict)  # tabla -> filas leídas
    columnas: dict[str, list[str]] = field(default_factory=dict)  # tabla -> columnas encontradas
    celdas: int = 0
    ilegibles: list[str] = field(default_factory=list)  # tablas que esta cuenta no pudo leer
    extras: list[str] = field(default_factory=list)  # qué más se revisó (texto del esquema, volcado, archivo)

    def informe(self) -> str:
        cabecera = (f"{len(self.tablas)} tablas, {sum(len(c) for c in self.columnas.values())} columnas, "
                    f"{sum(self.tablas.values())} filas, {self.celdas} celdas"
                    + (f"; además: {', '.join(self.extras)}" if self.extras else "")
                    + (f"; NO SE PUDIERON LEER: {', '.join(self.ilegibles)}" if self.ilegibles else ""))
        return f"{cabecera}\n{informe(self.hallazgos)}"

    def en(self, tabla: str, columna: str | None = None) -> list[Hallazgo]:
        lugar = f"base: {tabla}." + (columna or "")
        return [h for h in self.hallazgos if h.donde == lugar or (columna is None and h.donde.startswith(lugar))]


_ESQUEMAS_DEL_SISTEMA = ("information_schema", "pg_catalog", "pg_toast")

# Texto del esquema en PostgreSQL: comentarios, valores por omisión, restricciones, índices, vistas, funciones,
# disparadores y etiquetas de tipos enumerados. Cada consulta devuelve (dónde, texto).
_TEXTO_ESQUEMA_PG = {
    "comentarios": """
        SELECT n.nspname || '.' || c.relname || COALESCE('.' || a.attname, ''), d.description
        FROM pg_description d JOIN pg_class c ON c.oid = d.objoid AND d.classoid = 'pg_class'::regclass
        JOIN pg_namespace n ON n.oid = c.relnamespace
        LEFT JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = d.objsubid AND d.objsubid > 0
        WHERE n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg_toast%'""",
    "otros comentarios": """
        SELECT d.classoid::regclass::text || ' ' || d.objoid::text, d.description
        FROM pg_description d WHERE d.classoid <> 'pg_class'::regclass AND d.objoid >= 16384""",
    "valores por omisión": """
        SELECT n.nspname || '.' || c.relname || '.' || a.attname, pg_get_expr(ad.adbin, ad.adrelid)
        FROM pg_attrdef ad JOIN pg_class c ON c.oid = ad.adrelid JOIN pg_namespace n ON n.oid = c.relnamespace
        JOIN pg_attribute a ON a.attrelid = ad.adrelid AND a.attnum = ad.adnum
        WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')""",
    "restricciones": """
        SELECT n.nspname || '.' || co.conname, pg_get_constraintdef(co.oid)
        FROM pg_constraint co JOIN pg_namespace n ON n.oid = co.connamespace
        WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')""",
    "índices": """
        SELECT schemaname || '.' || indexname, indexdef FROM pg_indexes
        WHERE schemaname NOT IN ('pg_catalog', 'information_schema')""",
    "vistas": """
        SELECT schemaname || '.' || viewname, definition FROM pg_views
        WHERE schemaname NOT IN ('pg_catalog', 'information_schema')""",
    "funciones": """
        SELECT n.nspname || '.' || p.proname, p.prosrc FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')""",
    "disparadores": """
        SELECT c.relname || '.' || t.tgname, pg_get_triggerdef(t.oid) FROM pg_trigger t
        JOIN pg_class c ON c.oid = t.tgrelid WHERE NOT t.tgisinternal""",
    "tipos enumerados": """
        SELECT t.typname, e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid""",
    "nombres de columnas": """
        SELECT table_schema || '.' || table_name, column_name FROM information_schema.columns
        WHERE table_schema NOT IN ('pg_catalog', 'information_schema')""",
}


def _comillas(nombre: str) -> str:
    return '"' + nombre.replace('"', '""') + '"'


def revisar_base(conexion: Connection | Engine, marcas: Iterable[Marca] | Buscador, *, esquema: bool = True,
                 exigir_lectura: bool = True) -> Revision:
    """Busca las marcas en todas las tablas y columnas que existan en la base (por reflexión), más el texto del
    esquema. `conexion` puede ser un motor o una conexión abierta (ve también lo no confirmado de esa conexión).

    Si una tabla no se puede leer con esta cuenta queda en `ilegibles`; con `exigir_lectura` (por omisión) eso
    lanza: un canario que no pudo mirar una tabla no puede decir que está limpia."""
    if isinstance(conexion, Engine):
        with conexion.connect() as c:
            return revisar_base(c, marcas, esquema=esquema, exigir_lectura=exigir_lectura)
    b = marcas if isinstance(marcas, Buscador) else Buscador(marcas)
    r = Revision()
    insp = inspect(conexion)
    pg = conexion.dialect.name == "postgresql"
    esquemas = [None]
    if pg:
        esquemas = [e for e in insp.get_schema_names() if not e.startswith(_ESQUEMAS_DEL_SISTEMA)]
    for esquema_ in esquemas:
        nombres = list(insp.get_table_names(schema=esquema_)) + list(insp.get_view_names(schema=esquema_))
        if pg:
            nombres += list(insp.get_materialized_view_names(schema=esquema_))
        for tabla in sorted(set(nombres)):
            visible = tabla if esquema_ in (None, "public") else f"{esquema_}.{tabla}"
            columnas = [c["name"] for c in insp.get_columns(tabla, schema=esquema_)]
            r.columnas[visible] = columnas
            llave = [c for c in (insp.get_pk_constraint(tabla, schema=esquema_).get("constrained_columns") or [])
                     if c in columnas]
            origen = (_comillas(esquema_) + "." if esquema_ else "") + _comillas(tabla)
            # PostgreSQL entrega cada valor como lo escribe el servidor (el texto exacto de un JSON, por ejemplo)
            lista = ", ".join(f"CAST({_comillas(c)} AS TEXT) AS {_comillas(c)}" if pg else _comillas(c) for c in columnas)
            try:
                with conexion.begin_nested() if pg else _nada():
                    filas = conexion.execute(text(f"SELECT {lista} FROM {origen}")).mappings().all()
            except Exception as x:  # noqa: BLE001 - sin permiso de lectura, vista rota…
                r.ilegibles.append(f"{visible} ({type(x).__name__})")
                continue
            r.tablas[visible] = len(filas)
            for n, fila in enumerate(filas, 1):
                quien = ", ".join(f"{c}={fila[c]}" for c in llave) or f"fila {n}"
                for c in columnas:
                    valor = fila[c]
                    if valor is None:
                        continue
                    r.celdas += 1
                    r.hallazgos += b.en_valor(valor, f"base: {visible}.{c}", quien)
    if esquema:
        if pg:
            for nombre, consulta in _TEXTO_ESQUEMA_PG.items():
                try:
                    with conexion.begin_nested():
                        filas = conexion.execute(text(consulta)).all()
                except Exception as x:  # noqa: BLE001
                    r.ilegibles.append(f"esquema: {nombre} ({type(x).__name__})")
                    continue
                r.extras.append(f"{nombre} ({len(filas)})")
                for donde, contenido in filas:
                    r.hallazgos += b.en_texto(f"{donde}\n{contenido or ''}", f"esquema: {nombre}", str(donde))
        elif conexion.dialect.name == "sqlite":
            filas = conexion.execute(text("SELECT type, name, sql FROM sqlite_master")).all()
            r.extras.append(f"definiciones del esquema ({len(filas)})")
            for tipo, nombre, sql in filas:
                r.hallazgos += b.en_texto(f"{nombre}\n{sql or ''}", "esquema: definiciones", f"{tipo} {nombre}")
    if r.ilegibles and exigir_lectura:
        raise PermissionError("El canario no pudo leer: " + "; ".join(r.ilegibles)
                              + ". Revisa con una cuenta que lea toda la base (o pasa exigir_lectura=False y "
                                "trata `ilegibles` aparte).")
    return r


class _nada:
    def __enter__(self):
        return None

    def __exit__(self, *_):
        return False


# ---------------------------------------------------------------- volcado de PostgreSQL y archivo de SQLite

_FILA_DE_VOLCADO = re.compile(r'INSERT INTO (?:[\w"]+\.)?"?(\w+)"? ')


def ruta_pg_dump() -> str | None:
    """`pg_dump` del sistema: CANARIO_PG_DUMP, el camino de búsqueda o las carpetas usuales de PostgreSQL."""
    candidatos = [os.environ.get("CANARIO_PG_DUMP"), shutil.which("pg_dump")]
    candidatos += sorted(glob("/usr/lib/postgresql/*/bin/pg_dump"), reverse=True)
    return next((c for c in candidatos if c and Path(c).is_file()), None)


def volcar_postgresql(url, ejecutable: str | None = None) -> str:
    """Texto completo de `pg_dump` (esquema y datos, con INSERT) de la base de esa URL de SQLAlchemy. La clave, si
    la hay, va por el entorno del proceso hijo: nunca en la línea de órdenes ni en la salida."""
    from sqlalchemy.engine import make_url

    u = make_url(url) if isinstance(url, str) else url
    ejecutable = ejecutable or ruta_pg_dump()
    if ejecutable is None:
        raise FileNotFoundError("No se encontró pg_dump (define CANARIO_PG_DUMP).")
    entorno = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    if u.password:
        entorno["PGPASSWORD"] = u.password
    orden = [ejecutable, "--inserts", "--no-owner", "-h", u.host or "127.0.0.1", "-p", str(u.port or 5432),
             "-U", u.username or "", "-d", u.database or ""]
    r = subprocess.run(orden, env=entorno, capture_output=True, timeout=300)
    if r.returncode != 0:
        raise RuntimeError(f"pg_dump terminó con error {r.returncode}: {r.stderr.decode(errors='replace')[-400:]}")
    return r.stdout.decode("utf-8", errors="replace")


def revisar_volcado(volcado: str, marcas: Iterable[Marca] | Buscador) -> list[Hallazgo]:
    """Busca las marcas en un volcado de texto, línea por línea. En el hallazgo quedan el número de línea y, si
    la línea es una fila de datos, su tabla («línea 1088, tabla parametros_mensuales»)."""
    b = marcas if isinstance(marcas, Buscador) else Buscador(marcas)
    salida = []
    for n, linea in enumerate(volcado.splitlines(), 1):
        fila = _FILA_DE_VOLCADO.match(linea)
        salida += b.en_texto(linea, "volcado", f"línea {n}" + (f", tabla {fila.group(1)}" if fila else ""))
    return salida


def revisar_completo(motor: Engine, marcas: Iterable[Marca] | Buscador, *, url_volcado: str | None = None) -> Revision:
    """`revisar_base` y además el respaldo de esa base: el archivo en SQLite; el volcado `pg_dump` en PostgreSQL
    (con `url_volcado`, la URL de una cuenta que pueda volcar la base, si hay `pg_dump` en la máquina). Lo que se
    revisó de más queda anotado en `extras`; los hallazgos del respaldo llevan «volcado» o «archivo» como lugar.

    Ojo en SQLite después de vaciar columnas antiguas: lo borrado sigue en las páginas libres del archivo hasta
    que se compacta (VACUUM). Este buscador lo ve, igual que quien se lleve el archivo."""
    b = marcas if isinstance(marcas, Buscador) else Buscador(marcas)
    r = revisar_base(motor, b)
    if motor.dialect.name == "sqlite" and archivos_sqlite(motor):
        r.hallazgos += revisar_archivo_sqlite(motor, b)
        r.extras.append("archivo de la base")
    elif motor.dialect.name == "postgresql" and url_volcado and ruta_pg_dump():
        r.hallazgos += revisar_volcado(volcar_postgresql(url_volcado), b)
        r.extras.append("volcado pg_dump")
    return r


def archivos_sqlite(conexion: Connection | Engine) -> list[Path]:
    """El archivo de una base SQLite y sus acompañantes (diario y registro de escritura anticipada)."""
    motor = conexion if isinstance(conexion, Engine) else conexion.engine
    if motor.dialect.name != "sqlite" or not motor.url.database or motor.url.database == ":memory:":
        return []
    base = Path(motor.url.database)
    return [p for p in (base, Path(f"{base}-wal"), Path(f"{base}-journal")) if p.is_file()]


def revisar_archivo_sqlite(conexion: Connection | Engine, marcas: Iterable[Marca] | Buscador) -> list[Hallazgo]:
    """Busca las marcas en los bytes del archivo de la base (también en páginas libres, donde queda lo borrado):
    como texto en UTF-8, Latin-1 y UTF-16. Los números guardados como enteros no se ven aquí: los cubre
    `revisar_base`, que convierte cada celda a texto."""
    b = marcas if isinstance(marcas, Buscador) else Buscador(marcas)
    salida = []
    for ruta in archivos_sqlite(conexion):
        salida += b.en_bytes(ruta.read_bytes(), "archivo", ruta.name)
    return salida
