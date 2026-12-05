"""Cierre de los siete defectos del 18-11: casos que la auditoría (tests/auditoria_lanzamiento_18.py) no cubre.

La auditoría prueba intercalaciones deterministas en SQLite. Aquí se agregan los bordes de cada corrección y la
concurrencia real con hilos, que corre igual en SQLite y en PostgreSQL (tests/ejecutar_postgresql.py --suite completa):
tomar la empresa, reservar el lanzamiento del Job y votar una respuesta del chat. Todo con datos ficticios y sin red.

Con el cifrado total los datos de la cuenta, del estado del SII y del voto van en sobres: aquí se leen y se cambian
por sus campos (`u.email_verificado`, `est.huellas`, `f.motivo`), nunca dentro de una consulta. El dueño del bloqueo
del SII son ahora dos valores (`en_curso_desde` y `en_curso_por`): las pruebas del defecto 7 usan la ejecución que
devuelve `_tomar_ejecucion`.
"""

from __future__ import annotations

import csv
import io
import threading
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from app import sobre
from app.cifrado import cifrador
from app.db import motor, sesion
from app.miva import acceso_celular as otp, cierre, cuentas, disparar, sincronizar_sii as sync
from app.miva.conector_sii import ClaveInvalida
from app.miva.modelo_sii import SincronizacionSii
from app.modelos import Auditoria, Documento, FeedbackChat, MensajeProcesado, Usuario
from app.rutas import kiko, miva
from tests.ayuda_disparar import sin_reservas
from tests.ayuda_sms import con_sms  # noqa: E402

PERIODO = "2026-10"
EMPRESA = {"nombre": "Empresa Ficticia Cierre SpA", "rut": "99.999.999-9"}
CLAVE = "clave-sintetica-cierre"


@pytest.fixture(autouse=True)
def aislamiento(monkeypatch):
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


def _telefono():
    return "569" + f"{uuid4().int % 10**8:08d}"


def _alta(cliente, telefono=""):
    correo = f"cierre-{uuid4().hex}@example.invalid"
    r = cliente.post("/api/auth/register", json={
        "nombre": "Persona Ficticia", "email": correo, "password": CLAVE, "telefono": telefono,
        "consentimiento": {"terminos": True}, "empresa": EMPRESA})
    assert r.status_code == 201, r.text
    return r.json()["user"]["id"], r.json()["empresa"]["id"], correo


def _guardar_clave(cliente, clave="clave-sii-ficticia"):
    r = con_sms(cliente).put("/api/empresa/sii", json={"rutSii": EMPRESA["rut"], "claveSii": clave})
    assert r.status_code == 200, r.text


def _estado(empresa_id):
    with sesion() as s:
        return s.scalar(select(SincronizacionSii).where(SincronizacionSii.empresa_id == empresa_id))


def _csv(libro="ventas", folio="123"):
    salida = io.StringIO()
    w = csv.writer(salida, delimiter=";")
    w.writerow(["Tipo Doc", "Folio", "Fecha Docto", "RUT Proveedor" if libro == "compras" else "RUT Cliente",
                "Razon Social", "Monto Exento", "Monto Neto", "Monto IVA", "Monto Total"])
    w.writerow([33, folio, "18/10/2026", EMPRESA["rut"], "Contraparte Ficticia", 0, 100, 19, 119])
    return salida.getvalue().encode()


class Conector:
    """Conector de mentira: entrega un libro por pedido y deja intercalar algo durante la descarga."""

    def __init__(self, durante=None, error=None):
        self.durante, self.error, self.llamadas = durante, error, 0

    def descargar(self, cred, rut, periodo, libro):
        self.llamadas += 1
        if self.durante and self.llamadas == 1:
            self.durante()
        if self.error:
            raise self.error
        return _csv(libro)


def _documentos(empresa_id):
    with sesion() as s:
        return s.scalar(select(func.count()).select_from(Documento).where(Documento.empresa_id == empresa_id))


def _lanzamientos(empresa_id, evento=disparar.EVENTO_LANZADO):
    with sesion() as s:
        return [a for a in s.scalars(select(Auditoria).where(Auditoria.evento == evento))
                if a.detalle.get("empresa") == empresa_id]


# ---------------------------------------------------------------- defecto 4: teléfono de contacto

