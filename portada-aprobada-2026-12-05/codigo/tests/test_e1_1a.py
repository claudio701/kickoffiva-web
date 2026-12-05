"""Etapa 1, lote 1A (PLAN-BASE-SII-2026-11-26.md y PLAN-INTEGRACION-CODEX-ETAPA1-2026-11-28.md, B.2): la
sincronización con el SII no pierde meses, no gasta consultas de más y no borra documentos por una respuesta vacía.

Varias vienen de las pruebas de auditoría del 26-11-2026 (_archivo/pruebas-auditoria-sii-2026-11-26) y de la sonda S9 de
la revisión del 28-11, con la aserción invertida: allá pasaban mientras el defecto existía; aquí exigen el resultado
correcto. Datos inventados, RUT de ejemplo, sin red."""

import logging
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select

from app import admin, sobre
from app.db import sesion
from app.miva import carga, conector_sii, cuentas, rcv
from app.miva import sincronizar_sii as sync
from app.miva.conector_sii import (EVENTO_MANDATARIO_BLOQUEADO, VACIO_CONFIRMADO, ClaveInvalida, ConectorSimulado,
                                   Credencial, RcvAsincronoPendiente, RcvSobreLimite, SiiNoDisponible, SinPermiso,
                                   huella_credencial)
from app.miva.modelo_registros_sii import EmpresaAutorizadaSii
from app.modelos import Auditoria
from tests.ayuda_sms import con_sms
from tests.test_miva import COMPRAS, VENTAS
from tests.test_sincronizacion_sii import (P, RUT_DUENA, RUT_EMPRESA, RUT_MANDATARIO, _api_completa, _auditoria,  # noqa: F401
                                           _documentos, _estado, _fila_cruda, _fila_resumen, _guardar_clave, _sii,
                                           cuenta, sin_limites)


# ---------------------------------------------------------------- _fila_cruda sin las columnas con azar

def test_fila_cruda_deja_fuera_las_columnas_con_azar_y_comprueba_su_forma(cuenta):
    """La prueba intermitente de test_clave_guardada_baja_carga_y_calcula (:118): el sobre y el sello son base64url al
    azar y a veces traen «CMD» por pura coincidencia. _fila_cruda los deja fuera de la búsqueda de marcas (igual que
    test_sobre.py) después de comprobar su forma exacta."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    assert sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P]) == "ok"
    est = _estado(empresa_id)
    crudo = _fila_cruda("sincronizaciones_sii", "empresa_id", empresa_id)
    assert est.datos_cifrados not in crudo and est.sello not in crudo
    assert str(est.id) in crudo  # las demás columnas siguen ahí
    docs = _documentos(empresa_id)
    crudo = _fila_cruda("documentos", "empresa_id", empresa_id)
    assert len(docs) == 4
    for d in docs:
        assert sobre.FORMATO_SOBRE.fullmatch(d.datos_cifrados) and re.fullmatch(r"[A-Za-z0-9_-]{22}", d.sello)
        assert d.datos_cifrados not in crudo and d.sello not in crudo and d.particion_hash not in crudo


# ---------------------------------------------------------------- huella del libro (agregado de la revisión de 1C)

def test_la_huella_que_se_guarda_es_la_de_rcv_huella_libro(cuenta):
    """sincronizar_sii._bajar reconoce un archivo ya cargado con rcv.huella_libro, que lleva VERSION_LECTURA: al cambiar
    la manera de leer los montos, los libros ya cargados se vuelven a leer una vez (test_e1_1c.py:116)."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    assert sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P]) == "ok"
    assert _estado(empresa_id).huellas == {f"{P}:compras": rcv.huella_libro(COMPRAS.encode()),
                                           f"{P}:ventas": rcv.huella_libro(VENTAS.encode("latin-1"))}


# ---------------------------------------------------------------- 1A.7 las empresas autorizadas

TERCERO = [{"usrEmpRut": 99999999, "usrEmpDv": "9", "usrPrivilegios": ["CONSULTA"],
            "razonSocONombreEmp": "Otro Cliente Del Contador Ltda"}]


def _autorizadas(empresa_id):
    with sesion() as s:
        return [f.abrir() for f in s.scalars(select(EmpresaAutorizadaSii).where(EmpresaAutorizadaSii.empresa_id == empresa_id))]


def test_empresas_autorizadas_no_se_piden_si_entra_otra_persona(cuenta):
    """Invierte test_empresas_autorizadas_se_piden_y_guardan_aunque_entre_otra_persona (completitud_sii). La consulta
    entrega las empresas de QUIEN ENTRA: con la clave de un tercero (p. ej. su contador) serían las de ese tercero. Lo
    que hubiera quedado guardado de antes se borra."""
    c, empresa_id = cuenta
    _guardar_clave(c)  # entra 11.111.111-1; la empresa es 76.086.428-5
    with sesion() as s:
        s.add(EmpresaAutorizadaSii(empresa_id=empresa_id, rut="99999999-9",
                                   rut_hash=sobre.huella("empresas_autorizadas_sii.rut", empresa_id, "99999999-9")))
    sii = _sii()
    sii.registros_2_0 = {("empresas_autorizadas", RUT_EMPRESA): TERCERO}
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "ok"
    pedidas = {m for m, *_ in sii.__dict__.get("llamadas_2_0", [])}
    assert "empresas_autorizadas" not in pedidas and "f29" in pedidas  # lo demás sí se pide
    assert _autorizadas(empresa_id) == []


def test_empresas_autorizadas_se_piden_si_entra_la_propia_empresa(cuenta):
    c, empresa_id = cuenta
    assert con_sms(c).put("/api/empresa/sii", json={"rutSii": "76.086.428-5", "claveSii": "ClaveInventada1"}).status_code == 200
    sii = _sii()
    propias = [{"usrEmpRut": 76086428, "usrEmpDv": "5", "usrPrivilegios": ["CONSULTA"], "razonSocONombreEmp": "Almacén"}]
    sii.registros_2_0 = {("empresas_autorizadas", RUT_EMPRESA): propias}
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "ok"
    assert ("empresas_autorizadas", "clave", RUT_EMPRESA) in sii.llamadas_2_0
    assert [f["rut"] for f in _autorizadas(empresa_id)] == [RUT_EMPRESA]


# ---------------------------------------------------------------- 1A.4 más de 1.000 documentos

