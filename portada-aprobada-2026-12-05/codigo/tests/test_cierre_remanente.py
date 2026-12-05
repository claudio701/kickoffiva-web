"""Remanente de crédito fiscal de IVA en el cierre mensual: sin tope de meses y reajustado en UTM.

Regla (art. 27 del DL 825; SII, preguntas frecuentes 001.130.0790 y 001.130.1926): el remanente R al cierre del
período P se convierte en UTM con dos decimales a la UTM de P+1 (mes en que se presenta la declaración de P); el
remanente anterior reajustado de P+1 (código 504 del F29) es esas UTM por la UTM de P+2, al entero. Redondeo mitad
hacia arriba. Los valores esperados se calculan aquí con Decimal y quantize, no con la aritmética entera del
programa, y la UTM se lee directo del archivo de datos (tabla del SII).
"""

import copy
import json
import logging
from contextlib import contextmanager
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest

from tests.test_contabilidad import _consultas, _empresa_directa

RAIZ = Path(__file__).resolve().parent.parent
UTM_SII = {k: v for k, v in json.loads((RAIZ / "app" / "miva" / "utm_sii.json").read_text(encoding="utf-8")).items()
           if not k.startswith("_")}
ACTUAL = "2026-11"  # mes en que se escribió la prueba: período «actual» fijo, para no depender del reloj


def _siguiente(p: str) -> str:
    a, m = int(p[:4]), int(p[5:])
    return f"{a + 1}-01" if m == 12 else f"{a}-{m + 1:02d}"


