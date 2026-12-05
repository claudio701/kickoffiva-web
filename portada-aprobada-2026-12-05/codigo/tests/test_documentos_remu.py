"""Contratos de trabajo, liquidaciones de sueldo y finiquitos (casos calculados a mano).

Indicadores: Previred septiembre 2026 (UF 30-09-2026 = 41.057,20 → tope art. 172 de 90 UF = 3.695.148) para pagos
de octubre/noviembre 2026; ingreso mínimo 553.553.
"""

import io
import uuid
import zipfile
from datetime import date
from decimal import Decimal

import pytest

from app.db import sesion
from app.miva import cuentas
from app.remuneraciones import contratos, finiquito, liquidaciones, parametros
from app.remuneraciones.servicio import Invalido
from tests.test_remuneraciones import MES, OCT, ficha


@pytest.fixture(scope="module", autouse=True)
def indicadores():
    with sesion() as s:
        parametros.cargar_archivo(s)


@pytest.fixture()
def sep():
    with sesion() as s:
        return parametros.obtener(s, "2026-09")


def fin(f, sep, **d):
    datos = finiquito.validar({"fecha_termino": "2026-10-31", **d}, f)
    return finiquito.calcular(f, datos, sep)


# ---------------------------------------------------------------- finiquito

def test_antiguedad_y_dias_corridos():
    assert finiquito.antiguedad(date(2024, 3, 1), date(2026, 11, 1)) == (32, 0)
    assert finiquito.antiguedad(date(2026, 6, 10), date(2026, 11, 1)) == (4, 22)
    # 10 hábiles desde el domingo 01-11-2026: dom 1 + lun 2 a vie 6 + sáb 7 y dom 8 + lun 9 a vie 13 = 13 corridos
    assert finiquito.dias_corridos(Decimal(10), date(2026, 11, 1)) == 13
    assert finiquito.dias_corridos(Decimal("2.5"), date(2026, 11, 6)) == Decimal("4.5")  # vie 6, sáb, dom, lun 9 + 0,5


def test_finiquito_necesidades_empresa_sin_aviso(sep):
    """Ingreso 01-03-2024, término 31-10-2026: 2 años y 8 meses → 3 años (fracción > 6 meses, art. 163).
    Base art. 172: 800.000 + gratificación 200.000 + colación 50.000 + movilización 40.000 = 1.090.000 (< 90 UF).
    Años de servicio: 90 días × 1.090.000 / 30 = 3.270.000. Aviso previo: 1.090.000.
    Feriado proporcional desde 01-03-2026: 8 meses × 1,25 = 10 hábiles → 13 corridos × 800.000 / 30 = 346.666,7 → 346.667."""
    r = fin(ficha(), sep, causal="161-1", aviso_dado=False)
    assert (r.anios, r.base_172, r.tope_172) == (3, 1_090_000, 3_695_148)
    assert (r.indemnizacion_anios, r.aviso_previo, r.indemnizacion_obra) == (3_270_000, 1_090_000, 0)
    assert (Decimal(r.feriado_habiles), Decimal(r.feriado_corridos), r.feriado) == (10, 13, 346_667)
    assert r.total == 3_270_000 + 1_090_000 + 346_667


def test_finiquito_tope_90_uf_y_11_anios(sep):
    """Ingreso 15-01-2010: 16 años, 9 meses y 17 días → 17 años, tope 11 (330 días). Sueldo 4.000.000 > 90 UF:
    base 3.695.148 → 11 × 3.695.148 = 40.646.628. Con aviso dado no hay sustitutiva.
    Feriado desde 15-01-2026: 9 meses y 17 días = 11,25 + 0,7083 = 11,9583 hábiles; 11 hábiles desde el domingo
    01-11 suman 5 días inhábiles → 16,9583 corridos × 4.000.000 / 30 (art. 71, sin tope) = 2.261.111,1 → 2.261.111."""
    f = ficha(sueldo_base=4_000_000, gratificacion="ninguna", colacion=0, movilizacion=0, fecha_ingreso="2010-01-15")
    r = fin(f, sep, causal="161-1", aviso_dado=True)
    assert (r.anios, r.indemnizacion_anios, r.aviso_previo) == (17, 40_646_628, 0)
    assert r.feriado_corridos.startswith("16.958") and r.feriado == 2_261_111
    assert any("tope 330" in x for x in r.detalle) and any("90 UF" in x for x in r.detalle)