@pytest.mark.parametrize("con_pedido", [True, False], ids=["con_pedido_pendiente", "pasada_diaria"])
@pytest.mark.parametrize("error", [RcvSobreLimite(), RcvAsincronoPendiente()], ids=["sobre_limite", "asincrono_pendiente"])
def test_s9_sobre_limite_y_pendiente_quedan_en_error_interno_fuera_de_la_cola(cuenta, caplog, error, con_pedido):
    """Invierte la sonda S9 (sondas-revision-codex-28-11/test_sonda_revision_asinc_sync.py). Reintentar cada 15 minutos
    no sirve: sin la consulta asíncrona el libro no se puede traer. Queda en «error» con el mensaje «interno» (decisión
    D4, sin texto nuevo), sale de la cola de 15 minutos, la auditoría lo marca como espera y el registro lleva la frase
    fija del conector para que Kickoff lo revise. Cuenta como intento fallido (1A.2) y no borra nada."""
    c, empresa_id = cuenta
    _guardar_clave(c)  # queda pedida: en la cola de 15 minutos
    if not con_pedido:
        assert sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P]) == "ok"
    antes = _estado(empresa_id).intentos_fallidos
    with caplog.at_level(logging.WARNING, logger="kickoffiva.sii"):
        assert sync.sincronizar_empresa(empresa_id, _sii(errores={RUT_DUENA: error}), periodos=[P]) == "error"
    est = _estado(empresa_id)
    assert (est.estado, est.mensaje_codigo) == ("error", "interno")
    assert est.solicitada is None and est.intentos_fallidos == antes + 1
    assert empresa_id not in sync.empresas_a_sincronizar(solo_pendientes=True)
    assert empresa_id in sync.empresas_a_sincronizar(solo_pendientes=False)  # la pasada diaria la retoma
    registro = (f"Empresa={empresa_id}: RCV con más de 1.000 documentos de un tipo en el mes ({error.MOTIVO}); queda en "
                "error sin reintentos cada 15 minutos hasta la pasada diaria (por revisar)")
    assert registro in caplog.text and "sigue en la cola" not in caplog.text
    assert any(r.levelno == logging.WARNING and error.MOTIVO in r.getMessage() for r in caplog.records)
    for dato in ("76086428", "11111111", "Rosa", "ClaveInventada1"):
        assert dato not in caplog.text
    ultimo = _auditoria(empresa_id, "sii_sincronizacion")[-1]
    assert ultimo.evento == sync.EVENTO_ESPERA and ultimo.detalle == {"empresa": empresa_id, "estado": "error", "via": "clave_tercero"}
    if not con_pedido:
        assert len(_documentos(empresa_id)) == 4  # lo cargado antes sigue ahí


def test_sobre_limite_con_un_pedido_nuevo_durante_la_corrida_sigue_en_la_cola(cuenta, caplog):
    """Si la persona pidió algo mientras el trabajo consultaba, su pedido manda (regla de versión de `_guardar`)."""
    c, empresa_id = cuenta
    _guardar_clave(c)

    class PideDuranteLaCorrida(ConectorSimulado):
        def descargar(self, *a):
            with sesion() as s:  # lo que deja «Actualizar ahora»: una solicitud con fecha nueva
                sync.estado_de(s, empresa_id, para_escribir=True).solicitada = sync.ahora() + timedelta(seconds=1)
            raise RcvSobreLimite()

    with caplog.at_level(logging.WARNING, logger="kickoffiva.sii"):
        assert sync.sincronizar_empresa(empresa_id, PideDuranteLaCorrida(), periodos=[P]) == "pendiente"
    assert (f"Empresa={empresa_id}: RCV con más de 1.000 documentos de un tipo en el mes ({RcvSobreLimite.MOTIVO}); "
            "hay un pedido nuevo de la persona: sigue en la cola de 15 minutos") in caplog.text
    assert _estado(empresa_id).solicitada is not None
    assert _auditoria(empresa_id, "sii_sincronizacion")[-1].evento == sync.EVENTO_REEMPLAZADA


# ---------------------------------------------------------------- 1A.2 el tope de reintentos

