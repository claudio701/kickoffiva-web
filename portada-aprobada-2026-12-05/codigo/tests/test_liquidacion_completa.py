"""Liquidación completa «tipo contador»: haberes y descuentos con nombre, APV (régimen A y B), crédito de la caja de
compensación, tope del 45 % del art. 58, libro de remuneraciones y todas las liquidaciones del mes en un PDF.

Casos calculados a mano con los indicadores de Previred de octubre 2026 (UF 41.247,63, UTM 72.151):
13,5 UTM = 974.038,5 · 30 UTM = 2.164.530 · 50 UF = 2.062.381,5 → 2.062.382.
"""

import csv
import io
import re

import pytest

from app.db import sesion
from app.remuneraciones import calculo, documentos, libro, liquidaciones, parametros, previred, servicio
from tests.test_documentos_remu import EMP, empresa  # noqa: F401  (fixture)
from tests.test_remuneraciones import MES, OCT, SIN_NADA, ficha

SEP = "2026-09"


@pytest.fixture(scope="module", autouse=True)
def indicadores():
    with sesion() as s:
        parametros.cargar_archivo(s)


@pytest.fixture()
def p():
    with sesion() as s:
        return parametros.obtener(s, OCT)


GERENTE = dict(sueldo_base=2_000_000, gratificacion="ninguna", colacion=0, movilizacion=0, apv_institucion="005",
               apv_regimen="B", apv_monto=100_000, apv_contrato="APV-778")
MES_BONOS = dict(MES, haberes_extra=[{"nombre": "Bono de producción", "monto": 300_000, "imponible": True},
                                     {"nombre": "Viático", "monto": 60_000, "imponible": False}])


def test_haberes_con_nombre_y_apv_regimen_b(p):
    """Sueldo 2.000.000 + bono de producción imponible 300.000 = imponible 2.300.000; viático 60.000 no imponible.
    AFP Habitat 11,27 % = 259.210 · Fonasa 7 % = 161.000 · AFC 0,6 % = 13.800 · APV régimen B 100.000 (bajo 50 UF).
    Base = 2.300.000 − 259.210 − 161.000 − 13.800 − 100.000 = 1.765.990 → (1.765.990 − 974.038,5) × 4 % = 31.678.
    Descuentos 259.210 + 161.000 + 13.800 + 31.678 + 100.000 = 565.688 → líquido 2.360.000 − 565.688 = 1.794.312."""
    f = servicio.validar_ficha(ficha(**GERENTE), 553_553)
    l = calculo.liquidar(f, servicio.validar_mes(MES_BONOS, OCT), p, SIN_NADA, OCT)
    assert (l.imponible, l.otros_no_imponibles, l.total_haberes) == (2_300_000, 60_000, 2_360_000)
    assert (l.afp_trabajador, l.salud_legal, l.cesantia_trabajador) == (259_210, 161_000, 13_800)
    assert (l.apv, l.apv_regimen, l.apv_rebaja) == (100_000, "B", 100_000)
    assert (l.base_impuesto, l.impuesto_unico) == (1_765_990, 31_678)
    assert (l.total_descuentos, l.liquido) == (565_688, 1_794_312)
    # el APV se paga en Previred (campos 40 a 44, Tabla N° 11: Habitat = 005; Tabla N° 12: 1 = directa)
    c = [""] + previred.lineas_trabajador(f, l.a_dict(), OCT, SIN_NADA)[0]
    assert (c[40], c[41], c[42], c[43], c[44]) == ("005", "APV-778", "1", "100000", "0")
    assert l.total_previred == 261_510 +40_940 + 16_560 + 20_700 + 161_000 + 13_800 + 55_200 + 21_390 + 100_000

    # la liquidación muestra cada haber con su nombre, el APV y el líquido en palabras
    d = liquidaciones.datos(f, l.a_dict(), EMP, OCT, p)
    assert ("Bono de producción", 300_000) in d["imponibles"] and ("Viático", 60_000) in d["no_imponibles"]
    assert ("Otros no imponibles", 0) in d["no_imponibles"]
    assert ("Ahorro previsional voluntario (APV régimen B, AFP Habitat)", 100_000) in d["otros"]
    assert d["liquido"] == 1_794_312 and d["total_haberes"] == 2_360_000
    assert d["liquido_palabras"] == "un millón setecientos noventa y cuatro mil trescientos doce pesos"


