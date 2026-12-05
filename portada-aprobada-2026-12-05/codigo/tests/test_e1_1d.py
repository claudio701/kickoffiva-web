"""Etapa 1, lote 1D (VERSION-3/PLAN-BASE-SII-2026-11-26.md, PARTE B). Cada prueba exige el resultado correcto. Las
de 1D.1 y 1D.2 son las pruebas de auditoría del 26-11-2026 con la aserción invertida:
- completitud_sii/web_v3_sobre_0014.py, convertida en prueba del proyecto (1D.1);
- auditoria_sii/test_auditoria_sii.py::test_actualizar_ahora_durante_la_corrida_se_absorbe (1D.2).
Las de 1D.3, 1D.4 y 1D.5 son nuevas. Datos inventados, RUT de ejemplo y sin red.

- 1D.1 «Eliminar mi cuenta» con la base en la 0014 (la semana entre el corte y la 0015/0016, sin las 8 tablas de la
  0016) responde 200 y no deja la cuenta. Corre en SQLite y, con tests/ejecutar_postgresql.py, también en PostgreSQL
  con la cuenta restringida de la aplicación.
- 1D.2 «Actualizar ahora» apretado durante una corrida queda en la cola: el resultado de esa corrida es «reemplazado».
- 1D.3 Con ENTORNO=produccion la web no arranca con SII_CLAVE_EN_CLARO=1.
- 1D.4 Con un Job lanzado hace menos de ESPERA_JOB, para cualquier empresa, la web no lanza otro: el pedido queda en
  la cola de 15 minutos. Revisión de 1D.4: tampoco mientras alguna empresa tenga una ejecución en curso, ni aunque
  «Eliminar mi cuenta» haya borrado la fila con la reserva; las pruebas que lanzan no dejan reservas a las siguientes.
- 1D.5 La receta del Job (resumen, proxy, y el ritmo y el freno repartidos entre los dos Jobs), el párrafo de los más
  de 1.000 documentos, las 4 notas de crédito que restan, .env.example y la bajada de la 0016 dicen lo que corresponde.
"""

from __future__ import annotations

import os
import threading
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import sessionmaker

from app import cifrado, db
from app.config import Config
from app.db import motor, sesion
from app.miva import cuentas, disparar
from app.miva import sincronizar_sii as sync
from app.miva.conector_sii import ConectorSimulado
from app.miva.modelo_registros_sii import TABLAS_2_0
from app.miva.modelo_sii import SincronizacionSii
from app.modelos import Auditoria, Empresa, LlaveTestigo, Usuario
from app.rutas import miva as rutas_miva
from tests.test_miva import COMPRAS
from tests.test_produccion import _entorno_produccion
from tests.ayuda_disparar import sin_reservas, sin_reservas_vigentes
from tests.test_sincronizacion_sii import (P, RUT_EMPRESA, _auditoria, _documentos, _estado,  # noqa: F401
                                           _guardar_clave, cuenta, sin_limites)

RAIZ = Path(__file__).resolve().parents[1]
JOB = "projects/qa-ficticio/locations/qa/jobs/sii-ficticio"
EMPRESA = {"nombre": "Empresa Ficticia Lote 1D SpA", "rut": "76.086.428-5", "regimen": "propyme_general"}


def _web():
    from app.main import app

    return TestClient(app, headers={"Origin": "http://testserver"}, raise_server_exceptions=False)


def _alta(c) -> int:
    rutas_miva._limite_registro._marcas.clear()  # cinco altas por hora y por IP: aquí se crean varias seguidas
    r = c.post("/api/auth/register", json={
        "nombre": "Persona Ficticia", "email": f"e1d-{uuid4().hex}@example.invalid", "password": "clave-segura-1",
        "consentimiento": {"terminos": True}, "empresa": EMPRESA})
    assert r.status_code == 201, r.text
    return r.json()["empresa"]["id"]


@pytest.fixture(autouse=True)
def aislamiento(monkeypatch):
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    monkeypatch.setenv("SII_JOB_INMEDIATO", "")
    monkeypatch.setenv("SII_SINCRONIZAR_LOCAL", "0")


# ================================================================ 1D.1 eliminar la cuenta con la base en la 0014

def _url_admin_pg() -> str | None:
    from tests import conftest

    return conftest.QA_ADMIN_URL