def _vincular_sin_verificar(uid, telefono):
    """Deja la cuenta como la dejaban las versiones anteriores: huella de acceso sin haber verificado el número."""
    with sesion() as s:
        s.get(Usuario, uid).telefono_hash = otp.huella_telefono(otp.normalizar(telefono))


def _codigo(cliente, telefono):
    assert cliente.post("/api/auth/codigo", json={"telefono": telefono}).status_code == 200
    return cliente.post("/api/auth/codigo/verificar", json={"telefono": telefono, "codigo": otp.ultimo_simulado(telefono)})


def test_d4_vinculo_antiguo_sin_verificar_no_abre_la_cuenta_y_se_retira(cliente):
    telefono = _telefono()
    uid, _, correo = _alta(cliente, telefono)
    _vincular_sin_verificar(uid, telefono)  # dato heredado de antes de la corrección
    cliente.cookies.clear()
    r = _codigo(cliente, telefono)
    assert r.status_code == 200 and r.json().get("nuevo") is True and "user" not in r.json()
    assert cliente.get("/api/auth/yo").status_code == 401
    with sesion() as s:
        assert s.get(Usuario, uid).telefono_hash is None  # deja de servir para entrar; sigue como contacto cifrado
        assert any(a.detalle.get("usuario") == uid for a in s.scalars(
            select(Auditoria).where(Auditoria.evento == "celular_sin_verificar_desvinculado")))
    # quien sí demostró que el número es suyo puede crear su propia cuenta con el pase
    alta = cliente.post("/api/auth/registro-celular", json={
        "pase": r.json()["pase"], "telefono": telefono, "nombre": "Dueña Del Número",
        "consentimiento": {"terminos": True}, "empresa": {"nombre": "Otra Ficticia SpA", "rut": "11.111.111-1"}})
    assert alta.status_code == 201, alta.text
    assert alta.json()["user"]["id"] != uid
    # la cuenta original sigue entrando con su correo y contraseña
    cliente.cookies.clear()
    assert cliente.post("/api/auth/login", json={"email": correo, "password": CLAVE}).status_code == 200


def test_d4_cuenta_que_verifico_su_correo_tampoco_se_abre_por_el_contacto(cliente):
    """Una cuenta antigua que después verificó su correo queda sin contraseña («!»), pero su celular sigue sin verificar."""
    telefono = _telefono()
    uid, _, _ = _alta(cliente, telefono)
    with sesion() as s:
        u = s.get(Usuario, uid)
        u.email_verificado = True  # campos del sobre de la cuenta
        u.password_hash = "!"
    _vincular_sin_verificar(uid, telefono)
    cliente.cookies.clear()
    r = _codigo(cliente, telefono)
    assert r.json().get("nuevo") is True and cliente.get("/api/auth/yo").status_code == 401


@pytest.mark.parametrize("con_marca", [True, False])
def test_d4_celular_verificado_sigue_entrando(cliente, con_marca):
    """Cuenta creada con el celular (nueva, con marca; o anterior a la marca): entra con su código como siempre."""
    telefono = _telefono()
    r = _codigo(cliente, telefono)
    alta = cliente.post("/api/auth/registro-celular", json={
        "pase": r.json()["pase"], "telefono": telefono, "nombre": "Persona Ficticia",
        "consentimiento": {"terminos": True}, "empresa": EMPRESA})
    assert alta.status_code == 201, alta.text
    uid = alta.json()["user"]["id"]
    with sesion() as s:
        u = s.get(Usuario, uid)
        assert u.telefono_verificado is True and u.abrir()["telefono_verificado"] is True
        if not con_marca:  # cuenta de celular creada antes de que existiera la marca: sin valor en ese campo
            u.telefono_verificado = None
    with sesion() as s:
        assert bool(s.get(Usuario, uid).telefono_verificado) is con_marca
    cliente.cookies.clear()
    with sesion() as s:  # salta la espera de un minuto entre códigos
        from app.modelos import CodigoAcceso
        s.execute(delete(CodigoAcceso).where(CodigoAcceso.telefono_hash == otp.huella_telefono(telefono)))
    entrada = _codigo(cliente, telefono)
    assert entrada.status_code == 200 and entrada.json()["user"]["id"] == uid
    assert cliente.get("/api/auth/yo").status_code == 200


# ---------------------------------------------------------------- defecto 7: dueño del bloqueo

