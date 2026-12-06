"""Clasifica cada compra en su cuenta de gasto o costo.

1. Reglas por nombre del proveedor (gratis e inmediatas): Copec -> combustibles, Enel -> servicios básicos, etc.
   No sale ningún dato del sistema.
2. Lo que las reglas no reconocen lo puede ordenar Claude (con `clasificar_con_ia`), SOLO si el interruptor
   CLASIFICADOR_IA está encendido (por omisión está apagado: nada sale hacia la IA). Encendido, sale lo mínimo:
   - cada nombre de proveedor una sola vez (sin repetir por cada compra);
   - un número de orden local (0, 1, 2…) en vez del número interno del documento;
   - un tramo de monto (hasta 100 mil, hasta 1 millón, más de 1 millón) en vez del monto;
   - nunca el RUT, el folio, la fecha ni dato alguno de la empresa.
   La respuesta se aplica a todas las compras pendientes de ese proveedor.
La persona siempre puede cambiar la cuenta después (PUT /api/contabilidad/documentos/{id}/cuenta).
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata

from .config import config

log = logging.getLogger("kickoffiva.clasificador")

MAX_PROVEEDORES = 200  # nombres distintos por llamada; el resto queda pendiente para la siguiente
MAX_LARGO_NOMBRE = 120
MENSAJE_APAGADO = ("Por ahora ordenamos tus compras solo con reglas automáticas: ningún dato de tu empresa sale de "
                   "KickoffIVA. Si necesitas cambiar la cuenta de una compra, escríbenos por WhatsApp.")
TRAMOS = ((100_000, "hasta 100 mil"), (1_000_000, "hasta 1 millón"))
TRAMO_MAYOR = "más de 1 millón"


def ia_encendida() -> bool:
    """El interruptor CLASIFICADOR_IA, leído en cada llamada (lo consultan la ruta y `clasificar_con_ia`)."""
    return bool(config.clasificador_ia)


def tramo(monto: int) -> str:
    """Tramo de monto que se le muestra a la IA en vez del monto (las notas de crédito cuentan por su valor)."""
    valor = abs(int(monto or 0))
    for tope, nombre in TRAMOS:
        if valor <= tope:
            return nombre
    return TRAMO_MAYOR

CUENTAS = {
    "5.1.01": "Costo de ventas (mercadería para revender)",
    "5.2.01": "Gastos generales",
    "5.2.02": "Remuneraciones",
    "5.2.03": "Arriendos",
    "5.2.04": "Servicios básicos (luz, agua, gas, teléfono, internet)",
    "5.2.05": "Honorarios y asesorías",
    "5.2.06": "Combustibles y transporte",
    "5.3.01": "Gastos financieros (bancos, intereses, comisiones)",
    "1.2.01": "Activo fijo (equipos, muebles, vehículos)",
}

REGLAS: list[tuple[str, list[str]]] = [
    ("5.2.06", ["COPEC", "SHELL", "ENEX", "PETROBRAS", "ARAMCO", "COMBUSTIBLE", "ESTACION DE SERVICIO", "AUTOPISTA",
                "PEAJE", "COSTANERA NORTE", "VESPUCIO", "TRANSPORTE", "UBER", "CABIFY", "TURBUS", "PULLMAN"]),
    ("5.2.04", ["ENEL", "CGE", "CHILQUINTA", "SAESA", "FRONTEL", "AGUAS ANDINAS", "ESVAL", "ESSBIO", "NUEVOSUR",
                "AGUAS DEL", "METROGAS", "LIPIGAS", "ABASTIBLE", "GASCO", "ENTEL", "MOVISTAR", "TELEFONICA", "CLARO",
                "WOM", "VTR", "MUNDO PACIFICO", "GTD", "ELECTRICA", "SANITARIA"]),
    ("5.2.03", ["ARRIENDO", "INMOBILIARIA", "RENTAS"]),
    ("5.2.05", ["ASESORIA", "ASESORES", "CONSULTORA", "CONSULTORES", "ABOGADOS", "CONTADORES", "AUDITORES",
                "AUDITORIA"]),
    ("5.3.01", ["BANCO", "FINANCIERA", "TRANSBANK", "GETNET", "MERCADO PAGO", "SERVIPAG"]),
    ("5.1.01", ["DISTRIBUIDORA", "MAYORISTA", "IMPORTADORA", "ALVI", "COMERCIAL CCU", "EMBOTELLADORA",
                "AGROSUPER", "SOPROLE", "COLUN", "CAROZZI"]),
    ("1.2.01", ["SODIMAC MAQUINARIA", "AUTOMOTORA", "COMPUTACION"]),
]


def _normal(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().upper()
    return re.sub(r"[^A-Z0-9 ]+", " ", s)


def por_reglas(razon_social: str) -> str | None:
    n = f" {_normal(razon_social)} "
    for cuenta, claves in REGLAS:
        if any(f" {c} " in n or n.strip().startswith(c) for c in claves):
            return cuenta
    return None


ESQUEMA = {
    "type": "object",
    "properties": {
        "clasificaciones": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "integer"}, "cuenta": {"type": "string", "enum": list(CUENTAS)}},
                "required": ["id", "cuenta"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["clasificaciones"],
    "additionalProperties": False,
}


def minimizar(items: list[dict]) -> tuple[list[dict], list[list[int]]]:
    """De las compras pendientes a lo único que puede salir: [{"id": orden local, "proveedor", "tramo"}], con cada
    proveedor una sola vez, y aparte (se queda aquí) qué documentos corresponden a cada orden. El tramo es el de la
    compra más grande de ese proveedor. Los nombres vacíos no se envían."""
    orden: dict[str, int] = {}
    salida: list[dict] = []
    documentos: list[list[int]] = []
    mayor: list[int] = []
    for item in items:
        nombre = re.sub(r"\s+", " ", str(item.get("proveedor") or "")).strip()[:MAX_LARGO_NOMBRE]
        clave = _normal(nombre).strip()
        if not clave:
            continue
        i = orden.get(clave)
        if i is None:
            if len(salida) >= MAX_PROVEEDORES:
                continue
            i = orden[clave] = len(salida)
            salida.append({"id": i, "proveedor": nombre, "tramo": ""})
            documentos.append([])
            mayor.append(0)
        documentos[i].append(item["id"])
        mayor[i] = max(mayor[i], abs(int(item.get("neto") or 0)))
    for i, fila in enumerate(salida):
        fila["tramo"] = tramo(mayor[i])
    return salida, documentos


def clasificar_con_ia(items: list[dict], cliente=None) -> dict[int, str]:
    """items: [{"id", "proveedor", "neto"}] (id = número interno del documento). Devuelve {id: cuenta}.
    Con CLASIFICADOR_IA apagado no envía nada y devuelve {}. Si la IA falla, devuelve {} (las reglas bastan)."""
    if not items or not ia_encendida():
        return {}
    proveedores, documentos = minimizar(items)
    if not proveedores:
        return {}
    if cliente is None:
        from kiko.agente import _anthropic  # mismo proveedor que Kidzalito (API, Google Cloud o Vertex)
        cliente = _anthropic()
    from kiko import config as kcfg
    plan = "\n".join(f"- {c}: {n}" for c, n in CUENTAS.items())
    datos = json.dumps(proveedores, ensure_ascii=False)
    try:
        r = cliente.messages.create(
            model=kcfg.MODELO,
            max_tokens=16000,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": ESQUEMA}},
            system=("Eres contador en Chile. Clasificas a los proveedores de una pyme en la cuenta de gasto o costo "
                    "correcta, según el nombre del proveedor y el tramo de monto de sus compras. Si no es claro, usa "
                    "5.2.01 Gastos generales."),
            messages=[{"role": "user", "content": f"Cuentas posibles:\n{plan}\n\nProveedores (JSON):\n{datos}"}],
        )
        texto = next((b.text for b in r.content if b.type == "text"), "")
        salida = json.loads(texto)
        asignadas: dict[int, str] = {}
        for c in salida.get("clasificaciones", []):
            i, cuenta = c.get("id"), c.get("cuenta")
            if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < len(documentos) and cuenta in CUENTAS:
                for doc_id in documentos[i]:
                    asignadas[doc_id] = cuenta
        return asignadas
    except Exception as x:  # noqa: BLE001
        # sin traza ni mensaje: el error del proveedor puede repetir lo que se le envió
        log.error("La clasificación con IA falló (%s); quedan las reglas", type(x).__name__)
        return {}