def _motores():
    sin_pg = pytest.mark.skipif(_url_admin_pg() is None,
                                reason="requiere PostgreSQL (tests/ejecutar_postgresql.py --suite completa)")
    return ["sqlite", pytest.param("postgresql", marks=sin_pg)]


@pytest.fixture(params=_motores())
def web_sobre_0014(request, tmp_path, monkeypatch):
    """La web de hoy sobre una base aparte llevada con Alembic solo hasta la 0014, como queda producción la semana
    entre el corte de cifrado y la 0015/0016. En PostgreSQL la base la crea y la migra la cuenta administradora del
    ejecutor (dueña de las tablas) y la web entra con la cuenta restringida (APP_DB_ROL), igual que en producción.
    Entrega los dos motores: `app` (el de la web) y `admin` (el que migró; en SQLite es el mismo)."""
    cfg = AlembicConfig(str(RAIZ / "alembic.ini"))
    cfg.set_main_option("script_location", str(RAIZ / "migrations"))
    admin = nombre = None
    if request.param == "sqlite":
        original = db.config
        monkeypatch.setattr(db, "config", SimpleNamespace(cloud_sql_instancia="",
                                                          database_url=f"sqlite:///{tmp_path / 'web_0014.db'}"))
        migrador = app_motor = db.motor.__wrapped__()  # el mismo motor que arma app/db.py (FK de SQLite activas)
        monkeypatch.setattr(db, "config", original)
    else:
        admin_url = sa.make_url(_url_admin_pg())
        nombre = "e1d_" + uuid4().hex[:12]
        admin = sa.create_engine(admin_url, isolation_level="AUTOCOMMIT")
        with admin.connect() as con:
            con.exec_driver_sql(f'CREATE DATABASE "{nombre}"')
        rol_app = os.environ.get("APP_DB_ROL") or "kio_qa_app"
        monkeypatch.setenv("APP_DB_ROL", rol_app)
        monkeypatch.setenv("SII_DB_ROL", "")  # en el servidor temporal no existe la cuenta del Job
        migrador = sa.create_engine(admin_url.set(database=nombre))
        # la cuenta de la aplicación tiene la misma clave temporal que la administradora (tests/ejecutar_postgresql.py)
        app_motor = sa.create_engine(admin_url.set(username=rol_app, database=nombre))
    try:
        monkeypatch.setattr(db, "motor", lambda: migrador)
        command.upgrade(cfg, "0014")
        monkeypatch.setattr(db, "motor", lambda: app_motor)
        monkeypatch.setattr(db, "_fabrica", lambda: sessionmaker(bind=app_motor, expire_on_commit=False))
        with sesion() as s:  # la fila testigo, como la deja «cifrado-total ejecutar» el día del corte
            s.add(LlaveTestigo(**cifrado.testigo_nuevo()))
        yield SimpleNamespace(app=app_motor, admin=migrador)
    finally:
        app_motor.dispose()
        migrador.dispose()
        if admin is not None:
            with admin.connect() as con:
                con.exec_driver_sql(f'DROP DATABASE IF EXISTS "{nombre}" WITH (FORCE)')
            admin.dispose()


def test_eliminar_cuenta_con_la_base_en_la_0014_responde_200_y_no_deja_la_cuenta(web_sobre_0014):
    # la versión la lee la cuenta que migró: en PostgreSQL la de la aplicación no tiene permiso sobre alembic_version
    with web_sobre_0014.admin.connect() as con:
        assert con.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one() == "0014"
    with web_sobre_0014.app.connect() as con:  # las tablas, como las ve la web
        tablas = set(sa.inspect(con).get_table_names())
    assert not set(TABLAS_2_0) & tablas and "sincronizaciones_sii" in tablas  # aún sin las tablas de la 0016
    c = _web()
    empresa_id = _alta(c)
    assert c.post("/api/sii/mandatario").status_code == 200  # con su fila de estado del SII, que también se borra
    # Invertida: la auditoría obtenía 500 (OperationalError en el borrado de las tablas 2.0) y la cuenta seguía ahí
    r = c.post("/api/cuenta/eliminar", json={"password": "clave-segura-1"})
    assert r.status_code == 200, r.text
    with sesion() as s:
        assert s.scalar(select(func.count()).select_from(Usuario)) == 0
        assert s.scalar(select(func.count()).select_from(Empresa)) == 0
        assert s.scalar(select(func.count()).select_from(SincronizacionSii)
                        .where(SincronizacionSii.empresa_id == empresa_id)) == 0
        assert len(list(s.scalars(select(Auditoria).where(Auditoria.evento == "eliminar_cuenta")))) == 1