def test_apv_regimen_a_no_rebaja_el_impuesto(p):
    """Régimen A: el APV se descuenta pero no baja la base. Base 1.865.990 → (1.865.990 − 974.038,5) × 4 % = 35.678."""
    f = servicio.validar_ficha(ficha(**dict(GERENTE, apv_regimen="A")), 553_553)
    l = calculo.liquidar(f, servicio.validar_mes(MES_BONOS, OCT), p, SIN_NADA, OCT)
    assert (l.apv, l.apv_rebaja, l.base_impuesto, l.impuesto_unico) == (100_000, 0, 1_865_990, 35_678)
    assert l.liquido == 2_360_000 - (259_210 + 161_000 + 13_800 + 35_678 + 100_000)


def test_apv_regimen_b_rebaja_hasta_50_uf(p):
    """APV 2.500.000 al mes: solo 50 UF (2.062.382) rebajan la base (LIR art. 42 bis N° 1)."""
    f = servicio.validar_ficha(ficha(**dict(GERENTE, sueldo_base=9_000_000, apv_monto=2_500_000)), 553_553)
    l = calculo.liquidar(f, servicio.validar_mes(MES, OCT), p, SIN_NADA, OCT)
    assert l.apv == 2_500_000 and l.apv_rebaja == 2_062_382
    tope = 3_712_287  # 90 UF: AFP 418.375 (11,27 %), salud 259.860, AFC sobre 5.576.680 → 33.460
    assert l.base_impuesto == 9_000_000 - calculo.pct(tope, "11.27") - calculo.pct(tope, 7) - 33_460 - 2_062_382


def test_credito_ccaf_y_descuentos_pactados(p):
    """Sueldo 800.000 + gratificación 200.000 (caso básico) con caja Los Andes. Crédito social 50.000, cuota sindical
    8.000 y préstamo de la empresa 100.000. Líquido 901.300 − 50.000 − 108.000 = 743.300. El crédito va al campo 85 de
    Previred y se suma a lo que se paga ahí: 257.000 + 50.000 = 307.000 (la salud se reparte: caja 42.000,
    Fonasa 28.000)."""
    emp = dict(SIN_NADA, ccaf="01")
    mes = dict(MES, credito_ccaf=50_000, descuentos_extra=[{"nombre": "Cuota sindical", "monto": 8_000},
                                                           {"nombre": "Préstamo de la empresa (3/10)", "monto": 100_000}])
    f = servicio.validar_ficha(ficha(), 553_553)
    l = calculo.liquidar(f, servicio.validar_mes(mes, OCT), p, emp, OCT)
    assert (l.credito_ccaf, l.otros_descuentos, l.liquido) == (50_000, 108_000, 743_300)
    assert (l.fonasa, l.ccaf_salud, l.total_previred) == (28_000, 42_000, 307_000)
    c = [""] + previred.lineas_trabajador(f, l.a_dict(), OCT, emp)[0]
    assert (c[85], c[40], c[43]) == ("50000", "000", "0")
    d = liquidaciones.datos(f, l.a_dict(), EMP, OCT, p)
    assert d["otros"][:3] == [("Crédito caja de compensación", 50_000), ("Cuota sindical", 8_000),
                              ("Préstamo de la empresa (3/10)", 100_000)]
    # sin caja de compensación el crédito no se descuenta
    assert calculo.liquidar(f, servicio.validar_mes(mes, OCT), p, SIN_NADA, OCT).credito_ccaf == 0