def test_finiquito_obra_o_faena(sep):
    """Obra del 10-06-2026 al 31-10-2026: 4 meses y 22 días → 5 meses (fracción > 15 días) × 2,5 días = 12,5 días
    × 750.000 (600.000 + gratificación 150.000) / 30 = 312.500 (art. 163 inc. 3).
    Feriado: 4 meses y 22 días × 1,25 = 5,9167 hábiles → 6,9167 corridos × 20.000 = 138.333."""
    f = ficha(contrato="obra", obra="Construcción galpón", fecha_ingreso="2026-06-10", sueldo_base=600_000,
              colacion=0, movilizacion=0)
    r = fin(f, sep, causal="159-5")
    assert (r.meses_obra, r.indemnizacion_obra, r.indemnizacion_anios, r.feriado) == (5, 312_500, 0, 138_333)
    assert r.total == 450_833


def test_finiquito_renuncia_con_pendientes_y_descuentos(sep):
    """Renuncia: sin indemnizaciones. Feriado 10 proporcionales + 5 pendientes = 15 hábiles desde dom 01-11:
    hasta el vie 20 → 20 corridos + 1 festivo = 21 × 800.000 / 30 = 560.000. Más 100.000 pendientes, menos 30.000."""
    r = fin(ficha(), sep, causal="159-2", feriado_pendiente="5", festivos=1, remuneraciones_pendientes=100_000,
            otros_descuentos=30_000)
    assert (r.indemnizacion_anios, r.aviso_previo, r.feriado) == (0, 0, 560_000)
    assert r.total == 560_000 + 100_000 - 30_000


def test_finiquito_validacion(sep):
    with pytest.raises(Invalido) as e:
        finiquito.validar({"causal": "159-5", "fecha_termino": "2026-10-31"}, ficha())
    assert e.value.campo == "f_causal"
    with pytest.raises(Invalido) as e:
        finiquito.validar({"causal": "159-2", "fecha_termino": "2020-01-01"}, ficha())
    assert e.value.campo == "f_fecha_termino"
    # 161 con menos de un año: sin años de servicio, pero sí aviso previo
    r = fin(ficha(fecha_ingreso="2026-01-01"), sep, causal="161-1")
    assert r.indemnizacion_anios == 0 and r.aviso_previo == 1_090_000


# ---------------------------------------------------------------- contrato

EMP = {"nombre": "Pyme Sueldos SpA", "rut": "76086428-5", "giro": "venta de pan", "comuna": "Providencia",
       "domicilio": "Av. Providencia 123, Providencia", "representante_nombre": "Claudia Rojas",
       "representante_rut": "15111222-6", "email": ""}
CONTRATO = dict(fecha_nacimiento="1990-05-20", domicilio="Pasaje Uno 45, Maipú", cargo="Vendedor",
                funciones="Atender clientes y reponer productos", lugar_trabajo="Av. Providencia 123, Providencia",
                distribucion_jornada="lunes a viernes de 9:00 a 18:00, con una hora de colación")


def _texto(b):
    return " ".join(str(x) for bloque in b for x in bloque[1:])


@pytest.mark.parametrize("tipo,extra,debe", [
    ("indefinido", {}, "duración indefinida"),
    ("plazo_fijo", {"fecha_termino": "2025-02-28"}, "art. 159 N° 4"),
    ("obra", {"obra": "Remodelación del local"}, "art. 163, inciso tercero"),
    ("parcial", {"jornada": "2", "horas_semanales": 20, "sueldo_base": 300_000}, "art. 40 bis"),
])
def test_contrato_por_plantilla(tipo, extra, debe):
    f = ficha(**CONTRATO, **({"contrato": tipo} if tipo != "parcial" else {}), **extra)
    b = contratos.bloques(f, EMP, "2024-03-01", "Providencia", 553_553)
    texto = _texto(b)
    assert debe in texto
    assert b[0][0] == "aviso" and "revisarlo un abogado o el equipo de Kickoff" in b[0][1] and b[-1][0] == "aviso"
    for n in range(1, 8):  # las siete estipulaciones mínimas del art. 10 quedan citadas
        assert f"art. 10 N° {n}" in texto
    assert "En Providencia, a 1 de marzo de 2024" in texto and "nacido el 20 de mayo de 1990" in texto
    assert "12.345.678-5" in texto and "15.111.222-6" in texto