# ================================================================ 1D.2 «Actualizar ahora» durante una corrida

def test_actualizar_ahora_durante_la_corrida_queda_en_la_cola(cuenta):
    c, empresa_id = cuenta
    _guardar_clave(c)  # primer pedido: `solicitada` queda puesta y la corrida que sigue lo atiende
    pedido_inicial = _estado(empresa_id).solicitada
    assert pedido_inicial is not None

    class SiiConClic(ConectorSimulado):
        def descargar(self, credencial, rut_empresa, periodo, libro):
            contenido = super().descargar(credencial, rut_empresa, periodo, libro)
            if not getattr(self, "clic", False):
                # el archivo de compras YA se bajó; ahora la persona acepta una factura en sii.cl y aprieta el botón
                self.clic = True
                assert c.post("/api/sii/sincronizar").status_code == 202
            return contenido

    respuestas = {(RUT_EMPRESA, P, "compras"): COMPRAS.encode(), (RUT_EMPRESA, P, "ventas"): None}
    resultado = sync.sincronizar_empresa(empresa_id, SiiConClic(respuestas=respuestas), periodos=[P])
    est = _estado(empresa_id)
    # Invertida: el pedido llegó después de bajar el archivo, así que la corrida no lo da por atendido. Sigue en la
    # cola de 15 minutos con la fecha del clic, y el resultado de la corrida queda como reemplazado.
    assert est.solicitada is not None and sync._utc(est.solicitada) > sync._utc(pedido_inicial)
    assert empresa_id in sync.empresas_a_sincronizar(solo_pendientes=True)
    assert resultado == "pendiente" and (est.estado, est.mensaje_codigo) == ("pendiente", "pendiente")
    assert [a.evento for a in _auditoria(empresa_id, "sii_sincronizacion")][-1] == sync.EVENTO_REEMPLAZADA
    # lo que la corrida sí hizo queda
    assert est.ultima_ok is not None and len(_documentos(empresa_id, "compras")) == 1
    # la pasada siguiente atiende el pedido y lo cierra
    assert sync.sincronizar_empresa(empresa_id, ConectorSimulado(respuestas=respuestas), periodos=[P]) == "ok"
    est = _estado(empresa_id)
    assert est.solicitada is None and est.estado == "ok"
    assert empresa_id not in sync.empresas_a_sincronizar(solo_pendientes=True)


def test_actualizar_ahora_sin_corrida_en_curso_no_duplica_el_pedido(cuenta):
    c, empresa_id = cuenta
    _guardar_clave(c)
    antes = _estado(empresa_id).solicitada
    for _ in range(3):
        assert c.post("/api/sii/sincronizar").status_code == 202
    assert _estado(empresa_id).solicitada == antes  # un pedido que ya está en cola no se mueve


# ================================================================ 1D.3 la clave en claro no arranca en producción

def test_clave_en_claro_en_produccion_no_arranca(monkeypatch):
    cfg = _entorno_produccion(monkeypatch, ANTHROPIC_GOOGLE_CLOUD_WORKSPACE_ID="wrkspc_123", SII_CLAVE_EN_CLARO="1")
    assert cfg.produccion and cfg.sii_clave_en_claro is True
    with pytest.raises(RuntimeError, match="SII_CLAVE_EN_CLARO"):
        cfg.validar()


@pytest.mark.parametrize("valor", ["0", None])
def test_clave_en_claro_apagada_en_produccion_arranca(monkeypatch, valor):
    monkeypatch.delenv("SII_CLAVE_EN_CLARO", raising=False)
    extra = {} if valor is None else {"SII_CLAVE_EN_CLARO": valor}  # explícita o por omisión
    cfg = _entorno_produccion(monkeypatch, ANTHROPIC_GOOGLE_CLOUD_WORKSPACE_ID="wrkspc_123", **extra)
    assert cfg.sii_clave_en_claro is False and cfg.validar() == []


def test_clave_en_claro_fuera_de_produccion_se_acepta(monkeypatch):
    monkeypatch.setenv("SII_CLAVE_EN_CLARO", "1")
    cfg = Config()
    assert not cfg.produccion and cfg.sii_clave_en_claro is True and cfg.validar() == []


