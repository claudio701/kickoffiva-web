"""Cada artículo que cita el módulo de prescripción existe y está vigente en la biblioteca local (biblioteca/codigos,
texto oficial BCN). Las normas que no están en la biblioteca se verificaron en BCN y van en NORMAS_SOLO_BCN.

La biblioteca vive fuera del proyecto (en el repositorio del agente legal): si no está, la prueba se salta.
"""

import json
import re
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
BIBLIOTECA = RAIZ.parents[2] / "biblioteca" / "codigos"
FUENTES = [RAIZ / "app" / "prescripcion" / n for n in ("calculo.py", "escritos.py", "tramite.py")]

CUERPOS = {
    "CT": "ctrib", "Código Tributario": "ctrib",
    "CC": "cc", "Código Civil": "cc",
    "CPC": "cpc", "Código de Procedimiento Civil": "cpc",
    "COT": "cot", "Código Orgánico de Tribunales": "cot",
    "CCom": "ccom", "Código de Comercio": "ccom",
    "Ley 18.092": "l18092", "Ley 19.496": "l19496",
    "Ley de Tránsito": "ltransito", "Ley de Tránsito (DFL 1 de 2007)": "ltransito",
}
# Verificadas directamente en BCN (LeyChile) el 08-11-2026; no están en la biblioteca local.
NORMAS_SOLO_BCN = {"Ley 18.287", "Ley 15.231", "DS 307", "DS 900", "DS MOP 900", "Ley de Concesiones", "Ley 19.628", "Ley 21.713"}

_NOMBRES = "|".join(sorted(map(re.escape, CUERPOS), key=len, reverse=True))
# «CT art. 201», «CC arts. 2509 N° 1 y 2520», «Código Civil, artículos 2492, 2493 y 2514», «artículo 822 del Código de Comercio»
# Sin cuantificadores anidados (evita retroceso exponencial): se captura un tramo corto y después se sacan los números.
_TRAMO = r"(\d[\d ,y°NincbisterlaABC.)]{0,60})"
_DIRECTA = re.compile(rf"\b({_NOMBRES}),? (?:arts?\.|artículos?) {_TRAMO}")
_INVERSA = re.compile(rf"\b(?:artículos?|arts?\.) {_TRAMO} del ({_NOMBRES})\b")


def _numeros(texto: str) -> list[str]:
    texto = re.sub(r"(inc\.|inciso|N°) ?\w+|letra \w\)", "", texto)
    nums = re.findall(r"\d+(?: bis| ter| [ABC]\b)?", texto)  # «50 A» y «39 B» se guardan como «50 a» y «39 b» en la biblioteca
    return [n.lower() for n in nums if not re.fullmatch(r"(19|20)\d\d", n)]


def citas() -> set[tuple[str, str]]:
    encontradas = set()
    for f in FUENTES:
        t = re.sub(r"\s+", " ", f.read_text(encoding="utf-8").replace('"\n', "").replace('" "', ""))
        for cuerpo, nums in _DIRECTA.findall(t):
            encontradas |= {(CUERPOS[cuerpo], n) for n in _numeros(nums)}
        for nums, cuerpo in _INVERSA.findall(t):
            encontradas |= {(CUERPOS[cuerpo], n) for n in _numeros(nums)}
    return encontradas


@pytest.mark.skipif(not BIBLIOTECA.exists(), reason="biblioteca/codigos no está disponible en este entorno")
def test_toda_cita_existe_y_esta_vigente_en_la_biblioteca():
    encontradas = citas()
    assert len(encontradas) >= 38, "el extractor dejó de reconocer las citas"
    cache: dict[str, dict] = {}
    faltan = []
    for slug, art in sorted(encontradas):
        if slug not in cache:
            j = json.loads((BIBLIOTECA / f"{slug}.json").read_text(encoding="utf-8"))
            cache[slug] = {a["art"]: a for a in j["articulos"]}
        a = cache[slug].get(art)
        if a is None or a.get("derogado") not in (None, "no derogado", False):
            faltan.append(f"{slug} {art}")
    assert not faltan, "Citas que no están (o están derogadas) en la biblioteca: " + ", ".join(faltan)


def test_las_normas_fuera_de_la_biblioteca_estan_declaradas():
    """Si se cita una ley que no está en la biblioteca, debe estar en la lista de normas verificadas en BCN."""
    texto = " ".join(f.read_text(encoding="utf-8") for f in FUENTES)
    leyes = set(re.findall(r"\b(Ley \d{2}\.\d{3}|DS(?: MOP)? \d+)\b", texto))
    en_biblioteca = {"Ley 18.092", "Ley 19.496", "Ley 18.290"}
    sin_declarar = sorted(l for l in leyes - en_biblioteca if l not in NORMAS_SOLO_BCN)
    assert not sin_declarar, f"Leyes citadas sin verificar: {sin_declarar}"