def test_d7_ejecucion_sin_bloqueo_no_guarda_ni_libera(cliente):
    _, eid, _ = _alta(cliente)
    _guardar_clave(cliente)
    from app.miva import rcv

    antigua = sync._tomar_ejecucion(eid)
    assert sobre.FORMATO_SELLO.fullmatch(antigua.por) and _estado(eid).en_curso_por == antigua.por
    with sesion() as s:  # el bloqueo venció y otra ejecución tomó la empresa
        sync.estado_de(s, eid).en_curso_desde = antigua.marca - sync.BLOQUEO - timedelta(minutes=1)
    nueva = sync._tomar_ejecucion(eid)
    assert nueva is not None and nueva.marca != antigua.marca and nueva.por != antigua.por
    antes = _estado(eid)
    with pytest.raises(sync.BloqueoPerdido):
        sync._guardar(antigua, "ok", None, exito=True, via="clave", documentos=7)
    with pytest.raises(sync.BloqueoPerdido):
        sync._cargar_libro(antigua, PERIODO, "ventas", rcv.leer(_csv())[1], "huella-ficticia")
    with pytest.raises(sync.BloqueoPerdido):
        sync._renovar(antigua)
    sync._liberar(antigua)  # no hace nada: el bloqueo es de otra
    despues = _estado(eid)
    assert sync._utc(despues.en_curso_desde) == nueva.marca and despues.en_curso_por == nueva.por
    assert (despues.estado, despues.documentos, despues.huellas, despues.ultimo_intento, despues.version) == (
        antes.estado, antes.documentos, antes.huellas, antes.ultimo_intento, antes.version)
    assert _documentos(eid) == 0
    sync._liberar(nueva)
    libre = _estado(eid)
    assert libre.en_curso_desde is None and libre.en_curso_por is None


def test_d7_la_misma_marca_de_tiempo_con_otro_identificador_no_es_la_duena(cliente):
    """El caso que quedaba abierto en teoría: dos ejecuciones con la misma marca de tiempo, al microsegundo. Con el
    identificador al azar (`en_curso_por`) la que no tomó la empresa no puede cargar, guardar, renovar ni soltar."""
    from app.miva import rcv

    _, eid, _ = _alta(cliente)
    _guardar_clave(cliente)
    duena = sync._tomar_ejecucion(eid)
    impostora = sync.Ejecucion(eid, duena.marca, sobre.nuevo_sello())
    for intento in (lambda: sync._guardar(impostora, "ok", None, exito=True, via="clave", documentos=7),
                    lambda: sync._cargar_libro(impostora, PERIODO, "ventas", rcv.leer(_csv())[1], "huella-ficticia"),
                    lambda: sync._renovar(impostora)):
        with pytest.raises(sync.BloqueoPerdido):
            intento()
    sync._liberar(impostora)  # no suelta nada
    e = _estado(eid)
    assert sync._utc(e.en_curso_desde) == duena.marca and e.en_curso_por == duena.por
    assert e.estado == "pendiente" and _documentos(eid) == 0
    # la dueña sigue trabajando como si nada
    sync._renovar(duena)
    assert sync._cargar_libro(duena, PERIODO, "ventas", rcv.leer(_csv())[1], "huella-ficticia") == 1
    assert sync._guardar(duena, "ok", None, exito=True, via="clave", documentos=1) == "ok"
    sync._liberar(duena)
    e = _estado(eid)
    assert e.en_curso_desde is None and e.en_curso_por is None and e.huellas == {f"{PERIODO}:ventas": "huella-ficticia"}


def test_d7_ejecucion_sana_renueva_y_libera_al_terminar(cliente, monkeypatch):
    """Una corrida que avanza mueve su marca (no vence a los 30 minutos) y al final suelta la empresa."""
    _, eid, _ = _alta(cliente)
    _guardar_clave(cliente)
    marcas = []
    conector = Conector()
    descargar = conector.descargar

    def descargar_y_mirar(*a):
        marcas.append(sync._utc(_estado(eid).en_curso_desde))
        return descargar(*a)

    conector.descargar = descargar_y_mirar
    assert sync.sincronizar_empresa(eid, conector=conector, periodos=[PERIODO]) == "ok"
    assert len(marcas) == 2 and marcas[1] > marcas[0]  # la segunda descarga ya ve la marca renovada
    assert _estado(eid).en_curso_desde is None and _documentos(eid) == 2