def test_tres_intentos_fallidos_seguidos_sacan_a_la_empresa_de_la_cola_de_15_minutos(cuenta, caplog):
    """Parte de invertir test_c7 (verificador_sii): un error que se repite no se reintenta cada 15 minutos para siempre.
    Al tercer intento fallido seguido la empresa sale de la cola y espera la pasada diaria. «Actualizar ahora» le da un
    intento más; un resultado bueno vuelve el contador a cero."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    sii = _sii(errores={RUT_DUENA: SiiNoDisponible("ReadTimeout")})
    for i in (1, 2):
        assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "error"
        est = _estado(empresa_id)
        assert est.intentos_fallidos == i and est.solicitada is not None  # todavía en la cola de 15 minutos
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="kickoffiva.sii"):
        assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "error"
    est = _estado(empresa_id)
    assert est.intentos_fallidos == sync.MAX_INTENTOS_COLA == 3 and est.solicitada is None
    assert (est.estado, est.mensaje_codigo) == ("error", "sii_caido")  # lo que ve la persona no cambia
    assert empresa_id not in sync.empresas_a_sincronizar(solo_pendientes=True)
    assert empresa_id in sync.empresas_a_sincronizar(solo_pendientes=False)
    assert (f"Empresa={empresa_id}: 3 intentos fallidos seguidos; sale de la cola de 15 minutos y espera la pasada "
            "diaria") in caplog.text
    assert "sigue en la cola" not in caplog.text  # el registro dice adónde quedó de verdad
    # la persona aprieta «Actualizar ahora»: un intento más, y si vuelve a fallar sale de nuevo de la cola
    assert c.post("/api/sii/sincronizar").status_code == 202
    assert empresa_id in sync.empresas_a_sincronizar(solo_pendientes=True)
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "error"
    est = _estado(empresa_id)
    assert est.intentos_fallidos == 4 and est.solicitada is None
    # cuando vuelve a funcionar, el contador queda en cero
    assert sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P]) == "ok"
    assert _estado(empresa_id).intentos_fallidos == 0


def test_una_clave_nueva_despues_de_una_rechazada_tiene_sus_tres_intentos_en_la_cola(cuenta):
    """Revisión independiente de 1A, hallazgo 5 (sonda S-E invertida). Una clave rechazada (o «sin permiso») ya saca a
    la empresa de la cola hasta que la persona haga algo; el intento siguiente es de una conexión nueva y el tope cuenta
    desde cero. Antes: dos claves mal escritas y la tercera bien, con el SII sin responder, salía de la cola al primer
    intento con la clave nueva (intentos_fallidos=3)."""
    c, empresa_id = cuenta
    for clave in ("ClaveMala1", "ClaveMala2"):
        _guardar_clave(c, clave)
        assert sync.sincronizar_empresa(empresa_id, _sii(errores={RUT_DUENA: ClaveInvalida()}),
                                        periodos=[P]) == "clave_invalida"
        assert _estado(empresa_id).solicitada is None  # no se reintenta hasta que escriba otra
    _guardar_clave(c, "ClaveBuena3")
    caido = _sii(errores={RUT_DUENA: SiiNoDisponible("ReadTimeout")})
    for i in (1, 2):
        assert sync.sincronizar_empresa(empresa_id, caido, periodos=[P]) == "error"
        est = _estado(empresa_id)
        assert est.intentos_fallidos == i and est.solicitada is not None  # sigue en la cola de 15 minutos
    # el tope sigue valiendo para la clave nueva: al tercer intento fallido espera la pasada diaria
    assert sync.sincronizar_empresa(empresa_id, caido, periodos=[P]) == "error"
    est = _estado(empresa_id)
    assert est.intentos_fallidos == sync.MAX_INTENTOS_COLA and est.solicitada is None


def test_sin_permiso_tambien_deja_el_tope_en_cero_para_el_aviso_siguiente(cuenta, mandatario):
    """Lo mismo con el mandato: «sin permiso» espera que la persona revise su autorización en sii.cl y vuelva a avisar.
    Ese aviso parte con sus tres intentos."""
    c, eid = cuenta
    assert c.post("/api/sii/mandatario").status_code in (200, 202)
    assert admin.verificar_mandato(eid) is True
    caido = _ventas_sii(errores={RUT_MANDATARIO: SiiNoDisponible("ReadTimeout")})
    for _ in (1, 2):
        assert sync.sincronizar_empresa(eid, caido, periodos=[P]) == "error"
    assert _estado(eid).intentos_fallidos == 2
    assert sync.sincronizar_empresa(eid, _ventas_sii(errores={RUT_MANDATARIO: SinPermiso()}), periodos=[P]) == "sin_permiso"
    est = _estado(eid)
    assert (est.intentos_fallidos, est.solicitada) == (0, None)
    assert c.post("/api/sii/mandatario").status_code in (200, 202)  # la persona vuelve a avisar
    assert sync.sincronizar_empresa(eid, caido, periodos=[P]) == "error"
    est = _estado(eid)
    assert est.intentos_fallidos == 1 and est.solicitada is not None


# ---------------------------------------------------------------- 1A.3 el corte del mandatario

@pytest.fixture()
def mandatario(monkeypatch):
    """Clave del mandatario propia de cada prueba. La marca del corte queda en la auditoría (la base es compartida) y va
    por la huella de la credencial: con otra clave, las demás pruebas no la ven. Al terminar, este proceso olvida lo que
    supo del corte, como un proceso nuevo."""
    clave = f"ClaveDelMandatario-{uuid.uuid4().hex[:10]}"
    monkeypatch.setenv("SII_MANDATARIO_RUT", "22.222.222-2")
    monkeypatch.setenv("SII_MANDATARIO_CLAVE", clave)
    sync._CORTE.olvidar()
    yield Credencial("mandatario", RUT_MANDATARIO, clave)
    sync._CORTE.olvidar()


def _con_mandato(cliente, monkeypatch) -> int:
    """Persona nueva cuya empresa avisó el mandato y Kickoff ya lo verificó; sin clave propia."""
    from fastapi.testclient import TestClient

    from app.main import app
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    c = TestClient(app, headers={"Origin": "http://testserver"})
    r = c.post("/api/auth/register", json={
        "nombre": "Persona Prueba", "email": f"m-{uuid.uuid4().hex[:8]}@example.com", "password": "clave-segura-1",
        "consentimiento": {"terminos": True},
        "empresa": {"nombre": "Empresa Prueba SpA", "rut": "76.086.428-5", "regimen": "propyme_general"}})
    assert r.status_code == 201, r.text
    eid = r.json()["empresa"]["id"]
    assert c.post("/api/sii/mandatario").status_code in (200, 202)
    assert admin.verificar_mandato(eid) is True
    return eid


def _cortes(cred):
    with sesion() as s:
        return [a for a in s.scalars(select(Auditoria).where(Auditoria.evento == EVENTO_MANDATARIO_BLOQUEADO)
                                     .order_by(Auditoria.id))
                if a.detalle == {"credencial": huella_credencial(cred)}]


def _ventas_sii(**extra):
    return ConectorSimulado(respuestas={(RUT_EMPRESA, P, "ventas"): VENTAS.encode("latin-1")}, **extra)


def test_c6_clave_del_mandatario_rechazada_corta_la_via_con_un_solo_ingreso_fallido(cliente, monkeypatch, caplog,
                                                                                   mandatario):
    """Invierte test_c6_clave_mandatario_rechazada_se_prueba_con_cada_empresa_y_queda_en_cola (verificador_sii). Con 3
    empresas hay 1 solo ingreso fallido; las empresas salen de la cola de 15 minutos; queda un evento durable con la
    huella de la credencial (sin RUT ni clave) y un registro CRITICAL. En la pasada siguiente, 0 ingresos."""
    ids = [_con_mandato(cliente, monkeypatch) for _ in range(3)]
    sii = _ventas_sii(errores={RUT_MANDATARIO: ClaveInvalida()})
    with caplog.at_level(logging.WARNING, logger="kickoffiva.sii"):
        for eid in ids:
            assert sync.sincronizar_empresa(eid, sii, periodos=[P]) == "error"
    assert [v for v, *_ in sii.llamadas].count("mandatario") == 1
    pendientes = sync.empresas_a_sincronizar(solo_pendientes=True)
    for eid in ids:
        est = _estado(eid)
        assert (est.estado, est.mensaje_codigo, est.solicitada) == ("error", "interno", None)
        assert eid not in pendientes and eid in sync.empresas_a_sincronizar(solo_pendientes=False)
    cortes = _cortes(mandatario)
    assert len(cortes) == 1 and re.fullmatch(r"[0-9a-f]{64}", cortes[0].detalle["credencial"])
    assert mandatario.clave not in str(cortes[0].detalle) and "22222222" not in str(cortes[0].detalle)
    criticos = [r.getMessage() for r in caplog.records if r.levelno == logging.CRITICAL]
    assert len(criticos) == 1 and "rechazó la clave del Mandatario Digital" in criticos[0]
    assert mandatario.clave not in caplog.text
    # la pasada siguiente, en un proceso nuevo: la marca durable corta la vía antes de pedir nada
    sync._CORTE.olvidar()
    for eid in ids:
        assert sync.sincronizar_empresa(eid, sii, periodos=[P]) == "error"
    assert [v for v, *_ in sii.llamadas].count("mandatario") == 1 and len(_cortes(mandatario)) == 1


def test_la_marca_se_levanta_con_la_orden_de_admin(cliente, monkeypatch, capsys, mandatario):
    eid = _con_mandato(cliente, monkeypatch)
    assert sync.sincronizar_empresa(eid, _ventas_sii(errores={RUT_MANDATARIO: ClaveInvalida()}), periodos=[P]) == "error"
    (corte,) = _cortes(mandatario)
    assert corte.id in dict(admin.marcas_mandatario())
    # sin número: lista los cortes vigentes; con un número que no es un corte vigente, no hace nada
    admin.main(["levantar-mandatario"])
    assert f"{corte.id} (" in capsys.readouterr().out
    assert admin.levantar_mandatario(corte.id + 100_000) == []
    assert admin.levantar_mandatario(corte.id) == [corte.id]
    assert corte.id not in dict(admin.marcas_mandatario())
    assert admin.levantar_mandatario(corte.id) == []  # ya levantada
    with sesion() as s:
        levantado = s.scalars(select(Auditoria).where(Auditoria.evento == sync.EVENTO_MANDATARIO_LEVANTADO)
                              .order_by(Auditoria.id.desc())).first()
    assert levantado.detalle == {"id": corte.id}
    # un proceso nuevo vuelve a usar la vía (aquí la clave ya sirve)
    sync._CORTE.olvidar()
    sii = _ventas_sii()
    assert sync.sincronizar_empresa(eid, sii, periodos=[P]) == "ok"
    assert {v for v, *_ in sii.llamadas} == {"mandatario"}


def test_otra_clave_del_mandatario_no_queda_cortada(cliente, monkeypatch, mandatario):
    eid = _con_mandato(cliente, monkeypatch)
    assert sync.sincronizar_empresa(eid, _ventas_sii(errores={RUT_MANDATARIO: ClaveInvalida()}), periodos=[P]) == "error"
    monkeypatch.setenv("SII_MANDATARIO_CLAVE", mandatario.clave + "-nueva")  # se cambió en Secret Manager
    sync._CORTE.olvidar()
    sii = _ventas_sii()
    assert sync.sincronizar_empresa(eid, sii, periodos=[P]) == "ok"
    assert {v for v, *_ in sii.llamadas} == {"mandatario"}


def test_con_el_mandatario_cortado_entra_con_la_clave_propia(cuenta, mandatario):
    c, empresa_id = cuenta
    _guardar_clave(c)
    c.post("/api/sii/mandatario")
    admin.verificar_mandato(empresa_id)
    assert sync.sincronizar_empresa(empresa_id, _sii(errores={RUT_MANDATARIO: ClaveInvalida()}), periodos=[P]) == "ok"
    assert _estado(empresa_id).via == "clave"
    sii = _sii()
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "ok"
    assert {v for v, *_ in sii.llamadas} == {"clave"}  # la vía cortada ni se intenta


def test_varios_hilos_a_la_vez_hacen_un_solo_ingreso_fallido(cliente, monkeypatch, mandatario):
    """El trabajo corre varias empresas en paralelo (SII_PARALELO): mientras un hilo hace el primer ingreso con la clave
    del mandatario, los demás esperan su resultado en vez de probar la misma clave."""
    ids = [_con_mandato(cliente, monkeypatch) for _ in range(3)]

    class Lento(ConectorSimulado):
        def descargar(self, credencial, *a):
            time.sleep(0.3)  # el primer ingreso tarda: los otros hilos alcanzan a llegar
            return super().descargar(credencial, *a)

    sii = Lento(respuestas={(RUT_EMPRESA, P, "ventas"): VENTAS.encode("latin-1")},
                errores={RUT_MANDATARIO: ClaveInvalida()})
    resultados = []
    hilos = [threading.Thread(target=lambda i=i: resultados.append(sync.sincronizar_empresa(i, sii, periodos=[P])))
             for i in ids]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join(timeout=60)
    assert resultados == ["error"] * 3
    assert [v for v, *_ in sii.llamadas].count("mandatario") == 1 and len(_cortes(mandatario)) == 1


def test_levantar_un_corte_levanta_los_demas_cortes_de_la_misma_clave(cliente, monkeypatch, capsys, mandatario):
    """Revisión independiente de 1A, hallazgo 3 (sonda S-C invertida). La pasada diaria y la de pendientes (o dos
    tareas) pueden partir antes del primer corte: cada proceso hace su ingreso fallido y deja su propio evento, con la
    misma huella. `levantar-mandatario N` levanta todos los cortes vigentes de esa clave: si levantara solo N, el otro
    seguiría cortando la vía aunque la orden diga que el trabajo vuelve a usarla. Los cortes de otras claves quedan."""
    e1 = _con_mandato(cliente, monkeypatch)
    e2 = _con_mandato(cliente, monkeypatch)
    h = huella_credencial(mandatario)
    malo = _ventas_sii(errores={RUT_MANDATARIO: ClaveInvalida()})
    assert sync.sincronizar_empresa(e1, malo, periodos=[P]) == "error"  # proceso A: corte 1
    sync._CORTE.olvidar()
    sync._CORTE._leidas.add(h)  # proceso B: leyó las marcas antes de que A escribiera la suya
    assert sync.sincronizar_empresa(e2, malo, periodos=[P]) == "error"  # proceso B: corte 2
    cortes = _cortes(mandatario)
    assert len(cortes) == 2
    with sesion() as s:
        otras = {i for i, huella in sync.marcas_vigentes(s).items() if huella != h}
    admin.main(["levantar-mandatario", str(cortes[0].id)])
    salida = capsys.readouterr().out
    assert "vuelve a usar la clave del mandatario" in salida and str(cortes[1].id) in salida
    with sesion() as s:
        vigentes = sync.marcas_vigentes(s)
    assert h not in vigentes.values() and set(vigentes) == otras
    sync._CORTE.olvidar()  # proceso nuevo; la clave ya se arregló
    bueno = _ventas_sii()
    assert sync.sincronizar_empresa(e1, bueno, periodos=[P]) == "ok"
    assert {v for v, *_ in bueno.llamadas} == {"mandatario"}


def test_soltar_no_borra_el_primer_ingreso_de_otro_hilo(cliente, mandatario):
    """Revisión independiente de 1A, hallazgo 4. Solo el hilo que hace el primer ingreso puede soltarlo. Otro hilo que
    se cansó de esperar (SiiNoDisponible en `entrar`) pasa igual por el `finally` que llama `soltar`."""
    h = huella_credencial(mandatario)
    entro = []
    probador = threading.Thread(target=lambda: entro.append(sync._CORTE.entrar(h)))
    probador.start()
    probador.join(timeout=30)
    assert entro == [True] and sync._CORTE._estado[h] == sync._CORTE.PROBANDO
    sync._CORTE.soltar(h)  # este hilo no hace el primer ingreso
    assert sync._CORTE._estado.get(h) == sync._CORTE.PROBANDO


def test_un_hilo_que_se_cansa_de_esperar_no_deja_probar_la_clave_a_otro(cliente, monkeypatch, mandatario):
    """Revisión independiente de 1A, hallazgo 4 (sonda S-D invertida, sin depender de tiempos). A hace el primer
    ingreso y tarda; C espera su resultado; B se cansa de esperar. Antes, el `soltar` de B borraba el «probando» de A y
    C entraba a probar la misma clave en paralelo: dos ingresos fallidos con la clave mala. 1A.3 promete uno."""
    ids = [_con_mandato(cliente, monkeypatch) for _ in range(3)]
    en_curso, terminar, c_espera = threading.Event(), threading.Event(), threading.Event()

    class Lento(ConectorSimulado):
        def descargar(self, credencial, *a):
            self.llamadas.append((credencial.via, *a))
            if len(self.llamadas) == 1:  # el primer ingreso tarda hasta que la prueba lo suelte
                en_curso.set()
                terminar.wait(timeout=30)
            raise ClaveInvalida()

    sii = Lento()
    entrar = sync._CORTE.entrar

    def entrar_observado(huella):
        if threading.current_thread().name == "C":
            c_espera.set()
        return entrar(huella)

    monkeypatch.setattr(sync._CORTE, "entrar", entrar_observado)
    resultados = {}

    def hilo(nombre, eid):
        t = threading.Thread(name=nombre, target=lambda: resultados.__setitem__(
            nombre, sync.sincronizar_empresa(eid, sii, periodos=[P])))
        t.start()
        return t

    a = hilo("A", ids[0])
    assert en_curso.wait(timeout=30)  # A está en su primer ingreso
    monkeypatch.setattr(sync, "ESPERA_PRIMER_INGRESO", 30)
    c = hilo("C", ids[2])
    assert c_espera.wait(timeout=30)
    time.sleep(0.3)  # C ya espera el resultado de A (no lee la auditoría: A ya la leyó)
    monkeypatch.setattr(sync, "ESPERA_PRIMER_INGRESO", 0.2)
    b = hilo("B", ids[1])
    b.join(timeout=30)
    assert resultados["B"] == "error"  # se cansó de esperar: como un SII que no respondió
    time.sleep(0.3)  # si B hubiera soltado el primer ingreso de A, C ya estaría probando la clave
    terminar.set()
    a.join(timeout=30)
    c.join(timeout=30)
    assert resultados == {"A": "error", "B": "error", "C": "error"}
    assert [v for v, *_ in sii.llamadas].count("mandatario") == 1 and len(_cortes(mandatario)) == 1


# ---------------------------------------------------------------- 1A.5 el libro que queda vacío

def _cierre(c, periodo=P):
    r = c.get(f"/api/cierre/actual?periodo={periodo}")
    assert r.status_code == 200, r.text
    return r.json()


def _vacio(**libros):
    """Conector simulado que responde VACIO_CONFIRMADO (el proveedor confirmó `data: []`) en los libros que no se dan."""
    respuestas = {(RUT_EMPRESA, P, libro): libros.get(libro, VACIO_CONFIRMADO) for libro in ("compras", "ventas")}
    return ConectorSimulado(respuestas=respuestas)


def test_carga_acepta_una_lista_vacia_y_deja_el_libro_en_cero(cuenta):
    """1A.5: «hay que revisar que carga.cargar acepte una lista vacía». Borra los documentos y los asientos de ese libro
    y período, y nada más."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    assert sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P]) == "ok"
    with sesion() as s:
        assert carga.cargar(s, empresa_id, P, "compras", [], origen="sii") == 0
    assert _documentos(empresa_id, "compras") == [] and len(_documentos(empresa_id, "ventas")) == 3
    cierre = _cierre(c)
    assert cierre["creditoFiscal"] == 0 and cierre["debitoFiscal"] == 266_000
    from app import contabilidad
    with sesion() as s:  # sin asientos de compras: solo quedan los de las 3 ventas
        assert len(contabilidad.libro_diario(s, empresa_id, P)) == 3


