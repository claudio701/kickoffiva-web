"""Lectura del Registro de Compras y Ventas (RCV) que se descarga en sii.cl (archivo CSV separado por «;»).

Se reconocen las columnas por su nombre, sin depender del orden, porque el SII agrega columnas con el tiempo.
Las notas de crédito (TIPOS_RESTA: 60, 61, 106 y 112) restan; el resto suma.

La sincronización no vuelve a leer un libro cuyo archivo es idéntico al de la última vez (compara huella_libro).
VERSION_LECTURA va dentro de esa huella: al cambiar cómo se leen los montos se sube, y la pasada siguiente vuelve a
leer una vez cada libro ya cargado, en vez de dejar guardado lo que se leyó con la regla vieja.

Los mensajes de error no llevan nunca el contenido del archivo (un monto, un folio, un RUT, un nombre): dicen qué
falló y, a lo más, en qué fila. Así se pueden mostrar a la persona y pueden quedar en un registro.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime

TIPOS_RESTA = {60, 61, 106, 112}  # notas de crédito: 60 papel, 61 electrónica; 106 y 112 de exportación
VERSION_LECTURA = "2"  # súbela si cambia cómo se leen los montos (p. ej. TIPOS_RESTA): relee los libros ya cargados
MAX_FILAS = 20_000


class RCVInvalido(ValueError):
    pass


def huella_libro(contenido: bytes) -> str:
    """Huella con que la sincronización reconoce un archivo ya cargado: SHA-256 de «rcv<VERSION_LECTURA>:» más el
    archivo, en hexadecimal (64 caracteres, el mismo formato de antes). Con la versión adentro, un archivo idéntico
    deja de coincidir con la huella guardada cuando cambia la manera de leerlo."""
    return hashlib.sha256(f"rcv{VERSION_LECTURA}:".encode() + contenido).hexdigest()


@dataclass
class Linea:
    tipo_dte: int
    folio: str
    fecha: date | None
    rut: str
    razon_social: str
    exento: int
    neto: int
    iva: int
    total: int


def _normal(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


# columna lógica -> nombres posibles (normalizados) en el archivo del SII
COLUMNAS = {
    "tipo_dte": ["tipo doc", "tipo documento", "tipo dte"],
    "folio": ["folio"],
    "fecha": ["fecha docto", "fecha documento", "fecha emision"],
    "rut": ["rut proveedor", "rut cliente", "rut emisor", "rut receptor"],
    "razon_social": ["razon social"],
    "exento": ["monto exento"],
    "neto": ["monto neto"],
    "iva": ["monto iva recuperable", "monto iva"],
    "total": ["monto total"],
}
OBLIGATORIAS = ["tipo_dte", "folio", "neto", "iva", "total"]
# Montos de columnas que pueden faltar: la lectura estricta los toma como 0 si la columna no viene o la celda está
# vacía, igual que la lectura normal (_entero)
OPCIONALES_EN_CERO = {"exento"}


def _entero(v: str) -> int:
    v = (v or "").strip().replace(".", "").replace(" ", "")
    if not v:
        return 0
    v = v.replace(",", ".")
    try:
        return round(float(v))
    except (ValueError, OverflowError):  # texto que no es número, «nan», «inf» o un número fuera de rango
        pass
    # Fuera del bloque anterior y sin el valor: ni este error ni el que lo causó llevan lo que decía la celda.
    raise RCVInvalido("Monto inválido.")


def _fecha(v: str) -> date | None:
    v = (v or "").strip()
    for formato in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(v[:10], formato).date()
        except ValueError:
            continue
    return None


def leer(contenido: bytes, *, estricto: bool = False) -> tuple[str, list[Linea]]:
    """Devuelve (libro, líneas). libro = "compras" o "ventas" según las columnas del archivo."""
    for codificacion in ("utf-8-sig", "latin-1"):
        try:
            texto = contenido.decode(codificacion)
            break
        except UnicodeDecodeError:
            continue
    filas = list(csv.reader(io.StringIO(texto), delimiter=";"))
    if not filas:
        raise RCVInvalido("El archivo está vacío.")
    encabezado = [_normal(c) for c in filas[0]]
    indice: dict[str, int] = {}
    for logica, nombres in COLUMNAS.items():
        for nombre in nombres:  # en orden de preferencia
            if nombre in encabezado:
                indice[logica] = encabezado.index(nombre)
                break
    faltan = [c for c in OBLIGATORIAS if c not in indice]
    if faltan:
        raise RCVInvalido("No parece un archivo del Registro de Compras y Ventas del SII (faltan columnas: "
                          + ", ".join(faltan) + ").")
    if "rut proveedor" in encabezado:
        libro = "compras"
    elif "rut cliente" in encabezado:
        libro = "ventas"
    else:
        raise RCVInvalido("No se pudo saber si el archivo es de compras o de ventas.")

    lineas = []
    for numero, fila in enumerate(filas[1:], start=2):  # número de fila dentro del archivo (la 1 es el encabezado)
        if not any(c.strip() for c in fila):
            continue
        if len(lineas) >= MAX_FILAS:
            raise RCVInvalido(f"El archivo tiene más de {MAX_FILAS} documentos.")
        g = lambda k: fila[indice[k]] if k in indice and indice[k] < len(fila) else ""  # noqa: E731
        try:
            tipo = int(g("tipo_dte").strip())
        except ValueError:
            if estricto:
                raise RCVInvalido("El archivo trae una fila que no se pudo leer.") from None
            continue  # filas de totales o resúmenes
        if estricto:
            if len(g("folio").strip()) > 20 or len(g("rut").strip()) > 12:
                raise RCVInvalido("El archivo trae una fila que no se pudo leer.")
            fecha = g("fecha").strip()
            if fecha and (not re.fullmatch(r"\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2}|\d{2}-\d{2}-\d{4}", fecha)
                          or _fecha(fecha) is None):
                raise RCVInvalido("El archivo trae una fila que no se pudo leer.")
            for campo in ("exento", "neto", "iva", "total"):
                valor = g(campo).strip().replace(" ", "")
                if campo in OPCIONALES_EN_CERO and not valor:
                    continue
                if not re.fullmatch(r"-?(?:\d+|\d{1,3}(?:\.\d{3})+)(?:,0+)?", valor):
                    raise RCVInvalido("El archivo trae un monto que no se pudo leer.")
        signo = -1 if tipo in TIPOS_RESTA else 1
        try:
            def monto(k):
                if estricto:
                    valor = g(k).strip().replace(" ", "")
                    if k in OPCIONALES_EN_CERO and not valor:
                        return 0
                    return int(valor.replace(".", "").split(",", 1)[0])
                return _entero(g(k))
            exento, neto, iva, total = (signo * abs(monto(k)) for k in ("exento", "neto", "iva", "total"))
        except RCVInvalido:  # se dice la fila, nunca lo que traía la celda
            raise RCVInvalido(f"El archivo trae un monto que no se pudo leer (fila {numero}).") from None
        lineas.append(Linea(
            tipo_dte=tipo, folio=g("folio").strip()[:20], fecha=_fecha(g("fecha")),
            rut=g("rut").strip()[:12], razon_social=g("razon_social").strip()[:200],
            exento=exento, neto=neto, iva=iva, total=total,
        ))
    if not lineas:
        raise RCVInvalido("El archivo no trae documentos.")
    return libro, lineas