def test_d7_cuenta_borrada_durante_la_descarga_no_revive_nada(cliente):
    _, eid, _ = _alta(cliente)
    _guardar_clave(cliente)

    def borrar_cuenta():
        assert cliente.post("/api/cuenta/eliminar", json={"password": CLAVE}).status_code == 200

    assert sync.sincronizar_empresa(eid, conector=Conector(durante=borrar_cuenta), periodos=[PERIODO]) == "en_curso"
    assert _estado(eid) is None and _documentos(eid) == 0


def test_d7_tomar_la_empresa_con_hilos_solo_uno_gana(cliente):
    _, eid, _ = _alta(cliente)
    _guardar_clave(cliente)
    partida = threading.Barrier(8)

    def tomar(_):
        partida.wait(timeout=10)
        return sync._tomar_ejecucion(eid)

    with ThreadPoolExecutor(max_workers=8) as hilos:
        ganadoras = [ej for ej in hilos.map(tomar, range(8)) if ej is not None]
    assert len(ganadoras) == 1
    e = _estado(eid)
    assert sync._utc(e.en_curso_desde) == ganadoras[0].marca and e.en_curso_por == ganadoras[0].por
    sync._liberar(ganadoras[0])


def test_d7_quien_toma_la_empresa_espera_a_la_escritura_en_curso(cliente):
    """Bloqueo real entre dos conexiones (fila con FOR UPDATE en PostgreSQL; reserva de escritura en SQLite): si la
    ejecución antigua ya entró a su transacción de escritura, la que viene a tomar la empresa espera a que termine.
    Después la antigua no escribe más. Nunca quedan mezcladas las cargas de dos ejecuciones."""
    from app.miva import carga, rcv

    _, eid, _ = _alta(cliente)
    _guardar_clave(cliente)
    antigua = sync._tomar_ejecucion(eid)
    vencida = antigua.marca - sync.BLOQUEO - timedelta(minutes=1)
    with sesion() as s:  # el bloqueo de la ejecución antigua ya venció, pero ella sigue viva
        sync.estado_de(s, eid).en_curso_desde = vencida
    antigua.marca = vencida
    eventos = []

    def tomar():
        eventos.append(("tomada", sync._tomar_ejecucion(eid)))

    hilo = threading.Thread(target=tomar)
    with sesion() as s:
        sync._exigir_bloqueo(s, antigua)  # la antigua alcanza a entrar a su transacción de escritura
        hilo.start()
        hilo.join(timeout=1.0)
        assert hilo.is_alive() and eventos == []  # la otra espera: no toma la empresa a mitad de la escritura
        eventos.append(("escrito", carga.cargar(s, eid, PERIODO, "ventas", rcv.leer(_csv())[1], origen="sii")))
    hilo.join(timeout=10)
    assert [e[0] for e in eventos] == ["escrito", "tomada"] and eventos[1][1] is not None
    with pytest.raises(sync.BloqueoPerdido):  # desde ahí la antigua ya no puede escribir
        with sesion() as s:
            sync._exigir_bloqueo(s, antigua)
    assert _documentos(eid) == 1  # la carga que alcanzó a entrar quedó completa
    sync._liberar(antigua)  # y tampoco libera el bloqueo de la nueva
    e = _estado(eid)
    assert sync._utc(e.en_curso_desde) == eventos[1][1].marca and e.en_curso_por == eventos[1][1].por
    sync._liberar(eventos[1][1])


# ---------------------------------------------------------------- defecto 8: lo más nuevo manda

def test_d8_desconexion_durante_la_descarga_no_vuelve_a_ok(cliente):
    _, eid, _ = _alta(cliente)
    _guardar_clave(cliente)

    def desconectar():
        assert cliente.delete("/api/empresa/sii", params={"empresa": eid}).status_code == 200

    sync.sincronizar_empresa(eid, conector=Conector(durante=desconectar), periodos=[PERIODO])
    e = _estado(eid)
    assert e.estado == "sin_conectar" and e.solicitada is None
    assert cliente.get("/api/sii/estado").json()["conectado"] is False


def test_d8_resultado_viejo_no_culpa_a_la_clave_nueva(cliente):
    _, eid, _ = _alta(cliente)
    _guardar_clave(cliente, "clave-vieja")
    sync.sincronizar_empresa(eid, periodos=[PERIODO], conector=Conector(
        durante=lambda: _guardar_clave(cliente, "clave-nueva"), error=ClaveInvalida()))
    e = _estado(eid)
    assert (e.estado, e.intentos_fallidos) == ("pendiente", 0) and e.solicitada is not None
    # la pasada siguiente sí usa la clave nueva y cierra el pedido
    assert sync.sincronizar_empresa(eid, conector=Conector(), periodos=[PERIODO]) == "ok"
    e = _estado(eid)
    assert e.estado == "ok" and e.solicitada is None