def test_libro_vacio_con_clave_propia_conserva_credito_y_huella(cuenta):
    c, empresa_id = cuenta
    assert con_sms(c).put("/api/empresa/sii", json={"rutSii": "76.086.428-5", "claveSii": "ClaveInventada1"}).status_code == 200
    primero = ConectorSimulado(respuestas={(RUT_EMPRESA, P, "compras"): COMPRAS.encode(), (RUT_EMPRESA, P, "ventas"): None})
    assert sync.sincronizar_empresa(empresa_id, primero, periodos=[P]) == "ok"
    huella = _estado(empresa_id).huellas[f"{P}:compras"]
    vacio = _api_completa(lambda req: httpx.Response(200, json={"data": []}))
    assert vacio.descargar(Credencial("clave", RUT_DUENA, "x"), RUT_EMPRESA, P, "compras") is VACIO_CONFIRMADO
    assert sync.sincronizar_empresa(empresa_id, vacio, periodos=[P]) == "error"
    assert _cierre(c)["creditoFiscal"] == 380_000
    assert len(_documentos(empresa_id, "compras")) == 1
    assert _estado(empresa_id).huellas[f"{P}:compras"] == huella
    assert sync.sincronizar_empresa(empresa_id, primero, periodos=[P]) == "ok"


def test_un_libro_vacio_junto_a_otro_con_datos_conserva_ambos(cliente, monkeypatch, mandatario):
    eid = _con_mandato(cliente, monkeypatch)
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    huella = _estado(eid).huellas[f"{P}:compras"]
    assert sync.sincronizar_empresa(eid, _vacio(ventas=VENTAS.encode("latin-1")), periodos=[P]) == "error"
    assert len(_documentos(eid, "compras")) == 1 and len(_documentos(eid, "ventas")) == 3
    assert _estado(eid).huellas[f"{P}:compras"] == huella


