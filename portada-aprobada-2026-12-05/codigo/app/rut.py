"""RUT chileno: limpieza, validación del dígito verificador y formato."""

from __future__ import annotations

import re


def limpiar(raw: str) -> str:
    return re.sub(r"[^0-9kK]", "", str(raw or "")).upper()


def valido(raw: str) -> bool:
    s = limpiar(raw)
    if not 7 <= len(s) <= 9 or not s[:-1].isdigit():
        return False
    cuerpo, dv = s[:-1], s[-1]
    suma, factor = 0, 2
    for d in reversed(cuerpo):
        suma += int(d) * factor
        factor = 2 if factor == 7 else factor + 1
    r = 11 - suma % 11
    return dv == {11: "0", 10: "K"}.get(r, str(r))


def normalizar(raw: str) -> str:
    """'12.345.678-5' -> '12345678-5' (sin ceros a la izquierda). Supone un RUT válido."""
    s = limpiar(raw)
    return f"{int(s[:-1])}-{s[-1]}"


def formatear(raw: str) -> str:
    cuerpo, dv = normalizar(raw).split("-")
    return f"{int(cuerpo):,}".replace(",", ".") + "-" + dv
