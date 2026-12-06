"""Remuneraciones: cálculo de cotizaciones (casos hechos a mano), archivo de 105 campos de Previred, cifrado,
validación campo por campo y asiento contable.

Indicadores usados: Previred, remuneraciones octubre 2026 — UF 41.247,63 (31-10-2026), UTM 72.151, ingreso mínimo
553.553, tope AFP 90 UF = 3.712.287, tope AFC 135,2 UF = 5.576.680, SIS 1,78 %, expectativa de vida 0,72 %,
rentabilidad protegida 0,90 %, aporte empleador AFP 0,1 %, CCAF 4,2 % del 7 % de salud, ISL 0,93 %.
"""

import uuid

import pytest
from sqlalchemy import select

from app import contabilidad
from app.db import sesion
from app.miva import cuentas
from app.modelos import Asiento, RemuneracionMes, Trabajador
from app.remuneraciones import calculo, parametros, previred

OCT = "2026-10"


@pytest.fixture(scope="module", autouse=True)
def indicadores():
    with sesion() as s:
        parametros.cargar_archivo(s)


@pytest.fixture()
def p():
    with sesion() as s:
        return parametros.obtener(s, OCT)


def ficha(**k):
    base = {"rut": "12345678-5", "nombres": "Juan Pablo", "apellido_paterno": "Pérez", "apellido_materno": "Muñoz",
            "sexo": "M", "nacionalidad": "0", "fecha_ingreso": "2024-03-01", "fecha_termino": "", "contrato": "indefinido",
            "tipo_trabajador": "0", "afp": "05", "salud": "07", "jornada": "1", "horas_semanales": 42,
            "sueldo_base": 800_000, "gratificacion": "legal", "colacion": 50_000, "movilizacion": 40_000,
            "cargas_simples": 0, "cargas_maternales": 0, "cargas_invalidas": 0, "tramo": ""}
    base.update(k)
    return base


MES = {"dias": 30, "horas_extra": 0, "bonos": 0, "otros_no_imponibles": 0, "anticipo": 0, "ausencia": "",
       "ausencia_desde": "", "ausencia_hasta": "", "rima": 0}
SIN_NADA = {"mutual": "00", "tasa_mutual": None, "ccaf": "00", "sucursal_mutual": "0"}


# ---------------------------------------------------------------- cálculo (casos a mano)

def test_caso_basico_fonasa_habitat(p):
    """Sueldo 800.000 + gratificación 25 % = 200.000 (bajo el tope 4,75 × 553.553 / 12 = 219.115) → imponible 1.000.000.
    AFP Habitat 11,27 % = 112.700 (campo 28 con 0,1 %: 11,37 % = 113.700). Salud 7 % = 70.000. AFC 0,6 % = 6.000 y
    2,4 % = 24.000. SIS 17.800, expectativa 7.200, rentabilidad 9.000, ISL 9.300.
    Base impuesto 1.000.000 − 112.700 − 70.000 − 6.000 = 811.300 < 13,5 UTM (974.038,5) → exento."""
    l = calculo.liquidar(ficha(), MES, p, SIN_NADA, OCT)
    assert (l.sueldo, l.gratificacion, l.imponible) == (800_000, 200_000, 1_000_000)
    assert (l.afp_trabajador, l.cotizacion_afp, l.afp_empleador) == (112_700, 113_700, 1_000)
    assert (l.salud_legal, l.fonasa, l.ccaf_salud) == (70_000, 70_000, 0)
    assert (l.cesantia_trabajador, l.cesantia_empleador) == (6_000, 24_000)
    assert (l.sis, l.expectativa_vida, l.rentabilidad_protegida, l.accidentes) == (17_800, 7_200, 9_000, 9_300)
    assert (l.base_impuesto, l.impuesto_unico) == (811_300, 0)
    assert l.total_haberes == 1_090_000 and l.total_descuentos == 188_700 and l.liquido == 901_300
    assert l.costo_empleador == 68_300
    assert l.total_previred == 113_700 + 17_800 + 7_200 + 9_000 + 70_000 + 6_000 + 24_000 + 9_300  # 257.000
    assert l.tramo == "D" and l.movimientos == []


def test_tope_isapre_uf_mutual_plazo_fijo_e_impuesto(p):
    """Sueldo 4.000.000 > tope 3.712.287. AFP Uno 10,46 % = 388.305,22 → 388.305; campo 28 10,56 % = 392.017,5 → 392.018.
    Salud 7 % de 3.712.287 = 259.860 (plan 5 UF = 206.238 es menor: no hay adicional). Plazo fijo: AFC solo empleador
    3 % sobre 4.000.000 (bajo el tope AFC) = 120.000. Mutual 0,95 % = 35.266,7 → 35.267.
    Base impuesto 4.000.000 − 388.305 − 259.860 = 3.351.835:
      (2.164.530 − 974.038,5) × 4 % = 47.619,66 + (3.351.835 − 2.164.530) × 8 % = 94.984,40 → 142.604."""
    t = ficha(sueldo_base=4_000_000, gratificacion="ninguna", afp="35", salud="04", plan_moneda="2", plan_monto=5,
              fun="ABC123", contrato="plazo_fijo", colacion=0, movilizacion=0)
    emp = {"mutual": "01", "tasa_mutual": 0.95, "ccaf": "01", "sucursal_mutual": "0"}
    l = calculo.liquidar(t, MES, p, emp, OCT)
    assert l.renta_afp == 3_712_287 and l.renta_cesantia == 4_000_000
    assert (l.afp_trabajador, l.cotizacion_afp, l.afp_empleador) == (388_305, 392_018, 3_713)
    assert (l.sis, l.expectativa_vida, l.rentabilidad_protegida) == (66_079, 26_728, 33_411)
    assert (l.salud_legal, l.isapre_pactada, l.salud_adicional, l.fonasa, l.ccaf_salud) == (259_860, 206_238, 0, 0, 0)
    assert (l.cesantia_trabajador, l.cesantia_empleador, l.accidentes) == (0, 120_000, 35_267)
    assert (l.base_impuesto, l.impuesto_unico) == (3_351_835, 142_604)
    assert l.liquido == 4_000_000 - 388_305 - 259_860 - 142_604
    assert l.total_previred == 392_018 + 66_079 + 26_728 + 33_411 + 259_860 + 120_000 + 35_267


def test_isapre_con_cotizacion_adicional(p):
    """Imponible 1.000.000, plan 3 UF = 123.742,89 → 123.743; legal 70.000 → adicional 53.743. El impuesto solo
    descuenta el 7 % legal (LIR art. 42 N° 1)."""
    l = calculo.liquidar(ficha(salud="01", plan_moneda="2", plan_monto=3), MES, p, SIN_NADA, OCT)
    assert (l.salud_legal, l.isapre_pactada, l.salud_adicional) == (70_000, 123_743, 53_743)
    assert l.base_impuesto == 1_000_000 - 112_700 - 70_000 - 6_000
    assert l.liquido == 1_090_000 - 112_700 - 123_743 - 6_000


def test_impuesto_unico_por_tramos(p):
    """Base 10.000.000 con UTM 72.151 (LIR art. 43 N° 1): 47.619,66 + 115.441,60 + 194.807,70 + 331.894,60 +
    658.017,12 + (10.000.000 − 8.658.120) × 35 % = 469.658 → 1.817.438,68 → 1.817.439.
    Coincide con el método del SII: 10.000.000 × 35 % − 23,32 UTM = 1.817.438,68."""
    assert calculo.impuesto_unico(p, 10_000_000) == 1_817_439
    assert calculo.impuesto_unico(p, 974_038) == 0
    assert calculo.impuesto_unico(p, 1_000_000) == 1_038  # (1.000.000 − 974.038,5) × 4 % = 1.038,46