def test_todo_vacio_con_el_mandatario_no_borra_y_queda_por_revisar(cliente, monkeypatch, caplog, mandatario):
    """Regla obligatoria «todo vacío no borra» (riesgo 3 del plan): un proveedor podría responder `data: []` ante un
    mandato revocado (pendiente A-02). Si todos los libros de la corrida llegan vacíos y no entra la propia empresa
    verificada, no se borra nada: la empresa queda en «error» con el mensaje «interno» («Ya estamos revisando», sin
    texto nuevo), fuera de la cola de 15 minutos, y el registro lo marca por revisar."""
    eid = _con_mandato(cliente, monkeypatch)
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    c_antes = len(_documentos(eid))
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="kickoffiva.sii"):
        assert sync.sincronizar_empresa(eid, _vacio(), periodos=[P]) == "error"
    assert len(_documentos(eid)) == c_antes == 4  # nada borrado
    est = _estado(eid)
    assert (est.estado, est.mensaje_codigo, est.solicitada) == ("error", "interno", None)
    assert set(est.huellas) == {f"{P}:compras", f"{P}:ventas"}  # las huellas de lo cargado siguen
    assert (f"Empresa={eid}: el proveedor respondió sin documentos en un libro con datos guardados: "
            "se conserva la carga; por revisar") in caplog.text


def test_todo_vacio_con_una_clave_sin_verificar_no_borra_lo_que_subio_la_persona(cuenta):
    c, empresa_id = cuenta
    _guardar_clave(c)  # su clave, pero la empresa no está verificada: nunca le llegaron documentos por el SII
    r = c.post(f"/api/rcv?periodo={P}", files={"archivo": ("ventas.csv", VENTAS.encode("latin-1"), "text/csv")})
    assert r.status_code == 200 and _estado(empresa_id).verificado is False
    assert sync.sincronizar_empresa(empresa_id, _vacio(), periodos=[P]) == "error"
    assert len(_documentos(empresa_id, "ventas")) == 3
    assert (_estado(empresa_id).estado, _estado(empresa_id).mensaje_codigo) == ("error", "interno")


def test_todo_vacio_con_la_clave_de_un_tercero_no_borra_aunque_la_empresa_este_verificada(cuenta, caplog):
    """Revisión independiente de 1A, hallazgo 1 (sonda S-B invertida). La clave guardada es de un tercero (11.111.111-1;
    la empresa es 76.086.428-5): su contador, o el representante con su RUT personal. Su primera corrida trae documentos
    y deja la empresa verificada. Si después el tercero pierde el poder y el proveedor responde `data: []` en todo
    (riesgo 3, A-02: el mismo caso del mandatario revocado), no se borra nada: la excepción a «todo vacío no borra» es
    solo para la clave de la propia empresa."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    assert sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P]) == "ok"
    assert len(_documentos(empresa_id)) == 4 and _estado(empresa_id).verificado is True
    assert conector_sii._entra_la_empresa(Credencial("clave", RUT_DUENA, "x"), RUT_EMPRESA) is False
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="kickoffiva.sii"):
        assert sync.sincronizar_empresa(empresa_id, _vacio(), periodos=[P]) == "error"
    assert len(_documentos(empresa_id)) == 4  # nada borrado
    est = _estado(empresa_id)
    assert (est.estado, est.mensaje_codigo, est.solicitada) == ("error", "interno", None)
    assert set(est.huellas) == {f"{P}:compras", f"{P}:ventas"}
    assert (f"Empresa={empresa_id}: el proveedor respondió sin documentos en un libro con datos guardados: "
            "se conserva la carga; por revisar") in caplog.text


def test_todo_vacio_sin_nada_guardado_queda_ok(cuenta):
    """Sin documentos guardados en esos libros no hay nada que proteger: la corrida termina bien."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    assert sync.sincronizar_empresa(empresa_id, _vacio(), periodos=[P]) == "ok"
    assert _documentos(empresa_id) == []