def test_contrato_exige_datos_del_art_10():
    with pytest.raises(Invalido) as e:
        contratos.bloques(ficha(), EMP, "2024-03-01", "Providencia", None)
    assert e.value.campo == "fecha_nacimiento"
    with pytest.raises(Invalido) as e:
        contratos.bloques(ficha(**CONTRATO), dict(EMP, domicilio=""), "2024-03-01", "Providencia", None)
    assert e.value.campo == "emp_domicilio"
    with pytest.raises(Invalido) as e:  # plazo fijo de más de un año
        contratos.bloques(ficha(**CONTRATO, contrato="plazo_fijo", fecha_termino="2025-03-01"), EMP, "2024-03-01", "X", None)
    assert e.value.campo == "fecha_termino"
    contratos.bloques(ficha(**CONTRATO, contrato="plazo_fijo", fecha_termino="2026-02-28", profesional=True), EMP,
                      "2024-03-01", "X", None)  # con título profesional: hasta dos años


# ---------------------------------------------------------------- API: contrato, liquidación, finiquito

@pytest.fixture()
def empresa(cliente, monkeypatch):
    from app.rutas import miva as rutas_miva
    rutas_miva._limite_registro._marcas.clear()
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    cliente.post("/api/auth/register", json={"nombre": "Docs", "email": f"d-{uuid.uuid4().hex[:6]}@example.com",
                                             "password": "clave-segura-1", "consentimiento": {"terminos": True}})
    assert cliente.post("/api/empresas", json={"nombre": "Pyme Sueldos SpA", "rut": "76.086.428-5", "comuna": "Providencia"}).status_code == 201
    return cliente


def test_contrato_pdf_y_word_por_api(empresa):
    t = empresa.post("/api/remuneraciones/trabajadores", json=ficha(**CONTRATO)).json()
    r = empresa.get(f"/api/remuneraciones/trabajadores/{t['id']}/contrato")
    assert r.status_code == 422 and r.json()["campo"] == "emp_domicilio"
    r = empresa.put("/api/remuneraciones/empleador", json={"domicilio": "Av. Providencia 123", "representante_nombre": "Claudia Rojas",
                                                           "representante_rut": "15.111.222-7"})
    assert r.status_code == 422 and r.json()["campo"] == "emp_representante_rut"
    assert empresa.put("/api/remuneraciones/empleador", json={"domicilio": "Av. Providencia 123", "representante_nombre": "Claudia Rojas",
                                                              "representante_rut": "15.111.222-6"}).status_code == 200
    assert empresa.get("/api/remuneraciones/empleador").json()["representante_rut"] == "15.111.222-6"
    assert empresa.get("/api/empresa").json()["nombre"] == "Pyme Sueldos SpA"  # no se pierden los datos de la empresa
    pdf = empresa.get(f"/api/remuneraciones/trabajadores/{t['id']}/contrato?formato=pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF") and pdf.headers["content-type"] == "application/pdf"
    assert 'contrato-juan-pablo-perez.pdf' in pdf.headers["content-disposition"]
    w = empresa.get(f"/api/remuneraciones/trabajadores/{t['id']}/contrato?formato=docx")
    xml = zipfile.ZipFile(io.BytesIO(w.content)).read("word/document.xml").decode()
    assert "CONTRATO DE TRABAJO INDEFINIDO" in xml and "revisarlo un abogado o el equipo de Kickoff" in xml