def test_ingreso_a_mitad_de_mes_con_cargas_y_ccaf(p):
    """Entra el 16-10: 16 días. Sueldo 600.000 × 16/30 = 320.000 + gratificación 80.000 = 400.000.
    AFP Modelo 10,58 % = 42.320 (campo 28: 10,68 % = 42.720). Salud 28.000: CCAF 4,2 % = 16.800, Fonasa 11.200.
    Asignación familiar tramo A (≤ 649.039): 2 × 22.601 = 45.202 × 16/30 = 24.107,7 → 24.108 (menos de 25 días)."""
    t = ficha(fecha_ingreso="2026-10-16", sueldo_base=600_000, afp="34", colacion=0, movilizacion=0, cargas_simples=2)
    l = calculo.liquidar(t, dict(MES, dias=16), p, {**SIN_NADA, "ccaf": "01"}, OCT)
    assert (l.sueldo, l.gratificacion, l.imponible) == (320_000, 80_000, 400_000)
    assert (l.afp_trabajador, l.cotizacion_afp) == (42_320, 42_720)
    assert (l.salud_legal, l.ccaf_salud, l.fonasa) == (28_000, 16_800, 11_200)
    assert (l.tramo, l.cargas, l.asignacion_familiar) == ("A", 2, 24_108)
    assert l.liquido == 400_000 + 24_108 - 42_320 - 28_000 - 2_400
    assert l.total_previred == 42_720 + 7_120 + 2_880 + 3_600 + 28_000 + 2_400 + 9_600 + 3_720 - 24_108
    assert l.movimientos == [{"codigo": 1, "desde": "2026-10-16", "hasta": ""}]


def test_horas_extra_y_cesantia_11_anios(p):
    """Valor hora extra = 800.000 / 30 × 28 / (4 × 42) × 1,5 = 6.666,67; 10 horas = 66.667 (CT art. 32).
    Con 11 o más años de contrato indefinido el AFC es 0,8 % del empleador y 0 % del trabajador."""
    l = calculo.liquidar(ficha(fecha_ingreso="2015-01-01", gratificacion="ninguna"), dict(MES, horas_extra=10), p,
                         SIN_NADA, OCT)
    assert l.horas_extra == 66_667 and l.imponible == 866_667
    assert (l.cesantia_trabajador, l.cesantia_empleador) == (0, 6_933)  # 866.667 × 0,8 % = 6.933,3


def test_gratificacion_con_tope(p):
    l = calculo.liquidar(ficha(sueldo_base=2_000_000), MES, p, SIN_NADA, OCT)
    assert l.gratificacion == 219_115  # 4,75 × 553.553 / 12 = 219.114,73


def test_licencia_medica_rima(p):
    """Licencia del 1 al 10: trabaja 20 días (600.000). RIMA = 900.000 / 30 × 10 = 300.000 (campo 92).
    SIS y expectativa de vida van sobre RI + RIMA: 900.000 × 1,78 % = 16.020 y 900.000 × 0,72 % = 6.480;
    rentabilidad protegida solo sobre los días trabajados: 600.000 × 0,9 % = 5.400."""
    t = ficha(sueldo_base=900_000, gratificacion="ninguna", fecha_ingreso="2020-01-01", fecha_termino="2026-10-31")
    mes = dict(MES, dias=20, ausencia="licencia", ausencia_desde="2026-10-01", ausencia_hasta="2026-10-10", rima=900_000)
    l = calculo.liquidar(t, mes, p, SIN_NADA, OCT)
    assert (l.imponible, l.rima, l.sis, l.expectativa_vida, l.rentabilidad_protegida) == (600_000, 300_000, 16_020, 6_480, 5_400)
    assert [m["codigo"] for m in l.movimientos] == [3, 2]


# ---------------------------------------------------------------- archivo de Previred

def _campos(linea: str) -> list[str]:
    return linea.split(";")


def test_linea_previred_105_campos(p):
    l = calculo.liquidar(ficha(), MES, p, SIN_NADA, OCT).a_dict()
    contenido = previred.archivo([(ficha(), l)], OCT, SIN_NADA)
    assert contenido.endswith(b"\r\n")
    lineas = contenido.decode("latin-1").split("\r\n")[:-1]
    assert len(lineas) == 1
    c = [""] + _campos(lineas[0])  # numeración 1..105 como en el documento de Previred
    assert len(c) - 1 == 105
    assert (c[1], c[2], c[3], c[4], c[5]) == ("12345678", "5", "PEREZ", "MUÑOZ", "JUAN PABLO")
    assert (c[6], c[7], c[8], c[9], c[10], c[11], c[12], c[13], c[14], c[15]) == \
        ("M", "0", "01", "102026", "102026", "AFP", "0", "30", "00", "0")
    assert (c[16], c[17], c[18], c[22]) == ("", "", "D", "0")
    assert (c[26], c[27], c[28], c[29]) == ("05", "1000000", "113700", "17800")
    assert (c[32], c[38], c[40], c[45], c[62], c[63]) == ("00,00", "00,00", "000", "000", "0000", "00,00")
    assert (c[70], c[71], c[75], c[78], c[79], c[80]) == ("70000", "9300", "07", "1", "0", "0")
    assert (c[83], c[84], c[90]) == ("00", "0", "0")
    assert (c[92], c[93], c[94], c[95]) == ("0", "1", "7200", "9000")
    assert (c[96], c[97], c[98]) == ("00", "0", "0")
    assert (c[100], c[101], c[102], c[103], c[104], c[105]) == ("1000000", "6000", "24000", "0", "", "")
    for v in c[1:]:
        assert v == v.strip() and ";" not in v


def test_linea_previred_isapre_uf_ccaf_mutual(p):
    t = ficha(sueldo_base=4_000_000, gratificacion="ninguna", afp="35", salud="04", plan_moneda="2", plan_monto=5,
              fun="ABC-123", contrato="plazo_fijo")
    emp = {"mutual": "01", "tasa_mutual": 0.95, "ccaf": "01", "sucursal_mutual": "12"}
    l = calculo.liquidar(t, MES, p, emp, OCT).a_dict()
    c = [""] + _campos(previred.archivo([(t, l)], OCT, emp).decode("latin-1").strip())
    assert (c[26], c[27], c[28]) == ("35", "3712287", "392018")
    assert (c[70], c[75], c[76], c[77], c[78], c[79], c[80], c[81]) == \
        ("0", "04", "ABC123", "3712287", "2", "5,00", "259860", "0")
    assert (c[83], c[84], c[90], c[71]) == ("01", "3712287", "0", "0")
    assert (c[96], c[97], c[98], c[99]) == ("01", "3712287", "35267", "12")
    assert (c[100], c[101], c[102]) == ("4000000", "0", "120000")


def test_licencia_y_retiro_van_en_linea_adicional(p):
    t = ficha(sueldo_base=900_000, gratificacion="ninguna", fecha_ingreso="2020-01-01", fecha_termino="2026-10-31")
    mes = dict(MES, dias=20, ausencia="licencia", ausencia_desde="2026-10-01", ausencia_hasta="2026-10-10", rima=900_000)
    l = calculo.liquidar(t, mes, p, SIN_NADA, OCT).a_dict()
    lineas = previred.archivo([(t, l)], OCT, SIN_NADA).decode("latin-1").split("\r\n")[:-1]
    assert len(lineas) == 2
    a, b = [""] + _campos(lineas[0]), [""] + _campos(lineas[1])
    assert len(a) == len(b) == 106
    assert (a[13], a[14], a[15], a[16], a[17]) == ("20", "00", "3", "01-10-2026", "10-10-2026")
    assert (a[92], a[29], a[94], a[103], a[104]) == ("300000", "16020", "6480", "61603000", "0")  # Fonasa paga el subsidio
    assert (b[1], b[13], b[14], b[15], b[16], b[17]) == ("12345678", "0", "01", "2", "31-10-2026", "31-10-2026")
    assert (b[26], b[27], b[28], b[29], b[18]) == ("05", "0", "0", "0", "")


def test_texto_sin_tildes_y_sin_separador():
    assert previred.texto("José; Ñuñez  d'Ávila") == "JOSE ÑUÑEZ D AVILA"
    assert previred.uf(3.75) == "3,75" and previred.uf(4.0241) == "4,0241" and previred.tasa(0) == "00,00"


# ---------------------------------------------------------------- API

@pytest.fixture()
def empresa(cliente, monkeypatch):
    from app.rutas import miva as rutas_miva
    rutas_miva._limite_registro._marcas.clear()
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    cliente.email = f"r-{uuid.uuid4().hex[:6]}@example.com"
    cliente.post("/api/auth/register", json={"nombre": "Remu", "email": cliente.email, "password": "clave-segura-1",
                                             "consentimiento": {"terminos": True}})
    assert cliente.post("/api/empresas", json={"nombre": "Pyme Sueldos", "rut": "76.086.428-5"}).status_code == 201
    return cliente