def test_d8_actualizar_durante_descarga_conserva_el_resultado_y_el_pedido_nuevo(cliente):
    _, eid, _ = _alta(cliente)
    _guardar_clave(cliente)

    def repetir():
        # La corrida pudo haber descargado antes del clic. El pedido se atiende en la próxima pasada.
        for _ in range(3):
            assert cliente.post("/api/sii/sincronizar").status_code == 202

    assert sync.sincronizar_empresa(eid, conector=Conector(durante=repetir), periodos=[PERIODO]) == "pendiente"
    e = _estado(eid)
    assert e.estado == "pendiente" and e.solicitada is not None and e.documentos == 2
    assert _documentos(eid) == 2
    assert sync.sincronizar_empresa(eid, conector=Conector(), periodos=[PERIODO]) == "ok"
    e = _estado(eid)
    assert e.estado == "ok" and e.solicitada is None
    assert _documentos(eid) == 2  # libros iguales: no se vuelven a cargar


def test_d8_clave_nueva_mientras_el_trabajo_guarda_su_resultado_espera_su_turno_y_queda_pendiente(cliente, monkeypatch):
    """Concurrencia real, dos hilos y dos conexiones: el trabajo ya está guardando un resultado bueno (cambia el
    sobre del estado) cuando la persona guarda una clave nueva. La ruta lee la fila para escribir, así que espera a
    que el trabajo termine y escribe encima: responde 200 (no un «recarga la página»), el pedido nuevo queda en la
    cola y lo que el trabajo hizo también queda. Si la ruta leyera sin bloqueo, el control de versión del sobre
    rechazaría su guardado (409) y la clave no quedaría guardada."""
    from app.modelos import Empresa

    _, eid, _ = _alta(cliente)
    _guardar_clave(cliente, "clave-vieja")
    ej = sync._tomar_ejecucion(eid)
    with sesion() as s:
        ej.version = sync._version(s.get(Empresa, eid), sync.estado_de(s, eid))
    dentro, seguir = threading.Event(), threading.Event()
    version = sync._version

    def version_con_pausa(e, est):  # `_guardar` la llama con la fila ya bloqueada, dentro de su transacción
        dentro.set()
        assert seguir.wait(timeout=10)
        return version(e, est)

    monkeypatch.setattr(sync, "_version", version_con_pausa)
    resultados = {}
    trabajo = threading.Thread(target=lambda: resultados.update(
        trabajo=sync._guardar(ej, "ok", None, exito=True, via="clave", documentos=2)))
    web = threading.Thread(target=lambda: resultados.update(web=cliente.put(
        "/api/empresa/sii", json={"rutSii": EMPRESA["rut"], "claveSii": "clave-nueva"}).status_code))
    trabajo.start()
    assert dentro.wait(timeout=10)
    web.start()
    web.join(timeout=1.0)
    assert web.is_alive() and "web" not in resultados  # la ruta espera: no escribe a mitad del guardado del trabajo
    seguir.set()
    trabajo.join(timeout=10)
    web.join(timeout=10)
    assert resultados == {"trabajo": "ok", "web": 200}
    e = _estado(eid)
    assert e.estado == "pendiente" and e.mensaje_codigo == "pendiente" and e.solicitada is not None  # el pedido nuevo
    assert e.documentos == 2 and e.ultima_ok is not None and e.verificado is True  # lo que el trabajo sí hizo
    sync._liberar(ej)
    # la pasada siguiente usa la clave nueva y cierra el pedido
    assert sync.sincronizar_empresa(eid, conector=Conector(), periodos=[PERIODO]) == "ok"
    assert _estado(eid).solicitada is None


# ---------------------------------------------------------------- defecto 9: un Job por pedido

@pytest.fixture
def limpio():
    """Lote 1D.4: un Job lanzado hace menos de ESPERA_JOB o una ejecución en curso, para cualquier empresa, frena los
    demás lanzamientos, y la base se comparte entre pruebas. Cada prueba de lanzamientos parte y termina sin reservas
    (tests/ayuda_disparar.py): las que dejaron otras pruebas son de Jobs de mentira, y las de esta no frenan a las
    siguientes aunque haya adelantado el reloj."""
    sin_reservas()
    yield
    sin_reservas()


