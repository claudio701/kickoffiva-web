r"""Auditoría explícita: las vulnerabilidades deben FALLAR, sin xfail ni skip.

Ejecutar desde la raíz del proyecto:
    .\.venv\Scripts\python.exe -B tests/auditoria_lanzamiento_18.py

Este lanzador prepara el aislamiento ANTES de cargar tests/conftest.py. No usar
pytest directamente con el entorno de producción: conftest importa la app antes
de las fixtures. Se reutiliza su SQLite efímero; Alembic usa otro SQLite temporal.
El nombre de este archivo queda fuera del descubrimiento predeterminado test_*.
Los RUT, teléfonos, claves, nombres y antecedentes son exclusivamente sintéticos.
"""

from __future__ import annotations

import csv
import hashlib
import io
import os
from pathlib import Path
import socket
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import patch


RAIZ = Path(__file__).resolve().parents[1]
FUENTES = (
    "tests/auditoria_lanzamiento_18.py", "tests/conftest.py",
    "app/rutas/miva.py", "app/rutas/kiko.py", "app/modelos.py", "app/sobre.py", "app/cifrado.py", "app/db.py",
    "app/miva/acceso_celular.py", "app/miva/disparar.py",
    "app/miva/sincronizar_sii.py", "app/miva/modelo_sii.py",
    "app/miva/rcv.py", "app/miva/carga.py", "app/miva/cierre.py",
    "migrations/env.py", "migrations/versions/0010_acceso_telefono.py",
    "templates/mi-iva.html",
)


def _huellas():
    return {p: hashlib.sha256((RAIZ / p).read_bytes()).hexdigest() for p in FUENTES}


def _ejecutar():
    # Solo afecta este proceso. No lee .env, credenciales ni bases reales.
    os.environ.update({
        "PYTHON_DOTENV_DISABLED": "1", "PYTHONDONTWRITEBYTECODE": "1",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTEST_ADDOPTS": "",
        "CLOUD_SQL_INSTANCIA": "", "KMS_LLAVE": "", "KMS_LLAVE_SII": "",
        "KMS_LLAVE_SII_RSA": "", "LLAVE_SII_RSA": "", "LLAVES_DATOS_ANTERIORES": "",
        "SII_JOB_INMEDIATO": "", "SII_SINCRONIZAR_LOCAL": "0",
        "SII_CONECTOR": "ninguno", "SII_MANDATARIO_RUT": "", "SII_MANDATARIO_CLAVE": "",
        "SII_CLAVE_EN_CLARO": "1", "CODIGO_CANAL": "simulado",
        "ACCESO_CELULAR": "1", "ACCESO_CORREO": "1", "KIKO_IA_ACTIVA": "0",
        "ANTHROPIC_API_KEY": "", "KIKO_EVAL_REAL": "0", "RESEND_API_KEY": "",
        "IP_CLIENTE_CABECERA": "", "SOLO_POR_PROXY": "0",
    })
    os.environ.pop("PYTEST_PLUGINS", None)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(RAIZ))
    os.chdir(RAIZ)
    import pytest
    import httpx
    import requests

    def prohibido(*args, **kwargs):
        raise AssertionError("La auditoría prohíbe conexiones a servicios reales")

    conectar = socket.socket.connect

    def conectar_solo_bucle_interno(sock, address):
        # asyncio en Windows puede necesitar socketpair sobre loopback.
        if isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1"):
            return conectar(sock, address)
        return prohibido()

    antes = _huellas()
    print("AUDITORIA_LANZAMIENTO_18", flush=True)
    print("UTC=" + datetime.now(timezone.utc).isoformat(), flush=True)
    print("PYTHON=" + sys.version.split()[0], flush=True)
    for archivo, huella in antes.items():
        print(f"SHA256 {archivo} {huella}", flush=True)
    with (
        patch.object(socket.socket, "connect", conectar_solo_bucle_interno),
        patch.object(socket.socket, "connect_ex", prohibido),
        patch.object(socket, "create_connection", prohibido),
        patch.object(httpx.HTTPTransport, "handle_request", prohibido),
        patch.object(httpx.AsyncHTTPTransport, "handle_async_request", prohibido),
        patch.object(requests.sessions.Session, "request", prohibido),
    ):
        codigo = int(pytest.main([
            "-vv", "-ra", "--tb=short", "--color=no", "--maxfail=0",
            "-p", "no:cacheprovider", str(Path(__file__).resolve()), *sys.argv[1:],
        ]))
    despues = _huellas()
    cambios = [p for p in antes if antes[p] != despues[p]]
    print("FUENTES_CAMBIADAS_DURANTE_EJECUCION=" + repr(cambios), flush=True)
    print(f"PYTEST_EXIT_CODE={codigo}", flush=True)
    # Una corrida con fuentes cambiantes no acredita una versión coherente.
    return 2 if cambios else codigo