def test_jornada_parcial_hasta_30_horas(empresa):
    r = empresa.post("/api/remuneraciones/trabajadores", json=ficha(jornada="2", horas_semanales=32, sueldo_base=400_000))
    assert r.status_code == 422 and r.json()["campo"] == "horas_semanales" and "40 bis" in r.json()["error"]


def test_liquidaciones_cuadran_con_previred(empresa):
    """Cada liquidación muestra exactamente lo que va en la planilla de Previred del mismo mes, y la suma de lo
    descontado al trabajador más los aportes del empleador menos la asignación familiar es el total a pagar."""
    empresa.put("/api/remuneraciones/config", json={"mutual": "01", "tasa_mutual": 0.95, "ccaf": "01", "sucursal_mutual": "0"})
    ids = [empresa.post("/api/remuneraciones/trabajadores", json=x).json()["id"] for x in (
        ficha(),
        ficha(rut="15.111.222-6", nombres="Ana", apellido_paterno="Soto", sexo="F", fecha_ingreso="2026-10-16",
              sueldo_base=600_000, afp="34", colacion=0, movilizacion=0, cargas_simples=2),
        ficha(rut="9.876.543-3", nombres="Luis", apellido_paterno="Vera", sueldo_base=4_000_000, gratificacion="ninguna",
              afp="35", salud="04", plan_moneda="2", plan_monto=7, contrato="plazo_fijo"))]
    items = [dict(MES, trabajador_id=ids[0], anticipo=100_000), dict(MES, trabajador_id=ids[1], dias=16),
             dict(MES, trabajador_id=ids[2], horas_extra=5)]
    assert empresa.put(f"/api/remuneraciones/mes?periodo={OCT}", json={"items": items}).status_code == 200
    planilla = empresa.get(f"/api/remuneraciones/previred?periodo={OCT}").content.decode("latin-1").split("\r\n")[:-1]
    lineas = {int(x.split(";")[0]): [""] + x.split(";") for x in planilla}
    mes = empresa.get(f"/api/remuneraciones/mes?periodo={OCT}").json()

    with sesion() as s:
        p = parametros.obtener(s, OCT)
    total_previred = 0
    for fila in mes["filas"]:
        t, l = fila["trabajador"], fila["liquidacion"]
        c = lineas[int(t["rut"].replace(".", "").split("-")[0])]
        d = liquidaciones.datos(t | {"rut": t["rut"]}, l, EMP, OCT, p)
        legales = dict(d["legales"])
        aportes = dict(d["aportes"])
        afp = next(v for k, v in legales.items() if k.startswith("AFP"))
        salud = sum(v for k, v in legales.items()
                    if not k.startswith("AFP") and k not in ("Seguro de cesantía", "Impuesto único de segunda categoría"))
        assert d["liquido"] == l["liquido"]
        assert d["total_imponible"] == l["imponible"]
        assert l["renta_afp"] == int(c[27])
        assert afp + aportes["Aporte empleador AFP (0,1 %)"] == int(c[28])
        assert aportes["Seguro de invalidez y sobrevivencia (SIS)"] == int(c[29])
        assert aportes["Expectativa de vida"] == int(c[94]) and aportes["Rentabilidad protegida"] == int(c[95])
        assert salud == int(c[70]) + int(c[90]) + int(c[80]) + int(c[81])
        assert legales["Seguro de cesantía"] == int(c[101])
        assert aportes["Seguro de cesantía empleador"] == int(c[102])
        assert aportes["Accidentes del trabajo (mutual o ISL)"] == int(c[98]) + int(c[71])
        asignacion = dict(d["no_imponibles"])
        assert sum(v for k, v in asignacion.items() if k.startswith("Asignación familiar")) == int(c[22]) == int(c[91])
        planilla_trab = sum(int(c[i]) for i in (28, 29, 70, 71, 80, 81, 90, 94, 95, 98, 101, 102)) - int(c[91])
        assert planilla_trab == afp + salud + legales["Seguro de cesantía"] + d["total_aportes"] - int(c[22])
        total_previred += planilla_trab
        pdf = empresa.get(f"/api/remuneraciones/liquidacion/{t['id']}?periodo={OCT}")
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert total_previred == mes["resumen"]["totales"]["total_previred"]