@pytest.fixture
def lanzador(monkeypatch, limpio):
    lanzados = []
    monkeypatch.setenv("SII_JOB_INMEDIATO", "projects/qa-ficticio/locations/qa/jobs/sii-ficticio")
    monkeypatch.setattr(disparar, "_lanzar_job", lambda job, empresa: lanzados.append(empresa) or True)
    return lanzados


def test_d9_cuando_el_job_termina_un_pedido_nuevo_lanza_otro(cliente, lanzador, monkeypatch):
    _, eid, _ = _alta(cliente)
    _guardar_clave(cliente)                                    # conecta: primer Job
    assert cliente.post("/api/sii/sincronizar").status_code == 202   # mismo pedido: no lanza otro
    assert lanzador == [eid]
    assert sync.sincronizar_empresa(eid, conector=Conector(), periodos=[PERIODO]) == "ok"  # el Job hizo su trabajo
    # Lote 1D.4: ese Job puede seguir con otras empresas de la cola. Hasta ESPERA_JOB el pedido nuevo queda en cola
    assert cliente.post("/api/sii/sincronizar").status_code == 202
    assert lanzador == [eid] and _estado(eid).solicitada is not None
    reloj = sync.ahora
    monkeypatch.setattr(sync, "ahora", lambda: reloj() + disparar.ESPERA_JOB + timedelta(seconds=1))
    assert cliente.post("/api/sii/sincronizar").status_code == 202   # pasada la espera, el pedido lanza otro Job
    assert lanzador == [eid, eid]


def test_d9_con_una_ejecucion_en_curso_no_lanza_y_el_pedido_queda_en_cola(cliente, lanzador):
    _, eid, _ = _alta(cliente)
    _guardar_clave(cliente)
    assert lanzador == [eid]
    ej = sync._tomar_ejecucion(eid)  # el Job partió y está trabajando
    _guardar_clave(cliente, "clave-nueva")  # actualización legítima mientras tanto
    assert lanzador == [eid]
    assert _estado(eid).solicitada is not None and _estado(eid).estado == "pendiente"
    sync._liberar(ej)


def test_d9_lanzamiento_fallido_se_puede_reintentar(cliente, monkeypatch, limpio):
    _, eid, _ = _alta(cliente)
    resultados = iter([False, True])
    monkeypatch.setenv("SII_JOB_INMEDIATO", "projects/qa-ficticio/locations/qa/jobs/sii-ficticio")
    monkeypatch.setattr(disparar, "_lanzar_job", lambda job, empresa: next(resultados))
    _guardar_clave(cliente)  # el lanzamiento no sale (HTTP de error)
    assert len(_lanzamientos(eid, disparar.EVENTO_NO_LANZADO)) == 1
    assert cliente.post("/api/sii/sincronizar").status_code == 202  # reintenta y ahora sí
    assert len(_lanzamientos(eid)) == 2 and len(_lanzamientos(eid, disparar.EVENTO_NO_LANZADO)) == 1


def test_d9_tope_por_hora_y_job_que_nunca_partio(cliente, lanzador, monkeypatch):
    _, eid, _ = _alta(cliente)
    _guardar_clave(cliente)
    assert lanzador == [eid]
    reloj = sync.ahora
    # pasó la espera y el Job lanzado nunca tomó la empresa: se permite otro
    monkeypatch.setattr(sync, "ahora", lambda: reloj() + disparar.ESPERA_JOB + timedelta(seconds=1))
    assert disparar.sincronizar_ya(eid) is True and lanzador == [eid, eid]
    # tope por hora: con MAX lanzamientos anotados no sale otro, aunque el anterior ya no esté pendiente
    monkeypatch.setattr(disparar, "MAX_LANZAMIENTOS_HORA", 2)
    monkeypatch.setattr(sync, "ahora", lambda: reloj() + 3 * disparar.ESPERA_JOB)
    assert disparar.sincronizar_ya(eid) is False and lanzador == [eid, eid]
    assert _estado(eid).solicitada is not None  # el pedido sigue en cola para la pasada de cada 15 minutos


