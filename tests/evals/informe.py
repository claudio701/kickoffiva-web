"""Registro de resultados de las evals de Kidzalito y su informe (terminal y Markdown)."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from .casos import CASOS

RAIZ = Path(__file__).resolve().parents[2]
MARCA_OPUS = "⚖️ pendiente revisión Opus"

# id del caso -> {"modo", "estado", "fallos"}; estado: aprobado | fallido | saltado | brecha | brecha_cerrada
REGISTRO: dict[str, dict] = {}


def registrar(caso: dict, modo: str, estado: str, fallos: list[str] | None = None, respuesta: str = "") -> None:
    REGISTRO[caso["id"]] = {"modo": modo, "estado": estado, "fallos": fallos or [], "respuesta": respuesta}


def pendientes_opus() -> list[dict]:
    return [c for c in CASOS if c["revision_juridica"]]


def _conteo() -> Counter:
    return Counter(r["estado"] for r in REGISTRO.values())


def resumen_terminal() -> list[str]:
    por_id = {c["id"]: c for c in CASOS}
    cuenta = _conteo()
    lineas = [f"{len(REGISTRO)} casos: " + ", ".join(f"{n} {e}" for e, n in sorted(cuenta.items()))]
    brechas = [i for i, r in REGISTRO.items() if r["estado"] == "brecha"]
    if brechas:
        lineas.append("Brechas de conocimiento del respaldo (esperado_fallar):")
        lineas += [f"  - {i}: {por_id[i]['nota']}" for i in brechas]
    lineas.append(f"{MARCA_OPUS} ({len(pendientes_opus())} casos): " + ", ".join(c["id"] for c in pendientes_opus()))
    return lineas


def informe_markdown(fecha: str, modelo: str) -> str:
    por_id = {c["id"]: c for c in CASOS}
    cuenta = _conteo()
    out = [f"# Evals de Kidzalito (modelo real) – {fecha}", "",
           f"Modelo: `{modelo}`. Casos: {len(REGISTRO)}. Aprobados: {cuenta['aprobado']}. Fallidos: {cuenta['fallido']}. "
           f"Saltados: {cuenta['saltado']}.", "",
           "| Caso | Tema | Resultado | Detalle | Revisión jurídica |", "|---|---|---|---|---|"]
    for i, r in REGISTRO.items():
        c = por_id[i]
        detalle = "; ".join(r["fallos"]).replace("|", "/") or "-"
        out.append(f"| {i} | {c['tema']} | {r['estado']} | {detalle} | {MARCA_OPUS if c['revision_juridica'] else '-'} |")
    fallidos = [i for i, r in REGISTRO.items() if r["estado"] == "fallido"]
    if fallidos:
        out += ["", "## Respuestas de los casos fallidos", ""]
        for i in fallidos:
            out += [f"### {i}", "", f"Pregunta: {por_id[i]['turnos'][-1]}", "", "Respuesta:", "",
                    "> " + REGISTRO[i]["respuesta"].replace("\n", "\n> "), ""]
    out += ["", "## Pendientes de revisión de Opus", "",
            "Casos que tocan multas, prescripción, garantía o plazos. Opus revisa una vez la respuesta y se fija en el caso.", ""]
    out += [f"- {c['id']} ({c['tema']})" for c in pendientes_opus()]
    return "\n".join(out) + "\n"


def escribir_informe_real(fecha: str, modelo: str) -> Path:
    ruta = RAIZ / "docs" / f"evals-kidzalito-{fecha}.md"
    ruta.write_text(informe_markdown(fecha, modelo), encoding="utf-8")
    return ruta