def test_todo_vacio_con_el_mandatario_prueba_la_clave_propia_antes_de_dejarlo_por_revisar(cuenta, mandatario):
    """Si el mandatario trae todo vacío y la persona también dejó su clave, se pregunta con su clave: si con ella llegan
    los libros, la corrida termina bien con lo que trajo."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    c.post("/api/sii/mandatario")
    admin.verificar_mandato(empresa_id)
    assert sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P]) == "ok" and len(_documentos(empresa_id)) == 4

    class MandatoRevocado(ConectorSimulado):
        def descargar(self, credencial, rut_empresa, periodo, libro):
            self.llamadas.append((credencial.via, rut_empresa, periodo, libro))
            if credencial.via == "mandatario":
                return VACIO_CONFIRMADO
            return self.respuestas.get((rut_empresa, periodo, libro))

    sii = MandatoRevocado(respuestas=_sii().respuestas)
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "ok"
    assert {v for v, *_ in sii.llamadas} == {"mandatario", "clave"}
    assert len(_documentos(empresa_id)) == 4 and _estado(empresa_id).via == "clave"


# ---------------------------------------------------------------- integración 1B.2 + 1A.4 + 1A.5 con ConectorApi

DOC_COMPRA = {"detTipoDoc": None, "detRutDoc": 11111111, "detDvDoc": "1", "detRznSoc": "Proveedor Ltda", "detNroDoc": 900,
              "detFchDoc": "05/10/2026", "detMntExe": 0, "detMntNeto": 2_000_000, "detMntIVA": 380_000,
              "detMntTotal": 2_380_000}
DOC_VENTA = {**DOC_COMPRA, "detRutDoc": 76086428, "detDvDoc": "5", "detRznSoc": "Cliente Uno SpA", "detNroDoc": 101,
             "detMntNeto": 1_000_000, "detMntIVA": 190_000, "detMntTotal": 1_190_000}


def _proveedor(compras: int | None, ventas: int | None):
    """Proveedor de prueba por HTTP (el mismo ConectorApi de producción, con transporte falso). `compras`/`ventas`:
    cuántas facturas 33 dice el resumen del libro (None = `data: []`, el libro está vacío). El detalle entrega una."""
    cantidades = {"compras": compras, "ventas": ventas}

    def manejador(req):
        p = req.url.path.split("/")
        libro = p[2]
        if p[3] == "resumen":
            n = cantidades.get(libro)
            if p[-1] != "REGISTRO" or not n:
                return httpx.Response(200, json={"data": []})
            doc = DOC_COMPRA if libro == "compras" else DOC_VENTA
            return httpx.Response(200, json={"data": [_fila_resumen(33, True, n, neto=doc["detMntNeto"] * n,
                                                                    iva=doc["detMntIVA"] * n, total=doc["detMntTotal"] * n)]})
        if p[3] == "observados":
            return httpx.Response(200, json={"data": []})
        return httpx.Response(200, json={"data": [DOC_COMPRA if libro == "compras" else DOC_VENTA]})

    return _api_completa(manejador)


def test_integracion_conector_api_vacio_confirmado_y_sobre_limite(cuenta, caplog):
    """El ConectorApi real (1B.2) entrega VACIO_CONFIRMADO y RcvSobreLimite, y la sincronización (1A.4 y 1A.5) los
    trata: un libro vacío conserva lo cargado; más de 1.000 facturas de un tipo
    deja la empresa en error «interno» fuera de la cola, sin tocar lo cargado."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    assert sync.sincronizar_empresa(empresa_id, _proveedor(1, 1), periodos=[P]) == "ok"
    assert (_cierre(c)["creditoFiscal"], _cierre(c)["debitoFiscal"]) == (380_000, 190_000)
    # la compra sale del Registro: el resumen de compras viene vacío (VACIO_CONFIRMADO) y ventas trae su factura
    vacio = _proveedor(None, 1)
    assert vacio.descargar(Credencial("clave", RUT_DUENA, "x"), RUT_EMPRESA, P, "compras") is VACIO_CONFIRMADO
    assert sync.sincronizar_empresa(empresa_id, _proveedor(None, 1), periodos=[P]) == "error"
    assert (_cierre(c)["creditoFiscal"], _cierre(c)["debitoFiscal"]) == (380_000, 190_000)
    # más de 1.000 ventas en el mes: sin la consulta asíncrona, RcvSobreLimite
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="kickoffiva.sii"):
        assert sync.sincronizar_empresa(empresa_id, _proveedor(1, 1001), periodos=[P]) == "error"
    est = _estado(empresa_id)
    assert (est.estado, est.mensaje_codigo, est.solicitada) == ("error", "interno", None)
    assert RcvSobreLimite.MOTIVO in caplog.text
    assert _cierre(c)["debitoFiscal"] == 190_000  # lo cargado sigue ahí


def test_integracion_conector_api_todo_vacio_con_el_mandatario_no_borra(cliente, monkeypatch, mandatario):
    eid = _con_mandato(cliente, monkeypatch)
    assert sync.sincronizar_empresa(eid, _proveedor(1, 1), periodos=[P]) == "ok"
    assert sync.sincronizar_empresa(eid, _proveedor(None, None), periodos=[P]) == "error"
    assert len(_documentos(eid)) == 2
    assert (_estado(eid).estado, _estado(eid).mensaje_codigo) == ("error", "interno")


# ---------------------------------------------------------------- 1A.1 la racha, 1A.6 la primera carga en dos tiempos

@pytest.fixture()
def reloj(monkeypatch):
    """Fija la hora del trabajo (sync.ahora, en UTC). De ella salen los meses que se piden (en hora de Chile) y la marca
    `ultima_ok`. Parte el 5 de noviembre de 2026: el mes anterior es P (octubre). No en octubre: las fechas en claro de
    la fila de estado llevarían «2026-10», una de las marcas que test_sobre.py busca en toda la base compartida.
    reloj(2026, 5, 15) la mueve."""
    hora = {"t": datetime(2026, 11, 5, 15, tzinfo=timezone.utc)}
    monkeypatch.setattr(sync, "ahora", lambda: hora["t"])

    def mover(anio, mes, dia=15, h=15):
        hora["t"] = datetime(anio, mes, dia, h, tzinfo=timezone.utc)
    return mover


def _meses(llamadas) -> set[str]:
    return {periodo for _, _, periodo, _ in llamadas}


def test_plan_de_periodos():
    """Qué meses pide cada corrida automática. Del más nuevo al más antiguo; la historia, de a 2 meses por pasada."""
    hoy = datetime(2026, 5, 15, 12, tzinfo=sync.CHILE)
    lleno = {f"{p}:{l}": "h" for p in sync.periodos_a_bajar(True, hoy) for l in ("compras", "ventas")}
    # primera vez: solo el mes actual y el anterior
    assert sync.plan_de_periodos(None, {}, hoy) == (["2026-05", "2026-04"], [])
    # día a día, con la historia completa: los mismos dos meses
    ayer = datetime(2026, 5, 14, 12, tzinfo=timezone.utc)
    assert sync.plan_de_periodos(ayer, lleno, hoy) == (["2026-05", "2026-04"], [])
    # con historia por traer: los dos meses más nuevos que falten
    sin_historia = {k: v for k, v in lleno.items() if k[:7] >= "2026-02"}
    assert sync.plan_de_periodos(ayer, sin_historia, hoy) == (["2026-05", "2026-04"], ["2026-01", "2025-12"])
    # un mes al que le falta un libro no está completo
    medio = {k: v for k, v in lleno.items() if k != "2026-01:ventas"}
    assert sync.plan_de_periodos(ayer, medio, hoy) == (["2026-05", "2026-04"], ["2026-01"])
    # racha: la última corrida buena fue en enero; enero (que iba a medias) se vuelve a pedir y los meses sin nada
    # entran como historia
    enero = datetime(2026, 1, 15, 15, tzinfo=timezone.utc)
    racha = {k: v for k, v in lleno.items() if k[:7] not in ("2026-02", "2026-03")}
    assert sync.plan_de_periodos(enero, racha, hoy) == (["2026-05", "2026-04", "2026-01", "2025-12"], ["2026-03", "2026-02"])
    # un mes marcado con más de 1.000 documentos no se vuelve a pedir, ni dentro de una racha
    marcado = {**racha, "2026-01:compras": sync.HUELLA_SOBRE_LIMITE}
    assert sync.plan_de_periodos(enero, marcado, hoy) == (["2026-05", "2026-04", "2025-12"], ["2026-03", "2026-02"])
    # el tope: nunca más de 12 meses atrás
    hace_dos_anios = datetime(2024, 5, 15, 15, tzinfo=timezone.utc)
    refresco, historia = sync.plan_de_periodos(hace_dos_anios, lleno, hoy)
    assert len(refresco) == 12 and min(refresco) == "2025-06" and historia == []