# ================================================================ 1D.4 un Job inmediato a la vez

def _lanzamientos(empresa_id, evento=disparar.EVENTO_LANZADO):
    with sesion() as s:
        return [a for a in s.scalars(select(Auditoria).where(Auditoria.evento == evento))
                if a.detalle.get("empresa") == empresa_id]


@pytest.fixture
def limpio():
    """La regla mira las reservas y las ejecuciones de todas las empresas de la base, y la auditoría: se parte sin
    ninguna y se termina igual (tests/ayuda_disparar.py), aunque la prueba falle o haya adelantado el reloj."""
    sin_reservas()
    yield
    sin_reservas()


@pytest.fixture
def lanzador(monkeypatch, limpio):
    lanzados = []
    monkeypatch.setenv("SII_JOB_INMEDIATO", JOB)
    monkeypatch.setattr(disparar, "_lanzar_job", lambda job, empresa: lanzados.append(empresa) or True)
    return lanzados


def _luego(reloj, extra=timedelta(seconds=1)):
    return lambda: reloj() + disparar.ESPERA_JOB + extra


def test_con_un_job_recien_lanzado_para_otra_empresa_el_pedido_queda_en_cola(lanzador, monkeypatch):
    ca, cb = _web(), _web()
    a, b = _alta(ca), _alta(cb)
    assert ca.post("/api/sii/mandatario").status_code == 200 and lanzador == [a]
    assert cb.post("/api/sii/mandatario").status_code == 200
    assert lanzador == [a]  # el Job de A ya corre o está por partir: B no lanza otro proceso
    assert _lanzamientos(b) == [] and _estado(b).job_lanzado is None
    assert b in sync.empresas_a_sincronizar(solo_pendientes=True)  # el pedido de B no se pierde: queda en la cola
    # pasada la espera, el pedido siguiente de B sí lanza
    reloj = sync.ahora
    monkeypatch.setattr(sync, "ahora", lambda: reloj() + disparar.ESPERA_JOB + timedelta(seconds=1))
    assert cb.post("/api/sii/sincronizar").status_code == 202 and lanzador == [a, b]


def test_el_job_recien_lanzado_cuenta_aunque_ya_haya_atendido_a_su_empresa(lanzador):
    c = _web()
    a = _alta(c)
    assert c.post("/api/sii/mandatario").status_code == 200 and lanzador == [a]
    with motor().begin() as con:  # el Job ya tomó la empresa y terminó con ella (puede seguir con otras de la cola)
        con.execute(update(SincronizacionSii.__table__).where(SincronizacionSii.__table__.c.empresa_id == a)
                    .values(ultimo_intento=sync.ahora()))
    assert c.post("/api/sii/sincronizar").status_code == 202
    assert lanzador == [a] and a in sync.empresas_a_sincronizar(solo_pendientes=True)


def test_ocho_empresas_distintas_a_la_vez_lanzan_un_solo_job(lanzador, monkeypatch):
    """Concurrencia real: ocho empresas (como ocho instancias de la web) piden a la vez. La fila de cada una no frena
    a las otras: en PostgreSQL los lanzamientos pasan de a uno por un candado de la transacción; en SQLite, por la
    reserva de escritura. La ventana de carrera de verdad (entre mirar las reservas y confirmar) dura milisegundos y
    abrir las conexiones del grupo tarda más, así que los hilos llegaban casi en fila y la prueba pasaba a veces sin el
    candado (revisión de 1D.4). Aquí esa ventana dura 0,3 s: `detalle_auditoria`, que `_reservar` llama después del
    UPDATE y antes de confirmar, se demora."""
    import time

    ids = [_alta(_web()) for _ in range(8)]
    for eid in ids:
        with sesion() as s:
            sync.estado_de(s, eid)
    original = disparar.detalle_auditoria
    monkeypatch.setattr(disparar, "detalle_auditoria", lambda *a, **k: (time.sleep(0.3), original(*a, **k))[1])
    partida = threading.Barrier(8)

    def pedir(eid):
        partida.wait(timeout=10)
        return disparar.sincronizar_ya(eid)

    with ThreadPoolExecutor(max_workers=8) as hilos:
        resultados = list(hilos.map(pedir, ids))
    assert resultados.count(True) == 1 and len(lanzador) == 1
    with sesion() as s:
        assert s.scalar(select(func.count()).select_from(SincronizacionSii)
                        .where(SincronizacionSii.job_lanzado.is_not(None))) == 1