def _empresa_id(c) -> int:
    return c.get("/api/empresa").json()["id"]


def _asientos_remu(empresa_id: int, periodo: str) -> list[tuple[str, str]]:
    """(origen, glosa) de los asientos de origen «remu» de un período, leídos por `periodo_hash`."""
    with sesion() as s:
        asientos = s.scalars(select(Asiento).where(Asiento.empresa_id == empresa_id,
                                                   Asiento.periodo_hash == contabilidad.huella_periodo(empresa_id, periodo))
                             .order_by(Asiento.id))
        return [(a.origen, a.glosa) for a in asientos if a.origen == "remu"]


def test_validacion_campo_por_campo(empresa):
    r = empresa.post("/api/remuneraciones/trabajadores", json=ficha(rut="12.345.678-9"))
    assert r.status_code == 422 and r.json()["campo"] == "rut"
    r = empresa.post("/api/remuneraciones/trabajadores", json=ficha(nombres="J4"))
    assert r.json()["campo"] == "nombres"
    r = empresa.post("/api/remuneraciones/trabajadores", json=ficha(sueldo_base=400_000))
    assert r.json()["campo"] == "sueldo_base" and "ingreso mínimo" in r.json()["error"]
    r = empresa.post("/api/remuneraciones/trabajadores", json=ficha(salud="04", plan_moneda="2", plan_monto=""))
    assert r.json()["campo"] == "plan_monto"
    r = empresa.post("/api/remuneraciones/trabajadores", json=ficha(afp="99"))
    assert r.json()["campo"] == "afp"
    assert empresa.post("/api/remuneraciones/trabajadores", json=ficha(jornada="2", sueldo_base=300_000,
                                                                       horas_semanales=20)).status_code == 201
    r = empresa.post("/api/remuneraciones/trabajadores", json=ficha())
    assert r.status_code == 422 and "Ya registraste" in r.json()["error"]


def test_flujo_completo_mes_archivo_y_asiento(empresa):
    assert empresa.put("/api/remuneraciones/config", json={"mutual": "00", "ccaf": "00", "sucursal_mutual": "0"}).status_code == 200
    a = empresa.post("/api/remuneraciones/trabajadores", json=ficha()).json()
    b = empresa.post("/api/remuneraciones/trabajadores", json=ficha(
        rut="15.111.222-6", nombres="Ana", apellido_paterno="Soto", apellido_materno="", sexo="F",
        fecha_ingreso="2026-10-16", sueldo_base=600_000, afp="34", colacion=0, movilizacion=0, cargas_simples=2)).json()
    assert a["rut"] == "12.345.678-5" and a["afp_nombre"] == "Habitat"

    mes = empresa.get(f"/api/remuneraciones/mes?periodo={OCT}").json()
    assert [f["trabajador"]["nombres"] for f in mes["filas"]] == ["Juan Pablo", "Ana"]  # por apellido: Pérez, Soto
    sugeridos = {f["trabajador"]["id"]: f["mes"]["dias"] for f in mes["filas"]}
    assert sugeridos == {a["id"]: 30, b["id"]: 16}  # entró el 16-10

    # días = 0 sin motivo: se marca el campo del trabajador
    r = empresa.put(f"/api/remuneraciones/mes?periodo={OCT}", json={"items": [dict(MES, trabajador_id=a["id"], dias=0)]})
    assert r.status_code == 422 and r.json()["campo"] == "ausencia" and r.json()["trabajador"] == a["id"]

    items = [dict(MES, trabajador_id=a["id"]), dict(MES, trabajador_id=b["id"], dias=16)]
    r = empresa.put(f"/api/remuneraciones/mes?periodo={OCT}", json={"items": items})
    assert r.status_code == 200, r.text
    tot = r.json()["totales"]
    # sin CCAF la asignación familiar de Ana es 24.108 y su salud va entera a Fonasa
    assert tot["liquido"] == 901_300 + (400_000 + 24_108 - 42_320 - 28_000 - 2_400)
    assert tot["total_previred"] == 257_000 + (42_720 + 7_120 + 2_880 + 3_600 + 28_000 + 2_400 + 9_600 + 3_720 - 24_108)

    # archivo de carga masiva
    r = empresa.get(f"/api/remuneraciones/previred?periodo={OCT}")
    assert r.status_code == 200 and r.headers["content-disposition"].endswith('previred-76086428-5-102026.txt"')
    lineas = r.content.decode("latin-1").split("\r\n")[:-1]
    assert len(lineas) == 2 and all(len(x.split(";")) == 105 for x in lineas)
    ana = [""] + lineas[1].split(";")
    assert (ana[3], ana[4], ana[6], ana[15], ana[16], ana[18], ana[19], ana[22], ana[73]) == \
        ("SOTO", "", "F", "1", "16-10-2026", "A", "2", "24108", "24108")

    # asiento de remuneraciones: cuadra y separa gasto, leyes sociales, cotizaciones, impuesto y líquido
    diario = empresa.get(f"/api/contabilidad/diario?periodo={OCT}").json()["asientos"]
    remu = next(x for x in diario if x["origen"] == "remu")
    lin = {x["codigo"]: x for x in remu["lineas"]}
    assert remu["fecha"] == "2026-10-31"
    assert lin["5.2.02"]["debe"] == 1_090_000 + 400_000
    assert lin["5.2.07"]["debe"] == 68_300 + (400 + 7_120 + 2_880 + 3_600 + 9_600 + 3_720)
    assert lin["2.1.07"]["haber"] == tot["total_previred"] and lin["2.1.05"]["haber"] == tot["liquido"]
    assert sum(x["debe"] for x in remu["lineas"]) == sum(x["haber"] for x in remu["lineas"])
    assert empresa.get(f"/api/contabilidad/balance?desde={OCT}&hasta={OCT}").json()["cuadra"] is True

    # recalcular reemplaza el asiento, no lo duplica (los asientos se buscan por huella de período; el origen y la
    # glosa van dentro del sobre y se comparan aquí, en Python)
    assert empresa.put(f"/api/remuneraciones/mes?periodo={OCT}", json={"items": items}).status_code == 200
    assert _asientos_remu(_empresa_id(empresa), OCT) == [("remu", "Remuneraciones 10-2026")]
    diario = empresa.get(f"/api/contabilidad/diario?periodo={OCT}").json()["asientos"]
    assert sum(1 for x in diario if x["origen"] == "remu") == 1


def test_datos_del_trabajador_cifrados(empresa):
    t = empresa.post("/api/remuneraciones/trabajadores", json=ficha(rut="18.222.333-6", nombres="Rosa")).json()
    empresa.put(f"/api/remuneraciones/mes?periodo={OCT}", json={"items": [dict(MES, trabajador_id=t["id"])]})
    with sesion() as s:
        fila = s.get(Trabajador, t["id"])
        assert "18222333" not in fila.datos_cifrados and "Rosa" not in fila.datos_cifrados
        assert "800000" not in fila.datos_cifrados and len(fila.rut_hash) == 64
        assert fila.datos_cifrados.startswith("v2.")
        mes = s.scalar(select(RemuneracionMes).where(RemuneracionMes.trabajador_id == t["id"]))
        assert "901300" not in mes.datos_cifrados and mes.datos_cifrados.startswith("v2.")


def test_parametros_faltantes_y_baja(empresa):
    t = empresa.post("/api/remuneraciones/trabajadores", json=ficha(rut="9.876.543-3")).json()
    r = empresa.put("/api/remuneraciones/mes?periodo=2026-11", json={"items": [dict(MES, trabajador_id=t["id"])]})
    assert r.status_code == 422 and "indicadores" in r.json()["error"]
    assert "error" in empresa.get("/api/remuneraciones/mes?periodo=2026-11").json()["parametros"]
    assert empresa.delete(f"/api/remuneraciones/trabajadores/{t['id']}").status_code == 200
    assert empresa.get("/api/remuneraciones/trabajadores").json()["trabajadores"] == []
    assert empresa.get(f"/api/remuneraciones/previred?periodo={OCT}").status_code == 422


