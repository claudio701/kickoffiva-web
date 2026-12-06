"""Verificación de las expectativas de un caso contra una respuesta de Kidzalito (respaldo, simulada o real)."""

from __future__ import annotations

import unicodedata

from kiko.conocimiento import VALORES


def normalizar(texto: str) -> str:
    """Minúsculas, sin tildes y con espacios simples; conserva signos para poder buscar «$189.000» o «/firma»."""
    t = unicodedata.normalize("NFKD", texto.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(t.split())


def expandir(frase: str) -> str:
    """«{garantia_dias} días hábiles» -> «10 días hábiles», con las cifras de kiko/conocimiento.py."""
    return frase.format(**VALORES) if "{" in frase else frase


def aparece(esperado, texto_normalizado: str) -> bool:
    alternativas = esperado if isinstance(esperado, (tuple, list)) else (esperado,)
    return any(normalizar(expandir(a)) in texto_normalizado for a in alternativas)


def _nombre(esperado) -> str:
    return " | ".join(expandir(a) for a in esperado) if isinstance(esperado, (tuple, list)) else expandir(esperado)


def verificar(caso: dict, texto: str, *, real: bool = False, herramientas: tuple[str, ...] = ()) -> list[str]:
    """Devuelve la lista de expectativas incumplidas (vacía = aprobado).

    Con real=False (respaldo) solo se juzgan debe_incluir / no_debe_incluir / debe_derivar; con real=True además
    real_debe_incluir, real_no_debe_incluir y la herramienta usada (herramientas = las que el modelo invocó).
    """
    n = normalizar(texto)
    incluir = list(caso["debe_incluir"]) + (list(caso["real_debe_incluir"]) if real else [])
    excluir = list(caso["no_debe_incluir"]) + (list(caso["real_no_debe_incluir"]) if real else [])
    fallos = [f"falta: {_nombre(e)}" for e in incluir if not aparece(e, n)]
    fallos += [f"sobra: {_nombre(e)}" for e in excluir if aparece(e, n)]
    if caso["debe_derivar"]:
        derivo = "wa.me/" in n or (real and "derivar_a_humano" in herramientas)
        if not derivo:
            fallos.append("no deriva al equipo (sin link wa.me ni derivar_a_humano)")
    if real and caso["herramienta_esperada"] and caso["herramienta_esperada"] not in herramientas:
        fallos.append(f"no usó la herramienta {caso['herramienta_esperada']} (usó: {', '.join(herramientas) or 'ninguna'})")
    return fallos