def test_un_lanzamiento_fallido_no_frena_a_las_demas_empresas(monkeypatch, limpio):
    resultados = iter([False, True, True])
    lanzados = []
    monkeypatch.setenv("SII_JOB_INMEDIATO", JOB)
    monkeypatch.setattr(disparar, "_lanzar_job", lambda job, empresa: lanzados.append(empresa) or next(resultados))
    fijo = sync.ahora()  # un reloj aparte del de la base: el «no lanzado» se anota con el de la reserva
    monkeypatch.setattr(sync, "ahora", lambda: fijo)
    ca, cb, cc = _web(), _web(), _web()
    a, b, c = _alta(ca), _alta(cb), _alta(cc)
    assert ca.post("/api/sii/mandatario").status_code == 200  # Google lo rechaza: la reserva se borra
    assert _estado(a).job_lanzado is None and len(_lanzamientos(a, disparar.EVENTO_NO_LANZADO)) == 1
    assert [sync._utc(x.creado) for x in _lanzamientos(a) + _lanzamientos(a, disparar.EVENTO_NO_LANZADO)] == [fijo] * 2
    assert cb.post("/api/sii/mandatario").status_code == 200
    assert _estado(b).job_lanzado is not None and len(_lanzamientos(b)) == 1
    # el «no lanzado» de A no deja pasar un segundo Job, aunque la fila de B ya no tenga su reserva (como la deja
    # «Eliminar mi cuenta»): el último evento de la ventana es el lanzamiento de B
    with motor().begin() as con:
        con.execute(update(SincronizacionSii.__table__).values(job_lanzado=None))
    assert cc.post("/api/sii/mandatario").status_code == 200
    assert lanzados == [a, b] and _lanzamientos(c) == [] and c in sync.empresas_a_sincronizar(solo_pendientes=True)


def test_con_una_ejecucion_en_curso_de_otra_empresa_el_pedido_queda_en_cola(lanzador, monkeypatch):
    """Revisión de 1D.4 (sonda A invertida): la primera carga de una empresa a 20 consultas por minuto pasa de
    ESPERA_JOB. Pasada la espera, con el Job de A todavía trabajando (renueva su marca después de cada descarga), el
    pedido de B no lanza un segundo Job de pendientes: los dos sumarían su ritmo y su freno."""
    ca, cb = _web(), _web()
    a, b = _alta(ca), _alta(cb)
    assert ca.post("/api/sii/mandatario").status_code == 200 and lanzador == [a]
    luego = _luego(sync.ahora)
    with motor().begin() as con:  # el Job de A tomó la empresa y acaba de renovar su marca
        con.execute(update(SincronizacionSii.__table__).where(SincronizacionSii.__table__.c.empresa_id == a)
                    .values(en_curso_desde=luego(), en_curso_por="xCLhq7JPXpgj_KN6-BHW3Q"))
    monkeypatch.setattr(sync, "ahora", luego)
    assert cb.post("/api/sii/mandatario").status_code == 200
    assert lanzador == [a] and _lanzamientos(b) == [] and _estado(b).job_lanzado is None
    assert b in sync.empresas_a_sincronizar(solo_pendientes=True)  # el pedido de B queda en la cola de 15 minutos
    # una marca vencida (un proceso que murió hace más de BLOQUEO) no frena; con el Job de A terminado, B lanza
    with motor().begin() as con:
        con.execute(update(SincronizacionSii.__table__).where(SincronizacionSii.__table__.c.empresa_id == a)
                    .values(en_curso_desde=luego() - sync.BLOQUEO - timedelta(seconds=1)))
    assert cb.post("/api/sii/sincronizar").status_code == 202 and lanzador == [a, b]


def test_la_pasada_diaria_en_curso_tambien_frena_el_lanzamiento(lanzador):
    """Costo aceptado de la regla: mientras alguna empresa está tomada (por la pasada diaria, sin `job_lanzado`), la web
    no lanza. El pedido lo toma la pasada de cada 15 minutos."""
    ca, cb = _web(), _web()
    a, b = _alta(ca), _alta(cb)
    with sesion() as s:
        sync.estado_de(s, a)
    ej = sync._tomar_ejecucion(a)  # la pasada diaria trabaja en A
    assert ej is not None
    assert cb.post("/api/sii/mandatario").status_code == 200 and lanzador == []
    sync._liberar(ej)
    assert cb.post("/api/sii/sincronizar").status_code == 202 and lanzador == [b]