def test_otra_cuenta_no_ve_mis_trabajadores(empresa, cliente):
    t = empresa.post("/api/remuneraciones/trabajadores", json=ficha(rut="20.444.555-9")).json()
    empresa.post("/api/auth/salir")
    from app.rutas import miva as rutas_miva
    rutas_miva._limite_registro._marcas.clear()
    cliente.post("/api/auth/register", json={"nombre": "Otra", "email": f"o-{uuid.uuid4().hex[:6]}@example.com",
                                             "password": "clave-segura-1", "consentimiento": {"terminos": True}})
    cliente.post("/api/empresas", json={"nombre": "Otra Pyme", "rut": "76.086.428-5"})
    assert cliente.get("/api/remuneraciones/trabajadores").json()["trabajadores"] == []
    assert cliente.put(f"/api/remuneraciones/trabajadores/{t['id']}", json=ficha()).status_code == 404


def test_eliminar_cuenta_borra_trabajadores(empresa):
    t = empresa.post("/api/remuneraciones/trabajadores", json=ficha()).json()
    assert empresa.post("/api/cuenta/eliminar", json={"password": "clave-segura-1"}).status_code == 200
    with sesion() as s:
        assert s.get(Trabajador, t["id"]) is None


def test_escritura_exige_origen(empresa):
    from fastapi.testclient import TestClient

    from app.main import app
    otro = TestClient(app, headers={"Origin": "https://malo.example"}, cookies=empresa.cookies)
    assert otro.post("/api/remuneraciones/trabajadores", json=ficha()).status_code == 403


# ---------------------------------------------------------------- parámetros y migración

def test_parametros_se_actualizan_sin_tocar_el_codigo(p, sesion_administrativa):
    with sesion_administrativa() as s:
        nuevo = {"periodos": [dict(p, periodo="2026-12", utm=80_000, sis=1.5, expectativa_vida=1.0)]}
        nuevo["periodos"][0].pop("fuente")
        parametros.cargar(s, nuevo)
        q = parametros.obtener(s, "2026-12")
    assert (q["utm"], q["sis"]) == (80_000, 1.5)
    with pytest.raises(ValueError):
        with sesion_administrativa() as s:
            parametros.cargar(s, {"periodos": [{"periodo": "2027-01", "uf": 1}]})


def test_migracion_0005_crea_tablas_y_carga_indicadores(tmp_path, monkeypatch):
    from alembic import command
    from alembic.config import Config as AlembicConfig
    from sqlalchemy import create_engine, text

    import app.db
    from app.config import RAIZ

    motor = create_engine(f"sqlite:///{tmp_path}/mig.db")
    monkeypatch.setattr(app.db, "motor", lambda: motor)
    cfg = AlembicConfig(str(RAIZ / "alembic.ini"))
    cfg.set_main_option("script_location", str(RAIZ / "migrations"))
    command.upgrade(cfg, "head")
    with motor.connect() as c:
        assert {r[0] for r in c.execute(text("select periodo from parametros_mensuales"))} >= {"2026-09", "2026-10"}
        c.execute(text("select id, rut_hash, datos_cifrados from trabajadores"))
    command.downgrade(cfg, "0004")


# ---------------------------------------------------------------- cifrado total: sobres, huellas y asiento del mes

SEP = "2026-09"
TABLAS_REMU = ("trabajadores", "remuneraciones_mes", "remu_empresas")


def _crudo(tabla: str, empresa_id: int) -> list[dict]:
    """Las filas de una empresa tal como están en la base (SQL directo, sin modelos)."""
    from sqlalchemy import text
    with sesion() as s:
        return [dict(f._mapping) for f in s.execute(text(f"select * from {tabla} where empresa_id = :e order by 1"),
                                                    {"e": empresa_id})]


def _filas_mes(empresa_id: int, trabajador_id: int) -> dict[str, tuple]:
    """{período de adentro: (id, versión, huella, sobre)} de los meses guardados de un trabajador."""
    with sesion() as s:
        filas = s.scalars(select(RemuneracionMes).where(RemuneracionMes.empresa_id == empresa_id,
                                                        RemuneracionMes.trabajador_id == trabajador_id))
        return {f.periodo: (f.id, f.version, f.periodo_hash, f.datos_cifrados) for f in filas}


def test_dos_meses_no_chocan_y_el_mismo_mes_actualiza_la_misma_fila(empresa):
    from sqlalchemy.exc import IntegrityError

    from app.remuneraciones import servicio
    t = empresa.post("/api/remuneraciones/trabajadores", json=ficha(rut="11.111.111-1")).json()
    e = _empresa_id(empresa)
    item = dict(MES, trabajador_id=t["id"])
    for periodo in (SEP, OCT):
        assert empresa.put(f"/api/remuneraciones/mes?periodo={periodo}", json={"items": [item]}).status_code == 200
    antes = _filas_mes(e, t["id"])
    assert sorted(antes) == [SEP, OCT]  # una fila por mes, cada una con su período adentro
    assert {p: f[2] for p, f in antes.items()} == {SEP: servicio.huella_periodo(e, SEP), OCT: servicio.huella_periodo(e, OCT)}
    assert antes[SEP][2] != antes[OCT][2] and all(len(f[2]) == 64 for f in antes.values())
    # la huella lleva la empresa: el mismo período en otra empresa da otra huella
    assert servicio.huella_periodo(e + 1, OCT) != servicio.huella_periodo(e, OCT)

    # el mismo mes otra vez, con otro dato: la MISMA fila (mismo id, versión + 1, sobre nuevo); septiembre no se toca
    # con el bono, la gratificación (25 % de 900.000 = 225.000) queda en su tope de 219.115 (4,75 × 553.553 / 12):
    # imponible 800.000 + 100.000 + 219.115 = 1.119.115
    r = empresa.put(f"/api/remuneraciones/mes?periodo={OCT}", json={"items": [dict(item, bonos=100_000)]})
    assert r.status_code == 200 and r.json()["totales"]["imponible"] == 1_119_115
    despues = _filas_mes(e, t["id"])
    assert sorted(despues) == [SEP, OCT] and despues[SEP] == antes[SEP]
    assert despues[OCT][0] == antes[OCT][0] and despues[OCT][1] == antes[OCT][1] + 1
    assert despues[OCT][2] == antes[OCT][2] and despues[OCT][3] != antes[OCT][3]
    # cada mes se lee por su huella y trae lo suyo
    lee = lambda p: empresa.get(f"/api/remuneraciones/mes?periodo={p}").json()["filas"][0]  # noqa: E731
    assert (lee(SEP)["mes"]["bonos"], lee(SEP)["liquidacion"]["imponible"]) == (0, 1_000_000)
    assert (lee(OCT)["mes"]["bonos"], lee(OCT)["liquidacion"]["imponible"]) == (100_000, 1_119_115)

    # la base no admite una segunda fila del mismo trabajador y período (único trabajador_id + periodo_hash)
    with pytest.raises(IntegrityError):
        with sesion() as s:
            s.add(RemuneracionMes(empresa_id=e, trabajador_id=t["id"], periodo_hash=servicio.huella_periodo(e, OCT),
                                  periodo=OCT))
    assert sorted(_filas_mes(e, t["id"])) == [SEP, OCT]