def _a_utm(pesos: int, utm: int) -> Decimal:
    return (Decimal(pesos) / Decimal(utm)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _a_pesos(unidades: Decimal, utm: int) -> int:
    return int((unidades * utm).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _a_mano(movimientos: dict, desde: str, hasta: str, utm: dict = UTM_SII) -> dict:
    """La cadena del SII mes a mes, con Decimal. movimientos: {período: (débito, crédito)}. Devuelve lo que el
    cierre de `hasta` debe decir del remanente."""
    p, remanente, nominal, reajustado, sin_utm = desde, 0, 0, 0, set()
    while True:
        if p != desde:
            nominal = remanente
            if nominal and p in utm and _siguiente(p) in utm:
                reajustado = _a_pesos(_a_utm(nominal, utm[p]), utm[_siguiente(p)])
            else:
                reajustado = nominal
                if nominal:
                    sin_utm |= {m for m in (p, _siguiente(p)) if m not in utm}
        debito, credito = movimientos.get(p, (0, 0))
        saldo = debito - credito - reajustado
        remanente = max(0, -saldo)
        if p == hasta:
            return {"remanenteAnterior": reajustado, "remanenteAnteriorSinReajuste": nominal,
                    "reajusteRemanente": reajustado - nominal, "mesesSinUtm": sorted(sin_utm),
                    "ivaAPagar": max(0, saldo), "creditoArrastrable": -saldo if saldo < 0 else None}
        p = _siguiente(p)


def _documentos(s, eid: int, periodo: str, libro: str, *ivas: int, fecha: date | None = None) -> None:
    """Documentos sin sus asientos (aquí se prueba solo el cierre): uno por cada IVA, neto = IVA / 19 %."""
    from app.miva import carga
    from app.modelos import Documento
    particion = carga.huella_particion(eid, periodo, libro)
    fecha = fecha or date(int(periodo[:4]), int(periodo[5:]), 1)
    s.add_all(Documento(empresa_id=eid, origen="sii", particion_hash=particion, periodo=periodo, libro=libro,
                        tipo_dte=33, folio=f"{periodo}-{libro}-{i}", fecha=fecha,
                        rut="76086428-5", razon_social="Contraparte SpA", exento=0, neto=iva * 100 // 19, iva=iva,
                        total=iva * 100 // 19 + iva) for i, iva in enumerate(ivas))
    s.flush()


def _empresa_con(movimientos: dict, tasa: str = "0") -> int:
    """Empresa nueva con un documento de venta (débito) y uno de compra (crédito) por período, según movimientos."""
    from app.db import sesion
    with sesion() as s:
        eid = _empresa_directa(s, tasa)
        for periodo, (debito, credito) in movimientos.items():
            if debito:
                _documentos(s, eid, periodo, "ventas", debito)
            if credito:
                _documentos(s, eid, periodo, "compras", credito)
    return eid


def _remanente(c: dict) -> dict:
    return {k: c[k] for k in ("remanenteAnterior", "remanenteAnteriorSinReajuste", "reajusteRemanente", "mesesSinUtm",
                              "ivaAPagar", "creditoArrastrable")}


@contextmanager
def _parametros_mensuales(sesion_administrativa, utm_por_mes: dict):
    """Carga indicadores mensuales (como lo hace la administración, con app.remuneraciones.parametros.cargar) con la
    UTM indicada para cada mes, copiando el resto de un período real del archivo de Previred. Al salir deja la tabla
    como estaba. Las UTM de meses futuros son ficticias."""
    from sqlalchemy import delete

    from app.modelos import ParametroMensual
    from app.remuneraciones import parametros
    base = json.loads(parametros.ARCHIVO_INICIAL.read_text(encoding="utf-8"))["periodos"][-1]
    with sesion_administrativa() as s:
        antes = {m: (f.datos, f.fuente) for m in utm_por_mes if (f := s.get(ParametroMensual, m)) is not None}
        periodos = [copy.deepcopy(base) | {"periodo": m, "utm": u, "fuente": "prueba del cierre (UTM ficticia)"}
                    for m, u in utm_por_mes.items()]
        parametros.cargar(s, {"periodos": periodos})
    try:
        yield
    finally:
        with sesion_administrativa() as s:
            s.execute(delete(ParametroMensual).where(ParametroMensual.periodo.in_(list(utm_por_mes))))
            for m, (datos, fuente) in antes.items():
                s.add(ParametroMensual(periodo=m, datos=datos, fuente=fuente))


# ---------------------------------------------------------------- la regla

def test_ejemplo_del_sii_y_redondeo_mitad_hacia_arriba():
    from app.miva import cierre
    # SII, pregunta frecuente 001.130.1926: 2.500.000 / 43.000 = 58,14 UTM; 58,14 × 43.198 = 2.511.531,72 → 2.511.532
    assert cierre.reajustar(2_500_000, 43_000, 43_198) == (Decimal("58.14"), 2_511_532)
    assert _a_pesos(_a_utm(2_500_000, 43_000), 43_198) == 2_511_532  # la cuenta de esta prueba da lo mismo
    # mitad hacia arriba en los dos pasos: 1.005 / 200 = 5,025 → 5,03 UTM; 5,03 × 50 = 251,5 → 252
    assert cierre.reajustar(1_005, 200, 50) == (Decimal("5.03"), 252)
    # bajo la mitad, hacia abajo: 1.004 / 200 = 5,02 UTM; 5,02 × 75 = 376,5 → 377 y 5,02 × 73 = 366,46 → 366
    assert cierre.reajustar(1_004, 200, 75) == (Decimal("5.02"), 377)
    assert cierre.reajustar(1_004, 200, 73) == (Decimal("5.02"), 366)
    assert cierre.reajustar(0, 43_000, 43_198)[1] == 0
    for malo in ((-1, 43_000, 43_198), (1, 0, 43_198), (1, 43_000, -5)):
        with pytest.raises(ValueError):
            cierre.reajustar(*malo)


def test_ejemplo_del_sii_de_punta_a_punta_con_utm_de_parametros_mensuales(sesion_administrativa):
    """El mismo ejemplo por el cierre completo: remanente 2.500.000 al cierre de 2049-12; las UTM de 2050-01
    (43.000) y 2050-02 (43.198) no están en la tabla del SII y se leen de los indicadores mensuales."""
    from app.miva import cierre
    eid = _empresa_con({"2049-12": (0, 2_500_000)})
    with _parametros_mensuales(sesion_administrativa, {"2050-01": 43_000, "2050-02": 43_198}):
        c = cierre.calcular(eid, "2050-01")
    assert _remanente(c) == {"remanenteAnterior": 2_511_532, "remanenteAnteriorSinReajuste": 2_500_000,
                             "reajusteRemanente": 11_532, "mesesSinUtm": [], "ivaAPagar": 0,
                             "creditoArrastrable": 2_511_532}
    assert c["documentos"] == 0 and "Falta la UTM" not in c["nota"] and "desde 2049-12" in c["nota"]


def test_consumo_a_medias_calculado_a_mano_con_utm_reales():
    """Tres meses con la UTM real del SII (2025-02 = 67.294; 2025-03 = 68.034; 2025-04 = 68.306; 2025-05 = 68.648).

    2025-01: crédito 1.000.000, sin débito → remanente 1.000.000.
    2025-02: 1.000.000 / 67.294 = 14,860166 → 14,86 UTM; 14,86 × 68.034 = 1.010.985,24 → 1.010.985.
             Débito 400.000: saldo 400.000 − 1.010.985 = −610.985 → remanente 610.985 (se consume a medias).
    2025-03: 610.985 / 68.034 = 8,980583 → 8,98 UTM; 8,98 × 68.306 = 613.387,88 → 613.388.
             Débito 700.000: saldo 700.000 − 613.388 = 86.612 → IVA a pagar 86.612; remanente 0.
    2025-04: no entra remanente.
    """
    from app.miva import cierre
    eid = _empresa_con({"2025-01": (0, 1_000_000), "2025-02": (400_000, 0), "2025-03": (700_000, 0)}, tasa="0")
    assert (UTM_SII["2025-02"], UTM_SII["2025-03"], UTM_SII["2025-04"]) == (67_294, 68_034, 68_306)
    feb, mar, abr = (cierre.calcular(eid, p) for p in ("2025-02", "2025-03", "2025-04"))
    assert _remanente(feb) == {"remanenteAnterior": 1_010_985, "remanenteAnteriorSinReajuste": 1_000_000,
                               "reajusteRemanente": 10_985, "mesesSinUtm": [], "ivaAPagar": 0,
                               "creditoArrastrable": 610_985}
    assert _remanente(mar) == {"remanenteAnterior": 613_388, "remanenteAnteriorSinReajuste": 610_985,
                               "reajusteRemanente": 2_403, "mesesSinUtm": [], "ivaAPagar": 86_612,
                               "creditoArrastrable": None}
    assert mar["totalAPagar"] == 86_612 and (mar["debitoFiscal"], mar["documentos"]) == (700_000, 1)
    assert _remanente(abr) == {"remanenteAnterior": 0, "remanenteAnteriorSinReajuste": 0, "reajusteRemanente": 0,
                               "mesesSinUtm": [], "ivaAPagar": 0, "creditoArrastrable": None}
    # la cuenta de esta prueba (Decimal) da lo mismo
    mov = {"2025-01": (0, 1_000_000), "2025-02": (400_000, 0), "2025-03": (700_000, 0)}
    assert _a_mano(mov, "2025-01", "2025-03") == _remanente(mar)


# ---------------------------------------------------------------- sin tope de meses

def test_remanente_de_hace_30_y_48_meses_llega_reajustado_al_periodo_actual():
    """Con la ventana de 24 meses estos remanentes se perdían: el cierre daba remanente 0 y pedía pagar el débito.
    Sin movimientos, el remanente se mantiene en UTM (las unidades no cambian de un mes a otro) y llega a pesos de
    hoy: unidades × UTM del mes de presentación del período actual."""
    from app.miva import cierre
    # nacido hace 30 meses (2024-05): 1.000.000 / UTM 2024-06 (65.770) = 15,20 UTM
    a = _empresa_con({"2024-05": (0, 1_000_000)})
    unidades = _a_utm(1_000_000, UTM_SII["2024-06"])
    assert unidades == Decimal("15.20")
    c = cierre.calcular(a, ACTUAL)
    assert c["remanenteAnterior"] == _a_pesos(unidades, UTM_SII["2026-12"]) == 1_106_590  # 15,20 × 72.802
    assert c["remanenteAnteriorSinReajuste"] == _a_pesos(unidades, UTM_SII["2026-11"]) == 1_101_088  # 15,20 × 72.440
    assert c["reajusteRemanente"] == 5_502 and c["mesesSinUtm"] == [] and c["creditoArrastrable"] == 1_106_590
    assert _remanente(c) == _a_mano({"2024-05": (0, 1_000_000)}, "2024-05", ACTUAL)

    # nacido hace 48 meses (2022-11): el caso que perdía 45.232.783 y pedía pagar 226.111 de débito del mes
    b = _empresa_con({"2022-11": (0, 45_232_783), ACTUAL: (226_111, 0)})
    unidades = _a_utm(45_232_783, UTM_SII["2022-12"])
    assert unidades == Decimal("739.62")  # 45.232.783 / 61.157
    c = cierre.calcular(b, ACTUAL)
    llega = _a_pesos(unidades, UTM_SII["2026-12"])
    assert llega == 53_845_815  # 739,62 × 72.802 = 53.845.815,24
    assert c["remanenteAnterior"] == llega and c["mesesSinUtm"] == []
    assert c["ivaAPagar"] == 0 and c["totalAPagar"] == 0  # antes: 226.111
    assert c["creditoArrastrable"] == llega - 226_111
    assert _remanente(c) == _a_mano({"2022-11": (0, 45_232_783), ACTUAL: (226_111, 0)}, "2022-11", ACTUAL)


def test_meses_vacios_en_medio_y_lo_posterior_al_periodo_no_cuenta():
    from app.miva import cierre
    mov = {"2023-02": (0, 500_000), "2024-08": (100_000, 0), "2025-06": (0, 9_000_000)}
    eid = _empresa_con(mov)
    c = cierre.calcular(eid, "2025-04")  # 2025-06 queda después: no cuenta
    assert c["documentos"] == 0 and c["debitoFiscal"] == 0 and c["creditoFiscal"] == 0
    esperado = _a_mano({k: v for k, v in mov.items() if k <= "2025-04"}, "2023-02", "2025-04")
    assert _remanente(c) == esperado and esperado["remanenteAnterior"] > 400_000 and esperado["mesesSinUtm"] == []
    # el mes de la venta: el remanente sigue vivo después de 17 meses vacíos y paga el débito
    ago = cierre.calcular(eid, "2024-08")
    assert _remanente(ago) == _a_mano(mov, "2023-02", "2024-08") and ago["ivaAPagar"] == 0
    # antes del primer período con documentos no hay nada
    antes = cierre.calcular(eid, "2022-12")
    assert (antes["documentos"], antes["remanenteAnterior"], antes["ivaAPagar"], antes["creditoArrastrable"]) == \
        (0, 0, 0, None)
    assert "desde" not in antes["nota"]


def test_una_sola_consulta_filtrada_por_empresa_para_toda_la_historia():
    """Desde el primer período con documentos (2020-01, 82 meses antes) con una consulta, sin lista IN de huellas:
    el período va dentro del sobre y no se puede filtrar en SQL."""
    from app.db import sesion
    from app.miva import cierre
    with sesion() as s:
        eid = _empresa_directa(s)
        otra = _empresa_directa(s)
        _documentos(s, eid, "2020-01", "compras", 50_000)
        _documentos(s, eid, "2023-07", "ventas", 10_000, 5_000)
        _documentos(s, eid, "2026-10", "ventas", 20_000)
        _documentos(s, otra, "2026-10", "compras", 999_999)  # otra empresa: no cuenta
    with _consultas("documentos") as vistas:
        c = cierre.calcular(eid, "2026-10")
    assert len(vistas) == 1 and " IN " not in vistas[0].upper() and "empresa_id" in vistas[0], vistas
    assert c["documentos"] == 1 and c["creditoFiscal"] == 0
    mov = {"2020-01": (0, 50_000), "2023-07": (15_000, 0), "2026-10": (20_000, 0)}
    assert _remanente(c) == _a_mano(mov, "2020-01", "2026-10")
    assert "desde 2020-01" in c["nota"]


# ---------------------------------------------------------------- meses sin UTM

def test_mes_sin_utm_se_arrastra_sin_reajuste_y_se_informa(sesion_administrativa):
    from app.miva import cierre
    eid = _empresa_con({"2040-11": (0, 300_000)})
    c = cierre.calcular(eid, "2041-01")
    # 2040-11 → 2040-12 necesita las UTM de 2040-12 y 2041-01; 2040-12 → 2041-01, las de 2041-01 y 2041-02
    assert _remanente(c) == {"remanenteAnterior": 300_000, "remanenteAnteriorSinReajuste": 300_000,
                             "reajusteRemanente": 0, "mesesSinUtm": ["2040-12", "2041-01", "2041-02"],
                             "ivaAPagar": 0, "creditoArrastrable": 300_000}
    assert "Falta la UTM de 2040-12, 2041-01, 2041-02" in c["nota"]
    # con algunas UTM cargadas por la administración (ficticias), solo el paso que tiene las dos se reajusta
    with _parametros_mensuales(sesion_administrativa, {"2040-12": 100_000, "2041-01": 100_100}):
        c = cierre.calcular(eid, "2041-01")
    # paso 1: 300.000 / 100.000 = 3,00 UTM × 100.100 = 300.300; paso 2: falta 2041-02 → 300.300 sin reajuste
    assert _remanente(c) == {"remanenteAnterior": 300_300, "remanenteAnteriorSinReajuste": 300_300,
                             "reajusteRemanente": 0, "mesesSinUtm": ["2041-02"], "ivaAPagar": 0,
                             "creditoArrastrable": 300_300}
    # sin remanente no hace falta ninguna UTM: no se informa nada
    vacia = cierre.calcular(_empresa_con({"2040-11": (500, 0)}), "2041-01")
    assert vacia["mesesSinUtm"] == [] and "Falta la UTM" not in vacia["nota"]


def test_mes_sin_utm_en_medio_de_la_historia():
    """La tabla del SII parte en 2019-01: un remanente de 2018-11 cruza 2018-12 sin reajuste y desde ahí se
    reajusta."""
    from app.miva import cierre
    eid = _empresa_con({"2018-11": (0, 1_000_000)})
    c = cierre.calcular(eid, "2019-03")
    assert c["mesesSinUtm"] == ["2018-12"] and "Falta la UTM de 2018-12" in c["nota"]
    # 2018-12: entra 1.000.000 sin reajuste; 2019-01: 1.000.000 / 48.353 = 20,68 UTM × 48.305 = 998.947,40 → 998.947;
    # 2019-02: 998.947 / 48.305 = 20,68 × 48.353 = 999.940,04 → 999.940; 2019-03: 20,68 × 48.353 = 999.940
    assert (c["remanenteAnteriorSinReajuste"], c["remanenteAnterior"]) == (999_940, 999_940)
    assert _remanente(c) == _a_mano({"2018-11": (0, 1_000_000)}, "2018-11", "2019-03")
    assert cierre.calcular(eid, "2019-01")["remanenteAnterior"] == 998_947


# ---------------------------------------------------------------- fuente de la UTM

def test_tabla_del_sii_manda_y_una_diferencia_queda_en_el_registro(sesion_administrativa, caplog):
    from app.miva import cierre
    assert cierre.tabla_utm() == UTM_SII and min(UTM_SII) == "2019-01" and max(UTM_SII) == "2026-12"
    assert len(UTM_SII) == 96 and UTM_SII["2026-09"] == 71_721 and UTM_SII["2026-10"] == 72_151
    mov = {"2023-01": (0, 777_777)}
    eid = _empresa_con(mov)
    esperado = _a_mano(mov, "2023-01", "2023-04")
    caplog.set_level(logging.ERROR, logger="kickoffiva.cierre")
    with _parametros_mensuales(sesion_administrativa, {"2023-03": 99_999, "2023-04": UTM_SII["2023-04"]}):
        c = cierre.calcular(eid, "2023-04")
    assert _remanente(c) == esperado  # se usó la UTM del SII (62.450), no la cargada (99.999)
    errores = [r for r in caplog.records if r.name == "kickoffiva.cierre" and r.levelno == logging.ERROR]
    assert len(errores) == 1, [r.getMessage() for r in errores]  # 2023-04 coincide: sin error
    # solo cuántos meses: nada de la empresa, ni los meses que recorrió su cierre, ni las UTM (cada una delata su mes)
    assert errores[0].getMessage() == ("UTM distinta en la tabla del SII (utm_sii.json) y en parametros_mensuales en 1 "
                                       "mes(es): se usa la del SII. Hay que corregir parametros_mensuales.")


def test_utm_valida_de_parametros_mensuales():
    from app.miva import cierre
    for bueno, valor in ((71_721, 71_721), ("71721", 71_721), (71_721.0, 71_721), (" 72151 ", 72_151)):
        assert cierre._utm_valida(bueno) == valor
    for malo in (0, -5, 1.5, "x", "", None, True, float("nan"), float("inf"), [71_721], {"utm": 1}):
        assert cierre._utm_valida(malo) is None, malo


def test_documento_con_periodo_ilegible_falla_fuerte():
    from app.db import sesion
    from app.miva import cierre
    with sesion() as s:
        eid = _empresa_directa(s)
        _documentos(s, eid, "2026-13", "compras", 123_456, fecha=date(2026, 12, 1))
    with pytest.raises(RuntimeError) as e:
        cierre.calcular(eid, "2026-10")
    assert "123456" not in str(e.value) and "2026-13" not in str(e.value)


def test_utm_invalida_en_parametros_mensuales_no_se_usa_y_se_registra(sesion_administrativa, caplog):
    from sqlalchemy import delete

    from app.miva import cierre
    from app.modelos import ParametroMensual
    eid = _empresa_con({"2060-01": (0, 100_000)})
    meses = ["2060-02", "2060-03"]
    with sesion_administrativa() as s:  # escrita a mano: la carga normal (parametros.cargar) no la aceptaría
        assert all(s.get(ParametroMensual, m) is None for m in meses)
        s.add(ParametroMensual(periodo="2060-02", datos={"utm": "no es un número"}, fuente="prueba del cierre"))
        s.add(ParametroMensual(periodo="2060-03", datos={"utm": 80_000}, fuente="prueba del cierre (UTM ficticia)"))
    caplog.set_level(logging.ERROR, logger="kickoffiva.cierre")
    try:
        c = cierre.calcular(eid, "2060-02")
    finally:
        with sesion_administrativa() as s:
            s.execute(delete(ParametroMensual).where(ParametroMensual.periodo.in_(meses)))
    # 2060-01 → 2060-02 necesita 2060-02 (inválida: como si faltara) y 2060-03 (80.000): se arrastra sin reajuste
    assert c["mesesSinUtm"] == ["2060-02"] and c["remanenteAnterior"] == 100_000 and c["reajusteRemanente"] == 0
    mensajes = [r.getMessage() for r in caplog.records if r.name == "kickoffiva.cierre"]
    assert mensajes == ["parametros_mensuales trae una UTM que no es un entero positivo en 1 mes(es): no se usa."]