if __name__ == "__main__":
    raise SystemExit(_ejecutar())


from collections import defaultdict, deque
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from fastapi import HTTPException
from sqlalchemy import delete, func, inspect, select
from sqlalchemy.exc import IntegrityError

from app import claves_sii, db
from app.db import sesion
from app.miva import acceso_celular as otp, cuentas, disparar, sincronizar_sii as sync
from app.miva.conector_sii import ClaveInvalida
from app.modelos import Documento, FeedbackChat, Usuario
from app.rutas import kiko, miva


PERIODO = "2026-10"
EMPRESA = {"nombre": "Empresa Ficticia Auditoria SpA", "rut": "99.999.999-9"}
CLAVE_FICTICIA = "clave-sintetica-auditoria"


@pytest.fixture(autouse=True)
def aislamiento(monkeypatch):
    from tests import conftest

    motor = db.motor()
    assert motor.dialect.name == "sqlite", "Auditoría autorizada únicamente sobre SQLite efímero"
    assert Path(motor.url.database).resolve().parent == Path(conftest._tmp).resolve()
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    monkeypatch.setattr(miva, "config", replace(
        miva.config, acceso_celular=True, acceso_correo=True, sii_clave_en_claro=True))
    monkeypatch.setattr(otp, "config", replace(otp.config, codigo_canal="simulado"))
    for limite in (miva._limite_registro, miva._limite_login, miva._limite_codigo,
                   miva._limite_verificar, kiko._limite_feedback, kiko._limite_chat):
        monkeypatch.setattr(limite, "_marcas", defaultdict(deque))
    monkeypatch.setenv("SII_JOB_INMEDIATO", "")
    monkeypatch.setenv("SII_SINCRONIZAR_LOCAL", "0")
    monkeypatch.setenv("SII_MANDATARIO_RUT", "")
    monkeypatch.setenv("SII_MANDATARIO_CLAVE", "")
    with sesion() as s:
        s.execute(delete(FeedbackChat))


def _telefono():
    return "569" + f"{uuid4().int % 10**8:08d}"


def _alta(cliente, telefono="", email=None):
    correo = email or f"auditoria-{uuid4().hex}@example.invalid"
    respuesta = cliente.post("/api/auth/register", json={
        "nombre": "Persona Ficticia", "email": correo, "password": CLAVE_FICTICIA,
        "telefono": telefono, "consentimiento": {"terminos": True}, "empresa": EMPRESA,
    })
    assert respuesta.status_code == 201, respuesta.text
    datos = respuesta.json()
    return datos["user"]["id"], datos["empresa"]["id"], correo


def _guardar_clave(cliente, clave="clave-sii-ficticia-antigua"):
    from tests.ayuda_sms import con_sms  # verificación por SMS (base de datos 2.0)

    respuesta = con_sms(cliente).put("/api/empresa/sii", json={"rutSii": EMPRESA["rut"], "claveSii": clave})
    assert respuesta.status_code == 200, respuesta.text


def _estado(empresa_id):
    with sesion() as s:
        return sync.estado_de(s, empresa_id)


def _csv(libro="ventas", **cambios):
    datos = {"folio": "123", "rut": EMPRESA["rut"], "razon": "Contraparte Ficticia"}
    datos.update(cambios)
    salida = io.StringIO()
    w = csv.writer(salida, delimiter=";")
    w.writerow(["Tipo Doc", "Folio", "Fecha Docto", "RUT Proveedor" if libro == "compras" else "RUT Cliente",
                "Razon Social", "Monto Neto", "Monto IVA", "Monto Total"])
    w.writerow([33, datos["folio"], "18/10/2026", datos["rut"], datos["razon"], 100, 19, 119])
    return salida.getvalue().encode()