def test_validacion_de_items_campo_por_campo():
    def campo(**k):
        with pytest.raises(servicio.Invalido) as e:
            servicio.validar_mes(dict(MES, **k), OCT)
        return e.value.campo
    assert campo(haberes_extra=[{"nombre": "", "monto": 1000, "imponible": True}]) == "haber_0_nombre"
    assert campo(haberes_extra=[{"nombre": "Bono", "monto": 1, "imponible": True},
                                {"nombre": "Bono turno", "monto": "abc"}]) == "haber_1_monto"
    assert campo(descuentos_extra=[{"nombre": "=HYPERLINK(x)", "monto": 1000}]) == "descuento_0_nombre"
    assert campo(descuentos_extra=[{"nombre": "Seguro", "monto": 1}] * 11) == "descuento_10_nombre"
    assert campo(credito_ccaf=-5) == "credito_ccaf"
    # filas vacías se ignoran; montos con puntos se aceptan
    m = servicio.validar_mes(dict(MES, haberes_extra=[{"nombre": "", "monto": ""},
                                                     {"nombre": "Comisión", "monto": "45.000", "imponible": True}]), OCT)
    assert m["haberes_extra"] == [{"nombre": "Comisión", "monto": 45_000, "imponible": True}]
    with pytest.raises(servicio.Invalido) as e:
        servicio.validar_ficha(ficha(apv_institucion="005", apv_regimen="C", apv_monto=1000), 553_553)
    assert e.value.campo == "apv_regimen"
    with pytest.raises(servicio.Invalido) as e:
        servicio.validar_ficha(ficha(apv_institucion="999"), 553_553)
    assert e.value.campo == "apv_institucion"


def test_en_palabras():
    assert documentos.en_palabras(1_794_312) == "un millón setecientos noventa y cuatro mil trescientos doce"
    assert documentos.en_palabras(21_000) == "veintiún mil"
    assert documentos.en_palabras(100) == "cien" and documentos.en_palabras(101) == "ciento un"
    assert documentos.en_palabras(1_000_000) == "un millón de"
    assert documentos.en_palabras(2_000_000) == "dos millones de"
    assert documentos.en_palabras(553_553) == "quinientos cincuenta y tres mil quinientos cincuenta y tres"


def _paginas(pdf: bytes) -> int:
    return len(re.findall(rb"/Type\s*/Page[^s]", pdf))


