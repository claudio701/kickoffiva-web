"""La pantalla Mi IVA muestra el remanente de crédito fiscal reajustado (art. 27 del DL 825) con lo que entrega el
cierre: `remanenteAnterior` (ya reajustado), `remanenteAnteriorSinReajuste`, `reajusteRemanente`, `mesesSinUtm` y
`nota`. La regla del reajuste se prueba en tests/test_cierre_remanente.py; aquí se fija lo que une al servidor con
la pantalla, para que un cambio en uno no rompa a la otra en silencio:

  1. el contrato de GET /api/cierre/actual: los nombres y los tipos de los campos que lee static/js/mi-iva.js;
  2. la pantalla: la plantilla trae los elementos que el guion escribe, el guion no lee campos que el servidor no
     manda, no usa la consola ni HTML armado con datos, y los textos del remanente están donde deben;
  3. el guion de verdad (si hay Node en la máquina): qué escribe con cada respuesta del servidor.

Datos inventados.
"""

import json
import re
import shutil
import subprocess
import uuid
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db import sesion
from app.miva import carga, cuentas
from app.miva.rcv import Linea

RAIZ = Path(__file__).resolve().parent.parent
GUION = (RAIZ / "static" / "js" / "mi-iva.js").read_text(encoding="utf-8")
PLANTILLA = (RAIZ / "templates" / "mi-iva.html").read_text(encoding="utf-8")
PERIODO = re.compile(r"\d{4}-(0[1-9]|1[0-2])")

# Lo que la pantalla lee del cierre y con qué tipo lo espera. `entero`: un número entero de pesos (o una cuenta de
# documentos), nunca un booleano ni un texto; `numero`: entero o decimal; `entero_o_nada`: entero o null.
CONTRATO = {
    "totalAPagar": "entero", "debitoFiscal": "entero", "creditoFiscal": "entero", "ivaAPagar": "entero",
    "ppm": "entero", "documentos": "entero", "tasaPpm": "numero", "creditoArrastrable": "entero_o_nada",
    # el remanente: lo que agrega esta pantalla
    "remanenteAnterior": "entero", "remanenteAnteriorSinReajuste": "entero", "reajusteRemanente": "entero",
    "mesesSinUtm": "meses", "nota": "texto",
}


def _entero(v) -> bool:
    return type(v) is int


def _cumple(tipo: str, v) -> bool:
    if tipo == "entero":
        return _entero(v)
    if tipo == "numero":
        return type(v) in (int, float)
    if tipo == "entero_o_nada":
        return v is None or _entero(v)
    if tipo == "meses":  # lista de «AAAA-MM», en orden y sin repetir
        return (type(v) is list and all(type(m) is str and PERIODO.fullmatch(m) for m in v)
                and v == sorted(set(v)))
    if tipo == "texto":
        return type(v) is str and bool(v.strip())
    raise AssertionError(tipo)


def _cuenta(monkeypatch) -> tuple[TestClient, int]:
    """Cuenta nueva con su empresa, por las rutas de siempre. Devuelve el cliente con sesión y el id de la empresa."""
    from app.main import app
    from app.rutas import miva as rutas_miva
    rutas_miva._limite_registro._marcas.clear()
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    c = TestClient(app, headers={"Origin": "http://testserver"})
    r = c.post("/api/auth/register", json={
        "nombre": "Persona Inventada", "email": f"rem-{uuid.uuid4().hex[:8]}@example.com", "password": "clave-segura-1",
        "consentimiento": {"terminos": True}, "empresa": {"nombre": "Pyme Inventada SpA", "rut": "76.086.428-5"}})
    assert r.status_code == 201, r.text
    return c, c.get("/api/empresa").json()["id"]


def _compra(eid: int, periodo: str, iva: int) -> None:
    """Una factura de compra traída del SII en ese período: deja `iva` de crédito fiscal."""
    neto = iva * 100 // 19
    with sesion() as s:
        carga.cargar(s, eid, periodo, "compras",
                     [Linea(33, "1", date(int(periodo[:4]), int(periodo[5:]), 3), "76.111.111-6", "Proveedor Inventado",
                            0, neto, iva, neto + iva)], origen="sii")