def test_eliminar_la_cuenta_no_borra_la_espera_entre_lanzamientos(lanzador, monkeypatch):
    """Revisión de 1D.4 (sonda B invertida): «Eliminar mi cuenta» borra la fila de estado con su `job_lanzado`. Con
    alta + aviso de mandato (sin SMS) + borrado repetidos, cada vuelta lanzaba un Job dentro de la misma espera. La
    auditoría no se borra: el lanzamiento sigue contando."""
    c = _web()
    ids = []
    for _ in range(4):
        ids.append(_alta(c))
        assert c.post("/api/sii/mandatario").status_code == 200
        assert c.post("/api/cuenta/eliminar", json={"password": "clave-segura-1"}).status_code == 200
    assert lanzador == ids[:1], lanzador
    with sesion() as s:
        assert s.scalar(select(func.count()).select_from(SincronizacionSii)
                        .where(SincronizacionSii.job_lanzado.is_not(None))) == 0  # la reserva de la fila ya no está
    # pasada la espera, una empresa nueva sí lanza
    monkeypatch.setattr(sync, "ahora", _luego(sync.ahora))
    nueva = _web()
    eid = _alta(nueva)
    assert nueva.post("/api/sii/mandatario").status_code == 200 and lanzador == [ids[0], eid]


def test_una_prueba_que_adelanta_el_reloj_deja_reservas_del_futuro(lanzador, monkeypatch):
    """Revisión de 1D.4 (sonda C), primera mitad: la prueba lanza con el reloj adelantado y deja en la base un
    `job_lanzado` y un evento «del futuro». La prueba que sigue comprueba que la limpieza del final los cerró."""
    ca, cb = _web(), _web()
    a, b = _alta(ca), _alta(cb)
    assert ca.post("/api/sii/mandatario").status_code == 200
    reloj = sync.ahora
    monkeypatch.setattr(sync, "ahora", _luego(reloj))
    assert cb.post("/api/sii/mandatario").status_code == 200 and lanzador == [a, b]
    monkeypatch.setattr(sync, "ahora", reloj)
    assert sync._utc(_estado(b).job_lanzado) > sync.ahora()  # reserva «del futuro», con el reloj real
    assert not sin_reservas_vigentes()


def test_la_prueba_anterior_no_dejo_reservas_que_frenen_a_las_siguientes(monkeypatch):
    """Segunda mitad (sonda C invertida). Va justo después de la anterior y, a propósito, SIN la limpieza del
    comienzo: comprueba la del final del fixture `lanzador`. Antes, una prueba que lanzaba con el reloj adelantado
    frenaba por 10 a 20 minutos reales los lanzamientos de cualquier prueba siguiente, de cualquier archivo."""
    assert sin_reservas_vigentes()
    lanzados = []
    monkeypatch.setenv("SII_JOB_INMEDIATO", JOB)
    monkeypatch.setattr(disparar, "_lanzar_job", lambda job, empresa: lanzados.append(empresa) or True)
    try:
        c = _web()
        eid = _alta(c)
        assert c.post("/api/sii/mandatario").status_code == 200 and lanzados == [eid]
    finally:
        sin_reservas()


# ================================================================ 1D.5 documentación

def test_receta_del_job_trae_resumen_proxy_y_ritmo_repartido():
    doc = (RAIZ / "docs" / "SINCRONIZACION-SII.md").read_text(encoding="utf-8")
    receta = doc[doc.index("## Pasos para desplegar el Job"):doc.index("## Cifrado total")]
    for linea in ("SII_API_URL_RESUMEN:", 'SII_API_EXIGIR_PROXY: "1"', 'SII_RITMO_POR_MINUTO: "30"',
                  'SII_RITMO_POR_MINUTO: "20"'):
        assert linea in receta, linea

    def orden(job):
        inicio = receta.index(f"gcloud run jobs create {job} ")
        return receta[inicio:receta.index("--set-secrets", inicio)]

    diario, pendientes = orden("kickoffiva-sync-sii"), orden("kickoffiva-sync-sii-pendientes")
    assert "env-sii-diario.yaml" in diario and "--task-timeout=3600" in diario
    assert "env-sii-pendientes.yaml" in pendientes and "--task-timeout=3600" in pendientes
    # la comprobación revisa los dos archivos, y la recomendación de subir --tasks ya no multiplica el ritmo
    assert "env-sii-diario.yaml /tmp/env-sii-pendientes.yaml" in receta
    assert "subir `--tasks` (por ejemplo 4)" not in doc