def test_finiquito_por_api(empresa):
    t = empresa.post("/api/remuneraciones/trabajadores", json=ficha(**CONTRATO)).json()
    r = empresa.post(f"/api/remuneraciones/trabajadores/{t['id']}/finiquito", json={"causal": "", "fecha_termino": "2026-10-31"})
    assert r.status_code == 422 and r.json()["campo"] == "f_causal"
    r = empresa.post(f"/api/remuneraciones/trabajadores/{t['id']}/finiquito",
                     json={"causal": "161-1", "fecha_termino": "2026-10-31", "aviso_dado": False})
    assert r.status_code == 200 and r.json()["total"] == 3_270_000 + 1_090_000 + 346_667
    for formato in ("pdf", "docx"):
        doc = empresa.post(f"/api/remuneraciones/trabajadores/{t['id']}/finiquito/documento?formato={formato}",
                           json={"causal": "161-1", "fecha_termino": "2026-10-31"})
        assert doc.status_code == 200 and len(doc.content) > 1000
    xml = zipfile.ZipFile(io.BytesIO(doc.content)).read("word/document.xml").decode()
    assert "FINIQUITO DE CONTRATO DE TRABAJO" in xml and "art. 161 inciso primero" in xml and "$4.706.667" in xml
    assert "revisarlo un abogado o el equipo de Kickoff" in xml


# ---------------------------------------------------------------- auditoría y salida de los documentos

def _eventos_de(empresa_id: int, desde_id: int) -> list[tuple[str, dict]]:
    from sqlalchemy import select

    from app.modelos import Auditoria
    with sesion() as s:
        return [(a.evento, a.detalle) for a in s.scalars(select(Auditoria).where(Auditoria.id > desde_id).order_by(Auditoria.id))
                if a.detalle.get("empresa") == empresa_id]


def _ultimo_evento() -> int:
    from sqlalchemy import func, select

    from app.modelos import Auditoria
    with sesion() as s:
        return s.scalar(select(func.max(Auditoria.id))) or 0


def test_auditoria_de_documentos_sin_periodo_ni_causal(empresa):
    """Cada documento generado deja su evento con la empresa, el formato y los conteos. Nunca el período pagado ni
    la causal del término: describen a la persona y la auditoría queda en claro para siempre."""
    from app import seguridad
    e = empresa.get("/api/empresa").json()["id"]
    assert empresa.put("/api/remuneraciones/empleador", json={
        "domicilio": "Av. Providencia 123", "representante_nombre": "Claudia Rojas", "representante_rut": "15.111.222-6"}).status_code == 200
    ids = [empresa.post("/api/remuneraciones/trabajadores", json=x).json()["id"] for x in (
        ficha(**CONTRATO), ficha(rut="15.111.222-6", nombres="Ana", apellido_paterno="Soto", sexo="F"))]
    assert empresa.put(f"/api/remuneraciones/mes?periodo={OCT}",
                       json={"items": [dict(MES, trabajador_id=i) for i in ids]}).status_code == 200
    marca = _ultimo_evento()
    fin = {"causal": "161-1", "fecha_termino": "2026-10-31"}
    base = "/api/remuneraciones"
    descargas = [empresa.get(f"{base}/trabajadores/{ids[0]}/contrato?formato=docx"),
                 empresa.get(f"{base}/liquidacion/{ids[0]}?periodo={OCT}"),
                 empresa.get(f"{base}/liquidaciones?periodo={OCT}"),
                 empresa.get(f"{base}/libro?periodo={OCT}&formato=pdf"),
                 empresa.get(f"{base}/libro?periodo={OCT}&formato=csv"),
                 empresa.post(f"{base}/trabajadores/{ids[0]}/finiquito/documento?formato=pdf", json=fin),
                 empresa.get(f"{base}/previred?periodo={OCT}")]
    for r in descargas:
        assert r.status_code == 200 and len(r.content) > 100
        assert r.headers["cache-control"] == "no-store" and r.headers["content-disposition"].startswith("attachment")
    eventos = _eventos_de(e, marca)
    assert eventos == [
        ("contrato_generado", {"empresa": e, "formato": "docx"}),
        ("liquidacion_generada", {"empresa": e}),
        ("liquidaciones_generadas", {"empresa": e, "trabajadores": 2}),
        ("libro_remuneraciones", {"empresa": e, "formato": "pdf"}),
        ("libro_remuneraciones", {"empresa": e, "formato": "csv"}),
        ("finiquito_generado", {"empresa": e}),
        ("previred_generado", {"empresa": e, "lineas": 2}),
    ]
    for evento, detalle in eventos:
        assert not {"periodo", "causal", "categoria", "documentos", "via"} & set(detalle)
        assert seguridad.detalle_auditoria(evento, **detalle) == detalle  # todo lo escrito está en el catálogo
        assert OCT not in str(detalle) and "161" not in str(detalle)
    # el validador es el que manda: con período o causal no se podría escribir el evento
    for clave, valor in (("periodo", OCT), ("causal", "161-1")):
        with pytest.raises(ValueError):
            seguridad.detalle_auditoria("finiquito_generado", empresa=e, **{clave: valor})
    # calcular un finiquito sin generar el documento no deja evento; un documento que no sale, tampoco
    marca = _ultimo_evento()
    assert empresa.post(f"{base}/trabajadores/{ids[0]}/finiquito", json=fin).status_code == 200
    assert empresa.get(f"{base}/trabajadores/{ids[1]}/contrato").status_code == 422  # le faltan los datos del art. 10
    assert empresa.get(f"{base}/libro?periodo=2026-09").status_code == 422
    assert _eventos_de(e, marca) == []