def test_meses_de_una_racha_sin_sincronizar_se_bajan_al_volver(cuenta, reloj):
    """Invierte test_meses_de_una_racha_sin_sincronizar_no_se_bajan_nunca (auditoria_sii). De febrero a abril ninguna
    corrida termina bien; en mayo se piden de febrero a mayo (y enero, que en la última corrida buena iba a medias), y
    el remanente de mayo da 0."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    ventas_feb = ("Nro;Tipo Doc;Tipo Venta;Rut cliente;Razon Social;Folio;Fecha Docto;Monto Exento;Monto Neto;"
                  "Monto IVA;Monto total\n1;33;Del Giro;76086428-5;Cliente Uno SpA;300;10/02/2026;0;3000000;570000;3570000\n")
    sii = ConectorSimulado(respuestas={(RUT_EMPRESA, "2026-01", "compras"): COMPRAS.encode(),  # crédito 380.000
                                       (RUT_EMPRESA, "2026-02", "ventas"): ventas_feb.encode()})  # débito 570.000
    reloj(2026, 1, 15)
    assert sync.sincronizar_empresa(empresa_id, sii) == "ok"  # primera vez: enero y diciembre
    assert _meses(sii.llamadas) == {"2026-01", "2025-12"}
    sii.errores[RUT_DUENA] = SinPermiso()
    for mes in (2, 3, 4):
        reloj(2026, mes, 15)
        assert sync.sincronizar_empresa(empresa_id, sii) == "sin_permiso"
    del sii.errores[RUT_DUENA]
    sii.llamadas.clear()
    reloj(2026, 5, 15)
    assert sync.sincronizar_empresa(empresa_id, sii) == "ok"
    assert {"2026-02", "2026-03", "2026-04", "2026-05"} <= _meses(sii.llamadas)  # febrero y marzo ya no se pierden
    assert _meses(sii.llamadas) == {"2025-12", "2026-01", "2026-02", "2026-03", "2026-04", "2026-05"}
    feb = _cierre(c, "2026-02")
    assert feb["documentos"] == 1 and feb["debitoFiscal"] == 570_000
    assert _cierre(c, "2026-05")["remanenteAnterior"] == 0  # la venta de febrero se comió el remanente de enero


def test_c9_la_primera_carga_va_en_dos_tiempos(cuenta, reloj):
    """Adapta test_c9_consultas_de_la_primera_carga (verificador_sii). La primera pasada pide solo el mes actual y el
    anterior: unas 35 consultas o menos, contra 194 de los 12 meses. La historia llega en las pasadas diarias, de a dos
    meses, sin volver a pedir los meses que ya están; con la historia completa, la pasada diaria pide dos meses."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    pedidos = []

    def doc(tipo, folio):
        return {"detTipoDoc": None, "detRutDoc": 11111111, "detDvDoc": "1", "detRznSoc": "X", "detNroDoc": folio,
                "detFchDoc": "10/10/2026", "detMntExe": 0, "detMntNeto": 100_000, "detMntIVA": 19_000,
                "detMntTotal": 119_000}

    tipos = {"compras": {33: 5, 34: 1, 61: 1}, "ventas": {33: 5, 61: 1}}

    def manejador(req):
        pedidos.append(req.url.path)
        p = req.url.path.split("/")
        libro = p[2]
        if p[3] == "resumen":
            if p[-1] == "REGISTRO" or libro == "ventas":
                filas = [_fila_resumen(t, True, n, neto=100_000 * n, iva=19_000 * n, total=119_000 * n)
                         for t, n in tipos[libro].items()]
                return httpx.Response(200, json={"data": filas})
            return httpx.Response(200, json={"data": []})
        if p[3] == "observados":
            return httpx.Response(200, json={"data": []})
        tipo = int(p[-2]) if libro == "compras" else int(p[-1])
        return httpx.Response(200, json={"data": [doc(tipo, 1000 + i) for i in range(tipos[libro].get(tipo, 0))]})

    def meses_pedidos():
        return {p.split("/")[5] for p in pedidos}

    # el ritmo del conector (50 consultas por minuto) espera con un reloj falso: la prueba no duerme
    segundos = [0.0]
    api = _api_completa(manejador, reloj=lambda: segundos[0],
                        dormir=lambda s: segundos.__setitem__(0, segundos[0] + s))
    api.ventas_sin_estado = True
    assert sync.sincronizar_empresa(empresa_id, api) == "ok"
    assert len(pedidos) <= 35 and meses_pedidos() == {"202611", "202610"}  # 23 con este proveedor de prueba
    vistos = set(meses_pedidos())
    for _ in range(5):  # cinco pasadas diarias traen los otros diez meses
        pedidos.clear()
        assert sync.sincronizar_empresa(empresa_id, api) == "ok"
        nuevos = meses_pedidos() - {"202611", "202610"}
        assert len(nuevos) == 2 and not nuevos & vistos  # nunca se vuelve a pedir un mes de la historia
        vistos |= nuevos
    assert len(vistos) == 12
    meses_con_huella = {k[:7] for k in _estado(empresa_id).huellas}
    assert meses_con_huella == set(sync.periodos_a_bajar(True))
    pedidos.clear()
    assert sync.sincronizar_empresa(empresa_id, api) == "ok"
    assert meses_pedidos() == {"202611", "202610"}


class _FallaUnMes(ConectorSimulado):
    """Responde sin documentos y falla siempre en un mes (p. ej. >1.000 documentos de un tipo, o un 503 fijo)."""
    mes, error = None, None

    def descargar(self, credencial, rut_empresa, periodo, libro):
        self.llamadas.append((credencial.via, rut_empresa, periodo, libro))
        if periodo == self.mes and libro == "compras":
            raise self.error
        return self.respuestas.get((rut_empresa, periodo, libro))


def test_c7_un_error_que_se_repite_no_repite_la_primera_carga_cada_15_minutos(cuenta, reloj):
    """Invierte test_c7_error_permanente_repite_la_primera_carga_en_cada_pasada (verificador_sii). Antes cada pasada
    de 15 minutos volvía a pedir los 12 meses (23 descargas) y la empresa no salía nunca de la cola. Ahora la primera
    carga pide dos meses, y al tercer intento fallido la empresa sale de la cola y espera la pasada diaria."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    sii = _FallaUnMes()
    sii.mes, sii.error = "2026-10", SiiNoDisponible("ReadTimeout")
    for i in range(1, 4):
        sii.llamadas.clear()
        assert sync.sincronizar_empresa(empresa_id, sii) == "error"
        est = _estado(empresa_id)
        assert est.ultima_ok is None and est.intentos_fallidos == i
        assert len(sii.llamadas) == 3  # compras y ventas de noviembre, y compras de octubre (la que falla)
    assert _estado(empresa_id).solicitada is None
    assert empresa_id not in sync.empresas_a_sincronizar(solo_pendientes=True)
    assert empresa_id in sync.empresas_a_sincronizar(solo_pendientes=False)


def test_un_mes_de_la_historia_con_mas_de_1000_queda_marcado_y_no_frena_lo_demas(cuenta, reloj, caplog):
    """Si un mes viejo trae más de 1.000 documentos de un tipo, los meses nuevos valen igual: la corrida termina bien,
    ese libro queda marcado para no pedirlo cada día (sin la consulta asíncrona no se puede traer) y el registro lo
    deja por revisar. La historia sigue con los meses más antiguos."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    sii = _FallaUnMes(respuestas={(RUT_EMPRESA, P, "compras"): COMPRAS.encode()})
    sii.mes, sii.error = "2026-08", RcvSobreLimite()
    assert sync.sincronizar_empresa(empresa_id, sii) == "ok"  # noviembre y octubre
    sii.llamadas.clear()
    with caplog.at_level(logging.WARNING, logger="kickoffiva.sii"):
        assert sync.sincronizar_empresa(empresa_id, sii) == "ok"  # historia: septiembre y agosto (falla compras)
    assert _meses(sii.llamadas) == {"2026-11", "2026-10", "2026-09", "2026-08"}
    est = _estado(empresa_id)
    assert (est.estado, est.ultima_ok is not None) == ("ok", True)
    assert est.huellas["2026-08:compras"] == sync.HUELLA_SOBRE_LIMITE and "2026-08:ventas" in est.huellas
    assert (f"Empresa={empresa_id}: un mes de la historia trae más de 1.000 documentos de un tipo "
            f"({RcvSobreLimite.MOTIVO}); queda marcado y no se vuelve a pedir (por revisar)") in caplog.text
    sii.llamadas.clear()
    assert sync.sincronizar_empresa(empresa_id, sii) == "ok"
    assert _meses(sii.llamadas) == {"2026-11", "2026-10", "2026-07", "2026-06"}  # agosto no se vuelve a pedir


