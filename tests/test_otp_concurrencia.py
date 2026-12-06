"""Emisión OTP con conexiones y procesos independientes, sin proveedores reales.

Usa la base temporal de conftest o del ejecutor PostgreSQL. Para una ejecución
aislada también admite KICKOFFIVA_QA_OTP_URL, exclusivamente PostgreSQL local
en una base llamada otp_pruebas (preparada por quien ejecuta las pruebas).
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import multiprocessing
import os
from threading import Event
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app import db
from app.miva import acceso_celular as base, acceso_correo
from app.modelos import CodigoAcceso


@pytest.fixture
def motor_otp(monkeypatch):
    url = os.environ.get("KICKOFFIVA_QA_OTP_URL")
    if not url:
        yield db.motor()
        return
    destino = make_url(url)
    assert destino.get_backend_name() == "postgresql"
    assert destino.host == "127.0.0.1" and destino.database == "otp_pruebas"
    motor = create_engine(destino)
    fabrica = sessionmaker(bind=motor, expire_on_commit=False)
    monkeypatch.setattr(db, "_fabrica", lambda: fabrica)
    try:
        yield motor
    finally:
        motor.dispose()


@pytest.fixture(params=["celular", "correo"])
def canal(request, monkeypatch, motor_otp):
    nombre = request.param
    modulo = base if nombre == "celular" else acceso_correo
    clave = ("569" + f"{uuid4().int % 10**8:08d}" if nombre == "celular"
             else f"otp-{uuid4().hex}@example.invalid")
    th = base.huella_telefono(clave) if nombre == "celular" else acceso_correo.huella(clave)
    enviados = []
    monkeypatch.setattr(modulo, "_enviar", lambda *args: enviados.append(args))
    return nombre, modulo, clave, th, enviados


def _filas(th):
    with db.sesion() as s:
        return list(s.scalars(select(CodigoAcceso).where(CodigoAcceso.telefono_hash == th)
                              .order_by(CodigoAcceso.id)))


def _sembrar(th, clave, momento, edades):
    with db.sesion() as s:
        for indice, segundos in enumerate(edades):
            creado = momento - timedelta(seconds=segundos)
            s.add(CodigoAcceso(telefono_hash=th, codigo_hash=base._huella_codigo(clave, f"{indice:06d}"),
                               creado=creado, vence=creado + base.VIGENCIA, usado=indice > 0, intentos=0))


def _pedir(modulo, clave):
    try:
        return 200, modulo.pedir(clave)
    except HTTPException as error:
        return error.status_code, error.detail


def _proceso_pedir(url, nombre, clave, momento, primero, leido, segundo_sql, adelantado, soltar, resultados):
    """Cada hijo carga su propia app/pool: un mutex Python no puede proteger esta carrera."""
    from app.config import config

    object.__setattr__(config, "database_url", url)
    object.__setattr__(config, "cloud_sql_instancia", "")
    db.motor.cache_clear()
    db._fabrica.cache_clear()
    motor = db.motor()
    modulo = base if nombre == "celular" else acceso_correo
    enviados = []
    modulo._enviar = lambda *args: enviados.append(args)
    base.ahora = lambda: momento

    def generar(_):
        if primero:
            leido.set()
            assert soltar.wait(15), "el padre no liberó la primera emisión"
            return 100001
        adelantado.set()
        return 100002

    base.secrets.randbelow = generar

    @event.listens_for(motor, "before_cursor_execute")
    def registrar_sql(*_):
        if not primero:
            segundo_sql.set()

    try:
        resultados.put((*_pedir(modulo, clave), len(enviados)))
    finally:
        motor.dispose()


@pytest.mark.parametrize("previos", [0, 2], ids=["primer-codigo", "ultimo-cupo-horario"])
def test_dos_procesos_al_mismo_destinatario(canal, motor_otp, previos):
    nombre, _, clave, th, _ = canal
    momento = datetime.now(timezone.utc)
    _sembrar(th, clave, momento, [120, 240][:previos])
    contexto = multiprocessing.get_context("spawn")
    leido, segundo_sql, adelantado, soltar = (contexto.Event() for _ in range(4))
    resultados = contexto.Queue()
    url = motor_otp.url.render_as_string(hide_password=False)
    procesos = [contexto.Process(target=_proceso_pedir, args=(
        url, nombre, clave, momento, primero, leido, segundo_sql, adelantado, soltar, resultados))
        for primero in (True, False)]
    iniciados = []
    try:
        procesos[0].start()
        iniciados.append(procesos[0])
        assert leido.wait(15), "la primera solicitud no alcanzó la consulta de límites"
        procesos[1].start()
        iniciados.append(procesos[1])
        assert segundo_sql.wait(15), "la segunda solicitud no llegó a la base"
        # Sin serialización, el segundo proceso supera el conteo mientras el
        # primero sigue detenido. Con ella espera en la base, antes de leer.
        adelanto = adelantado.wait(0.75)
        soltar.set()
        respuestas = [resultados.get(timeout=15) for _ in procesos]
        for proceso in procesos:
            proceso.join(timeout=15)
            assert proceso.exitcode == 0
        assert sorted(r[0] for r in respuestas) == [200, 429], respuestas
        assert not adelanto, "ambos procesos aprobaron el conteo antes del primer commit"
        assert sum(r[2] for r in respuestas) == 1
        rechazo = next(r[1] for r in respuestas if r[0] == 429)
        assert ("hora" if previos == 2 else "minuto") in rechazo
        filas = _filas(th)
        assert len(filas) == previos + 1
        assert sum(not fila.usado for fila in filas) == 1
    finally:
        soltar.set()
        for proceso in iniciados:
            proceso.join(timeout=5)
            if proceso.is_alive():
                proceso.terminate()
                proceso.join(timeout=5)
            proceso.close()
        resultados.close()
        resultados.join_thread()


@pytest.mark.parametrize("edades, esperado", [
    ([59.999], 429), ([60], 200),
    ([3599.999, 240, 120], 429), ([3600, 240, 120], 200),
], ids=["antes-del-minuto", "minuto-exacto", "tres-en-la-hora", "hora-exacta"])
def test_fronteras_de_los_limites(canal, monkeypatch, edades, esperado):
    _, modulo, clave, th, enviados = canal
    momento = datetime.now(timezone.utc)
    monkeypatch.setattr(base, "ahora", lambda: momento)
    _sembrar(th, clave, momento, edades)
    assert _pedir(modulo, clave)[0] == esperado
    assert len(enviados) == (esperado == 200)
    assert len(_filas(th)) == len(edades) + (esperado == 200)


def test_rollback_restaura_codigos_y_libera_bloqueo(canal, motor_otp, monkeypatch):
    _, modulo, clave, th, enviados = canal
    momento = datetime.now(timezone.utc)
    monkeypatch.setattr(base, "ahora", lambda: momento)
    _sembrar(th, clave, momento, [120, 240])
    antes = [(c.id, c.codigo_hash, c.usado, c.creado, c.vence) for c in _filas(th)]

    def fallar_despues_de_insertar(con, cursor, sentencia, parametros, contexto, varios):
        if sentencia.lstrip().upper().startswith("INSERT INTO CODIGOS_ACCESO"):
            raise RuntimeError("fallo simulado después del INSERT")

    event.listen(motor_otp, "after_cursor_execute", fallar_despues_de_insertar)
    try:
        with pytest.raises(RuntimeError, match="después del INSERT"):
            modulo.pedir(clave)
    finally:
        event.remove(motor_otp, "after_cursor_execute", fallar_despues_de_insertar)
    assert [(c.id, c.codigo_hash, c.usado, c.creado, c.vence) for c in _filas(th)] == antes
    assert enviados == []
    # El rollback también debe liberar el bloqueo y devolver el último cupo.
    assert _pedir(modulo, clave)[0] == 200
    assert len(_filas(th)) == 3 and len(enviados) == 1


@pytest.mark.parametrize("previos", [0, 2])
def test_proveedor_falla_con_otra_solicitud_en_curso(canal, monkeypatch, previos):
    _, modulo, clave, th, enviados = canal
    momento = datetime.now(timezone.utc)
    monkeypatch.setattr(base, "ahora", lambda: momento)
    _sembrar(th, clave, momento, [120, 240][:previos])
    enviando, soltar = Event(), Event()

    def proveedor_caido(*_):
        enviando.set()
        assert soltar.wait(10)
        raise RuntimeError("proveedor simulado no disponible")

    monkeypatch.setattr(modulo, "_enviar", proveedor_caido)
    with ThreadPoolExecutor(max_workers=2) as grupo:
        primero = grupo.submit(_pedir, modulo, clave)
        try:
            assert enviando.wait(5)
            # El proveedor está fuera de la transacción: la siguiente consulta
            # termina sin esperar la red y ve el cupo reservado por el primero.
            segundo = grupo.submit(_pedir, modulo, clave)
            assert segundo.result(timeout=5)[0] == 429
        finally:
            soltar.set()
        assert primero.result(timeout=5)[0] == 503
    assert len(_filas(th)) == previos  # solo se descarta la emisión fallida
    monkeypatch.setattr(modulo, "_enviar", lambda *args: enviados.append(args))
    assert _pedir(modulo, clave)[0] == 200  # reintento inmediato, sin cupo fantasma
    assert len(_filas(th)) == previos + 1 and len(enviados) == 1
