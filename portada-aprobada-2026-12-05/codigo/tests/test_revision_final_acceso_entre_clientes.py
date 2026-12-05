"""Revisión i-final, punto 1 (acceso entre clientes). Dos cuentas por HTTP: la cuenta B intenta leer, cambiar o borrar
lo de la cuenta A cambiando cada identificador que aceptan las rutas (empresa, documento, trabajador, mes,
diagnóstico, causa). No es un hallazgo: es la evidencia de «revisado y correcto». Debe pasar.

Corre con el conftest del repositorio (copiar a tests/).
"""

import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.db import sesion
from app.miva import carga, cuentas
from app.miva.rcv import Linea
from app.modelos import Documento, RemuneracionMes, Trabajador
from app.prescripcion import tramite
from app.prescripcion.modelo import CausaPrescripcion, DiagnosticoPrescripcion
from app.remuneraciones import parametros

OCT = "2026-10"
HOY = date(2026, 11, 8)
DEUDA_TGR = {"periodo": "2021-03", "tipoImpuesto": "IVA (F29)", "folio": "998877", "fechaVencimiento": "2021-04-20"}
MES = {"dias": 30, "horas_extra": 0, "bonos": 0, "otros_no_imponibles": 0, "anticipo": 0, "ausencia": "",
       "ausencia_desde": "", "ausencia_hasta": "", "rima": 0}


def _ficha(rut, nombre):
    return {"rut": rut, "nombres": nombre, "apellido_paterno": "Prueba", "apellido_materno": "", "sexo": "F",
            "nacionalidad": "0", "fecha_ingreso": "2024-03-01", "fecha_termino": "", "contrato": "indefinido",
            "tipo_trabajador": "0", "afp": "05", "salud": "07", "jornada": "1", "horas_semanales": 42,
            "sueldo_base": 800_000, "gratificacion": "legal", "colacion": 0, "movilizacion": 0,
            "cargas_simples": 0, "cargas_maternales": 0, "cargas_invalidas": 0, "tramo": ""}


@pytest.fixture(scope="module", autouse=True)
def indicadores():
    with sesion() as s:
        parametros.cargar_archivo(s)


@pytest.fixture()
def dos(monkeypatch):
    from app.main import app
    from app.rutas import miva as rutas_miva
    from app.rutas import prescripcion as rutas_presc
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    monkeypatch.setattr(rutas_presc, "hoy", lambda: HOY)
    monkeypatch.setattr(tramite, "hoy", lambda: HOY)
    monkeypatch.setattr(tramite.correo, "enviar", lambda *a, **k: None)
    rutas_miva._limite_registro._marcas.clear()
    rutas_presc._limite._marcas.clear()
    clientes = []
    for nombre in ("Ana Uno", "Beto Dos"):
        c = TestClient(app, headers={"Origin": "http://testserver"})
        r = c.post("/api/auth/register", json={
            "nombre": nombre, "email": f"x-{uuid.uuid4().hex[:8]}@example.com", "password": "clave-segura-1",
            "consentimiento": {"terminos": True},
            # LA MISMA empresa (mismo RUT) en las dos cuentas: el sistema lo permite
            "empresa": {"nombre": "Pyme Compartida", "rut": "76.086.428-5"}})
        assert r.status_code == 201, r.text
        clientes.append(c)
    return clientes