@pytest.mark.parametrize("origen", ["registro", "login_heredado"])
def test_contacto_telefonico_no_da_acceso_a_cuenta_ajena(cliente, origen):
    telefono = _telefono()
    uid, _, correo = _alta(cliente, telefono)
    if origen == "login_heredado":
        # Cuenta antigua: tiene contacto cifrado, pero nunca verificó ese teléfono.
        with sesion() as s:
            s.get(Usuario, uid).telefono_hash = None
        cliente.cookies.clear()
        assert cliente.post("/api/auth/login", json={
            "email": correo, "password": CLAVE_FICTICIA}).status_code == 200
    cliente.cookies.clear()
    assert cliente.post("/api/auth/codigo", json={"telefono": telefono}).status_code == 200
    respuesta = cliente.post("/api/auth/codigo/verificar", json={
        "telefono": telefono, "codigo": otp.ultimo_simulado(telefono)})
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json().get("user", {}).get("id") != uid, (
        f"{origen}: el número de contacto sin verificación previa abrió la cuenta ajena")
    assert cliente.get("/api/auth/yo").status_code == 401


@pytest.fixture
def lease_reasignado(cliente, monkeypatch):
    _, eid, _ = _alta(cliente)
    _guardar_clave(cliente)
    nuevo_lease = []

    class ConectorIntercalado:
        def descargar(self, cred, rut, periodo, libro):
            if not nuevo_lease:
                futuro = sync.ahora() + sync.BLOQUEO + timedelta(seconds=1)
                with monkeypatch.context() as contexto:
                    contexto.setattr(sync, "ahora", lambda: futuro)
                    assert sync._tomar(eid), "Precondición: la segunda ejecución debe adquirir el lease vencido"
                nuevo_lease.append(_estado(eid).en_curso_desde)
            return _csv(libro)

    resultado = sync.sincronizar_empresa(eid, conector=ConectorIntercalado(), periodos=[PERIODO])
    assert len(nuevo_lease) == 1
    return eid, nuevo_lease[0], resultado


def test_propietario_obsoleto_no_escribe_tras_perder_lease(lease_reasignado):
    eid, _, resultado = lease_reasignado
    with sesion() as s:
        documentos = s.scalar(select(func.count()).select_from(Documento).where(Documento.empresa_id == eid))
    assert documentos == 0, f"La ejecución sin lease escribió {documentos} documentos; resultado={resultado}"


def test_propietario_obsoleto_no_libera_lease_nuevo(lease_reasignado):
    eid, marca_nueva, _ = lease_reasignado
    assert _estado(eid).en_curso_desde == marca_nueva, "El finally antiguo liberó el lease del nuevo propietario"


@pytest.mark.parametrize("resultado_antiguo", ["exito", "clave_invalida"])
def test_solicitud_y_estado_nuevos_sobreviven_al_job_antiguo(cliente, resultado_antiguo):
    _, eid, _ = _alta(cliente)
    _guardar_clave(cliente)
    solicitud_nueva = []

    class ConectorIntercalado:
        def descargar(self, cred, rut, periodo, libro):
            if not solicitud_nueva:
                _guardar_clave(cliente, "clave-sii-ficticia-NUEVA")
                solicitud_nueva.append(_estado(eid).solicitada)
            if resultado_antiguo == "clave_invalida":
                raise ClaveInvalida()
            return _csv(libro)

    sync.sincronizar_empresa(eid, conector=ConectorIntercalado(), periodos=[PERIODO])
    assert solicitud_nueva and solicitud_nueva[0] is not None
    actual = _estado(eid)
    assert actual.solicitada == solicitud_nueva[0], (
        f"El Job antiguo ({resultado_antiguo}) retiró la solicitud nueva; estado={actual.estado}")
    assert actual.estado == "pendiente", "El resultado antiguo reemplazó el estado de la configuración nueva"


@pytest.mark.parametrize("ruta", ["/api/sii/sincronizar", "/api/sii/mandatario"])
def test_solicitudes_repetidas_lanzan_un_solo_job(cliente, monkeypatch, ruta):
    from tests.ayuda_disparar import sin_reservas

    # Lote 1D.4: un Job recién lanzado o una ejecución en curso, de CUALQUIER empresa, frena el lanzamiento, y esta
    # base se comparte entre casos (el lease reasignado de arriba queda «en curso» en el futuro, y el primer caso de
    # esta prueba deja su lanzamiento): cada caso parte y termina sin reservas.
    sin_reservas()
    try:
        _, eid, _ = _alta(cliente)
        _guardar_clave(cliente)
        lanzamientos = []
        monkeypatch.setenv("SII_JOB_INMEDIATO", "projects/qa-ficticio/locations/qa/jobs/sii-ficticio")
        monkeypatch.setattr(disparar, "_lanzar_job", lambda job, empresa: lanzamientos.append(empresa) or True)
        respuestas = [cliente.post(ruta).status_code for _ in range(8)]
        assert respuestas[0] in (200, 202), respuestas
        assert all(c in (200, 202, 409, 429) for c in respuestas), respuestas
        assert lanzamientos == [eid], f"Ocho solicitudes pendientes lanzaron {len(lanzamientos)} Jobs: {respuestas}"
    finally:
        sin_reservas()


