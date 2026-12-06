"""Deudas prescritas: casos calculados a mano (prescrita, no prescrita, interrumpida y suspendida), escritos y API.

Todas las fechas esperadas se calcularon a mano con la regla del CC art. 48 (de fecha a fecha) y, en Tesorería,
la prórroga al día hábil siguiente del CT art. 10 inc. 4. «Hoy» es el domingo 08-11-2026.
"""

import dataclasses
import io
import uuid
import zipfile
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.orm.exc import StaleDataError

from app import seguridad
from app.db import sesion
from app.miva import cuentas
from app.prescripcion import calculo as c
from app.prescripcion import certificado, documentos, escritos
from app.prescripcion.modelo import DiagnosticoPrescripcion

HOY = date(2026, 11, 8)


def D(t: str) -> date:
    return date.fromisoformat(t)


# ---------------------------------------------------------------- utilidades de fechas (CC art. 48)

def test_plazos_de_fecha_a_fecha():
    assert c.sumar_anios(D("2021-04-20"), 3) == D("2024-04-20")
    assert c.sumar_meses(D("2023-08-31"), 6) == D("2024-02-29")  # mes más corto: último día
    assert c.sumar_anios(D("2020-02-29"), 1) == D("2021-02-28")
    assert not c.es_habil(D("2024-04-20"))  # sábado
    assert not c.es_habil(D("2025-09-18"))  # feriado fijo
    assert c.es_habil(D("2024-04-22"))


# ---------------------------------------------------------------- 1. Tesorería

def test_tesoreria_prescrita_con_prorroga_a_dia_habil():
    # F29 marzo 2021: vence 20-04-2021 + 3 años = 20-04-2024 (sábado) -> lunes 22-04-2024
    r = c.calcular_tesoreria(c.DeudaFiscal("2021-03", "IVA (F29)", D("2021-04-20")), HOY)
    assert r.fecha_prescripcion == D("2024-04-22")
    assert r.estado == "prescrita" and r.prescrita
    assert r.via == "administrativa"
    assert any("art. 10 inc. 4" in p for p in r.pasos)
    assert any("prescrita desde el 23-04-2024" in p for p in r.pasos)


def test_tesoreria_no_prescrita():
    # vence 20-05-2024 + 3 = 20-05-2027 (jueves)
    r = c.calcular_tesoreria(c.DeudaFiscal("2024-04", "IVA (F29)", D("2024-05-20")), HOY)
    assert r.fecha_prescripcion == D("2027-05-20")
    assert r.estado == "no_prescrita"
    assert any("faltan 193 días" in p for p in r.pasos)


def test_tesoreria_seis_anios_y_citacion():
    # no declaró: 6 años -> 20-04-2027; citación dentro del plazo: +3 meses -> 20-07-2027 (martes)
    r = c.calcular_tesoreria(c.DeudaFiscal("2021-03", "IVA (F29)", D("2021-04-20"), sin_declaracion=True,
                                           citacion=D("2023-01-10")), HOY)
    assert r.fecha_prescripcion == D("2027-07-20")
    assert r.estado == "no_prescrita"


def test_tesoreria_interrumpida_por_giro():
    # vence 20-04-2020 (término 20-04-2023); giro notificado el 15-09-2022 -> nuevo plazo 3 años: 15-09-2025 (lunes)
    r = c.calcular_tesoreria(c.DeudaFiscal("2020-03", "IVA (F29)", D("2020-04-20"), notificacion_giro=D("2022-09-15")), HOY)
    assert r.fecha_prescripcion == D("2025-09-15")
    assert r.prescrita


def test_tesoreria_interrumpida_por_convenio():
    # luego del giro, convenio de pago el 10-03-2024: art. 2515 CC, 5 años -> 10-03-2029 (sábado) -> lunes 12-03-2029
    r = c.calcular_tesoreria(c.DeudaFiscal("2020-03", "IVA (F29)", D("2020-04-20"), notificacion_giro=D("2022-09-15"),
                                           reconocimientos=[D("2024-03-10")]), HOY)
    assert r.fecha_prescripcion == D("2029-03-12")
    assert r.fecha_secundaria == D("2027-03-10")  # acción ejecutiva (3 años)
    assert r.estado == "no_prescrita"
    assert r.causales[0].startswith("✔ considerado")


def test_tesoreria_giro_despues_de_reconocimiento_no_interrumpe():
    # reconocimiento 10-01-2021: 5 años -> 10-01-2026 (sábado) -> lunes 12-01-2026. El giro posterior no interrumpe:
    # rige la prescripción del art. 2515 CC (CT art. 201 inc. 3)
    r = c.calcular_tesoreria(c.DeudaFiscal("2020-03", "IVA (F29)", D("2020-04-20"), reconocimientos=[D("2021-01-10")],
                                           notificacion_giro=D("2022-09-15")), HOY)
    assert r.fecha_prescripcion == D("2026-01-12") and r.prescrita
    assert any("no interrumpe" in p for p in r.pasos)


def test_tesoreria_suspendida_por_reclamo():
    # vence 20-04-2021, término 20-04-2024; reclamo del 10-01-2022 al 31-12-2024 = 1.087 días sin correr
    # 20-04-2024 + 1.087 días = 12-04-2027 (lunes)
    r = c.calcular_tesoreria(c.DeudaFiscal("2021-03", "IVA (F29)", D("2021-04-20"),
                                           suspensiones=[c.Periodo(D("2022-01-10"), D("2024-12-31"))]), HOY)
    assert r.fecha_prescripcion == D("2027-04-12")
    assert r.estado == "no_prescrita"
    assert any("1087 días" in p for p in r.pasos)


def test_tesoreria_requerimiento_en_plazo_y_fuera_de_plazo():
    en_plazo = c.calcular_tesoreria(c.DeudaFiscal("2023-03", "IVA (F29)", D("2023-04-20"),
                                                  requerimiento_judicial=D("2025-01-10")), HOY)
    assert en_plazo.estado == "en_juicio" and en_plazo.fecha_prescripcion is None
    tarde = c.calcular_tesoreria(c.DeudaFiscal("2021-03", "IVA (F29)", D("2021-04-20"),
                                               requerimiento_judicial=D("2025-06-02")), HOY)
    assert tarde.prescrita and tarde.via == "excepcion"


def test_tesoreria_convenio_despues_de_prescrita_advierte_renuncia():
    r = c.calcular_tesoreria(c.DeudaFiscal("2021-03", "IVA (F29)", D("2021-04-20"), reconocimientos=[D("2025-01-15")]), HOY)
    assert r.prescrita and r.fecha_prescripcion == D("2024-04-22")
    assert any("2494" in a for a in r.advertencias)


# ---------------------------------------------------------------- 2. Juzgado de Policía Local

def test_jpl_anotacion_prescrita():
    r = c.calcular_jpl(c.MultaJPL("transito", D("2022-03-01"), fecha_anotacion=D("2022-06-15")), HOY)
    assert r.fecha_prescripcion == D("2025-06-15") and r.prescrita and r.via == "jpl_anotacion"


def test_jpl_tag_borde_un_dia():
    # anotada el 09-11-2023: el plazo termina el 09-11-2026, todavía no prescribe; anotada el 07-11-2023 sí
    falta = c.calcular_jpl(c.MultaJPL("tag", D("2023-10-01"), fecha_anotacion=D("2023-11-09")), HOY)
    assert falta.fecha_prescripcion == D("2026-11-09") and falta.estado == "no_prescrita"
    assert "Ley de Tránsito (DFL 1 de 2007), art. 114" in falta.normas
    lista = c.calcular_jpl(c.MultaJPL("tag", D("2023-10-01"), fecha_anotacion=D("2023-11-07")), HOY)
    assert lista.prescrita


def test_jpl_accion_no_prescrita():
    r = c.calcular_jpl(c.MultaJPL("otra", D("2026-08-10")), HOY)
    assert r.fecha_prescripcion == D("2027-02-10") and r.estado == "no_prescrita" and r.via == "jpl_accion"


def test_jpl_interrumpida_y_paralizada():
    # infracción y denuncia 10-01-2023: quedaban 181 días (hasta 10-07-2023). Última actuación 01-03-2023:
    # la paralización cumple 1 año el 01-03-2024 y desde ahí corren 181 días -> 29-08-2024
    r = c.calcular_jpl(c.MultaJPL("transito", D("2023-01-10"), fecha_denuncia=D("2023-01-10"),
                                  fecha_ultima_actuacion=D("2023-03-01")), HOY)
    assert r.fecha_prescripcion == D("2024-08-29") and r.prescrita
    # con una actuación reciente, aún no
    r2 = c.calcular_jpl(c.MultaJPL("transito", D("2023-01-10"), fecha_denuncia=D("2023-01-10"),
                                   fecha_ultima_actuacion=D("2026-06-01")), HOY)
    assert r2.fecha_prescripcion == D("2027-11-29") and r2.estado == "no_prescrita"


def test_jpl_pena():
    r = c.calcular_jpl(c.MultaJPL("transito", D("2025-10-01"), fecha_sentencia_firme=D("2026-02-01")), HOY)
    assert r.fecha_prescripcion == D("2027-02-01") and r.via == "jpl_pena" and not r.prescrita


def test_jpl_reinscripcion_por_convenio_incumplido():
    r = c.calcular_jpl(c.MultaJPL("tag", D("2021-01-05"), fecha_anotacion=D("2021-03-01"),
                                  fecha_reinscripcion=D("2024-02-10")), HOY)
    assert r.fecha_prescripcion == D("2027-02-10") and not r.prescrita


# ---------------------------------------------------------------- 3. Consumo y cobranzas

def test_consumo_ejecutivo_prescrito():
    r = c.calcular_consumo(c.DeudaConsumo("ejecutivo", D("2020-03-31"), acreedor="Banco Uno"), HOY)
    assert r.fecha_prescripcion == D("2025-03-31") and r.fecha_secundaria == D("2023-03-31") and r.prescrita


def test_consumo_ejecutivo_parcial():
    r = c.calcular_consumo(c.DeudaConsumo("ejecutivo", D("2022-06-30")), HOY)
    assert r.fecha_secundaria == D("2025-06-30") and r.fecha_prescripcion == D("2027-06-30")
    assert r.estado == "parcial"


def test_consumo_mercantil_interrumpido_por_abono():
    sin = c.calcular_consumo(c.DeudaConsumo("mercantil", D("2021-02-28")), HOY)
    assert sin.fecha_prescripcion == D("2025-02-28") and sin.prescrita
    con = c.calcular_consumo(c.DeudaConsumo("mercantil", D("2021-02-28"), reconocimientos=[D("2023-05-15")]), HOY)
    assert con.fecha_prescripcion == D("2027-05-15") and con.estado == "no_prescrita"


def test_consumo_suspendido_menor_de_edad():
    # 15-01-2020 + 5 = 15-01-2025; suspensión 15-01-2020 a 31-12-2021 = 717 días -> 02-01-2027
    r = c.calcular_consumo(c.DeudaConsumo("ordinaria", D("2020-01-15"),
                                          suspensiones=[c.Periodo(D("2020-01-15"), D("2021-12-31"))]), HOY)
    assert r.fecha_prescripcion == D("2027-01-02") and r.estado == "no_prescrita"
    # en materia mercantil no hay suspensión (CCom art. 822 inc. 2)
    m = c.calcular_consumo(c.DeudaConsumo("mercantil", D("2020-01-15"),
                                          suspensiones=[c.Periodo(D("2020-01-15"), D("2021-12-31"))]), HOY)
    assert m.fecha_prescripcion == D("2024-01-15") and m.prescrita


def test_consumo_demanda():
    en_juicio = c.calcular_consumo(c.DeudaConsumo("ordinaria", D("2022-01-10"), fecha_notificacion_demanda=D("2024-01-10")), HOY)
    assert en_juicio.estado == "en_juicio"
    abandonada = c.calcular_consumo(c.DeudaConsumo("ordinaria", D("2020-01-10"), fecha_notificacion_demanda=D("2022-01-10"),
                                                   demanda_sin_efecto=True), HOY)
    assert abandonada.prescrita and abandonada.fecha_prescripcion == D("2025-01-10")
    tarde = c.calcular_consumo(c.DeudaConsumo("ejecutivo", D("2019-05-01"), fecha_notificacion_demanda=D("2025-08-01")), HOY)
    assert tarde.prescrita and tarde.via == "excepcion"


def test_consumo_pagare_cambiario():
    r = c.calcular_consumo(c.DeudaConsumo("pagare_letra", D("2025-10-01")), HOY)
    assert r.fecha_prescripcion == D("2026-10-01") and r.prescrita
    assert any("ordinario" in a for a in r.advertencias)


# ---------------------------------------------------------------- escritos

PERSONA = escritos.Persona("María José Núñez Soto", "12.345.678-5", "Av. Siempre Viva 123", "Ñuñoa", "maria@example.com")


def _texto_pdf(b: bytes) -> str:
    return " ".join(certificado.texto_de_pdf(b).split())