def test_recalcular_el_mes_tres_veces_deja_un_solo_asiento_remu(empresa):
    t = empresa.post("/api/remuneraciones/trabajadores", json=ficha(rut="13.333.333-9")).json()
    e = _empresa_id(empresa)
    # en el mismo mes hay además un asiento a mano, y en septiembre otro mes de sueldos: ninguno de los dos se toca
    manual = {"fecha": "2026-10-15", "glosa": "Aporte de capital",
              "lineas": [{"cuenta": "1.1.02", "debe": 500_000, "haber": 0}, {"cuenta": "3.1.01", "debe": 0, "haber": 500_000}]}
    assert empresa.post("/api/contabilidad/asientos", json=manual).status_code == 201
    assert empresa.put(f"/api/remuneraciones/mes?periodo={SEP}",
                       json={"items": [dict(MES, trabajador_id=t["id"])]}).status_code == 200
    for bonos in (0, 50_000, 120_000):  # tres cálculos del mismo mes, cada uno con montos distintos
        r = empresa.put(f"/api/remuneraciones/mes?periodo={OCT}", json={"items": [dict(MES, trabajador_id=t["id"], bonos=bonos)]})
        assert r.status_code == 200, r.text
        assert _asientos_remu(e, OCT) == [("remu", "Remuneraciones 10-2026")]
    tot = r.json()["totales"]
    assert tot["imponible"] == 800_000 + 120_000 + 219_115  # la gratificación (25 % de 920.000) queda en su tope

    with sesion() as s:
        del_mes = list(s.scalars(select(Asiento).where(Asiento.empresa_id == e,
                                                       Asiento.periodo_hash == contabilidad.huella_periodo(e, OCT))))
        assert sorted(a.origen for a in del_mes) == ["manual", "remu"]
        remu = next(a for a in del_mes if a.origen == "remu")
        assert remu.grupo_hash == contabilidad.huella_grupo(e, OCT, "remu", "-") and remu.documento_id is None
        lineas = {codigo: (debe, haber) for codigo, debe, haber in remu.lineas}
        # el asiento que queda es el del último cálculo
        assert lineas["5.2.02"] == (tot["total_haberes"] - tot["asignacion_familiar"], 0)
        assert lineas["2.1.05"] == (0, tot["liquido"]) and lineas["2.1.07"] == (0, tot["total_previred"])
        assert sum(d for d, _ in lineas.values()) == sum(h for _, h in lineas.values())
    assert _asientos_remu(e, SEP) == [("remu", "Remuneraciones 09-2026")]
    diario = empresa.get(f"/api/contabilidad/diario?periodo={OCT}").json()["asientos"]
    assert sorted(x["origen"] for x in diario) == ["manual", "remu"]
    assert empresa.get(f"/api/contabilidad/balance?desde={SEP}&hasta={OCT}").json()["cuadra"] is True


def test_el_calculo_del_mes_toma_primero_el_turno_de_la_empresa(empresa):
    """Un cálculo a la vez por empresa: lo primero que hace es tomar la fila de la empresa (en PostgreSQL, con
    FOR NO KEY UPDATE), antes de leer trabajadores, meses o asientos. Así dos cálculos simultáneos del mismo mes no
    dejan dos asientos. La carrera real se midió en PostgreSQL (informe del paquete); aquí queda fijo el orden."""
    import re

    from sqlalchemy import event
    from sqlalchemy.dialects import postgresql

    from app.db import motor
    from app.remuneraciones import servicio
    t = empresa.post("/api/remuneraciones/trabajadores", json=ficha(rut="22.000.222-5")).json()
    e = _empresa_id(empresa)
    sentencias = []

    def anotar(conn, cursor, statement, parameters, context, executemany):
        sentencias.append(re.sub(r"\s+", " ", statement).strip().lower())

    event.listen(motor(), "before_cursor_execute", anotar)
    try:
        with sesion() as s:
            assert servicio.calcular_mes(s, e, OCT, {t["id"]: dict(MES, trabajador_id=t["id"])})["trabajadores"] == 1
    finally:
        event.remove(motor(), "before_cursor_execute", anotar)
    assert sentencias[0].startswith("select empresas.id from empresas where empresas.id = ")
    otras = [i for i, x in enumerate(sentencias) if re.search(r"\b(trabajadores|remuneraciones_mes|asientos|cuentas)\b", x)]
    assert otras and min(otras) > 0

    class Anota:
        def execute(self, consulta):
            self.consulta = consulta

    anota = Anota()
    servicio._turno(anota, 7)
    en_postgresql = re.sub(r"\s+", " ", str(anota.consulta.compile(dialect=postgresql.dialect()))).strip()
    assert en_postgresql.startswith("SELECT empresas.id FROM empresas WHERE empresas.id = ")
    assert en_postgresql.endswith("FOR NO KEY UPDATE")


def test_mes_sin_montos_no_deja_asiento_y_no_falla(empresa):
    """Todo el mes con permiso sin goce de sueldo: no hay haberes, descuentos ni cotizaciones. El mes se guarda, no
    queda asiento (antes respondía 500 porque el asiento no tenía montos) y, si existía uno, se borra."""
    t = empresa.post("/api/remuneraciones/trabajadores", json=ficha(rut="14.444.444-2", colacion=0, movilizacion=0)).json()
    e = _empresa_id(empresa)
    assert empresa.put(f"/api/remuneraciones/mes?periodo={OCT}", json={"items": [dict(MES, trabajador_id=t["id"])]}).status_code == 200
    assert len(_asientos_remu(e, OCT)) == 1
    permiso = dict(MES, trabajador_id=t["id"], dias=0, ausencia="permiso", ausencia_desde="2026-10-01", ausencia_hasta="2026-10-31")
    r = empresa.put(f"/api/remuneraciones/mes?periodo={OCT}", json={"items": [permiso]})
    assert r.status_code == 200, r.text
    assert r.json()["trabajadores"] == 1 and set(r.json()["totales"].values()) == {0}
    assert _asientos_remu(e, OCT) == []
    assert empresa.get(f"/api/contabilidad/balance?desde={OCT}&hasta={OCT}").json()["cuadra"] is True


def test_nada_del_trabajador_ni_del_empleador_queda_legible_en_la_base(empresa):
    """Ficha, configuración del empleador y mes: por SQL directo solo se ven números internos, huellas y sobres v2."""
    import re

    from app import sobre
    from app.modelos import ConfigRemuneraciones
    assert empresa.put("/api/remuneraciones/config",
                       json={"mutual": "01", "tasa_mutual": 0.95, "ccaf": "01", "sucursal_mutual": "12"}).status_code == 200
    marcas = dict(rut="17.555.666-4", nombres="Zzcanaria", apellido_paterno="Zzmarcada", domicilio="Pasaje Zzoculto 4821",
                  email="zzcanario@example.invalid", cargo="Zzcargo secreto", sueldo_base=918_273)
    t = empresa.post("/api/remuneraciones/trabajadores", json=ficha(**marcas))
    assert t.status_code == 201, t.text
    t = t.json()
    e = _empresa_id(empresa)
    r = empresa.put(f"/api/remuneraciones/mes?periodo={OCT}", json={"items": [dict(MES, trabajador_id=t["id"], bonos=746_352)]})
    assert r.status_code == 200, r.text
    liquido = str(r.json()["totales"]["liquido"])

    columnas = {"trabajadores": {"id", "empresa_id", "rut_hash", "sello", "version", "datos_cifrados", "activo", "creado"},
                "remuneraciones_mes": {"id", "empresa_id", "trabajador_id", "sello", "version", "periodo_hash",
                                       "datos_cifrados", "actualizado"},
                "remu_empresas": {"empresa_id", "sello", "version", "datos_cifrados"}}
    prohibido = ("17555666", "17.555.666", "zzcanari", "zzmarcad", "zzoculto", "zzcargo", "918273", "746352", liquido,
                 OCT, "habitat", "fonasa")
    for tabla in TABLAS_REMU:
        filas = _crudo(tabla, e)
        assert len(filas) == 1, tabla
        fila = filas[0]
        assert set(fila) == columnas[tabla], tabla  # ni `periodo` ni `datos`: no hay columna donde quede algo legible
        assert sobre.FORMATO_SOBRE.fullmatch(fila["datos_cifrados"]) and sobre.FORMATO_SELLO.fullmatch(fila["sello"])
        for columna, valor in fila.items():
            if columna in ("creado", "actualizado"):  # marcas de tiempo técnicas
                continue
            for marca in prohibido:
                assert marca not in str(valor).lower(), (tabla, columna)
    assert re.fullmatch(r"[0-9a-f]{64}", _crudo("trabajadores", e)[0]["rut_hash"])
    assert re.fullmatch(r"[0-9a-f]{64}", _crudo("remuneraciones_mes", e)[0]["periodo_hash"])

    # y lo guardado se lee completo desde el sobre
    with sesion() as s:
        assert s.get(ConfigRemuneraciones, e).abrir() == {"mutual": "01", "tasa_mutual": 0.95, "sucursal_mutual": "12", "ccaf": "01"}
        ficha_guardada = s.get(Trabajador, t["id"]).abrir()
        assert (ficha_guardada["rut"], ficha_guardada["nombres"], ficha_guardada["sueldo_base"]) == ("17555666-4", "Zzcanaria", 918_273)
        mes = s.scalar(select(RemuneracionMes).where(RemuneracionMes.empresa_id == e, RemuneracionMes.trabajador_id == t["id"]))
        assert set(mes.abrir()) == {"periodo", "mes", "liquidacion"} and mes.periodo == OCT
    assert empresa.get("/api/remuneraciones/config").json() == {"mutual": "01", "tasa_mutual": 0.95, "sucursal_mutual": "12", "ccaf": "01"}
    # cambiar la configuración reemplaza el sobre de la misma fila
    assert empresa.put("/api/remuneraciones/config", json={"mutual": "00", "ccaf": "00", "sucursal_mutual": "0"}).status_code == 200
    assert empresa.get("/api/remuneraciones/config").json() == {"mutual": "00", "tasa_mutual": None, "sucursal_mutual": "0", "ccaf": "00"}
    assert len(_crudo("remu_empresas", e)) == 1 and _crudo("remu_empresas", e)[0]["version"] == 2