def test_feedback_no_persiste_antecedentes_en_claro(cliente, monkeypatch):
    # Conversación sintética real para que este caso no dependa del defecto de votos.
    sesion_chat = uuid4().hex
    monkeypatch.setattr(kiko.agente, "responder", lambda *args, **kwargs: "Respuesta ficticia de auditoría.")
    chat = cliente.post("/api/chat", json={"sesion": sesion_chat, "mensaje": "Consulta ficticia"})
    assert chat.status_code == 200
    marcador = "AntecedenteFicticioQA"
    voto = {"sesion": sesion_chat, "util": False,
            "motivo": f"Persona Ficticia vive en Calle Imaginaria y declara {marcador}."}
    if "respuesta_id" in chat.json():
        voto["respuesta_id"] = chat.json()["respuesta_id"]
    respuesta = cliente.post("/api/chat/feedback", json=voto)
    # Son seguras tanto la eliminación del texto libre como su almacenamiento cifrado.
    assert respuesta.status_code in (200, 201, 204, 400, 422), respuesta.text
    with db.motor().connect() as con:
        resultado = con.exec_driver_sql("SELECT * FROM feedback_chat")
        columnas, filas = list(resultado.keys()), resultado.all()
    if respuesta.status_code in (400, 422):
        assert filas == [], "El texto rechazado no debe persistir"
    else:
        assert len(filas) == 1
        assert marcador not in repr(filas), "El motivo sensible se recupera por SQL directo, sin descifrar"
        # Con los modelos de sobres: no queda ninguna columna de texto libre para el motivo, y lo que se guarde va
        # sellado (formato v2, atado a la fila). Cualquier otra columna cifrada que apareciera debe cumplir lo mismo.
        assert "motivo" not in columnas, "Volvió la columna en claro del motivo"
        for columna, valor in zip(columnas, filas[0]):
            if columna.endswith(("_cifrado", "_cifrada", "_cifrados")):
                assert isinstance(valor, str) and valor.startswith("v2."), f"{columna} no guarda un sobre v2"


def test_voto_requiere_una_respuesta_real(cliente):
    respuestas = [cliente.post("/api/chat/feedback", json={
        "sesion": uuid4().hex, "util": True}).status_code for _ in range(3)]
    with sesion() as s:
        votos = s.scalar(select(func.count()).select_from(FeedbackChat))
    assert votos == 0, f"Se aceptaron {votos} votos sin conversación ni respuesta: HTTP {respuestas}"
    assert all(c in (400, 401, 403, 404, 409, 422) for c in respuestas)


@pytest.mark.parametrize("columna", ["folio", "rut"])
@pytest.mark.parametrize("formula", ["=1+1", "+1+1", "-1+1", "@SUM(1)"])
def test_csv_rechaza_o_neutraliza_formulas_en_columnas_textuales(cliente, columna, formula):
    _alta(cliente)
    respuesta = cliente.post(f"/api/rcv?periodo={PERIODO}", files={
        "archivo": ("auditoria.csv", _csv(**{columna: formula}), "text/csv")})
    if respuesta.status_code == 422:
        # Validar el formato al importar es otra corrección válida; nada debe guardarse.
        assert cliente.get(f"/api/cierre/actual?periodo={PERIODO}").json()["documentos"] == 0
        return
    assert respuesta.status_code == 200, respuesta.text
    exportado = cliente.get(f"/api/libros/ventas?periodo={PERIODO}")
    assert exportado.status_code == 200
    filas = list(csv.reader(io.StringIO(exportado.text.lstrip("\ufeff")), delimiter=";"))
    assert len(filas) == 2
    valor = filas[1][1 if columna == "folio" else 3]
    assert not valor.lstrip(" \t\r\n").startswith(("=", "+", "-", "@")), (
        f"{columna} se exporta como fórmula activa: {valor!r}")


def test_control_razon_social_ya_neutraliza_formula(cliente):
    _alta(cliente)
    assert cliente.post(f"/api/rcv?periodo={PERIODO}", files={
        "archivo": ("auditoria.csv", _csv(razon="=1+1"), "text/csv")}).status_code == 200
    exportado = cliente.get(f"/api/libros/ventas?periodo={PERIODO}")
    filas = list(csv.reader(io.StringIO(exportado.text.lstrip("\ufeff")), delimiter=";"))
    assert filas[1][4] == "'=1+1"