def test_los_errores_de_documentos_no_traen_el_documento_ni_datos_del_trabajador(empresa):
    """Una respuesta de error es un JSON corto con el mensaje (y el campo a corregir): nunca un documento ni la ficha."""
    base = "/api/remuneraciones"
    t = empresa.post(f"{base}/trabajadores", json=ficha(**CONTRATO, nombres="Zzreservada")).json()
    assert empresa.put(f"{base}/mes?periodo={OCT}", json={"items": [dict(MES, trabajador_id=t["id"])]}).status_code == 200
    errores = [
        empresa.get(f"{base}/trabajadores/{t['id']}/contrato"),  # falta el domicilio de la empresa
        empresa.get(f"{base}/trabajadores/{t['id']}/contrato?formato=odt"),
        empresa.get(f"{base}/trabajadores/{t['id']}/contrato?fecha=ayer"),
        empresa.get(f"{base}/trabajadores/999999/contrato"),
        empresa.get(f"{base}/liquidacion/{t['id']}?periodo=2026-09"),  # mes sin calcular
        empresa.get(f"{base}/liquidacion/{t['id']}?periodo=octubre"),
        empresa.get(f"{base}/liquidacion/999999?periodo={OCT}"),
        empresa.get(f"{base}/liquidaciones?periodo=2026-09"),
        empresa.get(f"{base}/libro?periodo={OCT}&formato=xlsx"),
        empresa.get(f"{base}/previred?periodo=2026-09"),
        empresa.post(f"{base}/trabajadores/{t['id']}/finiquito/documento", json={"causal": "", "fecha_termino": "2026-10-31"}),
        empresa.post(f"{base}/trabajadores/{t['id']}/finiquito/documento?formato=odt", json={"causal": "161-1", "fecha_termino": "2026-10-31"}),
        empresa.post(f"{base}/trabajadores/{t['id']}/finiquito", json={"causal": "161-1", "fecha_termino": "1999-01-01"}),
    ]
    for r in errores:
        assert r.status_code in (404, 422), r.text
        assert r.headers["content-type"] == "application/json" and "content-disposition" not in r.headers
        cuerpo = r.json()
        assert set(cuerpo) <= {"error", "campo"} and len(r.content) < 400
        for marca in ("Zzreservada", "12345678", "12.345.678", "800000", "800.000", "Pasaje Uno", "%PDF"):
            assert marca not in r.text