def test_la_cuenta_b_no_alcanza_nada_de_la_cuenta_a(dos):
    a, b = dos
    ea = a.get("/api/empresa").json()["id"]
    eb = b.get("/api/empresa").json()["id"]
    assert ea != eb
    # --- datos de A
    with sesion() as s:
        carga.cargar(s, ea, OCT, "compras", [Linea(33, "101", date(2026, 10, 5), "76.111.111-6", "Proveedor A",
                                                    0, 100_000, 19_000, 119_000)], origen="sii")
        doc_a = s.scalar(select(Documento.id).where(Documento.empresa_id == ea))
    t_a = a.post("/api/remuneraciones/trabajadores", json=_ficha("12.345.678-5", "Ana")).json()["id"]
    assert a.put(f"/api/remuneraciones/mes?periodo={OCT}", json={"items": [dict(MES, trabajador_id=t_a)]}).status_code == 200
    diag = a.post("/api/prescripcion/diagnosticos", json={
        "categoria": "tesoreria", "deudas": [DEUDA_TGR],
        "persona": {"nombre": "Ana Uno Prueba", "rut": "12.345.678-5", "correo": "ana@example.com"}})
    assert diag.status_code == 201, diag.text
    d_a, causa_a = diag.json()["id"], diag.json()["causas"][0]["id"]
    cierre_a = a.get(f"/api/cierre/actual?periodo={OCT}").json()
    assert cierre_a["creditoFiscal"] == 19_000

    # --- B, con su propia sesión, prueba cada identificador de A
    intentos = {
        "activar empresa": b.post(f"/api/empresas/{ea}/activar"),
        "clasificar documento": b.put(f"/api/contabilidad/documentos/{doc_a}/cuenta", json={"cuenta": "5.2.03"}),
        "editar trabajador": b.put(f"/api/remuneraciones/trabajadores/{t_a}", json=_ficha("12.345.678-5", "Mala")),
        "baja trabajador": b.delete(f"/api/remuneraciones/trabajadores/{t_a}"),
        "contrato": b.get(f"/api/remuneraciones/trabajadores/{t_a}/contrato"),
        "liquidacion": b.get(f"/api/remuneraciones/liquidacion/{t_a}?periodo={OCT}"),
        "finiquito": b.post(f"/api/remuneraciones/trabajadores/{t_a}/finiquito", json={}),
        "finiquito doc": b.post(f"/api/remuneraciones/trabajadores/{t_a}/finiquito/documento", json={}),
        "ver diagnostico": b.get(f"/api/prescripcion/diagnosticos/{d_a}"),
        "escrito diagnostico": b.get(f"/api/prescripcion/diagnosticos/{d_a}/escrito.pdf"),
        "borrar diagnostico": b.delete(f"/api/prescripcion/diagnosticos/{d_a}"),
        "responder causa": b.post(f"/api/prescripcion/causas/{causa_a}/responder", json={"texto": "hola abogado"}),
        "texto causa": b.get(f"/api/prescripcion/causas/{causa_a}/texto"),
        "escrito causa": b.get(f"/api/prescripcion/causas/{causa_a}/escrito.docx"),
        "presentada": b.post(f"/api/prescripcion/causas/{causa_a}/presentada", json={"fecha": "2026-11-07"}),
    }
    mal = {k: r.status_code for k, r in intentos.items() if r.status_code not in (404, 422)}
    assert not mal, f"B alcanzó datos de A: {mal}"
    # finiquito/escritos responden 404 (no 422 de validación) cuando el id es de otro
    assert all(r.status_code == 404 for k, r in intentos.items() if k not in ("finiquito", "finiquito doc")), \
        {k: r.status_code for k, r in intentos.items()}
    # bandeja del abogado
    for ruta in ("/api/abogado/causas", f"/api/abogado/causas/{causa_a}", f"/api/abogado/causas/{causa_a}/escrito.pdf"):
        assert b.get(ruta).status_code == 403
    assert b.post(f"/api/abogado/causas/{causa_a}/aprobar").status_code == 403
    # mes de remuneraciones con el trabajador de A: no se calcula ni se guarda nada en A
    r = b.put(f"/api/remuneraciones/mes?periodo={OCT}", json={"items": [dict(MES, trabajador_id=t_a, bonos=999)]})
    assert r.status_code == 200 and r.json()["trabajadores"] == 0
    # lo que ve B de su empresa (mismo RUT): nada de A
    assert b.get(f"/api/cierre/actual?periodo={OCT}").json()["documentos"] == 0
    assert "Proveedor A" not in b.get(f"/api/libros/compras?periodo={OCT}").text
    assert b.get("/api/remuneraciones/trabajadores").json()["trabajadores"] == []
    assert b.get("/api/prescripcion/diagnosticos").json()["diagnosticos"] == []
    assert [e["id"] for e in b.get("/api/empresas").json()["empresas"]] == [eb]

    # --- A sigue intacta
    with sesion() as s:
        assert s.get(Trabajador, t_a).activo is True
        assert s.get(Documento, doc_a).cuenta_codigo != "5.2.03"
        assert s.get(DiagnosticoPrescripcion, d_a) is not None
        c = s.get(CausaPrescripcion, causa_a)
        assert c.estado == "por_revisar" and not (tramite.datos(c).get("respuestas"))
        assert s.scalar(select(func.count()).select_from(RemuneracionMes).where(RemuneracionMes.empresa_id == eb)) == 0
        m = s.scalar(select(RemuneracionMes).where(RemuneracionMes.trabajador_id == t_a))
        assert m.abrir()["mes"]["bonos"] == 0
    assert a.get(f"/api/cierre/actual?periodo={OCT}").json() == cierre_a


def test_sesion_de_a_no_sirve_tras_borrar_la_cuenta_y_b_no_hereda_la_empresa_activa(dos):
    a, b = dos
    ea = a.get("/api/empresa").json()["id"]
    assert a.post("/api/cuenta/eliminar", json={"password": "clave-segura-1"}).status_code == 200
    assert a.get("/api/empresa").status_code == 401
    assert b.post(f"/api/empresas/{ea}/activar").status_code == 404