def _cierre(c: TestClient, periodo: str) -> dict:
    r = c.get(f"/api/cierre/actual?periodo={periodo}")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/json")
    return r.json()


def _revisar_contrato(cierre: dict) -> None:
    faltan = sorted(set(CONTRATO) - set(cierre))
    assert not faltan, f"el cierre ya no trae campos que la pantalla lee: {faltan}"
    malos = {k: type(cierre[k]).__name__ for k, tipo in CONTRATO.items() if not _cumple(tipo, cierre[k])}
    assert not malos, f"campos del cierre con un tipo que la pantalla no espera: {malos}"
    # la letra chica dice «Incluye $X de reajuste (remanente original $Y…)» bajo el monto $Z: X + Y tiene que dar Z
    assert cierre["remanenteAnterior"] == cierre["remanenteAnteriorSinReajuste"] + cierre["reajusteRemanente"]
    assert cierre["remanenteAnterior"] >= 0 and cierre["remanenteAnteriorSinReajuste"] >= 0


# ---------------------------------------------------------------- 1. contrato del servidor

def test_contrato_del_cierre_con_remanente_reajustado(monkeypatch):
    """Compra con 190.000 de IVA en 2026-10 y nada más: en 2026-11 entra como remanente, reajustado.
    190.000 / UTM 2026-11 (72.440) = 2,62 UTM; 2,62 × UTM 2026-12 (72.802) = 190.741,24 → 190.741."""
    c, eid = _cuenta(monkeypatch)
    _compra(eid, "2026-10", 190_000)
    nov = _cierre(c, "2026-11")
    _revisar_contrato(nov)
    assert (nov["remanenteAnterior"], nov["remanenteAnteriorSinReajuste"], nov["reajusteRemanente"]) == \
        (190_741, 190_000, 741)
    assert nov["mesesSinUtm"] == [] and nov["creditoArrastrable"] == 190_741
    # el mes de la compra: todavía no entra remanente (campos presentes, en cero)
    octubre = _cierre(c, "2026-10")
    _revisar_contrato(octubre)
    assert (octubre["remanenteAnterior"], octubre["remanenteAnteriorSinReajuste"], octubre["reajusteRemanente"],
            octubre["mesesSinUtm"]) == (0, 0, 0, [])


def test_contrato_del_cierre_con_meses_sin_utm(monkeypatch):
    """Remanente que cruza meses sin UTM publicada (2040-12 a 2041-02): se arrastra en pesos, sin reajuste, y el
    cierre dice qué meses faltan, como lista de «AAAA-MM» en orden."""
    c, eid = _cuenta(monkeypatch)
    _compra(eid, "2040-11", 300_000)
    cierre = _cierre(c, "2041-01")
    _revisar_contrato(cierre)
    assert cierre["mesesSinUtm"] == ["2040-12", "2041-01", "2041-02"]
    assert (cierre["remanenteAnterior"], cierre["remanenteAnteriorSinReajuste"], cierre["reajusteRemanente"]) == \
        (300_000, 300_000, 0)
    assert "Falta la UTM" in cierre["nota"]


def test_contrato_del_cierre_sin_documentos(monkeypatch):
    """Empresa recién creada: los campos del remanente vienen igual (ceros y lista vacía) y la nota siempre viene."""
    c, _ = _cuenta(monkeypatch)
    cierre = _cierre(c, "2026-11")
    _revisar_contrato(cierre)
    assert (cierre["remanenteAnterior"], cierre["remanenteAnteriorSinReajuste"], cierre["reajusteRemanente"],
            cierre["mesesSinUtm"], cierre["creditoArrastrable"], cierre["documentos"]) == (0, 0, 0, [], None, 0)
    assert cierre["nota"].startswith("Cálculo referencial")


# ---------------------------------------------------------------- 2. la pantalla (plantilla y guion)

def _trozo_del_cierre() -> str:
    """La parte del guion que pinta el cierre: pintarCierre y pintarRemanente."""
    desde, hasta = GUION.index("async function pintarCierre("), GUION.index("let hayDocumentos")
    assert desde < hasta
    return GUION[desde:hasta]