def test_d9_ocho_pedidos_simultaneos_lanzan_un_solo_job(cliente, lanzador, monkeypatch):
    """Concurrencia real: ocho hilos (como ocho instancias) piden a la vez. En PostgreSQL pasan de a uno por el candado
    de la transacción y por la fila. La ventana de carrera (entre mirar las reservas y confirmar) dura 0,3 s:
    `detalle_auditoria`, que `_reservar` llama después del UPDATE y antes de confirmar, se demora. Sin eso los hilos
    llegaban casi en fila y la prueba no probaba el candado (revisión de 1D.4)."""
    import time

    _, eid, _ = _alta(cliente)
    with sesion() as s:
        sync.estado_de(s, eid)
    original = disparar.detalle_auditoria
    monkeypatch.setattr(disparar, "detalle_auditoria", lambda *a, **k: (time.sleep(0.3), original(*a, **k))[1])
    partida = threading.Barrier(8)

    def pedir(_):
        partida.wait(timeout=10)
        return disparar.sincronizar_ya(eid)

    with ThreadPoolExecutor(max_workers=8) as hilos:
        resultados = list(hilos.map(pedir, range(8)))
    assert resultados.count(True) == 1 and lanzador == [eid]
    assert len(_lanzamientos(eid)) == 1


def test_d9_sin_fila_de_estado_no_lanza(lanzador):
    assert disparar.sincronizar_ya(-12345) is False and lanzador == []


def test_d9_la_reserva_queda_en_la_fila_de_estado_y_la_auditoria_lleva_solo_la_empresa(cliente, lanzador, monkeypatch):
    """El lanzamiento reservado queda en `job_lanzado` (columna en claro, sin contenido) y en la auditoría, cuyo
    detalle es solo el número de la empresa. De las dos sale la regla «no lanzar otro mientras el anterior no parta»:
    «Eliminar mi cuenta» borra la fila, no la auditoría (revisión de 1D.4). El tope por hora se cuenta en la
    auditoría."""
    _, eid, _ = _alta(cliente)
    antes = sync.ahora()
    _guardar_clave(cliente)
    e = _estado(eid)
    assert lanzador == [eid] and antes <= sync._utc(e.job_lanzado) <= sync.ahora()
    assert [a.detalle for a in _lanzamientos(eid)] == [{"empresa": eid}]
    assert sync._utc(_lanzamientos(eid)[0].creado) == sync._utc(e.job_lanzado)
    assert cliente.post("/api/sii/sincronizar").status_code == 202 and lanzador == [eid]  # el Job aún no parte
    # sin la marca de la columna (como queda al borrar la fila) el evento de la auditoría sigue frenando...
    with motor().begin() as con:
        con.execute(SincronizacionSii.__table__.update().where(SincronizacionSii.__table__.c.empresa_id == eid)
                    .values(job_lanzado=None))
    assert cliente.post("/api/sii/sincronizar").status_code == 202 and lanzador == [eid]
    # ...hasta que pasa la espera: ahí el pedido lanza de nuevo
    reloj = sync.ahora
    monkeypatch.setattr(sync, "ahora", lambda: reloj() + disparar.ESPERA_JOB + timedelta(seconds=1))
    assert cliente.post("/api/sii/sincronizar").status_code == 202 and lanzador == [eid, eid]
    assert len(_lanzamientos(eid)) == 2 and _estado(eid).job_lanzado is not None
    # y la reserva no toca el sobre del estado: su versión no cambió con los lanzamientos
    assert _estado(eid).version == e.version


def test_d9_un_lanzamiento_fallido_borra_su_reserva(cliente, monkeypatch, limpio):
    _, eid, _ = _alta(cliente)
    monkeypatch.setenv("SII_JOB_INMEDIATO", "projects/qa-ficticio/locations/qa/jobs/sii-ficticio")
    monkeypatch.setattr(disparar, "_lanzar_job", lambda job, empresa: False)
    _guardar_clave(cliente)
    assert _estado(eid).job_lanzado is None and _estado(eid).solicitada is not None  # sin reserva; el pedido sigue en cola
    assert [a.detalle for a in _lanzamientos(eid, disparar.EVENTO_NO_LANZADO)] == [
        {"empresa": eid, "id": _lanzamientos(eid)[0].id}]

    def revienta(job, empresa):
        raise RuntimeError("sin credenciales")

    monkeypatch.setattr(disparar, "_lanzar_job", revienta)
    assert disparar.sincronizar_ya(eid) is False  # nunca le cae el error a la persona
    assert _estado(eid).job_lanzado is None and len(_lanzamientos(eid, disparar.EVENTO_NO_LANZADO)) == 2