def _receta() -> str:
    doc = (RAIZ / "docs" / "SINCRONIZACION-SII.md").read_text(encoding="utf-8")
    return doc[doc.index("## Pasos para desplegar el Job"):doc.index("## Cifrado total")]


def _variables_agregadas(receta: str, archivo: str) -> dict[str, str]:
    """Las variables que la receta agrega a /tmp/<archivo> con `cat >> ... <<'FIN'`."""
    import re

    bloques = re.findall(rf"cat >> /tmp/{re.escape(archivo)} <<'FIN'\n(.*?)\nFIN\n", receta, flags=re.S)
    assert len(bloques) == 1, archivo
    return dict(re.fullmatch(r'([A-Z0-9_]+): "?(.*?)"?', linea).groups() for linea in bloques[0].splitlines())


def test_receta_reparte_el_ritmo_y_el_freno_entre_los_dos_jobs(monkeypatch):
    """Contrato 0.5 y decisión técnica del 28-11 (B.4): el ritmo y el freno de 402/429 son de cada proceso, y el Job
    diario y el de pendientes pueden correr a la vez. 30 + 20 consultas por minuto (bajo 60) y 4 + 4 respuestas 402/429
    seguidas (bajo el bloqueo de 10 del proveedor). Una tarea por Job: con --tasks=N cada tarea suma su propio ritmo."""
    from app.miva import conector_sii

    receta = _receta()
    diario, pendientes = (_variables_agregadas(receta, "env-sii-diario.yaml"),
                          _variables_agregadas(receta, "env-sii-pendientes.yaml"))
    assert (diario["SII_RITMO_POR_MINUTO"], diario["SII_FRENO_402_429"]) == ("30", "4")
    assert (pendientes["SII_RITMO_POR_MINUTO"], pendientes["SII_FRENO_402_429"]) == ("20", "4")
    ritmos, frenos = [], []
    for variables in (diario, pendientes):  # el conector acepta los valores de la receta tal cual
        monkeypatch.setenv("SII_RITMO_POR_MINUTO", variables["SII_RITMO_POR_MINUTO"])
        monkeypatch.setenv("SII_FRENO_402_429", variables["SII_FRENO_402_429"])
        ritmos.append(conector_sii.ritmo_por_minuto())
        frenos.append(conector_sii.freno_402_429())
    assert sum(ritmos) <= 60 and sum(frenos) < 10
    for job in ("kickoffiva-sync-sii", "kickoffiva-sync-sii-pendientes"):
        inicio = receta.index(f"gcloud run jobs create {job} ")
        assert "--tasks=1 " in receta[inicio:receta.index("--set-secrets", inicio)], job
    # la tabla de variables del Job las nombra, y el freno ya no se describe como un 8 fijo
    doc = (RAIZ / "docs" / "SINCRONIZACION-SII.md").read_text(encoding="utf-8")
    tabla = doc[doc.index("**Variables del Job"):doc.index("**Qué se ajustó**")]
    for nombre in ("SII_RITMO_POR_MINUTO", "SII_FRENO_402_429"):
        assert f"| `{nombre}` |" in tabla, nombre
    assert "el freno propio tras 8 seguidos" not in doc


def test_la_guia_explica_que_pasa_con_mas_de_1000_documentos():
    """Decisión D4 del 28-11: sin texto nuevo para la persona. La empresa ve el mensaje «interno» que ya existe."""
    from app.miva import conector_sii

    doc = (RAIZ / "docs" / "SINCRONIZACION-SII.md").read_text(encoding="utf-8")
    inicio = doc.index("**Más de 1.000 documentos")
    parrafo = doc[inicio:doc.index("\n\n", inicio)]
    for texto in ("MAX_DOCUMENTOS_SINCRONO", "RcvSobreLimite", "RcvAsincronoPendiente", "`interno`",
                  sync.MENSAJES["interno"], conector_sii.RcvSobreLimite.MOTIVO, sync.EVENTO_ESPERA):
        assert texto in parrafo, texto
    assert conector_sii.ConectorApi.MAX_DOCUMENTOS_SINCRONO == 1000