def test_un_mes_cuya_huella_no_calza_con_su_sobre_no_se_lee_ni_se_pisa(empresa, caplog):
    """Si alguien mueve la huella de período de una fila (o un traspaso la deja mal), manda lo de adentro del sobre:
    la lectura y el recálculo se cortan con un registro crítico que solo trae números internos."""
    import logging

    from sqlalchemy import update

    from app.remuneraciones import servicio
    t = empresa.post("/api/remuneraciones/trabajadores", json=ficha(rut="16.666.666-K")).json()
    e = _empresa_id(empresa)
    item = dict(MES, trabajador_id=t["id"])
    assert empresa.put(f"/api/remuneraciones/mes?periodo={SEP}", json={"items": [item]}).status_code == 200
    antes = _crudo("remuneraciones_mes", e)
    with sesion() as s:  # la fila de septiembre queda con la huella de octubre
        s.execute(update(RemuneracionMes).where(RemuneracionMes.empresa_id == e)
                  .values(periodo_hash=servicio.huella_periodo(e, OCT)))
    caplog.set_level(logging.CRITICAL, logger="kickoffiva.remuneraciones")
    with sesion() as s:
        with pytest.raises(servicio.MesInconsistente):
            servicio.meses_guardados(s, e, OCT)
        with pytest.raises(servicio.MesInconsistente):
            servicio.calcular_mes(s, e, OCT, {t["id"]: item})
        s.rollback()
    criticos = [r.getMessage() for r in caplog.records if r.name == "kickoffiva.remuneraciones"]
    assert criticos and all(SEP not in m and OCT not in m and "16666666" not in m for m in criticos)
    despues = _crudo("remuneraciones_mes", e)
    assert [(f["id"], f["version"], f["datos_cifrados"]) for f in despues] == \
        [(f["id"], f["version"], f["datos_cifrados"]) for f in antes]  # el sobre de septiembre quedó intacto
    with sesion() as s:
        assert servicio.meses_guardados(s, e, SEP) == {}  # con su huella movida, septiembre ya no aparece como calculado


def test_otra_empresa_no_lee_ni_cambia_trabajadores_meses_ni_documentos(empresa, cliente):
    """Toda consulta lleva la empresa: con el número interno del trabajador de otra empresa no se obtiene nada."""
    from app.remuneraciones import servicio
    t = empresa.post("/api/remuneraciones/trabajadores", json=ficha(rut="19.999.999-0", nombres="Ajena")).json()
    e = _empresa_id(empresa)
    assert empresa.put(f"/api/remuneraciones/mes?periodo={OCT}", json={"items": [dict(MES, trabajador_id=t["id"])]}).status_code == 200
    antes = {tabla: _crudo(tabla, e) for tabla in TABLAS_REMU}
    empresa.post("/api/auth/salir")
    from app.rutas import miva as rutas_miva
    rutas_miva._limite_registro._marcas.clear()
    cliente.post("/api/auth/register", json={"nombre": "Otra", "email": f"o-{uuid.uuid4().hex[:6]}@example.com",
                                             "password": "clave-segura-1", "consentimiento": {"terminos": True}})
    assert cliente.post("/api/empresas", json={"nombre": "Otra Pyme", "rut": "77.777.777-7"}).status_code == 201
    otra = _empresa_id(cliente)
    assert otra != e
    tid = t["id"]
    fin = {"causal": "161-1", "fecha_termino": "2026-10-31"}
    respuestas = [
        cliente.put(f"/api/remuneraciones/trabajadores/{tid}", json=ficha()),
        cliente.delete(f"/api/remuneraciones/trabajadores/{tid}"),
        cliente.get(f"/api/remuneraciones/trabajadores/{tid}/contrato"),
        cliente.get(f"/api/remuneraciones/liquidacion/{tid}?periodo={OCT}"),
        cliente.post(f"/api/remuneraciones/trabajadores/{tid}/finiquito", json=fin),
        cliente.post(f"/api/remuneraciones/trabajadores/{tid}/finiquito/documento", json=fin),
    ]
    for r in respuestas:
        assert r.status_code == 404 and r.json() == {"error": "Trabajador no encontrado."}
    # el mes de la otra empresa no trae nada, y calcular con el número interno ajeno no calcula ni guarda nada
    assert cliente.get(f"/api/remuneraciones/mes?periodo={OCT}").json()["filas"] == []
    r = cliente.put(f"/api/remuneraciones/mes?periodo={OCT}", json={"items": [dict(MES, trabajador_id=tid, bonos=999_999)]})
    assert r.status_code == 200 and r.json()["trabajadores"] == 0
    for ruta in ("previred", "liquidaciones", "libro"):
        assert cliente.get(f"/api/remuneraciones/{ruta}?periodo={OCT}").status_code == 422
    assert _asientos_remu(otra, OCT) == []
    assert {tabla: _crudo(tabla, e) for tabla in TABLAS_REMU} == antes
    assert all(_crudo(tabla, otra) == [] for tabla in TABLAS_REMU)
    # el servicio tampoco entrega ni escribe la fila de otra empresa aunque le pasen su número interno
    with sesion() as s:
        assert servicio.trabajador_de(s, otra, tid) is None and servicio.trabajador_de(s, e, tid).id == tid
        with pytest.raises(LookupError):
            servicio.guardar_trabajador(s, otra, servicio.validar_ficha(ficha(rut="10.000.000-8"), None), tid)
        s.rollback()
    assert {tabla: _crudo(tabla, e) for tabla in TABLAS_REMU} == antes


def test_guardar_empleador_con_escritura_cruzada_responde_409_y_no_pisa(empresa, monkeypatch):
    """Si otro proceso cambia la empresa entre que esta ruta la lee y la guarda, responde 409 y no pisa nada."""
    from decimal import Decimal

    from app.modelos import Empresa
    from app.rutas import remuneraciones as rutas_remu
    e = _empresa_id(empresa)
    cuerpo = {"domicilio": "Av. Uno 123", "representante_nombre": "Claudia Rojas", "representante_rut": "15.111.222-6"}
    assert empresa.put("/api/remuneraciones/empleador", json=cuerpo).status_code == 200
    original = rutas_remu._empresa_activa

    def con_cruce(s, u):
        fila = original(s, u)
        fila.abrir()  # esta solicitud ya leyó el sobre…
        with sesion() as otra:  # …y otro proceso lo cambia antes de que guarde
            otra.get(Empresa, fila.id).tasa_ppm = Decimal("1.5")
        return fila

    monkeypatch.setattr(rutas_remu, "_empresa_activa", con_cruce)
    r = empresa.put("/api/remuneraciones/empleador", json=dict(cuerpo, domicilio="Calle Pisada 999"))
    assert r.status_code == 409 and "cambiaron mientras" in r.json()["error"]
    monkeypatch.setattr(rutas_remu, "_empresa_activa", original)
    with sesion() as s:
        datos = s.get(Empresa, e).abrir()
    assert datos["domicilio"] == "Av. Uno 123" and Decimal(datos["tasa_ppm"]) == Decimal("1.5")
    assert datos["nombre"] == "Pyme Sueldos" and datos["rut"] == "76086428-5"  # lo demás del sobre sigue ahí
    # sin cruce, el cambio entra y conserva lo que puso el otro proceso
    assert empresa.put("/api/remuneraciones/empleador", json=dict(cuerpo, domicilio="Calle Nueva 5")).status_code == 200
    with sesion() as s:
        datos = s.get(Empresa, e).abrir()
    assert datos["domicilio"] == "Calle Nueva 5" and Decimal(datos["tasa_ppm"]) == Decimal("1.5")
    assert empresa.get("/api/empresa").json()["nombre"] == "Pyme Sueldos"