# ---------------------------------------------------------------- defectos 13 y 14: feedback del chat

@pytest.fixture
def chat(cliente, monkeypatch):
    monkeypatch.setattr(kiko.agente, "responder", lambda *a, **k: "Respuesta ficticia.")
    sesion_chat = uuid4().hex

    def conversar(veces=1):
        for _ in range(veces):
            assert cliente.post("/api/chat", json={"sesion": sesion_chat, "mensaje": "Consulta"}).status_code == 200

    def votar(**extra):
        return cliente.post("/api/chat/feedback", json={"sesion": sesion_chat, "util": True, **extra})

    def votos():
        huella = cifrador().indice(sesion_chat, "kiko_feedback")[:12]
        with sesion() as s:
            return s.scalar(select(func.count()).select_from(FeedbackChat)
                            .where(FeedbackChat.respuesta_id.like(huella + "-%")))

    return sesion_chat, conversar, votar, votos


def test_d14_un_voto_por_respuesta(chat):
    _, conversar, votar, votos = chat
    assert votar().status_code == 409 and votos() == 0          # sin respuesta no hay voto
    conversar()
    assert votar().status_code == 200
    r = votar()
    assert r.status_code == 409 and "voto" in r.json()["error"] and votos() == 1   # la misma respuesta, dos veces
    conversar()
    assert votar().status_code == 200 and votos() == 2


def test_d14_la_constancia_no_guarda_la_sesion(chat):
    sesion_chat, conversar, _, _ = chat
    conversar(2)
    with sesion() as s:
        filas = list(s.scalars(select(MensajeProcesado.id_hash)
                               .where(MensajeProcesado.id_hash.in_(kiko._huellas_respuestas(sesion_chat)))))
    assert len(filas) == 2 and all(len(h) == 64 and sesion_chat not in h for h in filas)


def test_d14_votos_simultaneos_no_superan_las_respuestas(chat):
    _, conversar, votar, votos = chat
    conversar()
    partida = threading.Barrier(6)

    def uno(_):
        partida.wait(timeout=10)
        return votar().status_code

    with ThreadPoolExecutor(max_workers=6) as hilos:
        codigos = list(hilos.map(uno, range(6)))
    assert codigos.count(200) == 1 and set(codigos) <= {200, 409} and votos() == 1


def test_d13_motivo_solo_de_la_lista(chat):
    _, conversar, votar, votos = chat
    conversar(2)
    libre = votar(util=False, motivo="Persona Ficticia vive en Calle Imaginaria 12")
    assert libre.status_code == 422 and votos() == 0
    assert votar(util=False, motivo="incorrecta").status_code == 200 and votos() == 1
    with sesion() as s:  # el motivo va dentro del sobre del voto: se lee por su campo, no en la consulta
        motivos = {f.motivo for f in s.scalars(select(FeedbackChat)) if f.motivo is not None}
    assert "incorrecta" in motivos and motivos <= set(kiko.MOTIVOS)


# ---------------------------------------------------------------- defecto 15: fórmulas en el CSV

@pytest.mark.parametrize("valor, esperado", [
    ("=1+1", "'=1+1"), ("+56912345678", "'+56912345678"), ("-1", "'-1"), ("@SUM(1)", "'@SUM(1)"),
    ("  =1+1", "'  =1+1"), ("\t=1+1", "'\t=1+1"), ("\r=1", "'\r=1"),
    ("123", "123"), ("76.086.428-5", "76.086.428-5"), ("", ""), (None, ""), ("A-1", "A-1"),
])
def test_d15_texto_csv(valor, esperado):
    assert cierre.texto_csv(valor) == esperado


def test_d15_libro_de_compras_y_datos_normales_no_cambian(cliente):
    _alta(cliente)
    r = cliente.post(f"/api/rcv?periodo={PERIODO}", files={"archivo": ("c.csv", _csv("compras", folio="=2+2"), "text/csv")})
    assert r.status_code == 200, r.text  # la batería corre con la carga «rcv» encendida (tests/conftest.py)
    filas = list(csv.reader(io.StringIO(cliente.get(f"/api/libros/compras?periodo={PERIODO}").text.lstrip("﻿")),
                            delimiter=";"))
    assert filas[1][1] == "'=2+2" and filas[1][3] == EMPRESA["rut"] and filas[1][4] == "Contraparte Ficticia"