def test_la_guia_nombra_las_cuatro_notas_de_credito_que_restan():
    from app.miva import rcv

    doc = (RAIZ / "docs" / "SINCRONIZACION-SII.md").read_text(encoding="utf-8")
    ventas = doc[doc.index("**Ventas (12 meses revisados"):doc.index("**Hecho a partir de este hallazgo")]
    linea = next(l for l in ventas.splitlines() if "notas de crédito" in l and "restar" in l)
    for tipo in sorted(rcv.TIPOS_RESTA):
        assert f"{tipo}" in linea, tipo


def test_env_example_trae_ritmo_freno_simulado_e_identity_platform():
    from app.miva import conector_sii

    ejemplo = (RAIZ / ".env.example").read_text(encoding="utf-8")
    lineas = ejemplo.splitlines()
    # opcionales y comentadas, con su valor por omisión (el mismo del código): copiar el ejemplo no cambia nada
    assert f"# SII_RITMO_POR_MINUTO={conector_sii.RITMO_POR_MINUTO_POR_OMISION}" in lineas
    assert f"# SII_FRENO_402_429={conector_sii.FRENO_402_429_POR_OMISION}" in lineas
    assert "# SII_SIMULADO_PERMITIDO=0" in lineas
    # las cuatro de Identity Platform, presentes y vacías: con SMS_CANAL=ninguno no se usan (decisión D1, apagado)
    activas = dict(l.split("=", 1) for l in lineas if l and not l.startswith("#"))
    for nombre in ("IDENTITY_PLATFORM_API_KEY", "IDENTITY_PLATFORM_AUTH_DOMAIN", "IDENTITY_PLATFORM_PROJECT_ID",
                   "IDENTITY_PLATFORM_APP_ID"):
        assert activas.get(nombre, "no está").split("#")[0].strip() == "", nombre
    # el canal identity_platform ya no se describe como un esqueleto sin conectar
    bloque = ejemplo[ejemplo.index("CODIGO_CANAL="):ejemplo.index("SMS_CANAL=")]
    assert "esqueleto" not in bloque and "sin conectar" not in bloque
    assert "IDENTITY_PLATFORM_" in bloque


def test_env_example_dice_que_un_valor_raro_de_simulado_permitido_no_parte_en_ningun_entorno(monkeypatch):
    """Revisión de 1D.5: `obtener()` revisa SII_SIMULADO_PERMITIDO en cualquier entorno (conector_sii.simulado_permitido),
    no solo en producción. El comentario decía «en desarrollo no se usa»."""
    from app import config as configuracion
    from app.miva import conector_sii

    ejemplo = (RAIZ / ".env.example").read_text(encoding="utf-8")
    comentario = ejemplo[ejemplo.index("# SII_SIMULADO_DIR="):ejemplo.index("# SII_SIMULADO_PERMITIDO=0")]
    assert "en desarrollo no se usa" not in comentario
    assert "otro valor no deja\n# partir el conector, en cualquier entorno" in comentario
    # lo que dice el comentario es lo que hace el código: en desarrollo, con simulado y un valor raro, no parte
    assert not configuracion.config.produccion
    monkeypatch.setenv("SII_CONECTOR", "simulado")
    monkeypatch.setenv("SII_SIMULADO_PERMITIDO", "si")
    with pytest.raises(RuntimeError, match="SII_SIMULADO_PERMITIDO solo admite 0 o 1"):
        conector_sii.obtener()
    monkeypatch.setenv("SII_SIMULADO_PERMITIDO", "")  # sin valor, en desarrollo sí parte: no hace falta
    assert isinstance(conector_sii.obtener(), conector_sii.ConectorSimulado)


def test_la_bajada_de_la_0016_pide_un_respaldo_antes():
    fuente = (RAIZ / "migrations" / "versions" / "0016_registros_sii.py").read_text(encoding="utf-8")
    assert "se recuperan con la próxima sincronización" not in fuente
    cabecera, bajada = fuente.split('"""', 2)[1], fuente.split("def downgrade", 1)[1]
    assert "respaldo a pedido" in cabecera and "respaldo a pedido" in bajada