# ---------------------------------------------------------------- interruptor CARGAS_CLIENTE, grupo «remuneraciones»

MENSAJE_PAUSA = "Esta función está en pausa. Escríbenos por WhatsApp y te ayudamos."  # lo que lee el cliente
EMPLEADOR = {"domicilio": "Av. Providencia 123", "representante_nombre": "Claudia Rojas", "representante_rut": "15.111.222-6"}
DATOS_CONTRATO = dict(fecha_nacimiento="1990-05-20", domicilio="Pasaje Uno 45, Maipú", cargo="Vendedor",
                      funciones="Atender clientes", lugar_trabajo="Av. Providencia 123",
                      distribucion_jornada="lunes a viernes de 9:00 a 18:00")
FINIQUITO = {"causal": "161-1", "fecha_termino": "2026-10-31", "aviso_dado": False}


def _cargas(monkeypatch, encendidas):
    """La aplicación consulta el interruptor en cada solicitud: basta cambiar la configuración que ve app.seguridad."""
    import dataclasses

    from app import seguridad
    seguridad._cupo_carga_rechazada.reiniciar()
    monkeypatch.setattr(seguridad, "config", dataclasses.replace(seguridad.config, cargas_cliente=frozenset(encendidas)))


def _escrituras(tid: int) -> list[tuple[str, str, dict | None]]:
    """Una solicitud válida a cada ruta que recibe del cliente datos de sus trabajadores o sueldos."""
    base = "/api/remuneraciones"
    return [
        ("PUT", f"{base}/config", {"mutual": "01", "tasa_mutual": 0.95, "ccaf": "01", "sucursal_mutual": "0"}),
        ("POST", f"{base}/trabajadores", ficha(rut="21.000.111-5", nombres="Nueva")),
        ("PUT", f"{base}/trabajadores/{tid}", ficha(**DATOS_CONTRATO, sueldo_base=950_000)),
        ("PUT", f"{base}/mes?periodo={OCT}", {"items": [dict(MES, trabajador_id=tid, bonos=77_000)]}),
        ("PUT", f"{base}/empleador", dict(EMPLEADOR, domicilio="Otra Calle 77")),
        ("POST", f"{base}/trabajadores/{tid}/finiquito", FINIQUITO),
        ("POST", f"{base}/trabajadores/{tid}/finiquito/documento?formato=pdf", FINIQUITO),
        ("DELETE", f"{base}/trabajadores/{tid}", None),
    ]


def _lecturas_y_descargas(tid: int) -> list[str]:
    base = "/api/remuneraciones"
    return [f"{base}/opciones", f"{base}/parametros?periodo={OCT}", f"{base}/config", f"{base}/trabajadores",
            f"{base}/mes?periodo={OCT}", f"{base}/empleador", f"{base}/trabajadores/{tid}/contrato?formato=pdf",
            f"{base}/trabajadores/{tid}/contrato?formato=docx", f"{base}/liquidacion/{tid}?periodo={OCT}",
            f"{base}/liquidaciones?periodo={OCT}", f"{base}/libro?periodo={OCT}&formato=pdf",
            f"{base}/libro?periodo={OCT}&formato=csv", f"{base}/previred?periodo={OCT}"]


def _estado(empresa_id: int) -> dict:
    """Todo lo que las rutas de remuneraciones pueden escribir de una empresa, tal como está en la base."""
    from sqlalchemy import text
    estado = {tabla: _crudo(tabla, empresa_id) for tabla in (*TABLAS_REMU, "asientos")}
    with sesion() as s:
        estado["empresas"] = [dict(f._mapping) for f in s.execute(text("select * from empresas where id = :e"), {"e": empresa_id})]
    return estado


def _eventos(desde_id: int) -> list[tuple[str, dict]]:
    from app.modelos import Auditoria
    with sesion() as s:
        return [(a.evento, a.detalle) for a in s.scalars(select(Auditoria).where(Auditoria.id > desde_id).order_by(Auditoria.id))]


def _ultimo_evento() -> int:
    from sqlalchemy import func

    from app.modelos import Auditoria
    with sesion() as s:
        return s.scalar(select(func.max(Auditoria.id))) or 0


@pytest.fixture()
def con_sueldos(empresa):
    """Empresa con datos del empleador, un trabajador con todo lo del contrato y octubre calculado."""
    assert empresa.put("/api/remuneraciones/empleador", json=EMPLEADOR).status_code == 200
    t = empresa.post("/api/remuneraciones/trabajadores", json=ficha(**DATOS_CONTRATO))
    assert t.status_code == 201, t.text
    empresa.trabajador = t.json()["id"]
    r = empresa.put(f"/api/remuneraciones/mes?periodo={OCT}", json={"items": [dict(MES, trabajador_id=empresa.trabajador)]})
    assert r.status_code == 200, r.text
    return empresa


def test_el_grupo_remuneraciones_parte_encendido_y_se_apaga_con_la_variable_vacia(monkeypatch):
    import yaml

    from app.config import RAIZ, Config
    monkeypatch.delenv("CARGAS_CLIENTE", raising=False)
    assert "remuneraciones" in Config().cargas_cliente  # sin la variable: encendido
    produccion = yaml.safe_load((RAIZ / "deploy" / "env-produccion.yaml").read_text(encoding="utf-8"))["CARGAS_CLIENTE"]
    monkeypatch.setenv("CARGAS_CLIENTE", produccion)
    assert "remuneraciones" in Config().cargas_cliente  # como queda en producción: encendido
    monkeypatch.setenv("CARGAS_CLIENTE", "")
    assert Config().cargas_cliente == frozenset()  # la llave del dueño: vacía apaga también los formularios de Sueldos
    monkeypatch.setenv("CARGAS_CLIENTE", "prescripcion")
    assert "remuneraciones" not in Config().cargas_cliente


def test_toda_ruta_que_no_es_de_lectura_exige_el_grupo_remuneraciones():
    """Las rutas que reciben datos (todo lo que no es GET) llevan origen y grupo; ninguna lectura ni descarga lo lleva."""
    from app import seguridad
    from app.rutas import remuneraciones as rutas_remu
    grupo, origen = seguridad.exigir_carga("remuneraciones"), seguridad.exigir_origen
    con_grupo, sin_grupo = set(), set()
    for ruta in rutas_remu.router.routes:
        dependencias = [d.call for d in ruta.dependant.dependencies]
        for metodo in ruta.methods:
            (con_grupo if grupo in dependencias else sin_grupo).add((metodo, ruta.path))
            assert (grupo in dependencias) == (metodo != "GET"), (metodo, ruta.path)
            assert (origen in dependencias) == (metodo != "GET"), (metodo, ruta.path)
    base = "/api/remuneraciones"
    assert con_grupo == {("PUT", f"{base}/config"), ("POST", f"{base}/trabajadores"), ("PUT", f"{base}/trabajadores/{{trabajador_id}}"),
                         ("DELETE", f"{base}/trabajadores/{{trabajador_id}}"), ("PUT", f"{base}/mes"), ("PUT", f"{base}/empleador"),
                         ("POST", f"{base}/trabajadores/{{trabajador_id}}/finiquito"),
                         ("POST", f"{base}/trabajadores/{{trabajador_id}}/finiquito/documento")}
    assert sin_grupo == {("GET", f"{base}/{r}") for r in (
        "opciones", "parametros", "config", "trabajadores", "mes", "empleador", "trabajadores/{trabajador_id}/contrato",
        "liquidacion/{trabajador_id}", "liquidaciones", "libro", "previred")}