def test_mes_completo_por_api_libro_lote_y_asiento(empresa):  # noqa: F811
    empresa.put("/api/remuneraciones/config", json={"mutual": "00", "ccaf": "01", "sucursal_mutual": "0"})
    a = empresa.post("/api/remuneraciones/trabajadores", json=ficha()).json()
    b = empresa.post("/api/remuneraciones/trabajadores", json=ficha(rut="15.111.222-6", nombres="Ana",
                                                                    apellido_paterno="Soto", sexo="F", **GERENTE)).json()
    assert b["apv_institucion"] == "005"
    sindical = {"nombre": "Cuota sindical", "monto": 8_000}

    # 45 %: remuneración total 1.090.000 → máximo 490.500; crédito 50.000 + 8.000 + 440.000 = 498.000 se rechaza
    malo = dict(MES, trabajador_id=a["id"], credito_ccaf=50_000,
                descuentos_extra=[sindical, {"nombre": "Préstamo", "monto": 440_000}])
    r = empresa.put(f"/api/remuneraciones/mes?periodo={SEP}", json={"items": [malo]})
    assert r.status_code == 422 and r.json()["campo"] == "descuento_1_monto" and "45 %" in r.json()["error"]
    assert r.json()["trabajador"] == a["id"]

    # septiembre con descuentos pactados: octubre los propone de nuevo (cuota sindical, préstamo en cuotas)
    sep = [dict(MES, trabajador_id=a["id"], credito_ccaf=50_000, descuentos_extra=[sindical]),
           dict(MES_BONOS, trabajador_id=b["id"])]
    assert empresa.put(f"/api/remuneraciones/mes?periodo={SEP}", json={"items": sep}).status_code == 200
    filas = {f["trabajador"]["id"]: f for f in empresa.get(f"/api/remuneraciones/mes?periodo={OCT}").json()["filas"]}
    assert filas[a["id"]]["liquidacion"] is None
    assert filas[a["id"]]["mes"]["descuentos_extra"] == [sindical] and filas[a["id"]]["mes"]["credito_ccaf"] == 50_000
    assert filas[b["id"]]["mes"]["haberes_extra"] == MES_BONOS["haberes_extra"]

    oct_ = [dict(MES, trabajador_id=a["id"], credito_ccaf=50_000, descuentos_extra=[sindical]),
            dict(MES_BONOS, trabajador_id=b["id"])]
    r = empresa.put(f"/api/remuneraciones/mes?periodo={OCT}", json={"items": oct_})
    assert r.status_code == 200, r.text
    tot = r.json()["totales"]
    assert tot["otros_descuentos"] == 8_000 and tot["credito_ccaf"] == 50_000 and tot["apv"] == 100_000

    # asiento: los descuentos pactados quedan en Retenciones por pagar junto al impuesto; cuadra
    diario = empresa.get(f"/api/contabilidad/diario?periodo={OCT}").json()["asientos"]
    lin = {x["codigo"]: x for x in next(x for x in diario if x["origen"] == "remu")["lineas"]}
    assert lin["2.1.06"]["haber"] == tot["impuesto_unico"] + 8_000
    assert lin["2.1.07"]["haber"] == tot["total_previred"] and lin["2.1.05"]["haber"] == tot["liquido"]
    assert sum(x["debe"] for x in lin.values()) == sum(x["haber"] for x in lin.values())

    # Previred: APV de Ana y crédito CCAF de Juan Pablo
    planilla = empresa.get(f"/api/remuneraciones/previred?periodo={OCT}").content.decode("latin-1").split("\r\n")[:-1]
    lineas = {x.split(";")[0]: [""] + x.split(";") for x in planilla}
    assert lineas["12345678"][85] == "50000" and lineas["15111222"][43] == "100000"

    # libro de remuneraciones: cada fila haberes − descuentos = líquido y los totales son los del mes
    r = empresa.get(f"/api/remuneraciones/libro?periodo={OCT}&formato=csv")
    assert r.status_code == 200 and r.content.startswith("﻿".encode())
    filas_csv = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig")), delimiter=";"))
    cab = filas_csv[0]
    col = {c: i for i, c in enumerate(cab)}
    assert len(filas_csv) == 4 and filas_csv[-1][0] == "TOTALES"
    for x in filas_csv[1:]:
        assert int(x[col["Total haberes"]]) - int(x[col["Total descuentos"]]) == int(x[col["Líquido"]])
        assert int(x[col["Total imponible"]]) + int(x[col["No imponibles"]]) + int(x[col["Asig. familiar"]]) \
            == int(x[col["Total haberes"]])
        partes = ("AFP", "Salud", "Cesantía", "Impuesto único", "Otros descuentos", "Anticipo")
        assert sum(int(x[col[k]]) for k in partes) == int(x[col["Total descuentos"]])
    assert int(filas_csv[-1][col["Líquido"]]) == tot["liquido"]
    assert int(filas_csv[-1][col["Total haberes"]]) == tot["total_haberes"]
    ana = next(x for x in filas_csv if x[1] == "15.111.222-6")
    assert int(ana[col["Bonos y otros imponibles"]]) == 300_000 and int(ana[col["Otros descuentos"]]) == 100_000
    pdf = empresa.get(f"/api/remuneraciones/libro?periodo={OCT}")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF") and b"/MediaBox [ 0 0 792 612 ]" in pdf.content

    # todas las liquidaciones en un PDF, una hoja por trabajador; cada una cabe en una hoja
    lote = empresa.get(f"/api/remuneraciones/liquidaciones?periodo={OCT}")
    assert lote.status_code == 200 and _paginas(lote.content) == 2
    assert _paginas(empresa.get(f"/api/remuneraciones/liquidacion/{b['id']}?periodo={OCT}").content) == 1
    assert empresa.get("/api/remuneraciones/libro?periodo=2026-08").status_code == 422


def test_libro_tolera_liquidaciones_antiguas(p):
    """Las liquidaciones guardadas antes de esta versión no traen los campos nuevos: el libro y el PDF igual salen."""
    f = servicio.validar_ficha(ficha(), 553_553)
    l = calculo.liquidar(f, MES, p, SIN_NADA, OCT).a_dict()
    for k in ("haberes_extra", "descuentos_extra", "otros_descuentos", "apv", "apv_regimen", "apv_rebaja",
              "credito_ccaf", "horas_extra_cantidad"):
        l.pop(k)
    fs, tot = libro.filas([(f, l)])
    assert tot["liquido"] == 901_300 and fs[0]["otros"] == 0
    assert liquidaciones.datos(f, l, EMP, OCT, p)["liquido"] == 901_300