def test_un_mes_con_mas_de_1000_que_sale_de_los_frescos_no_deja_la_empresa_en_error(cuenta, reloj, caplog):
    """Revisión independiente de 1A, hallazgo 2 (sonda S-A invertida). Noviembre se cargó el 5, con pocos documentos, y
    a fin de mes pasa los 1.000. Mientras es uno de los dos meses frescos, la corrida queda en error «interno» (D4). Al
    salir de los frescos vuelve como mes de la racha (ya tenía huella): ahí RcvSobreLimite lo deja marcado, igual que en
    la historia, y la empresa vuelve a «ok». Antes quedaba en error hasta que el mes salía de la ventana de 12 meses, y
    cada pasada diaria pedía un mes más (23 descargas en octubre de 2027)."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    sii = _FallaUnMes(respuestas={(RUT_EMPRESA, "2026-11", "compras"): COMPRAS.encode()})
    assert sync.sincronizar_empresa(empresa_id, sii) == "ok"  # 5-11: noviembre y octubre
    cargado = _estado(empresa_id).huellas["2026-11:compras"]
    assert cargado not in sync.MARCAS
    con_noviembre = len(_documentos(empresa_id, "compras", "2026-11"))
    assert con_noviembre == 1
    sii.mes, sii.error = "2026-11", RcvSobreLimite()  # noviembre pasa los 1.000
    for anio, mes, dia in [(2026, 11, 28), (2026, 12, 10)]:  # todavía es uno de los dos meses frescos: error (D4)
        reloj(anio, mes, dia)
        assert sync.sincronizar_empresa(empresa_id, sii) == "error"
        assert _estado(empresa_id).huellas["2026-11:compras"] == cargado
    reloj(2027, 1, 10)
    sii.llamadas.clear()
    with caplog.at_level(logging.WARNING, logger="kickoffiva.sii"):
        assert sync.sincronizar_empresa(empresa_id, sii) == "ok"  # noviembre ya no es fresco
    assert "2026-11" in _meses(sii.llamadas)  # se pidió como mes de la racha y quedó marcado
    est = _estado(empresa_id)
    assert (est.estado, est.mensaje_codigo) == ("ok", None)
    assert (sync._utc(est.ultima_ok).year, sync._utc(est.ultima_ok).month) == (2027, 1)
    assert est.huellas["2026-11:compras"] == cargado
    assert est.limites_libro["2026-11:compras"] == cargado
    assert len(_documentos(empresa_id, "compras", "2026-11")) == con_noviembre  # lo cargado antes no se toca
    assert f"({RcvSobreLimite.MOTIVO}); queda marcado y no se vuelve a pedir (por revisar)" in caplog.text
    # las pasadas siguientes no vuelven a pedir noviembre, y el refresco no crece mes a mes
    for anio, mes, dia in [(2027, 1, 11), (2027, 2, 10)]:
        reloj(anio, mes, dia)
        sii.llamadas.clear()
        assert sync.sincronizar_empresa(empresa_id, sii) == "ok"
        assert "2026-11" not in _meses(sii.llamadas)
        assert len(sii.llamadas) <= (8 if mes == 1 else 10)  # en febrero también se refresca diciembre


def test_un_error_en_la_historia_no_cambia_el_resultado_y_se_reintenta_al_dia_siguiente(cuenta, reloj, caplog):
    c, empresa_id = cuenta
    _guardar_clave(c)
    sii = _FallaUnMes(respuestas={(RUT_EMPRESA, P, "compras"): COMPRAS.encode()})
    sii.mes, sii.error = "2026-08", conector_sii.ProveedorSinCupo("HTTP 429")
    assert sync.sincronizar_empresa(empresa_id, sii) == "ok"
    sii.llamadas.clear()
    sii.__dict__.pop("llamadas_2_0", None)
    with caplog.at_level(logging.WARNING, logger="kickoffiva.sii"):
        assert sync.sincronizar_empresa(empresa_id, sii) == "ok"
    assert "2026-07" not in _meses(sii.llamadas)  # con el proveedor sin cupo no se pide nada más
    # ni las lecturas extra (solo el detalle del Registro, que el conector entrega de lo ya bajado)
    assert {m for m, *_ in sii.__dict__.get("llamadas_2_0", [])} <= {"detalle_rcv"}
    assert (f"Empresa={empresa_id}: un mes de la historia no se pudo traer (HTTP 429); sigue en la próxima pasada "
            "diaria") in caplog.text
    est = _estado(empresa_id)
    assert est.estado == "ok" and "2026-08:compras" not in est.huellas
    sii.error = None
    sii.mes = None
    sii.llamadas.clear()
    assert sync.sincronizar_empresa(empresa_id, sii) == "ok"
    assert {"2026-08", "2026-07"} <= _meses(sii.llamadas)  # se retoma donde quedó


def test_un_vacio_sin_confirmar_se_vuelve_a_pedir_cuando_el_proveedor_entrega_datos(cliente, monkeypatch, reloj,
                                                                                  mandatario):
    """Con el mandatario, un vacío en todo no se aplica («todo vacío no borra») y el mes queda marcado como «sin
    confirmar». Cuando el proveedor vuelve a entregar datos, esos meses se vuelven a pedir: si el vacío era un mandato
    que todavía no funcionaba, los libros de esos meses no se pierden."""
    eid = _con_mandato(cliente, monkeypatch)
    vacio = ConectorSimulado(respuestas={(RUT_EMPRESA, p, l): VACIO_CONFIRMADO
                                         for p in sync.periodos_a_bajar(True) for l in ("compras", "ventas")})
    assert sync.sincronizar_empresa(eid, vacio) == "ok"  # noviembre y octubre; no había nada guardado que proteger
    assert sync.sincronizar_empresa(eid, vacio) == "ok"  # pasada diaria: la historia avanza con septiembre y agosto
    huellas = _estado(eid).huellas
    assert {k[:7] for k in huellas} == {"2026-11", "2026-10", "2026-09", "2026-08"}
    assert set(huellas.values()) == {sync.HUELLA_VACIO_SIN_CONFIRMAR} and _documentos(eid) == []
    # el mandato empieza a entregar los libros: llega un archivo y los vacíos sin confirmar dejan de contar
    con_datos = ConectorSimulado(respuestas={(RUT_EMPRESA, P, "ventas"): VENTAS.encode("latin-1")})
    assert sync.sincronizar_empresa(eid, con_datos) == "ok"  # noviembre, octubre, julio y junio
    huellas = _estado(eid).huellas
    assert sync.HUELLA_VACIO_SIN_CONFIRMAR not in huellas.values()
    assert huellas[f"{P}:ventas"] == rcv.huella_libro(VENTAS.encode("latin-1"))
    con_datos.llamadas.clear()
    assert sync.sincronizar_empresa(eid, con_datos) == "ok"
    assert _meses(con_datos.llamadas) == {"2026-11", "2026-10", "2026-09", "2026-08"}  # septiembre y agosto, otra vez