def test_con_el_grupo_apagado_las_cargas_responden_403_y_no_procesan_nada(con_sueldos, monkeypatch):
    from app import seguridad
    from app.remuneraciones import documentos, finiquito, servicio
    c, tid = con_sueldos, con_sueldos.trabajador
    e = _empresa_id(c)
    antes, marca = _estado(e), _ultimo_evento()

    def prohibido(*a, **k):
        raise AssertionError("con el grupo apagado no se valida, no se calcula, no se guarda ni se genera nada")

    for modulo, nombre in ((servicio, "validar_ficha"), (servicio, "validar_mes"), (servicio, "guardar_trabajador"),
                           (servicio, "guardar_config"), (servicio, "calcular_mes"), (servicio, "asiento_del_mes"),
                           (finiquito, "validar"), (finiquito, "calcular"), (documentos, "generar")):
        monkeypatch.setattr(modulo, nombre, prohibido)
    _cargas(monkeypatch, {"rcv", "certificado", "asientos", "prescripcion"})  # todos menos «remuneraciones»
    assert seguridad.MENSAJES_CARGA["remuneraciones"] == MENSAJE_PAUSA
    for metodo, ruta, cuerpo in _escrituras(tid):
        r = c.request(metodo, ruta, json=cuerpo)
        assert r.status_code == 403, (metodo, ruta, r.text)
        assert r.json() == {"error": MENSAJE_PAUSA}, (metodo, ruta)  # solo el mensaje: nada del trabajador ni de la empresa
    assert _estado(e) == antes  # ni una fila cambió: trabajadores, meses, configuración, empresa y asientos
    eventos = _eventos(marca)
    assert eventos == [("carga_rechazada", {"grupo": "remuneraciones"})] * len(_escrituras(tid))
    # lo mismo sin la variable en "" pero con sesión de otro origen o sin sesión: nunca se procesa
    assert c.put("/api/remuneraciones/config", json={"mutual": "00", "ccaf": "00"}, headers={"Origin": "https://malo.example"}).status_code == 403


def test_con_el_grupo_apagado_las_lecturas_y_las_descargas_siguen(con_sueldos, monkeypatch):
    c, tid = con_sueldos, con_sueldos.trabajador
    e = _empresa_id(c)
    encendido = {ruta: c.get(ruta) for ruta in _lecturas_y_descargas(tid)}
    assert all(r.status_code == 200 for r in encendido.values()), {k: r.status_code for k, r in encendido.items()}
    assert encendido["/api/remuneraciones/opciones"].json()["pausa"] == ""
    antes = _estado(e)
    _cargas(monkeypatch, set())  # CARGAS_CLIENTE=""
    for ruta in _lecturas_y_descargas(tid):
        r = c.get(ruta)
        assert r.status_code == 200, (ruta, r.text)
        if r.headers["content-type"].startswith("application/json") and not ruta.endswith("/opciones"):
            assert r.json() == encendido[ruta].json(), ruta  # la lectura entrega lo mismo que con el grupo encendido
        else:
            assert len(r.content) > 100, ruta
    # la pantalla sabe que la función está en pausa (y con qué mensaje) por la lectura de opciones
    opciones = c.get("/api/remuneraciones/opciones").json()
    assert opciones["pausa"] == MENSAJE_PAUSA
    assert {k: v for k, v in opciones.items() if k != "pausa"} == \
        {k: v for k, v in encendido["/api/remuneraciones/opciones"].json().items() if k != "pausa"}
    assert _estado(e) == antes  # leer y descargar no cambia nada (las descargas solo dejan su evento de auditoría)


def test_con_el_grupo_encendido_las_cargas_funcionan_como_hoy(con_sueldos, monkeypatch):
    c, tid = con_sueldos, con_sueldos.trabajador
    _cargas(monkeypatch, {"remuneraciones"})  # solo este grupo: no depende de los demás
    esperado = {"PUT": 200, "POST": 200, "DELETE": 200}
    for metodo, ruta, cuerpo in _escrituras(tid):
        r = c.request(metodo, ruta, json=cuerpo)
        assert r.status_code == (201 if ruta.endswith("/trabajadores") else esperado[metodo]), (metodo, ruta, r.text)
    # y lo que se cargó quedó: configuración, ficha nueva, sueldo editado, mes con el bono, empleador y la baja
    assert c.get("/api/remuneraciones/config").json()["mutual"] == "01"
    assert c.get("/api/remuneraciones/empleador").json()["domicilio"] == "Otra Calle 77"
    assert [t["nombres"] for t in c.get("/api/remuneraciones/trabajadores").json()["trabajadores"]] == ["Nueva"]
    # apagar y volver a encender en caliente: la misma ruta pasa de 403 a 200 sin reiniciar nada
    _cargas(monkeypatch, set())
    assert c.put("/api/remuneraciones/empleador", json=EMPLEADOR).status_code == 403
    _cargas(monkeypatch, {"remuneraciones"})
    assert c.put("/api/remuneraciones/empleador", json=EMPLEADOR).status_code == 200


def test_sin_sesion_ninguna_ruta_de_remuneraciones_entrega_nada(cliente, monkeypatch):
    """Con o sin el grupo, sin sesión no sale ningún dato ni documento: 401 (o el 403 del grupo apagado)."""
    for encendidas, permitidos in (({"remuneraciones"}, {401}), (set(), {401, 403})):
        _cargas(monkeypatch, encendidas)
        for ruta in _lecturas_y_descargas(1):
            r = cliente.get(ruta)
            assert r.status_code == 401 and set(r.json()) == {"error"}, ruta
        for metodo, ruta, cuerpo in _escrituras(1):
            r = cliente.request(metodo, ruta, json=cuerpo)
            assert r.status_code in permitidos and set(r.json()) == {"error"}, (metodo, ruta)


# ---------------------------------------------------------------- reglas del cifrado total en los archivos del paquete

def test_los_archivos_de_remuneraciones_no_usan_el_cifrado_antiguo_ni_campos_del_sobre_en_sql():
    """Búsqueda en el código del paquete: nada del formato antiguo, ningún campo del sobre usado como columna y
    ninguna escritura de auditoría fuera del validador."""
    import re

    from app.config import RAIZ
    archivos = [*sorted((RAIZ / "app" / "remuneraciones").glob("*.py")), RAIZ / "app" / "rutas" / "remuneraciones.py"]
    pruebas = [RAIZ / "tests" / n for n in ("test_remuneraciones.py", "test_documentos_remu.py", "test_liquidacion_completa.py")]
    prohibidos = ["cifrar_" + "json(", "descifrar_" + "json(", "datos_cifrados" + "=", "contraparte_" + "cifrada",
                  "Linea" + "Asiento", "CTX_" + "EMPRESA", "Session." + "merge", ".merge" + "("]
    for archivo in archivos + pruebas:
        texto = archivo.read_text(encoding="utf-8")
        for nombre in prohibidos:
            assert nombre not in texto, (archivo.name, nombre)
    # campos que pasaron al sobre, usados como atributo de la clase (eso sería SQL): ninguno
    como_columna = re.compile(r"\b(RemuneracionMes\.periodo\b(?!_hash)|ConfigRemuneraciones\.datos\b(?!_cifrados)"
                              r"|Asiento\.(periodo\b(?!_hash)|origen|glosa|fecha|estado|lineas)\b"
                              r"|Empresa\.tasa_ppm\b|Trabajador\.datos\b(?!_cifrados))")
    for archivo in archivos + pruebas:
        hallados = [m.group(0) for m in como_columna.finditer(archivo.read_text(encoding="utf-8"))]
        assert hallados == [], (archivo.name, hallados)
    # toda escritura de auditoría de las rutas pasa por detalle_auditoria, en un solo lugar
    rutas = (RAIZ / "app" / "rutas" / "remuneraciones.py").read_text(encoding="utf-8")
    assert rutas.count("Auditoria(") == 1 and "detalle=detalle_auditoria(evento, **claves)" in rutas
    assert not re.search(r"_auditar\([^)]*\b(periodo|causal)\s*=", rutas)
    for archivo in archivos:
        assert "Auditoria(" not in archivo.read_text(encoding="utf-8") or archivo.name == "remuneraciones.py"
