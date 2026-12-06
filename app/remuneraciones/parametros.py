"""Indicadores previsionales por mes (tabla parametros_mensuales).

Cambian todos los meses (UF, UTM, comisiones de AFP, SIS, topes en UF), por eso no están en el código: se cargan
desde un JSON con el mismo formato de `parametros_previred.json` y se pueden reemplazar cuando Previred publica
el PDF «Indicadores Previsionales» de cada mes.
"""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..modelos import ParametroMensual

ARCHIVO_INICIAL = Path(__file__).with_name("parametros_previred.json")
OBLIGATORIOS = ("uf", "utm", "ingreso_minimo", "tope_afp_uf", "tope_cesantia_uf", "afp", "aporte_empleador_afp", "sis",
                "expectativa_vida", "rentabilidad_protegida", "salud_legal", "ccaf_salud", "cesantia", "accidentes_base",
                "asignacion_familiar", "impuesto_unico", "jornada_semanal")


class ParametrosFaltantes(LookupError):
    pass


def validar(p: dict) -> None:
    faltan = [k for k in OBLIGATORIOS if k not in p]
    if faltan:
        raise ValueError(f"Período {p.get('periodo')}: faltan {', '.join(faltan)}")
    if not p["afp"] or any("trabajador" not in v for v in p["afp"].values()):
        raise ValueError("Cada AFP necesita su tasa de cargo del trabajador.")
    for k in ("indefinido", "indefinido_11", "plazo_fijo"):
        if k not in p["cesantia"]:
            raise ValueError(f"Falta la tasa de cesantía «{k}».")
    if float(p["uf"]) <= 0 or int(p["utm"]) <= 0:
        raise ValueError("UF y UTM deben ser positivas.")


def cargar(s: Session, contenido: dict) -> list[str]:
    """Inserta o reemplaza los períodos del JSON. Devuelve los períodos cargados."""
    cargados = []
    for p in contenido["periodos"]:
        validar(p)
        datos = {k: v for k, v in p.items() if k not in ("periodo", "fuente")}
        fila = s.get(ParametroMensual, p["periodo"])
        if fila is None:
            s.add(ParametroMensual(periodo=p["periodo"], datos=datos, fuente=p.get("fuente", "")[:300]))
        else:
            fila.datos, fila.fuente = datos, p.get("fuente", "")[:300]
        cargados.append(p["periodo"])
    s.flush()
    return cargados


def cargar_archivo(s: Session, ruta: str | Path = ARCHIVO_INICIAL) -> list[str]:
    return cargar(s, json.loads(Path(ruta).read_text(encoding="utf-8")))


def obtener(s: Session, periodo: str) -> dict:
    fila = s.get(ParametroMensual, periodo)
    if fila is None:
        raise ParametrosFaltantes(f"Aún no están cargados los indicadores previsionales de {periodo[5:]}-{periodo[:4]}. "
                                  "Previred los publica a comienzos del mes siguiente.")
    return {**fila.datos, "periodo": periodo, "fuente": fila.fuente}


def periodos(s: Session) -> list[str]:
    return list(s.scalars(select(ParametroMensual.periodo).order_by(ParametroMensual.periodo.desc())))