def test_control_codigo_anterior_no_revive_tras_consumir_nuevo(monkeypatch):
    telefono = _telefono()
    huella = otp.huella_telefono(telefono)
    valores = iter([123456, 654321])
    monkeypatch.setattr(otp.secrets, "randbelow", lambda _: next(valores))
    momento = otp.ahora()
    anterior = otp.crear_codigo(huella, telefono, None, "tope ficticio")
    monkeypatch.setattr(otp, "ahora", lambda: momento + timedelta(seconds=61))
    nuevo = otp.crear_codigo(huella, telefono, None, "tope ficticio")
    assert otp.verificar(telefono, nuevo)[1]
    with pytest.raises(HTTPException) as rechazo:
        otp.verificar(telefono, anterior)
    assert rechazo.value.status_code == 401


def test_control_correo_duplicado_no_quema_pase_celular(cliente):
    _, _, correo = _alta(cliente)
    cliente.cookies.clear()
    telefono = _telefono()
    assert cliente.post("/api/auth/codigo", json={"telefono": telefono}).status_code == 200
    verificado = cliente.post("/api/auth/codigo/verificar", json={
        "telefono": telefono, "codigo": otp.ultimo_simulado(telefono)})
    assert verificado.status_code == 200
    datos = {"pase": verificado.json()["pase"], "telefono": telefono, "email": correo,
             "nombre": "Persona Ficticia", "consentimiento": {"terminos": True}, "empresa": EMPRESA}
    assert cliente.post("/api/auth/registro-celular", json=datos).status_code == 409
    datos["email"] = "otro-" + uuid4().hex + "@example.invalid"
    assert cliente.post("/api/auth/registro-celular", json=datos).status_code == 201


def test_downgrade_0010_rechazado_conserva_cuentas_dependencias_y_esquema(tmp_path, monkeypatch):
    """Control de no destrucción: PASAR no significa que el downgrade sea viable."""
    monkeypatch.setattr(db, "config", SimpleNamespace(
        cloud_sql_instancia="", database_url=f"sqlite:///{tmp_path / 'downgrade.db'}"))
    motor = db.motor.__wrapped__()
    monkeypatch.setattr(db, "motor", lambda: motor)
    cfg = AlembicConfig(str(RAIZ / "alembic.ini"))
    cfg.set_main_option("script_location", str(RAIZ / "migrations"))

    def instantanea(con):
        tablas = inspect(con).get_table_names()
        filas = {t: con.exec_driver_sql('SELECT * FROM "' + t.replace('"', '""') + '" ORDER BY 1').all()
                 for t in tablas}
        esquema = con.exec_driver_sql(
            "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name").all()
        return filas, esquema

    try:
        command.upgrade(cfg, "0010")
        with motor.begin() as con:
            con.exec_driver_sql("""INSERT INTO usuarios
                (id,email_hash,telefono_hash,datos_cifrados,password_hash,intentos_fallidos,creado)
                VALUES (1,NULL,'telefono-ficticio','cifrado-ficticio','!',0,'2026-11-18')""")
            con.exec_driver_sql("""INSERT INTO empresas
                (id,usuario_id,rut_hash,datos_cifrados,tasa_ppm,creada)
                VALUES (1,1,'rut-ficticio','cifrado-ficticio',0,'2026-11-18')""")
            con.exec_driver_sql("""INSERT INTO sesiones (token_hash,usuario_id,creada,vence)
                VALUES ('sesion-ficticia',1,'2026-11-18','2026-11-19')""")
            con.exec_driver_sql("""INSERT INTO codigos_acceso
                (id,telefono_hash,codigo_hash,intentos,usado,vence,creado)
                VALUES (1,'telefono-ficticio','codigo-ficticio',0,1,'2026-11-19','2026-11-18')""")
        with motor.connect() as con:
            antes = instantanea(con)
        error = None
        try:
            command.downgrade(cfg, "0009")
        except (IntegrityError, RuntimeError) as rechazo:
            error = rechazo
        with motor.connect() as con:
            assert instantanea(con) == antes, "El downgrade fallido alteró datos, índices o tablas"
            assert con.exec_driver_sql("PRAGMA foreign_key_check").all() == []
            assert con.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
        assert error is not None, "Esta prueba documenta el rechazo conservador, no una degradación destructiva"
        if isinstance(error, IntegrityError):
            assert "NOT NULL" in str(error.orig) and "email_hash" in str(error.orig)
    finally:
        motor.dispose()