def test_el_guion_lee_del_cierre_solo_campos_del_contrato():
    """Ni un campo inventado, ni uno sin fijar: lo que el guion lee de la respuesta (`c.campo`) es exactamente el
    contrato de arriba. Si la pantalla empieza a usar otro campo, hay que agregarlo al contrato (y a sus pruebas)."""
    leidos = set(re.findall(r"\bc\.([A-Za-z_]\w*)", _trozo_del_cierre()))
    assert leidos == set(CONTRATO), sorted(leidos ^ set(CONTRATO))


def test_la_plantilla_trae_lo_que_el_guion_escribe(cliente):
    html = cliente.get("/mi-iva").text
    ids = set(re.findall(r'\bid="([^"]+)"', html))
    usados = set(re.findall(r"\$\('(c-[a-z0-9-]+)'\)", GUION))
    assert {"c-remanente", "c-reajuste", "c-sin-utm", "c-nota"} <= usados
    assert usados <= ids, sorted(usados - ids)
    # la letra chica del remanente parte escondida y vacía: solo aparece si el servidor informa reajuste o meses sin UTM
    for i in ("c-reajuste", "c-sin-utm"):
        assert re.search(rf'<dd class="note c-detalle[^"]*" id="{i}" hidden></dd>', html), i
    assert 'class="note c-detalle alerta" id="c-sin-utm"' in html
    # el remanente sigue en su línea de siempre y el detalle va justo debajo, dentro de la misma lista
    orden = [html.index(f'id="{i}"') for i in ("c-credito", "c-remanente", "c-reajuste", "c-sin-utm", "c-iva")]
    assert orden == sorted(orden)
    # la nota fija que decía que NO se reajustaba ya no es cierta: ahora la nota la escribe el servidor
    assert "No incluye el reajuste" not in html and "No incluye el reajuste" not in PLANTILLA
    assert re.search(r'<p class="note" id="c-nota">Cálculo referencial[^<]*</p>', html)
    css = (RAIZ / "static" / "css" / "landing.css").read_text(encoding="utf-8")
    assert ".miva .calc-out dd.c-detalle" in css and ".miva .calc-out .note.alerta" in css


def test_textos_del_remanente_y_nada_de_consola_ni_html_con_datos():
    trozo = _trozo_del_cierre()
    for texto in ("'Incluye '", "' de reajuste (remanente original '", "', actualizado por UTM según art. 27 DL 825).'",
                  "'Sin UTM publicada para '", "': ese tramo va sin reajuste.'"):
        assert texto in trozo, texto
    # el reajuste se muestra solo si es distinto de cero
    assert "c.reajusteRemanente !== 0" in trozo
    # mismo formato de pesos del resto del archivo
    assert "clp(c.reajusteRemanente)" in trozo and "clp(c.remanenteAnteriorSinReajuste)" in trozo
    assert "clp(c.remanenteAnterior)" in trozo
    # nada del cliente va a la consola, y lo que manda el servidor se escribe como texto, nunca como HTML
    assert not re.search(r"\bconsole\s*\.", GUION)
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function", GUION)
    assert "$('c-nota').textContent" in trozo and "$('c-reajuste').textContent" in trozo
    assert "$('c-sin-utm').textContent" in trozo
    # al salir de la cuenta, la letra chica y la nota (montos y meses de la empresa) no quedan en pantalla
    salir = GUION[GUION.index("function dejarAcceso("):GUION.index("$('b-salir')")]
    assert "pintarRemanente({})" in salir


# ---------------------------------------------------------------- 3. el guion de verdad, con Node

NODE = shutil.which("node")
ARNES = r"""
const els = {};
const $ = id => els[id] || (els[id] = { textContent: id === 'c-nota' ? 'NOTA DE LA PLANTILLA' : '', hidden: false });
%s
const casos = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const salida = casos.map(c => {
  pintarRemanente(c);
  return Object.fromEntries(['c-remanente', 'c-reajuste', 'c-sin-utm', 'c-nota'].map(i => [i, [$(i).textContent, $(i).hidden]]));
});
process.stdout.write(JSON.stringify(salida));
"""