def _texto_docx(b: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        assert z.testzip() is None
        return z.read("word/document.xml").decode("utf-8")


def test_escrito_tesoreria_con_datos_correctos():
    rs = [c.calcular_tesoreria(c.DeudaFiscal("2021-03", "IVA (F29)", D("2021-04-20"), folio="998877"), HOY),
          c.calcular_tesoreria(c.DeudaFiscal("2024-04", "IVA (F29)", D("2024-05-20")), HOY)]  # no prescrita: no va
    titulo, bloques = escritos.armar(c.TESORERIA, PERSONA, rs, "Regional Metropolitana Santiago Oriente", HOY)
    assert titulo == "Solicitud de prescripción a Tesorería"
    pdf = documentos.pdf(bloques, titulo)
    assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF")
    t = _texto_pdf(pdf)
    for esperado in ["MARÍA JOSÉ NÚÑEZ SOTO", "12.345.678-5", "Ñuñoa", "folio 998877", "22-04-2024", "23-04-2024",
                     "artículo 201 del Código Tributario", "BORRADOR PARA REVISIÓN", "SANTIAGO ORIENTE"]:
        assert esperado in t, esperado
    assert "2024-04" not in t  # la deuda no prescrita no se incluye
    x = _texto_docx(documentos.docx(bloques, titulo))
    assert "MARÍA JOSÉ NÚÑEZ SOTO" in x and "abogado de Kickoff" in x and "22-04-2024" in x


def test_escrito_tesoreria_excepcion_y_demanda():
    r = c.calcular_tesoreria(c.DeudaFiscal("2021-03", "IVA (F29)", D("2021-04-20"), requerimiento_judicial=D("2025-06-02")), HOY)
    titulo, bloques = escritos.armar(c.TESORERIA, PERSONA, [r], "", HOY)
    assert titulo.startswith("Excepción")
    assert "177 N° 2" in " ".join(t for _, t in bloques)
    demanda = " ".join(t for _, t in escritos.judicial_tesoreria(PERSONA, [r], "Santiago", HOY))
    assert "FISCO DE CHILE" in demanda and "Consejo de Defensa del Estado" in demanda and "artículo 48" in demanda


def test_escrito_jpl_alza_anotacion():
    r = c.calcular_jpl(c.MultaJPL("tag", D("2022-03-01"), rol="12345-2022", patente="ABCD12",
                                  fecha_anotacion=D("2022-06-15")), HOY)
    titulo, bloques = escritos.armar(c.JPL, PERSONA, [r], "Primer Juzgado de Policía Local de Ñuñoa", HOY)
    t = _texto_pdf(documentos.pdf(bloques, titulo))
    for esperado in ["rol 12345-2022", "patente ABCD12", "15-06-2025", "Registro de Multas de Tránsito No Pagadas",
                     "artículo 24 de la Ley 18.287", "artículo 114", "PRIMER JUZGADO DE POLICÍA LOCAL DE ÑUÑOA"]:
        assert esperado in t, esperado


def test_escrito_consumo_demanda_y_excepcion():
    r = c.calcular_consumo(c.DeudaConsumo("ejecutivo", D("2020-03-31"), acreedor="Banco Uno"), HOY)
    titulo, bloques = escritos.armar(c.CONSUMO, PERSONA, [r], "Juzgado de Letras en lo Civil de Santiago", HOY)
    t = " ".join(x for _, x in bloques)
    assert titulo == "Demanda de prescripción extintiva" and "BANCO UNO" in t and "artículo 2515" in t and "31-03-2025" in t
    tarde = c.calcular_consumo(c.DeudaConsumo("ejecutivo", D("2019-05-01"), acreedor="Cobranzas X",
                                              fecha_notificacion_demanda=D("2025-08-01")), HOY)
    titulo2, b2 = escritos.armar(c.CONSUMO, PERSONA, [tarde], "", HOY)
    assert titulo2 == "Excepción de prescripción" and "464 N° 17" in " ".join(x for _, x in b2)


def test_sin_deudas_prescritas_no_hay_escrito():
    r = c.calcular_tesoreria(c.DeudaFiscal("2024-04", "IVA (F29)", D("2024-05-20")), HOY)
    with pytest.raises(ValueError):
        escritos.armar(c.TESORERIA, PERSONA, [r], "", HOY)


def test_pdf_de_muchas_paginas():
    rs = [c.calcular_tesoreria(c.DeudaFiscal(f"2019-{m:02d}", "IVA (F29)", D(f"2019-{m:02d}-20")), HOY) for m in range(1, 13)]
    _, bloques = escritos.armar(c.TESORERIA, PERSONA, rs, "", HOY)
    pdf = documentos.pdf(bloques)
    paginas = pdf.count(b"/Type /Page ")
    assert paginas >= 3 and f"de {paginas}".encode() in pdf


def test_lectura_certificado_tgr():
    lineas = [("p", "CERTIFICADO DE DEUDA"), ("p", "F29 03-2021 folio 123456 vence 20-04-2021 $150.000"),
              ("p", "Formulario 22 2022-04 folio 7788990 vencimiento 30-04-2022 $1.200.000"), ("p", "Total adeudado")]
    filas = certificado.leer(documentos.pdf(lineas))
    assert filas == [
        {"periodo": "2021-03", "tipoImpuesto": "IVA (F29)", "folio": "123456", "fechaVencimiento": "2021-04-20", "monto": 150000},
        {"periodo": "2022-04", "tipoImpuesto": "Renta (F22)", "folio": "7788990", "fechaVencimiento": "2022-04-30", "monto": 1200000},
    ]
    assert certificado.leer(b"%PDF-1.4 imagen escaneada sin texto") == []


# ---------------------------------------------------------------- API

@pytest.fixture()
def con_cuenta(cliente, monkeypatch):
    from app.rutas import miva as rutas_miva
    from app.rutas import prescripcion as rutas
    rutas_miva._limite_registro._marcas.clear()
    rutas._limite._marcas.clear()
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    monkeypatch.setattr(rutas, "hoy", lambda: HOY)
    r = cliente.post("/api/auth/register", json={"nombre": "Pedro Pérez", "email": f"p-{uuid.uuid4().hex[:6]}@example.com",
                                                 "password": "clave-segura-1", "consentimiento": {"terminos": True}})
    assert r.status_code == 201, r.text
    return cliente


DEUDA_TGR = {"periodo": "2021-03", "tipoImpuesto": "IVA (F29)", "folio": "998877", "fechaVencimiento": "2021-04-20"}


def test_api_calcular_gratis_sin_cuenta(cliente, monkeypatch):
    from app.rutas import prescripcion as rutas
    monkeypatch.setattr(rutas, "hoy", lambda: HOY)
    rutas._limite._marcas.clear()
    r = cliente.post("/api/prescripcion/calcular", json={"categoria": "tesoreria", "deudas": [DEUDA_TGR]})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["prescritas"] == 1 and d["resultados"][0]["fechaPrescripcion"] == "2024-04-22"
    assert d["resultados"][0]["prescritaDesde"] == "2024-04-23" and d["puedeEscrito"]
    # validación
    malo = cliente.post("/api/prescripcion/calcular", json={"categoria": "tesoreria", "deudas": [{"periodo": "2021-03"}]})
    assert malo.status_code == 422 and "vencimiento" in malo.json()["error"]
    futuro = cliente.post("/api/prescripcion/calcular", json={"categoria": "jpl", "deudas": [{"fechaInfraccion": "2027-01-01"}]})
    assert futuro.status_code == 422 and "futura" in futuro.json()["error"]
    assert cliente.post("/api/prescripcion/calcular", json={"categoria": "otra", "deudas": [DEUDA_TGR]}).status_code == 422


def test_api_certificado(cliente):
    pdf = documentos.pdf([("p", "F29 03-2021 folio 123456 vence 20-04-2021 $150.000")])
    r = cliente.post("/api/prescripcion/certificado", files={"archivo": ("cert.pdf", pdf, "application/pdf")})
    assert r.status_code == 200 and r.json()["deudas"][0]["periodo"] == "2021-03"
    r = cliente.post("/api/prescripcion/certificado", files={"archivo": ("x.pdf", b"%PDF-1.4 nada", "application/pdf")})
    assert r.status_code == 422


def test_api_diagnostico_cifrado_escritos_y_privacidad(con_cuenta, cliente):
    assert cliente.post("/api/prescripcion/diagnosticos", json={
        "categoria": "tesoreria", "deudas": [DEUDA_TGR], "persona": {"nombre": "María Núñez", "rut": "12.345.678-9"}}).status_code == 422
    r = con_cuenta.post("/api/prescripcion/diagnosticos", json={
        "categoria": "tesoreria", "deudas": [DEUDA_TGR], "destino": "Regional Metropolitana",
        "persona": {"nombre": "María Núñez", "rut": "123456785", "domicilio": "Calle Uno 1", "comuna": "Ñuñoa",
                    "correo": "maria@example.com"}})
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["persona"]["rut"] == "12.345.678-5" and d["prescritas"] == 1
    with sesion() as s:
        x = s.get(DiagnosticoPrescripcion, d["id"])
        assert "María" not in x.datos_cifrados and "998877" not in x.datos_cifrados and "12.345" not in x.datos_cifrados
    assert [z["id"] for z in con_cuenta.get("/api/prescripcion/diagnosticos").json()["diagnosticos"]][0] == d["id"]
    pdf = con_cuenta.get(f"/api/prescripcion/diagnosticos/{d['id']}/escrito.pdf")
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    assert "MARÍA NÚÑEZ" in _texto_pdf(pdf.content) and "REGIONAL METROPOLITANA" in _texto_pdf(pdf.content)
    docx = con_cuenta.get(f"/api/prescripcion/diagnosticos/{d['id']}/escrito.docx")
    assert docx.status_code == 200 and "folio 998877" in _texto_docx(docx.content)
    judicial = con_cuenta.get(f"/api/prescripcion/diagnosticos/{d['id']}/escrito.docx?via=judicial")
    assert "FISCO DE CHILE" in _texto_docx(judicial.content)
    assert con_cuenta.get(f"/api/prescripcion/diagnosticos/{d['id']}/escrito.exe").status_code == 404

    # otra persona no ve ni descarga el diagnóstico
    from fastapi.testclient import TestClient
    from app.main import app
    otro = TestClient(app, headers={"Origin": "http://testserver"})
    otro.post("/api/auth/register", json={"nombre": "Otra Persona", "email": f"o-{uuid.uuid4().hex[:6]}@example.com",
                                          "password": "clave-segura-2", "consentimiento": {"terminos": True}})
    assert otro.get(f"/api/prescripcion/diagnosticos/{d['id']}").status_code == 404
    assert otro.get(f"/api/prescripcion/diagnosticos/{d['id']}/escrito.pdf").status_code == 404
    assert otro.delete(f"/api/prescripcion/diagnosticos/{d['id']}").status_code == 404

    assert con_cuenta.delete(f"/api/prescripcion/diagnosticos/{d['id']}").status_code == 200
    assert con_cuenta.get(f"/api/prescripcion/diagnosticos/{d['id']}").status_code == 404


def test_api_no_prescrita_no_genera_escrito(con_cuenta):
    r = con_cuenta.post("/api/prescripcion/diagnosticos", json={
        "categoria": "jpl", "deudas": [{"tipoMulta": "transito", "fechaInfraccion": "2026-08-10"}],
        "persona": {"nombre": "Pedro Pérez", "rut": "12.345.678-5"}})
    assert r.status_code == 201 and r.json()["prescritas"] == 0
    e = con_cuenta.get(f"/api/prescripcion/diagnosticos/{r.json()['id']}/escrito.pdf")
    assert e.status_code == 422 and "prescrita" in e.json()["error"]


def test_api_diagnostico_exige_sesion(cliente):
    cliente.cookies.clear()
    assert cliente.get("/api/prescripcion/diagnosticos").status_code == 401


def test_borrar_cuenta_borra_diagnosticos(con_cuenta):
    r = con_cuenta.post("/api/prescripcion/diagnosticos", json={
        "categoria": "consumo", "deudas": [{"tipoTitulo": "ejecutivo", "fechaExigibilidad": "2020-03-31", "acreedor": "Banco"}],
        "persona": {"nombre": "Pedro Pérez", "rut": "12.345.678-5"}})
    did = r.json()["id"]
    assert con_cuenta.post("/api/cuenta/eliminar", json={"password": "clave-segura-1"}).status_code == 200
    with sesion() as s:
        assert s.get(DiagnosticoPrescripcion, did) is None


def test_prescripcion_va_adentro_no_en_la_portada(cliente):
    """Las deudas prescritas no se ofrecen en el cuerpo de la portada: se llega por el menú, el pie o Mi IVA."""
    portada = cliente.get("/").text
    cuerpo = portada.split('<main id="contenido">')[1].split("</main>")[0]
    assert "prescrib" not in cuerpo and "#prescripcion" not in cuerpo
    # 22-11-2026: el menú (escritorio y celular) enlaza con el tipo ya elegido: Tesorería, Policía Local y Autopistas
    # decisión del dueño 03-12-2026: fuera de la primera versión. Antes cada tipo aparecía 2 veces (menú de escritorio
    # y de celular) y Mi IVA traía la sección id="prescripcion", su guion y el aviso del abogado; hoy nada de eso se ve
    for tipo in ("tesoreria", "jpl", "autopista"):
        assert portada.count(f'href="/mi-iva?presc={tipo}#prescripcion"') == 0, tipo
    miva = cliente.get("/mi-iva").text
    assert 'id="prescripcion"' not in miva and "/static/js/prescripcion.js" not in miva and "abogado de Kickoff" not in miva


# ---------------------------------------------------------------- 4. Autopistas

def test_peaje_prescrito_y_argumento_de_cuatro_anios():
    # boleta vencida el 10-06-2020: 5 años (CC art. 2515) -> 10-06-2025; con 4 años (CCom art. 822) -> 10-06-2024
    r = c.calcular_peaje(c.DeudaPeaje(D("2020-06-10"), concesionaria="Autopista Uno", cobranza="Cobranzas X"), HOY)
    assert r.fecha_prescripcion == D("2025-06-10") and r.prescrita and r.via == "carta"
    assert r.fecha_secundaria == D("2024-06-10")
    assert any("19.628 art. 17" in a for a in r.advertencias)
    assert any("43 inc. 4" in p for p in r.pasos)  # más de 5 años: no cuenta como mora para la rebaja de multas


def test_peaje_no_prescrito():
    r = c.calcular_peaje(c.DeudaPeaje(D("2023-02-15")), HOY)
    assert r.fecha_prescripcion == D("2028-02-15") and r.estado == "no_prescrita"
    assert not any("43 inc. 4" in p for p in r.pasos)


def test_peaje_interrumpido_por_convenio():
    # vence 20-01-2019 (término 20-01-2024); convenio 05-03-2022 -> 05-03-2027
    r = c.calcular_peaje(c.DeudaPeaje(D("2019-01-20"), reconocimientos=[D("2022-03-05")]), HOY)
    assert r.fecha_prescripcion == D("2027-03-05") and r.estado == "no_prescrita"


def test_peaje_suspendido():
    # vence 10-01-2021 -> 10-01-2026; interdicción del 10-01-2021 al 31-12-2021 = 356 días -> 01-01-2027
    r = c.calcular_peaje(c.DeudaPeaje(D("2021-01-10"), suspensiones=[c.Periodo(D("2021-01-10"), D("2021-12-31"))]), HOY)
    assert r.fecha_prescripcion == D("2027-01-01") and r.estado == "no_prescrita"


def test_peaje_demandado_tarde_y_a_tiempo():
    tarde = c.calcular_peaje(c.DeudaPeaje(D("2019-01-20"), fecha_notificacion_demanda=D("2025-03-01")), HOY)
    assert tarde.prescrita and tarde.via == "excepcion" and tarde.fecha_prescripcion == D("2024-01-20")
    a_tiempo = c.calcular_peaje(c.DeudaPeaje(D("2022-01-20"), fecha_notificacion_demanda=D("2025-03-01")), HOY)
    assert a_tiempo.estado == "en_juicio"
    pago_tardio = c.calcular_peaje(c.DeudaPeaje(D("2019-01-20"), reconocimientos=[D("2025-05-01")]), HOY)
    assert pago_tardio.prescrita and any("2494" in a for a in pago_tardio.advertencias)


def test_multa_por_no_pagar_peaje_se_anota_y_prescribe_en_tres_anios():
    r = c.calcular_jpl(c.MultaJPL("peaje", D("2021-09-01"), fecha_anotacion=D("2022-05-01")), HOY)
    assert r.fecha_prescripcion == D("2025-05-01") and r.prescrita
    assert r.normas[0].startswith("Ley de Concesiones")


def test_escritos_autopista():
    rs = [c.calcular_peaje(c.DeudaPeaje(D("2020-06-10"), concesionaria="Autopista Uno", cobranza="Cobranzas X"), HOY),
          c.calcular_jpl(c.MultaJPL("tag", D("2022-03-01"), patente="ABCD12", fecha_anotacion=D("2022-06-15")), HOY)]
    titulo, carta = escritos.autopista(PERSONA, rs, "", "Juzgado de Policía Local de Ñuñoa", HOY)
    t = _texto_pdf(documentos.pdf(carta, titulo))
    assert titulo == "Carta que opone la prescripción"
    for esperado in ["Ñuñoa, 08-11-2026", "Autopista Uno / Cobranzas X", "10-06-2025", "artículo 37 de la Ley 19.496",
                     "artículos 17 y 18", "no constituye reconocimiento", "BORRADOR PARA REVISIÓN"]:
        assert esperado in t, esperado
    assert "patente ABCD12" not in t  # la multa va en otro escrito
    titulo, sernac = escritos.autopista(PERSONA, rs, "Cobranzas X", "", HOY, "sernac")
    s = " ".join(x for _, x in sernac)
    assert "SERVICIO NACIONAL DEL CONSUMIDOR" in s and "artículo 26" in s and "artículo 2 letra a)" in s
    titulo, multas = escritos.autopista(PERSONA, rs, "", "Juzgado de Policía Local de Ñuñoa", HOY, "multas")
    m = " ".join(x for _, x in multas)
    assert "patente ABCD12" in m and "artículo 114" in m and "JUZGADO DE POLICÍA LOCAL DE ÑUÑOA" in m
    with pytest.raises(ValueError):  # sólo hay una multa: no hay peajes para la carta
        escritos.autopista(PERSONA, [rs[1]], "", "", HOY, "carta")
    with pytest.raises(ValueError):  # nadie demandó: no corresponde la excepción
        escritos.autopista(PERSONA, rs, "", "", HOY, "excepcion")
    tarde = c.calcular_peaje(c.DeudaPeaje(D("2019-01-20"), concesionaria="Autopista Dos", fecha_notificacion_demanda=D("2025-03-01")), HOY)
    titulo, exc = escritos.autopista(PERSONA, [tarde], "", "Tercer Juzgado de Policía Local de Santiago", HOY)
    e = " ".join(x for _, x in exc)
    assert titulo.startswith("Excepción") and "«Autopista Dos con María José Núñez Soto»" in e and "multa del inciso segundo" in e


def test_api_autopista(con_cuenta):
    deudas = [{"tipoAutopista": "peaje", "fechaVencimiento": "2020-06-10", "concesionaria": "Autopista Uno", "cobranza": "Cobranzas X"},
              {"tipoAutopista": "multa_peaje", "fechaInfraccion": "2021-09-01", "fechaAnotacion": "2022-05-01"},
              {"tipoAutopista": "multa_tag", "fechaInfraccion": "2026-08-10"}]
    calc = con_cuenta.post("/api/prescripcion/calcular", json={"categoria": "autopista", "deudas": deudas}).json()
    assert [r["estado"] for r in calc["resultados"]] == ["prescrita", "prescrita", "no_prescrita"]
    assert [x["id"] for x in calc["documentos"]] == ["carta", "sernac", "multas"]
    r = con_cuenta.post("/api/prescripcion/diagnosticos", json={
        "categoria": "autopista", "deudas": deudas, "destino": "Cobranzas X", "juzgado": "Juzgado de Policía Local de Maipú",
        "persona": {"nombre": "Pedro Pérez", "rut": "12.345.678-5", "correo": "pedro@example.com"}})
    assert r.status_code == 201, r.text
    did = r.json()["id"]
    carta = con_cuenta.get(f"/api/prescripcion/diagnosticos/{did}/escrito.docx?via=carta")
    assert carta.status_code == 200 and "Señores Cobranzas X" in _texto_docx(carta.content)
    multas = con_cuenta.get(f"/api/prescripcion/diagnosticos/{did}/escrito.pdf?via=multas")
    assert "JUZGADO DE POLICÍA LOCAL DE MAIPÚ" in _texto_pdf(multas.content)
    assert con_cuenta.get(f"/api/prescripcion/diagnosticos/{did}/escrito.pdf?via=excepcion").status_code == 422
    assert con_cuenta.get(f"/api/prescripcion/diagnosticos/{did}/escrito.pdf?via=otra").status_code == 404
    malo = con_cuenta.post("/api/prescripcion/calcular", json={"categoria": "autopista", "deudas": [{"tipoAutopista": "peaje"}]})
    assert malo.status_code == 422 and "boleta" in malo.json()["error"]


# ---------------------------------------------------------------- 5. Tramitación: el caso pasa solo al abogado y el cliente ve en qué va

from app.prescripcion import tramite  # noqa: E402
from app.prescripcion.modelo import CausaPrescripcion  # noqa: E402


@pytest.fixture()
def correos_enviados(monkeypatch):
    monkeypatch.setenv("AVISAR_ABOGADOS", "1")
    enviados = []
    monkeypatch.setattr(tramite.correo, "enviar", lambda para, asunto, texto, remitente=None: enviados.append((para, asunto, texto)))
    return enviados


def _diag(cliente, categoria, deudas, **extra):
    r = cliente.post("/api/prescripcion/diagnosticos", json={
        "categoria": categoria, "deudas": deudas, "persona": {"nombre": "Pedro Pérez", "rut": "12.345.678-5",
                                                               "correo": "pedro@example.com"}, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def test_sumar_dias_habiles():
    # requerimiento el lunes 02-06-2025: 10 días hábiles (sin fines de semana) -> lunes 16-06-2025
    assert tramite.sumar_habiles(D("2025-06-02"), 10) == D("2025-06-16")
    # viernes 12-09-2025 + 3 hábiles: 15, 16, (18 y 19 feriados), 17 -> miércoles 17-09-2025
    assert tramite.sumar_habiles(D("2025-09-12"), 3) == D("2025-09-17")


def test_caso_prescrito_pasa_solo_al_abogado(con_cuenta, correos_enviados):
    d = _diag(con_cuenta, "tesoreria", [DEUDA_TGR])
    assert [c["estado"] for c in d["causas"]] == ["por_revisar"]
    assert d["causas"][0]["nombre"] == "Solicitud de prescripción a Tesorería"
    assert correos_enviados and correos_enviados[-1][0] == "pedro@example.com"
    assert "Recibimos tu caso" in correos_enviados[-1][1]
    with sesion() as s:
        c = s.get(CausaPrescripcion, d["causas"][0]["id"])
        assert c.plazo == HOY + __import__("datetime").timedelta(days=5) and not c.urgente
        assert {p["id"] for p in c.pauta} >= {"identidad", "fechas", "certificado", "escrito"}
        assert "Pedro" not in c.datos_cifrados


def test_caso_no_prescrito_no_crea_causa(con_cuenta, correos_enviados):
    d = _diag(con_cuenta, "jpl", [{"tipoMulta": "transito", "fechaInfraccion": "2026-08-10"}])
    assert d["causas"] == [] and correos_enviados == []


def test_excepcion_tesoreria_es_urgente_con_plazo_legal(con_cuenta, correos_enviados):
    deuda = {**DEUDA_TGR, "requerimientoJudicial": "2025-06-02"}
    d = _diag(con_cuenta, "tesoreria", [deuda])
    with sesion() as s:
        c = s.get(CausaPrescripcion, d["causas"][0]["id"])
        assert c.documento == "excepcion" and c.urgente and c.plazo == D("2025-06-16")
        assert "CT art. 176" in c.plazo_motivo


def test_autopista_abre_carta_y_multas(con_cuenta, correos_enviados):
    d = _diag(con_cuenta, "autopista", [
        {"tipoAutopista": "peaje", "fechaVencimiento": "2020-06-10", "concesionaria": "Autopista Uno"},
        {"tipoAutopista": "multa_tag", "fechaInfraccion": "2022-03-01", "fechaAnotacion": "2022-06-15"}],
        destino="Autopista Uno", juzgado="Juzgado de Policía Local de Maipú")
    assert [c["nombre"] for c in d["causas"]] == ["Carta que opone la prescripción",
                                                  "Solicitud de prescripción de multas al Juzgado de Policía Local"]


def test_flujo_completo_del_caso(con_cuenta, correos_enviados, monkeypatch):
    d = _diag(con_cuenta, "tesoreria", [DEUDA_TGR], destino="Regional Metropolitana")
    cid = d["causas"][0]["id"]
    # el abogado pide un antecedente: el cliente lo ve y responde
    with sesion() as s:
        c, x = s.get(CausaPrescripcion, cid), s.get(DiagnosticoPrescripcion, d["id"])
        with pytest.raises(tramite.TransicionInvalida):  # no se aprueba sin completar la pauta
            tramite.aprobar(c, x, HOY)
        tramite.observar(c, x, "Envíanos el certificado de deuda de la TGR actualizado.", HOY)
    assert "El abogado necesita algo" in correos_enviados[-1][1]
    mio = con_cuenta.get("/api/prescripcion/diagnosticos").json()["diagnosticos"][0]["causas"][0]
    assert mio["estado"] == "observada" and mio["pide"].startswith("Envíanos el certificado")
    r = con_cuenta.post(f"/api/prescripcion/causas/{cid}/responder", json={"texto": "Lo subí recién, es del 07-11-2026."})
    assert r.status_code == 200 and r.json()["estado"] == "por_revisar"
    assert con_cuenta.post(f"/api/prescripcion/causas/{cid}/responder", json={"texto": "otra vez"}).status_code == 422
    # pauta completa -> aprobar -> presentar -> Tesorería rechaza -> se abre sola la demanda contra el Fisco
    with sesion() as s:
        c, x = s.get(CausaPrescripcion, cid), s.get(DiagnosticoPrescripcion, d["id"])
        for p in c.pauta:
            tramite.marcar_pauta(c, p["id"], True)
        tramite.aprobar(c, x, HOY)
        with pytest.raises(tramite.TransicionInvalida):
            tramite.presentar(c, x, D("2026-11-09"), "", HOY)  # fecha futura
        tramite.presentar(c, x, HOY, "TGR-2026-555", HOY)
        assert c.plazo == D("2027-03-08")  # 120 días: silencio de Tesorería (CT art. 197 bis)
        nueva = tramite.resultado(s, c, x, False, HOY)
        assert nueva.documento == "judicial" and nueva.estado == "por_revisar"
        titulo, bloques = tramite.escrito_de(nueva, x, calculo_resultados(x), HOY)
        assert titulo == "Demanda de prescripción contra el Fisco"
    causas = con_cuenta.get(f"/api/prescripcion/diagnosticos/{d['id']}").json()["causas"]
    assert [(c["estado"], c["ingreso"]) for c in causas] == [("rechazada", "TGR-2026-555"), ("por_revisar", "")]
    assert [a for p, a, _ in correos_enviados if p == "pedro@example.com"] == [
        "Recibimos tu caso de prescripción", "El abogado necesita algo para tu caso", "Tu solicitud está aprobada: preséntala en línea",
        "Presentamos tu escrito", "Hubo una respuesta en tu caso"]
    assert "Ya preparamos el siguiente paso" in correos_enviados[-1][2]
    # la demanda que se abrió sola también les llega a los abogados de Tesorería
    assert ("tbenavente@kickoff.cl", "Nueva causa N° %d · Demanda de prescripción contra el Fisco" % nueva.id) in \
        [(p, a) for p, a, _ in correos_enviados]


def calculo_resultados(x):
    from app.rutas import prescripcion as rutas
    d = rutas.NuevoDiagnostico.model_validate(x.abrir())
    return rutas.calcular(d.categoria, d.deudas, HOY)


def test_otro_cliente_no_responde_causas_ajenas(con_cuenta, correos_enviados):
    d = _diag(con_cuenta, "tesoreria", [DEUDA_TGR])
    from fastapi.testclient import TestClient
    from app.main import app
    otro = TestClient(app, headers={"Origin": "http://testserver"})
    otro.post("/api/auth/register", json={"nombre": "Otra Persona", "email": f"x-{uuid.uuid4().hex[:6]}@example.com",
                                          "password": "clave-segura-2", "consentimiento": {"terminos": True}})
    cid = d["causas"][0]["id"]
    assert otro.post(f"/api/prescripcion/causas/{cid}/responder", json={"texto": "hola hola"}).status_code == 404
    assert otro.post(f"/api/prescripcion/causas/{cid}/presentada", json={"fecha": "2026-11-08"}).status_code == 404
    assert otro.get(f"/api/prescripcion/causas/{cid}/texto").status_code == 404
    assert otro.get(f"/api/prescripcion/causas/{cid}/escrito.pdf").status_code == 404
    assert otro.get("/api/prescripcion/diagnosticos").json() == {"diagnosticos": []}


@pytest.fixture()
def sin_causas_previas():
    """La tarea diaria recorre todas las causas de la base: se parte sin las que dejaron otras pruebas, para que
    los conteos sean exactos."""
    with sesion() as s:
        s.execute(delete(CausaPrescripcion))
        s.execute(delete(DiagnosticoPrescripcion))


def _carta_presentada(cliente, presentada: date) -> dict:
    """Diagnóstico de autopista con su carta aprobada y presentada en la fecha dada (ya confirmado en la base)."""
    d = _diag(cliente, "autopista", [{"tipoAutopista": "peaje", "fechaVencimiento": "2020-06-10"}], destino="Cobranzas X")
    with sesion() as s:
        c, x = s.get(CausaPrescripcion, d["causas"][0]["id"]), s.get(DiagnosticoPrescripcion, d["id"])
        for p in c.pauta:
            tramite.marcar_pauta(c, p["id"], True)
        tramite.aprobar(c, x, HOY)
        tramite.presentar(c, x, presentada, "", HOY)
    return d


def _causas_de(diagnostico_id: int) -> list[dict]:
    """Las causas de un diagnóstico, leídas de la base en una sesión aparte (lo confirmado)."""
    with sesion() as s:
        return [{"id": c.id, "documento": c.documento, "estado": c.estado, "historial": c.abrir().get("historial", []),
                 "version": c.version, "datos": c.abrir()}
                for c in s.scalars(select(CausaPrescripcion).where(CausaPrescripcion.diagnostico_id == diagnostico_id)
                                   .order_by(CausaPrescripcion.id))]


def test_tarea_diaria_abre_sernac_y_resume_al_abogado(con_cuenta, correos_enviados, monkeypatch, sin_causas_previas):
    monkeypatch.setenv("ABOGADOS_KICKOFF", "abogado@kickoff.cl")
    d = _carta_presentada(con_cuenta, D("2026-10-20"))  # hace 19 días, sin respuesta
    r = tramite.diario(HOY)
    assert r["sernac_abiertos"] == 1
    assert tramite.diario(HOY)["sernac_abiertos"] == 0  # no se duplica
    assert any(p == "abogado@kickoff.cl" and "causas por revisar" in a for p, a, _ in correos_enviados)
    nombres = [c["nombre"] for c in con_cuenta.get(f"/api/prescripcion/diagnosticos/{d['id']}").json()["causas"]]
    assert nombres == ["Carta que opone la prescripción", "Reclamo ante el Sernac"]
    # el resumen solo trae conteos: es lo que queda en la auditoría
    assert set(r) == set(seguridad.CONTEOS_AUDITORIA["prescripcion_diario"])
    assert seguridad.detalle_auditoria("prescripcion_diario", **r) == r


def test_tarea_diaria_dos_dias_seguidos_abre_un_solo_reclamo_sernac(con_cuenta, correos_enviados, monkeypatch,
                                                                    sin_causas_previas):
    """La carta sigue «presentada» después de abrir el reclamo, así que al día siguiente vuelve a cumplir la
    condición: lo que impide el segundo reclamo es encontrar el primero entre las causas del diagnóstico (se
    cargan por diagnostico_id y el tipo de escrito, que va en el sobre, se compara en Python)."""
    monkeypatch.setenv("ABOGADOS_KICKOFF", "abogado@kickoff.cl")
    d = _carta_presentada(con_cuenta, D("2026-10-20"))
    otro = _carta_presentada(con_cuenta, D("2026-10-21"))  # otro diagnóstico: su reclamo no cuenta para el primero
    assert tramite.diario(HOY)["sernac_abiertos"] == 2
    assert tramite.diario(HOY + timedelta(days=1))["sernac_abiertos"] == 0
    assert tramite.diario(HOY + timedelta(days=2))["sernac_abiertos"] == 0
    for diag in (d, otro):
        causas = _causas_de(diag["id"])
        assert [c["documento"] for c in causas] == ["carta", "sernac"]
        carta, sernac = causas
        assert carta["estado"] == "presentada" and sernac["estado"] == "por_revisar"
        assert [e["evento"] for e in carta["historial"]].count("Sin respuesta en 15 días: se abrió el reclamo ante el Sernac") == 1
        avisos = [a for _, a, _ in correos_enviados if a == f"Nueva causa N° {sernac['id']} · Reclamo ante el Sernac"]
        assert len(avisos) == len(tramite.responsables("autopista")) == 1


def test_rechazo_de_la_carta_despues_del_reclamo_de_la_tarea_diaria_no_abre_un_segundo_reclamo(
        con_cuenta, abogado, correos_enviados, sin_causas_previas):
    """Defecto anotado por P5 (D8), corregido en la integración final: la tarea diaria abre el reclamo ante el Sernac
    a los 15 días sin respuesta; si después el abogado registra el rechazo de la carta, no se abre otro. El cliente
    recibe el mismo texto que antes («Ya preparamos el siguiente paso…»: el reclamo ya está preparado) y los
    abogados no reciben un segundo aviso de causa nueva."""
    d = _carta_presentada(con_cuenta, D("2026-10-20"))
    assert tramite.diario(HOY)["sernac_abiertos"] == 1
    carta, sernac = _causas_de(d["id"])
    nuevas_antes = [a for _, a, _ in correos_enviados if a.startswith("Nueva causa")]
    r = abogado.post(f"/api/abogado/causas/{carta['id']}/resultado", json={"acogida": False})
    assert r.status_code == 200, r.text
    assert [(c["documento"], c["estado"]) for c in _causas_de(d["id"])] == [("carta", "rechazada"), ("sernac", "por_revisar")]
    assert [a for _, a, _ in correos_enviados if a.startswith("Nueva causa")] == nuevas_antes  # ningún aviso nuevo
    para, asunto, texto = correos_enviados[-1]
    assert asunto == "Hubo una respuesta en tu caso" and "Ya preparamos el siguiente paso y el abogado lo revisa." in texto
    assert tramite.diario(HOY + timedelta(days=1))["sernac_abiertos"] == 0
    assert [c["documento"] for c in _causas_de(d["id"])] == ["carta", "sernac"]


def test_rechazo_de_la_carta_sin_reclamo_previo_abre_el_reclamo(con_cuenta, abogado, correos_enviados,
                                                                 sin_causas_previas):
    d = _carta_presentada(con_cuenta, D("2026-11-01"))  # menos de 15 días: la tarea diaria todavía no abrió nada
    assert tramite.diario(HOY)["sernac_abiertos"] == 0
    (carta,) = _causas_de(d["id"])
    assert abogado.post(f"/api/abogado/causas/{carta['id']}/resultado", json={"acogida": False}).status_code == 200
    carta, sernac = _causas_de(d["id"])
    assert (carta["estado"], sernac["documento"], sernac["estado"]) == ("rechazada", "sernac", "por_revisar")
    assert any(a == f"Nueva causa N° {sernac['id']} · Reclamo ante el Sernac" for _, a, _ in correos_enviados)
    assert tramite.diario(HOY + timedelta(days=30))["sernac_abiertos"] == 0  # la carta ya no está presentada


def test_tarea_diaria_confirma_cada_causa_antes_de_enviar_sus_correos(con_cuenta, monkeypatch, sin_causas_previas):
    """Cada correo de la tarea diaria sale cuando el cambio de su causa ya está confirmado: otra conexión ya ve el
    reclamo abierto (o la demanda) en el momento en que el correo se envía."""
    monkeypatch.setenv("AVISAR_ABOGADOS", "1")
    monkeypatch.setenv("ABOGADOS_KICKOFF", "abogado@kickoff.cl")
    carta = _carta_presentada(con_cuenta, D("2026-10-20"))
    tgr = _diag(con_cuenta, "tesoreria", [DEUDA_TGR])
    with sesion() as s:
        c, x = s.get(CausaPrescripcion, tgr["causas"][0]["id"]), s.get(DiagnosticoPrescripcion, tgr["id"])
        for p in c.pauta:
            tramite.marcar_pauta(c, p["id"], True)
        tramite.aprobar(c, x, HOY)
        tramite.presentar(c, x, D("2026-07-01"), "", HOY)  # 120 días ya pasaron
    vistos = []

    def enviar(para, asunto, texto, remitente=None):
        # lo que ve OTRA conexión en el momento del envío
        vistos.append((asunto, [c["documento"] for c in _causas_de(carta["id"])],
                       [(c["documento"], c["estado"]) for c in _causas_de(tgr["id"])]))

    monkeypatch.setattr(tramite.correo, "enviar", enviar)
    r = tramite.diario(HOY)
    assert r["sernac_abiertos"] == 1 and r["silencios_tgr"] == 1
    del_sernac = [v for v in vistos if "Reclamo ante el Sernac" in v[0]]
    assert del_sernac and all(v[1] == ["carta", "sernac"] for v in del_sernac)
    del_silencio = [v for v in vistos if v[0] == "Hubo una respuesta en tu caso" or "Demanda de prescripción contra el Fisco" in v[0]]
    assert len(del_silencio) >= 2 and all(v[2] == [("", "rechazada"), ("judicial", "por_revisar")] for v in del_silencio)
    # cada causa en su transacción: cuando salen los correos de la carta (número menor, va primero), la solicitud a
    # Tesorería todavía no se ha tocado
    assert all(v[2] == [("", "presentada")] for v in del_sernac)
    # el resumen sale al final, con todo confirmado
    assert "causas por revisar" in vistos[-1][0] and vistos[-1][1] == ["carta", "sernac"]


def _cambio_simultaneo(causa_id: int, evento: str) -> None:
    """Lo que haría el abogado o el cliente desde otra conexión mientras la tarea diaria tiene la causa leída."""
    with sesion() as s:
        c = s.get(CausaPrescripcion, causa_id)
        tramite._evento(c, evento, "abogado", HOY)


def test_tarea_diaria_si_la_causa_cambio_entretanto_recarga_y_reintenta_una_vez(con_cuenta, correos_enviados,
                                                                                monkeypatch, sin_causas_previas):
    monkeypatch.setenv("ABOGADOS_KICKOFF", "abogado@kickoff.cl")
    d = _carta_presentada(con_cuenta, D("2026-10-20"))
    carta_id = d["causas"][0]["id"]
    original, llamadas, conflictos = tramite._hay_sernac, [], []

    def hay_sernac(s, diagnostico_id):
        # la causa ya está leída en la transacción de la tarea; la primera vez, alguien la cambia desde otra conexión
        llamadas.append(diagnostico_id)
        if len(llamadas) == 1:
            _cambio_simultaneo(carta_id, "El abogado dejó una nota")
        return original(s, diagnostico_id)

    seguir = tramite._seguir

    def seguir_anotando(causa_id, h):
        try:
            return seguir(causa_id, h)
        except StaleDataError:
            conflictos.append(causa_id)
            raise

    monkeypatch.setattr(tramite, "_hay_sernac", hay_sernac)
    monkeypatch.setattr(tramite, "_seguir", seguir_anotando)
    antes = len(correos_enviados)
    r = tramite.diario(HOY)
    assert conflictos == [carta_id] and len(llamadas) == 2  # el primer intento chocó; el segundo releyó la causa
    assert r["sernac_abiertos"] == 1
    carta, sernac = _causas_de(d["id"])
    # no se perdió nada: está lo que escribió el abogado entretanto y lo que hizo la tarea, y hay un solo reclamo
    eventos = [e["evento"] for e in carta["historial"]]
    assert eventos[-2:] == ["El abogado dejó una nota", "Sin respuesta en 15 días: se abrió el reclamo ante el Sernac"]
    assert sernac["documento"] == "sernac"
    # el intento que chocó no envió nada: el aviso de la causa nueva salió una sola vez
    nuevos = [a for _, a, _ in correos_enviados[antes:] if a.startswith("Nueva causa")]
    assert nuevos == [f"Nueva causa N° {sernac['id']} · Reclamo ante el Sernac"]


def test_tarea_diaria_si_choca_dos_veces_no_pisa_nada_y_sigue_con_las_demas(con_cuenta, correos_enviados, monkeypatch,
                                                                             sin_causas_previas):
    monkeypatch.setenv("ABOGADOS_KICKOFF", "abogado@kickoff.cl")
    d = _carta_presentada(con_cuenta, D("2026-10-20"))
    otra = _carta_presentada(con_cuenta, D("2026-10-20"))
    carta_id = d["causas"][0]["id"]
    original, notas = tramite._hay_sernac, []

    def hay_sernac(s, diagnostico_id):
        if diagnostico_id == d["id"]:  # cada vez que la tarea lee esta causa, alguien la cambia antes de que guarde
            notas.append(f"Nota {len(notas) + 1}")
            _cambio_simultaneo(carta_id, notas[-1])
        return original(s, diagnostico_id)

    monkeypatch.setattr(tramite, "_hay_sernac", hay_sernac)
    with pytest.raises(tramite.SeguimientoIncompleto) as e:
        tramite.diario(HOY)
    assert e.value.causas == [carta_id] and "1 causas" in str(e.value)
    assert e.value.resumen["sernac_abiertos"] == 1  # la otra causa sí tuvo su seguimiento
    assert notas == ["Nota 1", "Nota 2"]  # un intento y un solo reintento
    (carta,) = _causas_de(d["id"])  # sin reclamo, y con las dos notas intactas
    assert [e["evento"] for e in carta["historial"]][-2:] == ["Nota 1", "Nota 2"]
    assert [c["documento"] for c in _causas_de(otra["id"])] == ["carta", "sernac"]
    # al día siguiente, sin choques, la causa pendiente se retoma
    monkeypatch.setattr(tramite, "_hay_sernac", original)
    assert tramite.diario(HOY + timedelta(days=1))["sernac_abiertos"] == 1
    assert [c["documento"] for c in _causas_de(d["id"])] == ["carta", "sernac"]


def test_dos_corridas_simultaneas_de_la_tarea_diaria_abren_un_solo_reclamo(con_cuenta, correos_enviados, monkeypatch,
                                                                           sin_causas_previas):
    """Dos ejecuciones del trabajo a la vez (por ejemplo, un reintento que se cruza con la corrida anterior): las dos
    leen la carta sin reclamo. Como abrir el reclamo también escribe en el sobre de la carta, la segunda en guardar
    choca (StaleDataError), no guarda su reclamo, relee y ve que ya existe."""
    import threading

    monkeypatch.setenv("ABOGADOS_KICKOFF", "abogado@kickoff.cl")
    d = _carta_presentada(con_cuenta, D("2026-10-20"))
    original, barrera, propio = tramite._hay_sernac, threading.Barrier(2, timeout=20), threading.local()

    def hay_sernac(s, diagnostico_id):
        hay = original(s, diagnostico_id)
        if not getattr(propio, "esperado", False):  # la primera lectura de cada corrida: espera a que la otra también lea
            propio.esperado = True
            barrera.wait()
        return hay

    monkeypatch.setattr(tramite, "_hay_sernac", hay_sernac)
    resumenes, errores = [], []

    def correr():
        try:
            resumenes.append(tramite.diario(HOY))
        except Exception as e:  # pragma: no cover
            errores.append(repr(e))

    antes = len(correos_enviados)
    hilos = [threading.Thread(target=correr) for _ in range(2)]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join(timeout=60)
    assert errores == [] and not any(hilo.is_alive() for hilo in hilos)
    assert sorted(r["sernac_abiertos"] for r in resumenes) == [0, 1]
    carta, sernac = _causas_de(d["id"])  # exactamente dos causas: la carta y un solo reclamo
    assert (carta["documento"], sernac["documento"]) == ("carta", "sernac")
    assert [e["evento"] for e in carta["historial"]].count("Sin respuesta en 15 días: se abrió el reclamo ante el Sernac") == 1
    assert [a for _, a, _ in correos_enviados[antes:] if a.startswith("Nueva causa")] == [f"Nueva causa N° {sernac['id']} · Reclamo ante el Sernac"]


def test_tarea_diaria_una_causa_que_falla_no_detiene_a_las_demas_ni_deja_contenido_en_el_registro(
        con_cuenta, correos_enviados, monkeypatch, sin_causas_previas, caplog):
    monkeypatch.setenv("ABOGADOS_KICKOFF", "abogado@kickoff.cl")
    d = _carta_presentada(con_cuenta, D("2026-10-20"))
    otra = _carta_presentada(con_cuenta, D("2026-10-20"))
    original = tramite._hay_sernac

    def hay_sernac(s, diagnostico_id):
        if diagnostico_id == d["id"]:
            raise ValueError("Pedro Pérez 12.345.678-5 Cobranzas X")  # un error cuyo mensaje trae contenido
        return original(s, diagnostico_id)

    monkeypatch.setattr(tramite, "_hay_sernac", hay_sernac)
    with caplog.at_level("INFO"), pytest.raises(tramite.SeguimientoIncompleto) as e:
        tramite.diario(HOY)
    assert e.value.causas == [d["causas"][0]["id"]] and e.value.resumen["sernac_abiertos"] == 1
    assert [c["documento"] for c in _causas_de(otra["id"])] == ["carta", "sernac"]
    registro = "\n".join(r.getMessage() for r in caplog.records) + str(e.value)
    assert "ValueError" in registro
    for marca in ("Pedro", "12.345.678", "Cobranzas", "pedro@example.com", "Reclamo ante el Sernac", "kickoff.cl"):
        assert marca not in registro, marca


def test_orden_diario_valida_audita_y_termina_con_error_si_quedo_algo_pendiente(con_cuenta, correos_enviados, monkeypatch,
                                                                                sin_causas_previas, capsys):
    from app import cifrado
    from app.config import config
    from app.modelos import Auditoria

    monkeypatch.setenv("ABOGADOS_KICKOFF", "abogado@kickoff.cl")
    monkeypatch.setattr(tramite, "hoy", lambda: HOY)
    pasos = []
    monkeypatch.setattr(type(config), "validar_trabajo", lambda self, con_llaves=True: pasos.append(("validar", con_llaves)))
    autoprueba = cifrado.autoprueba
    monkeypatch.setattr(cifrado, "autoprueba", lambda s=None: (pasos.append(("autoprueba", s is not None)), autoprueba(s))[1])
    d = _carta_presentada(con_cuenta, D("2026-10-20"))

    def ultima():
        with sesion() as s:
            a = s.scalars(select(Auditoria).where(Auditoria.evento == "prescripcion_diario").order_by(Auditoria.id.desc())).first()
            return (a.id, a.actor, a.detalle) if a else (0, "", {})

    antes = ultima()[0]
    with pytest.raises(SystemExit) as uso:
        tramite.main(["otra-cosa"])
    assert "Uso:" in str(uso.value) and pasos == []
    tramite.main(["diario"])
    # antes de leer ninguna causa: configuración del trabajo (con llaves) y autoprueba contra la base
    assert pasos == [("validar", True), ("autoprueba", True)]
    n, actor, detalle = ultima()
    assert n > antes and actor == "local"
    # la carta (plazo vencido el 04-11) y su reclamo recién abierto (plazo a 5 días)
    assert detalle == {"abiertas": 2, "por_revisar": 1, "aprobadas_sin_presentar": 0, "vencen_en_3_dias": 1, "urgentes": 0,
                       "sernac_abiertos": 1, "silencios_tgr": 0}
    assert "sernac_abiertos" in capsys.readouterr().out
    # con una causa que no se pudo procesar: igual audita lo hecho y el trabajo termina con error, sin contenido
    otra = _carta_presentada(con_cuenta, D("2026-10-20"))
    original = tramite._hay_sernac

    def hay_sernac(s, diagnostico_id):
        if diagnostico_id == otra["id"]:
            raise RuntimeError("Pedro Pérez")
        return original(s, diagnostico_id)

    monkeypatch.setattr(tramite, "_hay_sernac", hay_sernac)
    with pytest.raises(SystemExit) as salida:
        tramite.main(["diario"])
    assert salida.value.code == (f"Quedaron 1 causas sin seguimiento (números internos: {otra['causas'][0]['id']}). "
                                 "Se retoman en la próxima corrida.")
    assert "Pedro" not in str(salida.value.code)
    assert ultima()[0] > n and ultima()[2]["sernac_abiertos"] == 0 and ultima()[2]["abiertas"] == 3
    assert d["id"] != otra["id"]


def test_borrar_diagnostico_borra_sus_causas(con_cuenta, correos_enviados):
    d = _diag(con_cuenta, "tesoreria", [DEUDA_TGR])
    assert con_cuenta.delete(f"/api/prescripcion/diagnosticos/{d['id']}").status_code == 200
    with sesion() as s:
        assert s.get(CausaPrescripcion, d["causas"][0]["id"]) is None


# ---------------------------------------------------------------- 6. Bandeja del abogado (/abogado)

@pytest.fixture()
def abogado(cliente, monkeypatch, correos_enviados):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.rutas import miva as rutas_miva
    rutas_miva._limite_registro._marcas.clear()
    email = f"abogado-{uuid.uuid4().hex[:6]}@kickoff.cl"
    monkeypatch.setenv("ABOGADOS_KICKOFF", f"otro@kickoff.cl, {email.upper()}")
    monkeypatch.setattr(tramite, "hoy", lambda: HOY)
    ab = TestClient(app, headers={"Origin": "http://testserver"})
    r = ab.post("/api/auth/register", json={"nombre": "Abogada Kickoff", "email": email, "password": "clave-segura-9",
                                           "consentimiento": {"terminos": True}})
    assert r.status_code == 201
    assert ab.get("/api/abogado/causas").status_code == 403  # el correo de la lista solo no basta
    from app import admin
    from app.cifrado import cifrador
    from app.modelos import Usuario
    from sqlalchemy import select as _select
    with sesion() as s:  # la abogada demostró que el correo es suyo (ingreso con código al correo)
        s.scalar(_select(Usuario).where(Usuario.email_hash == cifrador().indice(email, "email"))).email_verificado = True
    assert admin.rol_abogado(email)
    return ab


def test_bandeja_solo_para_abogados(con_cuenta, abogado, cliente):
    assert con_cuenta.get("/api/abogado/causas").status_code == 403
    assert "sólo para los abogados" in con_cuenta.get("/api/abogado/yo").json()["error"]
    anon = __import__("fastapi.testclient", fromlist=["TestClient"]).TestClient(__import__("app.main", fromlist=["app"]).app)
    assert anon.get("/api/abogado/causas").status_code == 401
    assert abogado.get("/api/abogado/yo").json() == {"abogado": True, "nombre": "Abogada Kickoff"}
    pagina = cliente.get("/abogado")
    assert pagina.status_code == 200 and "noindex" in pagina.headers["X-Robots-Tag"] and "/static/js/abogado.js" in pagina.text


def test_bandeja_ordena_urgentes_primero(con_cuenta, abogado, correos_enviados):
    normal = _diag(con_cuenta, "tesoreria", [DEUDA_TGR])
    urgente = _diag(con_cuenta, "tesoreria", [{**DEUDA_TGR, "requerimientoJudicial": "2025-06-02"}])
    b = abogado.get("/api/abogado/causas").json()
    ids = [c["id"] for c in b["causas"]]
    assert ids.index(urgente["causas"][0]["id"]) < ids.index(normal["causas"][0]["id"])
    fila = next(c for c in b["causas"] if c["id"] == urgente["causas"][0]["id"])
    assert fila["urgente"] and fila["vencido"] and fila["cliente"] == "Pedro Pérez" and fila["rut"] == "12.345.678-5"
    assert b["urgentes"] >= 1 and b["conteo"]["por_revisar"] >= 2


def test_abogado_tramita_de_principio_a_fin(con_cuenta, abogado, correos_enviados):
    d = _diag(con_cuenta, "tesoreria", [DEUDA_TGR], destino="Regional Metropolitana")
    cid = d["causas"][0]["id"]
    f = abogado.get(f"/api/abogado/causas/{cid}").json()
    assert f["persona"]["nombre"] == "Pedro Pérez" and f["resultados"][0]["fechaPrescripcion"] == "2024-04-22"
    assert abogado.post(f"/api/abogado/causas/{cid}/aprobar").status_code == 422  # falta la pauta
    r = abogado.post(f"/api/abogado/causas/{cid}/observar", json={"texto": "Envíanos tu certificado de deuda actualizado."})
    assert r.json()["estado"] == "observada" and r.json()["observaciones"][0]["texto"].startswith("Envíanos")
    con_cuenta.post(f"/api/prescripcion/causas/{cid}/responder", json={"texto": "Listo, lo envié por correo."})
    f = abogado.get(f"/api/abogado/causas/{cid}").json()
    assert f["estado"] == "por_revisar" and f["respuestas"][0]["texto"] == "Listo, lo envié por correo."
    for p in f["pauta"]:
        f = abogado.put(f"/api/abogado/causas/{cid}/pauta", json={"item": p["id"], "ok": True}).json()
    assert f["pautaOk"] == f["pautaTotal"]
    assert abogado.post(f"/api/abogado/causas/{cid}/aprobar").json()["estado"] == "aprobada"
    pdf = abogado.get(f"/api/abogado/causas/{cid}/escrito.pdf")
    assert pdf.status_code == 200 and "REGIONAL METROPOLITANA" in _texto_pdf(pdf.content)
    assert abogado.post(f"/api/abogado/causas/{cid}/presentar", json={"fecha": "2026-11-09"}).status_code == 422
    f = abogado.post(f"/api/abogado/causas/{cid}/presentar", json={"fecha": "2026-11-06", "ingreso": "TGR-77"}).json()
    assert f["estado"] == "presentada" and f["ingreso"] == "TGR-77" and f["plazo"] == "2027-03-06"
    assert abogado.post(f"/api/abogado/causas/{cid}/resultado", json={"acogida": True}).json()["estado"] == "acogida"
    assert correos_enviados[-1][1] == "¡Tu deuda quedó prescrita!"
    # el cliente lo ve en Mi IVA
    causa = con_cuenta.get(f"/api/prescripcion/diagnosticos/{d['id']}").json()["causas"][0]
    assert causa["estadoTexto"] == "Acogida: ¡prescripción declarada!"
    with sesion() as s:
        eventos = [a.evento for a in s.scalars(select(__import__("app.modelos", fromlist=["Auditoria"]).Auditoria))]
        assert {"abogado_observar", "abogado_aprobar", "abogado_presentar", "abogado_resultado", "abogado_descargar"} <= set(eventos)


def test_abogado_envia_carta_a_la_cobranza(con_cuenta, abogado, correos_enviados):
    d = _diag(con_cuenta, "autopista", [{"tipoAutopista": "peaje", "fechaVencimiento": "2020-06-10", "concesionaria": "Autopista Uno"}],
              destino="Cobranzas X")
    cid = d["causas"][0]["id"]
    assert abogado.post(f"/api/abogado/causas/{cid}/enviar-carta", json={"correo": "cobro@cobranzasx.cl"}).status_code == 422  # sin aprobar
    for p in abogado.get(f"/api/abogado/causas/{cid}").json()["pauta"]:
        abogado.put(f"/api/abogado/causas/{cid}/pauta", json={"item": p["id"], "ok": True})
    abogado.post(f"/api/abogado/causas/{cid}/aprobar")
    assert abogado.post(f"/api/abogado/causas/{cid}/enviar-carta", json={"correo": "no-es-correo"}).status_code == 422
    f = abogado.post(f"/api/abogado/causas/{cid}/enviar-carta", json={"correo": "Cobro@CobranzasX.cl"}).json()
    assert f["estado"] == "presentada" and f["correoDestino"] == "cobro@cobranzasx.cl" and f["plazo"] == "2026-11-23"
    para, asunto, texto = next(x for x in correos_enviados if x[0] == "cobro@cobranzasx.cl")
    assert "Pedro Pérez" in asunto and "Señores Cobranzas X" in texto and "Ley 19.628" in texto
    assert "BORRADOR" not in texto  # la carta enviada no lleva el aviso interno
    # el asunto pasa por el proveedor de correo y queda en bandejas ajenas: no lleva el RUT; el RUT va en la carta
    assert asunto == "Oposición de prescripción · Pedro Pérez"
    assert "12.345.678-5" not in asunto and "RUT" not in asunto and "RUT 12.345.678-5" in texto
    assert len([x for x in correos_enviados if x[0] == "cobro@cobranzasx.cl"]) == 1


def test_solicitud_tgr_cita_197_bis():
    r = c.calcular_tesoreria(c.DeudaFiscal("2021-03", "IVA (F29)", D("2021-04-20")), HOY)
    assert "Código Tributario, art. 197 bis" in r.normas and any("120 días" in a for a in r.advertencias)
    _, bloques = escritos.armar(c.TESORERIA, PERSONA, [r], "", HOY)
    texto = " ".join(x for _, x in bloques)
    assert "artículo 197 bis del Código Tributario" in texto and "no se ha iniciado la cobranza" in texto
    # en la vía de excepción (ya hay requerimiento) no se cita el 197 bis
    exc = c.calcular_tesoreria(c.DeudaFiscal("2021-03", "IVA (F29)", D("2021-04-20"), requerimiento_judicial=D("2025-06-02")), HOY)
    assert "Código Tributario, art. 197 bis" not in exc.normas


def test_silencio_de_tesoreria_a_los_120_dias_abre_la_demanda(con_cuenta, correos_enviados, sin_causas_previas):
    d = _diag(con_cuenta, "tesoreria", [DEUDA_TGR])
    with sesion() as s:
        cz, x = s.get(CausaPrescripcion, d["causas"][0]["id"]), s.get(DiagnosticoPrescripcion, d["id"])
        assert any(p["id"] == "sin_cobranza" for p in cz.pauta)
        for p in cz.pauta:
            tramite.marcar_pauta(cz, p["id"], True)
        tramite.aprobar(cz, x, HOY)
        tramite.presentar(cz, x, D("2026-07-01"), "", HOY)  # 01-07-2026 + 120 días = 29-10-2026, ya pasó
        assert cz.plazo == D("2026-10-29")
    # la tarea diaria abre sus propias transacciones: trabaja sobre lo ya confirmado
    r = tramite.diario(HOY)
    assert r["silencios_tgr"] == 1
    with sesion() as s:
        assert s.get(CausaPrescripcion, d["causas"][0]["id"]).estado == "rechazada"
    assert tramite.diario(HOY)["silencios_tgr"] == 0
    assert tramite.diario(HOY + timedelta(days=1))["silencios_tgr"] == 0
    causas = con_cuenta.get(f"/api/prescripcion/diagnosticos/{d['id']}").json()["causas"]
    assert [x["nombre"] for x in causas] == ["Solicitud de prescripción a Tesorería", "Demanda de prescripción contra el Fisco"]
    assert any("silencio" in e["evento"] for e in causas[0]["historial"])

def test_causas_de_tesoreria_van_a_tomas_y_javier(con_cuenta, correos_enviados, monkeypatch):
    monkeypatch.delenv("RESPONSABLES_TESORERIA", raising=False)
    monkeypatch.setenv("ABOGADOS_KICKOFF", "")
    assert tramite.responsables("tesoreria") == ["tbenavente@kickoff.cl", "jvargas@kickoff.cl"]
    assert {"tbenavente@kickoff.cl", "jvargas@kickoff.cl"} <= set(tramite.abogados())  # ambos entran a la bandeja
    d = _diag(con_cuenta, "tesoreria", [DEUDA_TGR])
    cid = d["causas"][0]["id"]
    a_abogados = [(p, a, x) for p, a, x in correos_enviados if p.endswith("@kickoff.cl")]
    assert [p for p, _, _ in a_abogados] == ["tbenavente@kickoff.cl", "jvargas@kickoff.cl"]
    assert a_abogados[0][1] == f"Nueva causa N° {cid} · Solicitud de prescripción a Tesorería"
    assert "Pedro" not in a_abogados[0][2] and "12.345.678" not in a_abogados[0][2]  # sin datos del cliente en el correo
    # una excepción urgente lo dice en el asunto
    _diag(con_cuenta, "tesoreria", [{**DEUDA_TGR, "requerimientoJudicial": "2025-06-02"}])
    assert correos_enviados[-3][1].startswith("URGENTE · Nueva causa")


def test_responsables_se_cambian_por_variable(monkeypatch):
    monkeypatch.setenv("RESPONSABLES_TESORERIA", "Otra@Kickoff.cl")
    monkeypatch.setenv("ABOGADOS_KICKOFF", "general@kickoff.cl")
    assert tramite.responsables("tesoreria") == ["otra@kickoff.cl"]
    assert tramite.responsables("jpl") == ["general@kickoff.cl"]  # sin responsables propios: todos los abogados

def test_en_desarrollo_no_se_avisa_a_los_abogados_reales(monkeypatch):
    enviados = []
    monkeypatch.delenv("AVISAR_ABOGADOS", raising=False)
    monkeypatch.setattr(tramite.correo, "enviar", lambda *a, **k: enviados.append(a))
    tramite.avisar_abogados(CausaPrescripcion(id=1, categoria="tesoreria", documento="", plazo=HOY, plazo_motivo="x", urgente=False))
    assert enviados == []

def test_cliente_presenta_en_linea_la_solicitud_a_tesoreria(con_cuenta, correos_enviados):
    d = _diag(con_cuenta, "tesoreria", [DEUDA_TGR], destino="Regional Metropolitana")
    cid = d["causas"][0]["id"]
    assert con_cuenta.get(f"/api/prescripcion/causas/{cid}/texto").status_code == 422  # aún sin aprobar
    with sesion() as s:
        cz, x = s.get(CausaPrescripcion, cid), s.get(DiagnosticoPrescripcion, d["id"])
        for p in cz.pauta:
            tramite.marcar_pauta(cz, p["id"], True)
        tramite.aprobar(cz, x, HOY)
        assert cz.plazo == D("2026-11-15") and "en línea" in cz.plazo_motivo
    aviso = next(t for p, a, t in correos_enviados if a == "Tu solicitud está aprobada: preséntala en línea")
    assert tramite.TRAMITE_TGR in aviso and "nunca te la pedimos" in aviso
    causa = con_cuenta.get(f"/api/prescripcion/diagnosticos/{d['id']}").json()["causas"][0]
    assert causa["presentaTu"] and causa["tramiteUrl"] == "https://tgr.gob.cl/solicitar-prescripcion-administrativa/"
    texto = con_cuenta.get(f"/api/prescripcion/causas/{cid}/texto").json()["texto"]
    assert "artículo 197 bis" in texto and "PEDRO PÉREZ" in texto and "BORRADOR" not in texto
    pdf = con_cuenta.get(f"/api/prescripcion/causas/{cid}/escrito.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    # fechas malas: futura o muy antigua
    assert con_cuenta.post(f"/api/prescripcion/causas/{cid}/presentada", json={"fecha": "2026-11-09"}).status_code == 422
    assert con_cuenta.post(f"/api/prescripcion/causas/{cid}/presentada", json={"fecha": "2026-08-01"}).status_code == 422
    r = con_cuenta.post(f"/api/prescripcion/causas/{cid}/presentada", json={"fecha": "2026-11-08", "numero": "  SOL-123 "})
    assert r.status_code == 200, r.text
    c2 = r.json()
    assert c2["estado"] == "presentada" and c2["ingreso"] == "SOL-123" and not c2["presentaTu"]
    with sesion() as s:
        assert s.get(CausaPrescripcion, cid).plazo == D("2027-03-08")  # 120 días
    asuntos = [(p, a) for p, a, _ in correos_enviados]
    assert ("pedro@example.com", "Registramos tu solicitud") in asuntos
    assert ("tbenavente@kickoff.cl", f"Causa N° {cid}: el cliente presentó la solicitud en la TGR") in asuntos
    assert con_cuenta.post(f"/api/prescripcion/causas/{cid}/presentada", json={"fecha": "2026-11-08"}).status_code == 422  # ya presentada


def test_otros_escritos_los_presenta_el_abogado(con_cuenta, correos_enviados):
    d = _diag(con_cuenta, "jpl", [{"tipoMulta": "transito", "fechaInfraccion": "2022-03-01", "fechaAnotacion": "2022-06-15"}])
    cid = d["causas"][0]["id"]
    assert not d["causas"][0]["presentaTu"]
    r = con_cuenta.post(f"/api/prescripcion/causas/{cid}/presentada", json={"fecha": "2026-11-08"})
    assert r.status_code == 422 and "abogado" in r.json()["error"]

def test_tesoreria_mixta_abre_excepcion_y_una_solicitud_por_el_resto(con_cuenta, correos_enviados):
    sin_cobro = [{**DEUDA_TGR, "folio": "111"}, {"periodo": "2021-04", "tipoImpuesto": "IVA (F29)", "folio": "222",
                                                   "fechaVencimiento": "2021-05-20"}]
    cobrada = {"periodo": "2020-12", "tipoImpuesto": "IVA (F29)", "folio": "333", "fechaVencimiento": "2021-01-20",
               "requerimientoJudicial": "2025-06-02"}
    d = _diag(con_cuenta, "tesoreria", sin_cobro + [cobrada])
    assert [c["nombre"] for c in d["causas"]] == ["Excepción de prescripción ante Tesorería", "Solicitud de prescripción a Tesorería"]
    with sesion() as s:
        x = s.get(DiagnosticoPrescripcion, d["id"])
        rs = calculo_resultados(x)
        exc, sol = (s.get(CausaPrescripcion, c["id"]) for c in d["causas"])
        t_exc = " ".join(t for _, t in tramite.escrito_de(exc, x, rs, HOY)[1])
        t_sol = " ".join(t for _, t in tramite.escrito_de(sol, x, rs, HOY)[1])
    assert "folio 333" in t_exc and "folio 111" not in t_exc
    assert "folio 111" in t_sol and "folio 222" in t_sol and "folio 333" not in t_sol and "197 bis" in t_sol

def test_revision_procesal_de_los_escritos(con_cuenta, correos_enviados):
    # demanda: profesión u oficio del demandante (CPC art. 254 N° 2) y datos faltantes marcados [●]
    r = c.calcular_consumo(c.DeudaConsumo("ejecutivo", D("2020-03-31"), acreedor="Banco Uno"), HOY)
    _, b = escritos.armar(c.CONSUMO, PERSONA, [r], "", HOY)
    t = " ".join(x for _, x in b)
    assert "[● profesión u oficio]" in t and "RUT [● RUT]" in t and "artículo 254 N° 2" in t
    con_prof = escritos.Persona(**{**PERSONA.__dict__, "profesion": "comerciante"})
    assert "MARÍA JOSÉ NÚÑEZ SOTO, comerciante, cédula" in " ".join(x for _, x in escritos.armar(c.CONSUMO, con_prof, [r], "", HOY)[1])
    # la demanda contra el Fisco ya no afirma una representación sin verificar
    rt = c.calcular_tesoreria(c.DeudaFiscal("2021-03", "IVA (F29)", D("2021-04-20")), HOY)
    dem = " ".join(x for _, x in escritos.judicial_tesoreria(PERSONA, [rt], "Santiago", HOY))
    assert "Presidente del Consejo" not in dem and "[● abogado procurador fiscal" in dem
    # el borrador lleva la nota interna; la versión final no lleva ni la nota ni el aviso
    tipos = [tipo for tipo, _ in escritos.armar(c.TESORERIA, PERSONA, [rt], "", HOY)[1]]
    assert tipos[0] == "aviso" and tipos[-1] == "interno"
    _, bloques = escritos.armar(c.TESORERIA, PERSONA, [rt], "", HOY)
    final = _texto_pdf(documentos.pdf(bloques, "x", final=True))
    borrador = _texto_pdf(documentos.pdf(bloques, "x"))
    assert "BORRADOR" not in final and "POR CONFIRMAR" not in final and "Borrador KickoffIVA" not in final
    assert "BORRADOR PARA REVISIÓN" in borrador and "POR CONFIRMAR" in borrador and "art. 197 bis" in borrador
    assert "POR CONFIRMAR" not in tramite.texto_plano(bloques)


def test_el_cliente_adjunta_la_version_final(con_cuenta, correos_enviados):
    d = _diag(con_cuenta, "tesoreria", [DEUDA_TGR])
    cid = d["causas"][0]["id"]
    with sesion() as s:
        cz, x = s.get(CausaPrescripcion, cid), s.get(DiagnosticoPrescripcion, d["id"])
        for p in cz.pauta:
            tramite.marcar_pauta(cz, p["id"], True)
        tramite.aprobar(cz, x, HOY)
    t = _texto_pdf(con_cuenta.get(f"/api/prescripcion/causas/{cid}/escrito.pdf").content)
    assert "PEDRO PÉREZ" in t and "BORRADOR" not in t and "POR CONFIRMAR" not in t

def test_cliente_ve_hasta_cuando_responde_tesoreria(con_cuenta, correos_enviados):
    d = _diag(con_cuenta, "tesoreria", [DEUDA_TGR])
    cid = d["causas"][0]["id"]
    assert d["causas"][0]["esperaHasta"] is None
    with sesion() as s:
        cz, x = s.get(CausaPrescripcion, cid), s.get(DiagnosticoPrescripcion, d["id"])
        for p in cz.pauta:
            tramite.marcar_pauta(cz, p["id"], True)
        tramite.aprobar(cz, x, HOY)
    r = con_cuenta.post(f"/api/prescripcion/causas/{cid}/presentada", json={"fecha": "2026-11-08"}).json()
    assert r["esperaHasta"] == "2027-03-08"

# ---------------------------------------------------------------- 7. Todo dentro del sobre (cifrado total)

from app import sobre  # noqa: E402
from app.db import motor  # noqa: E402
from app.main import MENSAJE_CONFLICTO  # noqa: E402
from app.modelos import Auditoria  # noqa: E402

PAUSA = "Esta función está en pausa. Escríbenos por WhatsApp y te ayudamos."


def _crudo(tabla: str, donde: str, valor: int) -> list[dict]:
    """Las filas tal como están en la base, sin pasar por los modelos."""
    with sesion() as s:
        return [dict(f) for f in s.execute(text(f"SELECT * FROM {tabla} WHERE {donde} = :v ORDER BY id"), {"v": valor}).mappings()]


def test_flujo_completo_con_todos_los_campos_dentro_del_sobre(con_cuenta, abogado, correos_enviados):
    """Crear, observar, responder, aprobar, presentar y resultado por las rutas reales. En la base quedan en claro
    solo los vínculos, el estado del trámite y las marcas de tiempo; todo lo demás va dentro del sobre."""
    from sqlalchemy import inspect

    d = _diag(con_cuenta, "tesoreria", [DEUDA_TGR], destino="Regional Metropolitana")
    cid = d["causas"][0]["id"]
    assert abogado.post(f"/api/abogado/causas/{cid}/observar", json={"texto": "Envíanos tu certificado actualizado."}).status_code == 200
    assert con_cuenta.post(f"/api/prescripcion/causas/{cid}/responder", json={"texto": "Listo, va adjunto."}).status_code == 200
    for punto in abogado.get(f"/api/abogado/causas/{cid}").json()["pauta"]:
        assert abogado.put(f"/api/abogado/causas/{cid}/pauta", json={"item": punto["id"], "ok": True}).status_code == 200
    assert abogado.post(f"/api/abogado/causas/{cid}/aprobar").json()["estado"] == "aprobada"
    f = abogado.post(f"/api/abogado/causas/{cid}/presentar", json={"fecha": "2026-11-06", "ingreso": "TGR-7788"}).json()
    assert f["estado"] == "presentada" and f["plazo"] == "2027-03-06"
    assert abogado.post(f"/api/abogado/causas/{cid}/resultado", json={"acogida": False}).json()["estado"] == "rechazada"

    columnas = {tabla: {c["name"] for c in inspect(motor()).get_columns(tabla)}
                for tabla in ("diagnosticos_prescripcion", "causas_prescripcion")}
    assert columnas == {
        "diagnosticos_prescripcion": {"id", "usuario_id", "sello", "version", "datos_cifrados", "creado"},
        "causas_prescripcion": {"id", "diagnostico_id", "usuario_id", "estado", "sello", "version", "datos_cifrados",
                                "creada", "actualizada"}}
    diagnostico = _crudo("diagnosticos_prescripcion", "id", d["id"])
    causas = _crudo("causas_prescripcion", "diagnostico_id", d["id"])
    assert len(diagnostico) == 1 and [c["estado"] for c in causas] == ["rechazada", "por_revisar"]
    for fila in diagnostico + causas:
        assert sobre.FORMATO_SOBRE.fullmatch(fila["datos_cifrados"]) and sobre.FORMATO_SELLO.fullmatch(fila["sello"])
    # nada del contenido se lee en la base (las marcas de tiempo técnicas quedan fuera de la búsqueda)
    visible = repr([{k: v for k, v in fila.items() if k not in ("creado", "creada", "actualizada")}
                    for fila in diagnostico + causas])
    for marca in ("tesoreria", "Pedro", "12.345.678", "pedro@example.com", "998877", "2021-03", "Regional", "Envíanos",
                  "Listo, va", "TGR-7788", "2026-11-06", "judicial", "Tesorería rechazó", "identidad", "Rechazada",
                  "sistema", "abogado", "cliente"):
        assert marca not in visible, marca

    # y adentro está todo, completo
    primera, demanda = _causas_de(d["id"])
    assert set(primera["datos"]) == {"categoria", "documento", "plazo", "plazo_motivo", "urgente", "pauta", "historial",
                                     "presentada", "observaciones", "respuestas", "ingreso"}
    assert (primera["datos"]["categoria"], primera["datos"]["documento"], primera["datos"]["presentada"],
            primera["datos"]["ingreso"], primera["datos"]["plazo"], primera["datos"]["urgente"]) == \
        ("tesoreria", "", "2026-11-06", "TGR-7788", None, False)
    assert primera["datos"]["observaciones"][0]["texto"] == "Envíanos tu certificado actualizado."
    assert primera["datos"]["respuestas"][0]["texto"] == "Listo, va adjunto."
    assert all(punto["ok"] for punto in primera["datos"]["pauta"])
    assert [e["actor"] for e in primera["datos"]["historial"]] == ["sistema", "abogado", "cliente", "abogado", "abogado", "abogado"]
    assert (demanda["datos"]["documento"], demanda["datos"]["categoria"], demanda["datos"]["plazo"]) == ("judicial", "tesoreria", "2026-11-13")
    with sesion() as s:
        x = s.get(DiagnosticoPrescripcion, d["id"])
        abierto = x.abrir()
        assert set(abierto) == {"categoria", "deudas", "persona", "destino", "juzgado", "total", "prescritas"}
        assert (x.categoria, x.total, x.prescritas) == ("tesoreria", 1, 1) and abierto["persona"]["rut"] == "12.345.678-5"
    # lo que ven el cliente y el abogado sigue saliendo del sobre
    mio = con_cuenta.get("/api/prescripcion/diagnosticos").json()["diagnosticos"][0]
    assert (mio["categoria"], mio["total"], mio["prescritas"]) == ("tesoreria", 1, 1)
    assert [(c["estado"], c["ingreso"], c["presentada"]) for c in mio["causas"]] == [("rechazada", "TGR-7788", "2026-11-06"),
                                                                                    ("por_revisar", "", None)]


def test_ninguna_consulta_usa_un_campo_del_sobre():
    """Los campos del sobre no son columnas: cualquier uso en una consulta lanza TypeError."""
    for campo in ("categoria", "documento", "plazo", "plazo_motivo", "urgente", "pauta", "historial", "presentada"):
        with pytest.raises(TypeError, match="no se puede usar en SQL"):
            select(CausaPrescripcion).where(getattr(CausaPrescripcion, campo) == "x")
        with pytest.raises(TypeError, match="no se puede usar en SQL"):
            select(CausaPrescripcion).order_by(getattr(CausaPrescripcion, campo))
    for campo in ("categoria", "total", "prescritas"):
        with pytest.raises(TypeError, match="no se puede usar en SQL"):
            select(DiagnosticoPrescripcion).where(getattr(DiagnosticoPrescripcion, campo) == 1)


def test_datos_y_guardar_datos_solo_tocan_sus_cuatro_claves(con_cuenta, correos_enviados):
    assert tramite.CLAVES_DATOS == ("observaciones", "respuestas", "ingreso", "correo_destino")
    d = _diag(con_cuenta, "tesoreria", [DEUDA_TGR])
    cid = d["causas"][0]["id"]
    nota = [{"fecha": "2026-11-08", "texto": "Falta el certificado."}]
    with sesion() as s:
        c = s.get(CausaPrescripcion, cid)
        antes = c.abrir()
        assert tramite.datos(c) == {} and set(antes) == {"categoria", "documento", "plazo", "plazo_motivo", "urgente",
                                                         "pauta", "historial"}
        tramite.guardar_datos(c, {"ingreso": "N-1", "observaciones": nota})
        tramite.guardar_datos(c, {"correo_destino": "cobro@example.com"})  # una clave no borra las otras tres
        assert tramite.datos(c) == {"ingreso": "N-1", "observaciones": nota, "correo_destino": "cobro@example.com"}
        # cualquier otra clave se rechaza completa: los campos de la causa no se cambian por aquí
        for malo in ({"plazo": "2030-01-01"}, {"ingreso": "N-2", "urgente": True}, {"pauta": []}, {"estado": "aprobada"}):
            with pytest.raises(ValueError, match="guardar_datos solo admite"):
                tramite.guardar_datos(c, malo)
    with sesion() as s:
        c = s.get(CausaPrescripcion, cid)
        despues, version = c.abrir(), c.version
        assert {k: v for k, v in despues.items() if k not in tramite.CLAVES_DATOS} == antes  # lo demás, intacto
        assert tramite.datos(c) == {"ingreso": "N-1", "observaciones": nota, "correo_destino": "cobro@example.com"}
        # lo que entrega datos() es una copia: cambiarla no cambia la causa ni la deja marcada para guardar
        copia = tramite.datos(c)
        copia["ingreso"] = "otro"
        copia["observaciones"].append({"fecha": "2026-11-09", "texto": "de más"})
    with sesion() as s:
        c = s.get(CausaPrescripcion, cid)
        assert c.version == version and c.abrir() == despues


def test_auditoria_de_prescripcion_solo_numeros_internos_y_estado(con_cuenta, abogado, correos_enviados):
    with sesion() as s:
        ultimo = s.scalar(select(Auditoria.id).order_by(Auditoria.id.desc()).limit(1)) or 0
    d = _diag(con_cuenta, "tesoreria", [DEUDA_TGR])
    cid = d["causas"][0]["id"]
    abogado.put(f"/api/abogado/causas/{cid}/pauta", json={"item": "identidad", "ok": True})
    abogado.post(f"/api/abogado/causas/{cid}/observar", json={"texto": "Envíanos tu certificado actualizado."})
    assert abogado.get(f"/api/abogado/causas/{cid}/escrito.pdf").status_code == 200
    with sesion() as s:
        nuevos = [(a.evento, a.actor, a.detalle) for a in s.scalars(select(Auditoria).where(Auditoria.id > ultimo).order_by(Auditoria.id))
                  if a.evento.startswith(("prescripcion_", "abogado_"))]
    assert nuevos == [("prescripcion_diagnostico", "titular", {"id": d["id"]}),  # sin el tipo de deuda
                      ("abogado_pauta", "abogado", {"causa": cid, "estado": "por_revisar"}),
                      ("abogado_observar", "abogado", {"causa": cid, "estado": "observada"}),
                      ("abogado_descargar", "abogado", {"causa": cid, "estado": "observada"})]
    for evento, _, detalle in nuevos:  # cada detalle pasa el validador único de P0
        assert seguridad.detalle_auditoria(evento, **detalle) == detalle
    with pytest.raises(ValueError):
        seguridad.detalle_auditoria("prescripcion_diagnostico", id=d["id"], categoria="tesoreria")


def test_leer_no_escribe_ni_vuelve_a_sellar(con_cuenta, abogado, correos_enviados):
    """Las pantallas del cliente y del abogado leen la pauta y el historial (listas del sobre) solo para mostrarlos:
    ninguna lectura cambia la versión, el sobre ni la marca de actualización de la causa o del diagnóstico."""
    d, cid = _causa_observada(con_cuenta, abogado)
    antes = (_crudo("causas_prescripcion", "diagnostico_id", d["id"]), _crudo("diagnosticos_prescripcion", "id", d["id"]))
    assert con_cuenta.get("/api/prescripcion/diagnosticos").status_code == 200
    assert con_cuenta.get(f"/api/prescripcion/diagnosticos/{d['id']}").json()["causas"][0]["historial"]
    assert con_cuenta.get(f"/api/prescripcion/diagnosticos/{d['id']}/escrito.pdf").status_code == 200
    assert abogado.get("/api/abogado/causas").json()["causas"]
    assert abogado.get("/api/abogado/causas?filtro=observada").json()["causas"]
    ficha = abogado.get(f"/api/abogado/causas/{cid}").json()
    assert ficha["pauta"] and ficha["historial"] and ficha["observaciones"]
    assert (_crudo("causas_prescripcion", "diagnostico_id", d["id"]), _crudo("diagnosticos_prescripcion", "id", d["id"])) == antes


# ---------------------------------------------------------------- 8. Dos personas sobre la misma causa (409)

def _causa_observada(con_cuenta, abogado) -> tuple[dict, int]:
    d = _diag(con_cuenta, "tesoreria", [DEUDA_TGR])
    cid = d["causas"][0]["id"]
    r = abogado.post(f"/api/abogado/causas/{cid}/observar", json={"texto": "Envíanos tu certificado actualizado."})
    assert r.status_code == 200 and r.json()["estado"] == "observada"
    return d, cid


def test_abogado_marca_la_pauta_y_el_cliente_responde_sobre_la_misma_lectura_el_segundo_recibe_409(
        con_cuenta, abogado, correos_enviados, monkeypatch):
    """El cliente ya leyó la causa; antes de que guarde, el abogado marca un punto de la pauta y confirma. Los dos
    partieron de la misma versión: el cliente, que guarda segundo, recibe 409 y no pisa la marca del abogado. Al
    reintentar entra su respuesta y la marca sigue ahí."""
    d, cid = _causa_observada(con_cuenta, abogado)
    (antes,) = _causas_de(d["id"])
    original, en_medio = tramite.datos, []

    def datos_con_el_abogado_en_medio(c):
        if not en_medio:  # dentro de la solicitud del cliente, con la causa ya leída
            en_medio.append(None)
            en_medio[0] = abogado.put(f"/api/abogado/causas/{cid}/pauta", json={"item": "identidad", "ok": True})
        return original(c)

    monkeypatch.setattr(tramite, "datos", datos_con_el_abogado_en_medio)
    r = con_cuenta.post(f"/api/prescripcion/causas/{cid}/responder", json={"texto": "Aquí va el certificado."})
    assert en_medio[0].status_code == 200  # el primero en guardar
    assert r.status_code == 409 and r.json() == {"error": MENSAJE_CONFLICTO}  # el segundo
    (causa,) = _causas_de(d["id"])
    assert causa["estado"] == "observada" and causa["version"] == antes["version"] + 1
    assert {punto["id"]: punto["ok"] for punto in causa["datos"]["pauta"]}["identidad"] is True  # lo del abogado quedó
    assert "respuestas" not in causa["datos"] and causa["datos"]["observaciones"] == antes["datos"]["observaciones"]
    assert causa["datos"]["historial"] == antes["datos"]["historial"]
    # nada se perdió: el cliente vuelve a enviar y ahora están las dos cosas
    r = con_cuenta.post(f"/api/prescripcion/causas/{cid}/responder", json={"texto": "Aquí va el certificado."})
    assert r.status_code == 200 and r.json()["estado"] == "por_revisar"
    (causa,) = _causas_de(d["id"])
    assert causa["estado"] == "por_revisar" and causa["version"] == antes["version"] + 2
    assert [x["texto"] for x in causa["datos"]["respuestas"]] == ["Aquí va el certificado."]
    assert {punto["id"]: punto["ok"] for punto in causa["datos"]["pauta"]}["identidad"] is True
    assert causa["datos"]["observaciones"] == antes["datos"]["observaciones"]


def test_cliente_responde_y_el_abogado_marca_la_pauta_sobre_la_misma_lectura_el_segundo_recibe_409(
        con_cuenta, abogado, correos_enviados, monkeypatch):
    """El caso inverso: el abogado ya leyó la causa y, antes de que guarde, el cliente responde y confirma."""
    d, cid = _causa_observada(con_cuenta, abogado)
    (antes,) = _causas_de(d["id"])
    original, en_medio = tramite.marcar_pauta, []

    def marcar_con_el_cliente_en_medio(c, item, ok):
        if not en_medio:
            en_medio.append(None)
            en_medio[0] = con_cuenta.post(f"/api/prescripcion/causas/{cid}/responder", json={"texto": "Aquí va el certificado."})
        return original(c, item, ok)

    def auditadas():
        with sesion() as s:
            return len(list(s.scalars(select(Auditoria.id).where(Auditoria.evento == "abogado_pauta"))))

    monkeypatch.setattr(tramite, "marcar_pauta", marcar_con_el_cliente_en_medio)
    n = auditadas()
    r = abogado.put(f"/api/abogado/causas/{cid}/pauta", json={"item": "identidad", "ok": True})
    assert en_medio[0].status_code == 200 and r.status_code == 409 and r.json() == {"error": MENSAJE_CONFLICTO}
    assert auditadas() == n  # lo que no se guardó tampoco quedó en la auditoría
    (causa,) = _causas_de(d["id"])
    assert causa["estado"] == "por_revisar" and causa["version"] == antes["version"] + 1  # lo del cliente quedó
    assert [x["texto"] for x in causa["datos"]["respuestas"]] == ["Aquí va el certificado."]
    assert {punto["id"]: punto["ok"] for punto in causa["datos"]["pauta"]}["identidad"] is False
    # el abogado repite la marca sobre la causa ya actualizada: entra, y la respuesta del cliente sigue ahí
    r = abogado.put(f"/api/abogado/causas/{cid}/pauta", json={"item": "identidad", "ok": True})
    assert r.status_code == 200 and r.json()["respuestas"][0]["texto"] == "Aquí va el certificado."
    (causa,) = _causas_de(d["id"])
    assert {punto["id"]: punto["ok"] for punto in causa["datos"]["pauta"]}["identidad"] is True
    assert [x["texto"] for x in causa["datos"]["respuestas"]] == ["Aquí va el certificado."] and auditadas() == n + 1


def test_un_cambio_que_choca_no_envia_correos(con_cuenta, abogado, correos_enviados, monkeypatch):
    """Los correos de una transición salen después de confirmarla: si choca (409), el cliente no recibe el aviso de
    algo que no quedó guardado."""
    d = _diag(con_cuenta, "tesoreria", [DEUDA_TGR])
    cid = d["causas"][0]["id"]
    original, en_medio = tramite.observar, []

    def observar_con_otro_en_medio(c, x, texto, h):
        if not en_medio:
            en_medio.append(None)
            _cambio_simultaneo(cid, "Otro abogado dejó una nota")
        return original(c, x, texto, h)

    monkeypatch.setattr(tramite, "observar", observar_con_otro_en_medio)
    antes = len(correos_enviados)
    r = abogado.post(f"/api/abogado/causas/{cid}/observar", json={"texto": "Envíanos tu certificado actualizado."})
    assert r.status_code == 409 and len(correos_enviados) == antes
    (causa,) = _causas_de(d["id"])
    assert causa["estado"] == "por_revisar" and "observaciones" not in causa["datos"]
    assert causa["datos"]["historial"][-1]["evento"] == "Otro abogado dejó una nota"
    r = abogado.post(f"/api/abogado/causas/{cid}/observar", json={"texto": "Envíanos tu certificado actualizado."})
    assert r.status_code == 200 and [a for _, a, _ in correos_enviados[antes:]] == ["El abogado necesita algo para tu caso"]


def test_la_carta_no_sale_si_la_causa_cambio_entretanto(con_cuenta, abogado, correos_enviados, monkeypatch):
    d = _diag(con_cuenta, "autopista", [{"tipoAutopista": "peaje", "fechaVencimiento": "2020-06-10", "concesionaria": "Autopista Uno"}],
              destino="Cobranzas X")
    cid = d["causas"][0]["id"]
    for punto in abogado.get(f"/api/abogado/causas/{cid}").json()["pauta"]:
        abogado.put(f"/api/abogado/causas/{cid}/pauta", json={"item": punto["id"], "ok": True})
    assert abogado.post(f"/api/abogado/causas/{cid}/aprobar").json()["estado"] == "aprobada"
    original, en_medio = tramite.escrito_de, []

    def escrito_con_otro_en_medio(c, x, rs, h):
        if not en_medio:
            en_medio.append(None)
            _cambio_simultaneo(cid, "Otro abogado dejó una nota")
        return original(c, x, rs, h)

    monkeypatch.setattr(tramite, "escrito_de", escrito_con_otro_en_medio)
    antes = len(correos_enviados)
    r = abogado.post(f"/api/abogado/causas/{cid}/enviar-carta", json={"correo": "cobro@cobranzasx.cl"})
    assert r.status_code == 409 and len(correos_enviados) == antes  # ni la carta ni el aviso al cliente
    (causa,) = _causas_de(d["id"])
    assert causa["estado"] == "aprobada" and "correo_destino" not in causa["datos"]
    r = abogado.post(f"/api/abogado/causas/{cid}/enviar-carta", json={"correo": "cobro@cobranzasx.cl"})
    assert r.status_code == 200 and r.json()["estado"] == "presentada"
    assert [p for p, _, _ in correos_enviados[antes:]] == ["cobro@cobranzasx.cl", "pedro@example.com"]


def test_si_el_correo_de_la_carta_falla_la_causa_sigue_aprobada(con_cuenta, abogado, correos_enviados, monkeypatch):
    d = _diag(con_cuenta, "autopista", [{"tipoAutopista": "peaje", "fechaVencimiento": "2020-06-10", "concesionaria": "Autopista Uno"}],
              destino="Cobranzas X")
    cid = d["causas"][0]["id"]
    for punto in abogado.get(f"/api/abogado/causas/{cid}").json()["pauta"]:
        abogado.put(f"/api/abogado/causas/{cid}/pauta", json={"item": punto["id"], "ok": True})
    abogado.post(f"/api/abogado/causas/{cid}/aprobar")
    (antes,) = _causas_de(d["id"])
    enviados = len(correos_enviados)

    def caido(para, asunto, texto, remitente=None):
        raise tramite.correo.CorreoNoEnviado("caído")

    with monkeypatch.context() as m:
        m.setattr(tramite.correo, "enviar", caido)
        r = abogado.post(f"/api/abogado/causas/{cid}/enviar-carta", json={"correo": "cobro@cobranzasx.cl"})
    assert r.status_code == 502 and "No se pudo enviar el correo" in r.json()["error"]
    assert _causas_de(d["id"]) == [antes] and len(correos_enviados) == enviados  # nada guardado, ningún aviso


# ---------------------------------------------------------------- 9. Interruptor CARGAS_CLIENTE, grupo «prescripcion»

def _cargas(monkeypatch, encendidas):
    """La aplicación consulta el interruptor en cada solicitud: basta cambiar la configuración que ve app.seguridad."""
    monkeypatch.setattr(seguridad, "config", dataclasses.replace(seguridad.config, cargas_cliente=frozenset(encendidas)))


def _rutas_de_la_aplicacion():
    from fastapi.routing import APIRoute

    from app.main import app

    def rutas(contenedor):
        for r in getattr(contenedor, "routes", []):
            if isinstance(r, APIRoute):
                yield r
            elif hasattr(r, "original_router"):  # routers incluidos con include_router
                yield from rutas(r.original_router)
            else:
                yield from rutas(r)

    todas = list(rutas(app))
    assert len(todas) > 60  # se recorrieron de verdad las rutas de la aplicación
    return {(m, r.path): {dep.call for dep in r.dependant.dependencies} for r in todas for m in r.methods}


def test_toda_ruta_de_prescripcion_que_recibe_datos_del_cliente_esta_bajo_el_interruptor():
    """Si mañana se agrega otra ruta que escribe en /api/prescripcion/, esta prueba obliga a decidir su grupo."""
    rutas = {clave: deps for clave, deps in _rutas_de_la_aplicacion().items() if clave[1].startswith("/api/prescripcion/")}
    con_grupo = {clave for clave, deps in rutas.items() if seguridad.exigir_carga("prescripcion") in deps}
    assert con_grupo == {("POST", "/api/prescripcion/calcular"), ("POST", "/api/prescripcion/diagnosticos"),
                         ("POST", "/api/prescripcion/causas/{causa_id}/responder"),
                         ("POST", "/api/prescripcion/causas/{causa_id}/presentada")}
    assert all(seguridad.exigir_origen in rutas[clave] for clave in con_grupo)
    # las demás que no son de lectura: el certificado (su propio grupo, apagado por omisión) y borrar lo propio
    escriben = {clave for clave in rutas if clave[0] not in ("GET", "HEAD", "OPTIONS")}
    assert escriben - con_grupo == {("POST", "/api/prescripcion/certificado"),
                                    ("DELETE", "/api/prescripcion/diagnosticos/{diagnostico_id}")}
    assert seguridad.exigir_carga("certificado") in rutas[("POST", "/api/prescripcion/certificado")]
    assert seguridad.exigir_carga("prescripcion") not in rutas[("POST", "/api/prescripcion/certificado")]
    # la bandeja es del abogado de Kickoff, no una carga del cliente: no pasa por el interruptor
    de_carga = {seguridad.exigir_carga(g) for g in seguridad.MENSAJES_CARGA}
    bandeja = {clave: deps for clave, deps in _rutas_de_la_aplicacion().items() if clave[1].startswith("/api/abogado/")}
    assert len(bandeja) >= 10 and not any(deps & de_carga for deps in bandeja.values())


def test_el_grupo_prescripcion_esta_encendido_por_omision(monkeypatch):
    from app.config import Config

    monkeypatch.delenv("CARGAS_CLIENTE", raising=False)
    assert "prescripcion" in Config().cargas_cliente
    monkeypatch.setenv("CARGAS_CLIENTE", "")
    assert Config().cargas_cliente == frozenset()
    assert seguridad.MENSAJES_CARGA["prescripcion"] == PAUSA


def test_con_el_grupo_prescripcion_apagado_las_cargas_responden_403_y_no_procesan_nada(con_cuenta, abogado, correos_enviados,
                                                                                       monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app
    from app.rutas import prescripcion as rutas

    seguridad._cupo_carga_rechazada.reiniciar()
    # con el grupo encendido: un caso con una pregunta del abogado pendiente y otro aprobado, listo para presentar
    d, cid = _causa_observada(con_cuenta, abogado)
    d2 = _diag(con_cuenta, "tesoreria", [DEUDA_TGR])
    cid2 = d2["causas"][0]["id"]
    with sesion() as s:
        c, x = s.get(CausaPrescripcion, cid2), s.get(DiagnosticoPrescripcion, d2["id"])
        for punto in c.pauta:
            tramite.marcar_pauta(c, punto["id"], True)
        tramite.aprobar(c, x, HOY)
    nuevo = {"categoria": "tesoreria", "deudas": [DEUDA_TGR], "persona": {"nombre": "Pedro Pérez", "rut": "12.345.678-5",
                                                                            "correo": "pedro@example.com"}}

    def las_cuatro(c):
        return {"calcular": c.post("/api/prescripcion/calcular", json={"categoria": "tesoreria", "deudas": [DEUDA_TGR]}),
                "diagnosticos": c.post("/api/prescripcion/diagnosticos", json=nuevo),
                "responder": c.post(f"/api/prescripcion/causas/{cid}/responder", json={"texto": "Aquí va el certificado."}),
                "presentada": c.post(f"/api/prescripcion/causas/{cid2}/presentada", json={"fecha": "2026-11-08", "numero": "S-1"})}

    def estado():
        with sesion() as s:
            rechazos = [a.detalle for a in s.scalars(select(Auditoria).where(Auditoria.evento == "carga_rechazada"))]
            diagnosticos = len(list(s.scalars(select(DiagnosticoPrescripcion.id))))
        return _causas_de(d["id"]), _causas_de(d2["id"]), diagnosticos, len(correos_enviados), len(rechazos), rechazos[-4:]

    antes = estado()
    _cargas(monkeypatch, {"rcv", "certificado", "asientos", "remuneraciones"})  # todos menos «prescripcion»

    def prohibido(*a, **k):
        raise AssertionError("con el grupo «prescripcion» apagado no se debe calcular, guardar ni avisar")

    with monkeypatch.context() as m:
        for nombre in ("calcular", "_persona", "_causa_cliente"):
            m.setattr(rutas, nombre, prohibido)
        for nombre in ("crear_causas", "presentar", "guardar_datos", "datos", "avisar_cliente", "a_abogados"):
            m.setattr(tramite, nombre, prohibido)
        for nombre, r in las_cuatro(con_cuenta).items():
            assert r.status_code == 403 and r.json() == {"error": PAUSA}, (nombre, r.status_code, r.text)
        # también sin sesión: el interruptor va antes de pedir la cuenta
        anonimo = TestClient(app, headers={"Origin": "http://testserver"})
        for nombre, r in las_cuatro(anonimo).items():
            assert r.status_code == 403 and r.json() == {"error": PAUSA}, (nombre, r.status_code)
    despues = estado()
    assert despues[:4] == antes[:4]  # ni causas, ni diagnósticos, ni correos
    # cada rechazo dejó su evento, con solo el grupo
    assert despues[4] == antes[4] + 8 and despues[5] == [{"grupo": "prescripcion"}] * 4

    # leer, descargar y borrar lo propio no son cargas: siguen atendiendo con el grupo apagado
    assert [x["id"] for x in con_cuenta.get("/api/prescripcion/diagnosticos").json()["diagnosticos"]][:2] == [d2["id"], d["id"]]
    assert con_cuenta.get(f"/api/prescripcion/diagnosticos/{d['id']}").json()["causas"][0]["pide"].startswith("Envíanos")
    assert "artículo 197 bis" in con_cuenta.get(f"/api/prescripcion/causas/{cid2}/texto").json()["texto"]
    assert con_cuenta.get(f"/api/prescripcion/causas/{cid2}/escrito.pdf").content.startswith(b"%PDF")
    assert con_cuenta.get(f"/api/prescripcion/diagnosticos/{d['id']}/escrito.pdf").status_code == 200
    # el abogado de Kickoff sigue trabajando su bandeja
    assert abogado.get("/api/abogado/causas").status_code == 200
    assert abogado.put(f"/api/abogado/causas/{cid}/pauta", json={"item": "identidad", "ok": True}).status_code == 200
    # el certificado es otro grupo: aquí está encendido y sigue leyendo
    pdf = documentos.pdf([("p", "F29 03-2021 folio 123456 vence 20-04-2021 $150.000")])
    assert con_cuenta.post("/api/prescripcion/certificado", files={"archivo": ("cert.pdf", pdf, "application/pdf")}).status_code == 200

    # encendido de nuevo, las cuatro funcionan como siempre
    _cargas(monkeypatch, {"prescripcion"})
    respuestas = las_cuatro(con_cuenta)
    assert {n: r.status_code for n, r in respuestas.items()} == {"calcular": 200, "diagnosticos": 201, "responder": 200, "presentada": 200}
    assert respuestas["responder"].json()["estado"] == "por_revisar" and respuestas["presentada"].json()["ingreso"] == "S-1"
    # y borrar también con el grupo apagado
    _cargas(monkeypatch, set())
    assert con_cuenta.delete(f"/api/prescripcion/diagnosticos/{respuestas['diagnosticos'].json()['id']}").status_code == 200


def test_la_pantalla_avisa_la_pausa_y_no_ofrece_el_formulario_con_el_grupo_apagado(cliente, monkeypatch):
    # decisión del dueño 03-12-2026: fuera de la primera versión. Antes, con el grupo encendido la pantalla traía los 4
    # botones data-presc y con el grupo apagado el aviso de pausa (id="pr-pausa") y el resto de la sección; hoy la sección
    # «¿Tu deuda ya prescribió?» no está en Mi IVA con ningún grupo (las rutas de la API siguen bajo su grupo)
    html = cliente.get("/mi-iva").text  # la batería corre con todos los grupos encendidos
    assert "data-presc=" not in html and 'id="pr-pausa"' not in html and PAUSA not in html
    _cargas(monkeypatch, {"remuneraciones"})
    html = cliente.get("/mi-iva").text
    assert 'id="pr-pausa"' not in html and PAUSA not in html and "data-presc=" not in html and "¿Qué deuda quieres revisar?" not in html
    for elemento in ("prescripcion", "f-presc", "pr-deudas", "b-pr-otra", "err-presc", "pr-resultado", "f-pr-escrito",
                     "pr-descargas", "pr-mios", "pr-lista"):
        assert f'id="{elemento}"' not in html, elemento
    _cargas(monkeypatch, {"prescripcion"})
    html = cliente.get("/mi-iva").text
    assert "data-presc=" not in html and 'id="pr-pausa"' not in html and "pr-cert" not in html


ARNES_PAUSA = r"""
// Ejecuta static/js/prescripcion.js con un documento de mentira que no trae los botones del paso 1 (grupo
// «prescripcion» apagado) y comprueba que el guion carga entero y pide «Mis casos».
const fs = require('fs'), vm = require('vm');
const [ruta, modo] = process.argv.slice(2);
const oyentes = [], pedidos = [];
function falso(nombre, inicial = {}) {
  const props = Object.assign({ dataset: {}, children: [], hidden: true, textContent: '' }, inicial);
  return new Proxy(function () {}, {
    get(_, k) {
      if (k in props) return props[k];
      if (k === Symbol.iterator) return function* () {};
      if (k === Symbol.toPrimitive) return () => '';
      if (k === 'then') return undefined;
      if (k === 'addEventListener') return (tipo, fn) => { oyentes.push({ nombre, tipo, fn }); };
      if (k === 'querySelectorAll') return () => [];
      return (props[k] = falso(nombre + '.' + String(k)));
    },
    set(_, k, v) { props[k] = v; return true; },
    apply() { return falso(nombre + '()'); },
  });
}
const porId = {};
const tipos = modo === 'pausa' ? [] : ['tesoreria', 'jpl', 'consumo', 'autopista'].map(t => falso('tipo:' + t, { dataset: { presc: t } }));
const document = falso('document', {
  getElementById: id => (porId[id] = porId[id] || falso('#' + id)),
  querySelectorAll: sel => sel === '[data-presc]' ? tipos : [],
  createElement: tag => falso('<' + tag + '>'),
});
const window = falso('window', { KickoffValidar: falso('validar', { sesion: () => { pedidos.push('sesion'); return Promise.resolve(null); } }) });
for (const [k, v] of Object.entries({ window, document, location: falso('location'), history: falso('history'),
  navigator: falso('navigator'), localStorage: falso('localStorage'), sessionStorage: falso('sessionStorage'),
  fetch: falso('fetch'), FormData: falso('FormData') })) globalThis[k] = v;
const salida = { modo, error: null };
try {
  vm.runInThisContext(fs.readFileSync(ruta, 'utf8'), { filename: ruta });
  salida.oyentesDeTipo = oyentes.filter(o => o.nombre.startsWith('tipo:')).length;
  salida.oyenteDeCalcular = oyentes.some(o => o.nombre === '#f-presc' && o.tipo === 'submit');
  salida.pidioMisCasos = pedidos.includes('sesion');
} catch (e) { salida.error = String(e); }
console.log(JSON.stringify(salida));
"""


def test_el_guion_de_prescripcion_carga_entero_sin_los_botones_del_paso_1():
    """Con el grupo apagado la pantalla no dibuja los botones «¿Qué deuda quieres revisar?». Se ejecuta el guion de
    verdad (con node): tiene que cargar completo, sin error, y seguir pidiendo «Mis casos»."""
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("node no está instalado: el guion de la pantalla no se puede ejecutar aquí")
    guion = Path(__file__).resolve().parent.parent / "static" / "js" / "prescripcion.js"
    for modo, tipos in (("pausa", 0), ("normal", 4)):
        r = subprocess.run([node, "-", str(guion), modo], input=ARNES_PAUSA, capture_output=True, text=True, encoding="utf-8",
                           timeout=60)
        assert r.returncode == 0, r.stderr[-800:]
        assert json.loads(r.stdout.strip().splitlines()[-1]) == {
            "modo": modo, "error": None, "oyentesDeTipo": tipos, "oyenteDeCalcular": True, "pidioMisCasos": True}