def _pintar(casos: list[dict]) -> list[dict]:
    """Corre pintarRemanente (el código del archivo, sin copiarlo aquí) sobre elementos de mentira y devuelve, por
    cada respuesta del servidor, {id: [texto, escondido]}."""
    lineas = {n: next(x for x in GUION.splitlines() if x.startswith(f"  const {n} = "))
              for n in ("clp", "MESES", "mesDe")}
    desde, hasta = GUION.index("  const NOTA_CIERRE = "), GUION.index("  // Sin conexión y sin documentos")
    codigo = "\n".join(lineas.values()) + "\n" + GUION[desde:hasta]
    r = subprocess.run([NODE, "-e", ARNES % codigo], input=json.dumps(casos), capture_output=True, text=True,
                       timeout=60, check=False)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout)


@pytest.mark.skipif(NODE is None, reason="sin Node en esta máquina: el guion se revisa solo por su texto")
def test_el_guion_pinta_el_remanente_como_corresponde():
    base = {"remanenteAnterior": 0, "remanenteAnteriorSinReajuste": 0, "reajusteRemanente": 0, "mesesSinUtm": [],
            "nota": "Cálculo referencial con los documentos cargados."}
    malicioso = '<img src=x onerror="alert(1)"> & <b>nota</b>'
    muchos = [f"2040-{m:02d}" for m in range(1, 13)]
    con, sin_utm, cero, baja, sin_nota, raro, largo, vacio = _pintar([
        # reajuste distinto de cero (ejemplo de tests/test_cierre_remanente.py: febrero de 2025)
        base | {"remanenteAnterior": 1_010_985, "remanenteAnteriorSinReajuste": 1_000_000, "reajusteRemanente": 10_985},
        # meses sin UTM: sin reajuste, con aviso
        base | {"remanenteAnterior": 300_000, "remanenteAnteriorSinReajuste": 300_000,
                "mesesSinUtm": ["2040-12", "2041-01", "2041-02"], "nota": "Nota con aviso. Falta la UTM de 2040-12."},
        base,  # sin remanente
        # la UTM bajó: reajuste negativo, con el signo que ya usa el archivo
        base | {"remanenteAnterior": 998_947, "remanenteAnteriorSinReajuste": 1_000_000, "reajusteRemanente": -1_053},
        {k: v for k, v in base.items() if k != "nota"} | {"remanenteAnterior": 5},  # sin nota: queda la de la plantilla
        # texto del servidor con forma de HTML: se escribe tal cual, como texto
        base | {"nota": malicioso, "mesesSinUtm": ["<b>2040-12</b>"]},
        base | {"mesesSinUtm": muchos},  # más de seis meses: no se listan uno por uno
        {},  # al salir de la cuenta: todo limpio
    ])
    assert con == {
        "c-remanente": ["$1.010.985", False],
        "c-reajuste": ["Incluye $10.985 de reajuste (remanente original $1.000.000, actualizado por UTM según "
                       "art. 27 DL 825).", False],
        "c-sin-utm": ["", True],
        "c-nota": ["Cálculo referencial con los documentos cargados.", False]}
    assert sin_utm == {
        "c-remanente": ["$300.000", False], "c-reajuste": ["", True],
        "c-sin-utm": ["Sin UTM publicada para diciembre 2040, enero 2041, febrero 2041: ese tramo va sin reajuste.",
                      False],
        "c-nota": ["Nota con aviso. Falta la UTM de 2040-12.", False]}
    assert cero == {"c-remanente": ["$0", False], "c-reajuste": ["", True], "c-sin-utm": ["", True],
                    "c-nota": ["Cálculo referencial con los documentos cargados.", False]}
    assert baja["c-reajuste"] == ["Incluye -$1.053 de reajuste (remanente original $1.000.000, actualizado por UTM "
                                  "según art. 27 DL 825).", False]
    assert sin_nota["c-nota"] == ["NOTA DE LA PLANTILLA", False] and sin_nota["c-remanente"] == ["$5", False]
    assert raro["c-nota"] == [malicioso, False]
    assert raro["c-sin-utm"] == ["Sin UTM publicada para <b>2040-12</b>: ese tramo va sin reajuste.", False]
    assert largo["c-sin-utm"] == ["Sin UTM publicada para 12 meses, de enero 2040 a diciembre 2040: ese tramo va sin "
                                  "reajuste.", False]
    assert vacio == {"c-remanente": ["", False], "c-reajuste": ["", True], "c-sin-utm": ["", True],
                     "c-nota": ["NOTA DE LA PLANTILLA", False]}
