"""Lote 2A de la Etapa 2 (PLAN-BASE-SII-2026-11-26.md y REVISION-ETAPA-2-CODEX-2026-11-29.md). Datos de ejemplo.

2A.1 Una sola cuenta verificada por RUT (gana la última que acredita con su clave) y la evidencia en el sobre.
2A.2 La verificación vence a los 12 meses de su inicio (`mandato_desde`), «por vencer» desde el mes 11; renovar con la
     clave no mueve el inicio.
2A.3 Los eventos sii_sincronizacion* llevan la vía (código cerrado) y el catálogo de eventos de 2B y 2C.
B2   Una pasada en vuelo pierde el bloqueo si la purga (invalidar_pasada_en_vuelo) o soporte cambian la revisión."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, select

from app import admin
from app.db import sesion
from app.miva import sincronizar_sii as sync
from app.miva.conector_sii import ConectorSimulado
from app.miva.modelo_sii import SincronizacionSii
from app.modelos import Auditoria, Documento
from app.seguridad import (CLAVES_POR_EVENTO, EVENTOS_ETAPA_2, EVENTO_DATOS_SII_PURGADOS, EVENTO_EMPRESA_BORRADA,
                           EVENTO_INGRESO, EVENTO_MANDATO_RETIRADO, EVENTO_MANDATO_VENCIDO, EVENTO_SII_DESCONECTADO,
                           EVENTO_SUPRESION_REGISTRADA, VIAS_INGRESO, VIAS_SII, detalle_auditoria)
from tests.ayuda_sms import con_sms
from tests.test_e1_1a import mandatario  # noqa: F401
from tests.test_sincronizacion_sii import (P, RUT_EMPRESA, _auditoria, _documentos, _estado, _guardar_clave,  # noqa: F401
                                           _sii, cuenta, sin_limites)

T0 = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)


def _reloj(monkeypatch, inicio=T0):
    reloj = [inicio]
    monkeypatch.setattr(sync, "ahora", lambda: reloj[0])
    return reloj


def _eventos(empresa_id, evento):
    with sesion() as s:
        return [a for a in s.scalars(select(Auditoria).where(Auditoria.evento == evento).order_by(Auditoria.id))
                if a.detalle.get("empresa") == empresa_id]


def _otra_cuenta_mismo_rut(cliente, monkeypatch):
    from app.miva import cuentas
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    cliente.cookies.clear()
    r = cliente.post("/api/auth/register", json={
        "nombre": "Pedro Soto", "email": f"p-{uuid.uuid4().hex[:6]}@example.com", "password": "clave-segura-2",
        "consentimiento": {"terminos": True},
        "empresa": {"nombre": "Almacén Rosa SpA", "rut": "76.086.428-5", "regimen": "propyme_general"}})
    assert r.status_code == 201, r.text
    return r.json()["empresa"]["id"]


# ---------------------------------------------------------------- 2A.2 vencimiento

def test_mas_meses_respeta_el_fin_de_mes():
    assert sync._mas_meses(datetime(2026, 1, 31, tzinfo=timezone.utc), 1) == datetime(2026, 2, 28, tzinfo=timezone.utc)
    assert sync._mas_meses(datetime(2028, 2, 29, tzinfo=timezone.utc), 12) == datetime(2029, 2, 28, tzinfo=timezone.utc)
    assert sync._mas_meses(datetime(2026, 12, 15, tzinfo=timezone.utc), 11) == datetime(2027, 11, 15, tzinfo=timezone.utc)
    assert sync._mas_meses(T0, 12) == datetime(2027, 11, 29, 12, tzinfo=timezone.utc)


def test_soporte_vence_a_los_12_meses_y_avisa_desde_el_11(cuenta, monkeypatch):
    c, eid = cuenta
    assert c.post("/api/sii/mandatario").status_code == 200
    assert admin.verificar_mandato(eid)
    est = _estado(eid)
    inicio = sync._utc(est.mandatario_verificado)
    assert sync.inicio_mandato(est) == inicio and est.mandato_fuente == "soporte"
    assert sync.estado_mandato(est, momento=inicio + timedelta(days=300)) == "vigente"
    assert sync.estado_mandato(est, momento=sync._mas_meses(inicio, 11)) == "por_vencer"
    assert sync.mandato_verificado(est, momento=sync._mas_meses(inicio, 12) - timedelta(seconds=1))
    vence = sync._mas_meses(inicio, 12)
    assert not sync.mandato_verificado(est, momento=vence) and sync.estado_mandato(est, momento=vence) == "vencido"

    # la corrida siguiente al vencimiento la quita, deja el evento y no borra datos
    _reloj(monkeypatch, vence + timedelta(days=1))
    sync.sincronizar_empresa(eid, _sii(), periodos=[P])
    est = _estado(eid)
    assert est.mandatario_verificado is None and not est.verificado and est.mandato_desde is None
    assert sync.estado_mandato(est) == "sin_verificar"
    assert [a.detalle for a in _eventos(eid, EVENTO_MANDATO_VENCIDO)] == [{"empresa": eid}]


def test_renovar_con_la_clave_no_mueve_el_inicio_y_a_los_12_meses_vuelve_a_partir(cuenta, monkeypatch):
    c, eid = cuenta
    reloj = _reloj(monkeypatch)
    _guardar_clave(c)
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    est = _estado(eid)
    assert sync.inicio_mandato(est) == T0 and est.mandato_desde == {"t": T0.isoformat(), "rev": 0}
    assert est.mandato_evidencia == "clave_tercero"  # RUT personal del representante (H1)

    reloj[0] = T0 + timedelta(days=40)  # reprueba: la clave se vuelve a probar y renueva la evidencia
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    est = _estado(eid)
    assert sync._utc(est.mandatario_verificado) == reloj[0]  # la columna se mueve…
    assert sync.inicio_mandato(est) == T0  # …el inicio no
    assert sync.estado_mandato(est, momento=sync._mas_meses(T0, 11) + timedelta(days=1)) == "por_vencer"

    reloj[0] = sync._mas_meses(T0, 12) + timedelta(days=1)
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    est = _estado(eid)
    assert len(_eventos(eid, EVENTO_MANDATO_VENCIDO)) == 1
    # la misma corrida la vuelve a acreditar con la clave (que sigue trayendo libros): cadena nueva
    assert sync.mandato_verificado(est) and sync.inicio_mandato(est) == reloj[0]
    assert _documentos(eid)  # nada se borró


def test_fila_anterior_al_lote_toma_su_inicio_de_la_columna(cuenta, monkeypatch):
    c, eid = cuenta
    reloj = _reloj(monkeypatch)
    _guardar_clave(c)
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    with sesion() as s:  # como una fila de antes del lote: sin mandato_desde
        sync.estado_de(s, eid, para_escribir=True).mandato_desde = None
    assert sync.inicio_mandato(_estado(eid)) == T0
    reloj[0] = T0 + timedelta(days=40)
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    assert sync.inicio_mandato(_estado(eid)) == T0  # quedó sellado antes de la renovación


# ---------------------------------------------------------------- 2A.1 una sola cuenta por RUT

def test_una_sola_cuenta_verificada_por_rut_gana_la_ultima_que_acredita(cuenta, monkeypatch):
    c, primera = cuenta
    _guardar_clave(c)
    assert sync.sincronizar_empresa(primera, _sii(), periodos=[P]) == "ok"
    assert sync.mandato_verificado(_estado(primera))

    segunda = _otra_cuenta_mismo_rut(c, monkeypatch)
    _guardar_clave(c)
    assert sync.sincronizar_empresa(segunda, _sii(), periodos=[P]) == "ok"
    assert sync.mandato_verificado(_estado(segunda))
    assert not sync.mandato_verificado(_estado(primera))
    with sesion() as s:
        assert primera not in sync.otras_cuentas_verificadas(s, segunda)
    assert [a.detalle for a in _eventos(primera, EVENTO_MANDATO_RETIRADO)] == [{"empresa": primera}]

    # renovar la segunda no retira nada más; la primera puede volver a acreditarse con su propia clave
    assert sync.sincronizar_empresa(segunda, _sii(), periodos=[P]) == "ok"
    assert len(_eventos(primera, EVENTO_MANDATO_RETIRADO)) == 1


# ---------------------------------------------------------------- 2A.3 vía en la auditoría y catálogo

def test_la_auditoria_lleva_la_via(cuenta, mandatario):  # noqa: F811
    c, eid = cuenta
    assert con_sms(c).put("/api/empresa/sii", json={"rutSii": "76.086.428-5", "claveSii": "ClaveInventada1"}).status_code == 200
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    assert _auditoria(eid, "sii_sincronizacion")[-1].detalle == {"empresa": eid, "estado": "ok", "via": "clave_propia"}
    assert _estado(eid).mandato_evidencia == "clave_propia"
    assert c.post("/api/sii/mandatario").status_code == 200
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    assert _auditoria(eid, "sii_sincronizacion")[-1].detalle == {"empresa": eid, "estado": "ok", "via": "mandatario"}
    assert all(RUT_EMPRESA not in str(a.detalle) and "76086428" not in str(a.detalle) for a in _auditoria(eid, ""))


def test_catalogo_de_eventos_para_2b_y_2c():
    assert set(VIAS_SII) == {"mandatario", "clave_propia", "clave_tercero"}
    for v in VIAS_SII:
        detalle_auditoria("sii_sincronizacion", empresa=1, estado="ok", via=v)
    for malo in ("clave", "76086428-5", "mandatario x"):
        with pytest.raises(ValueError):
            detalle_auditoria("sii_sincronizacion", empresa=1, estado="ok", via=malo)
    with pytest.raises(ValueError):  # la vía solo vale en los eventos del SII y del ingreso
        detalle_auditoria("clave_sii_guardada", empresa=1, via="mandatario")
    assert len(set(EVENTOS_ETAPA_2)) == len(EVENTOS_ETAPA_2) == 7
    for v in VIAS_INGRESO:
        detalle_auditoria(EVENTO_INGRESO, usuario=3, via=v)
    with pytest.raises(ValueError):
        detalle_auditoria(EVENTO_INGRESO, usuario=3, via="google")
    detalle_auditoria(EVENTO_EMPRESA_BORRADA, empresa=1, usuario=2, filas=40)
    detalle_auditoria(EVENTO_DATOS_SII_PURGADOS, empresa=1, filas=12)
    detalle_auditoria(EVENTO_SII_DESCONECTADO, empresa=1, quitado="clave", verificacion_retirada=True)
    with pytest.raises(ValueError):
        detalle_auditoria(EVENTO_SII_DESCONECTADO, empresa=1, quitado="todo")
    detalle_auditoria(EVENTO_SUPRESION_REGISTRADA, tipo="datos_sii", huella="a" * 64)
    with pytest.raises(ValueError):
        detalle_auditoria(EVENTO_SUPRESION_REGISTRADA, tipo="cuenta", huella="correo@example.com")
    detalle_auditoria(EVENTO_MANDATO_VENCIDO, empresa=1)
    assert "via" in CLAVES_POR_EVENTO["sii_sincronizacion_espera"]


# ---------------------------------------------------------------- B2 pasada en vuelo

def test_pasada_en_vuelo_y_purga(cuenta):
    """La purga (lote 2B) llama a invalidar_pasada_en_vuelo en su transacción y borra: la pasada que estaba bajando
    libros con las credenciales en memoria ya no escribe nada, ni su resultado."""
    c, eid = cuenta
    _guardar_clave(c)
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    assert _documentos(eid)
    antes = len(_auditoria(eid, "sii_sincronizacion"))

    class PurgaDuranteLaBajada(ConectorSimulado):
        def descargar(self, *a):
            if not self.llamadas:
                with sesion() as s:
                    sync.invalidar_pasada_en_vuelo(s, eid)
                    s.execute(delete(Documento).where(Documento.empresa_id == eid))
            return super().descargar(*a)

    otro = dict(_sii().respuestas)
    otro = {k: v.replace(b"Cliente Uno", b"Cliente Dos") if isinstance(v, bytes) else v for k, v in otro.items()}
    assert sync.sincronizar_empresa(eid, PurgaDuranteLaBajada(respuestas=otro), periodos=[P]) == "en_curso"
    assert _documentos(eid) == []  # nada volvió a escribirse
    assert len(_auditoria(eid, "sii_sincronizacion")) == antes  # ni su resultado
    est = _estado(eid)
    assert est.en_curso_desde is None and est.en_curso_por is None and est.solicitada is None
    assert est.revision_mandato == 1
    assert sync.inicio_mandato(est) is not None and est.mandato_desde["rev"] == 1  # la cadena no se reinicia


def test_invalidar_suelta_el_bloqueo_de_otra_pasada(cuenta):
    c, eid = cuenta
    ej = sync._tomar_ejecucion(eid)
    assert ej is not None
    with sesion() as s:
        sync.invalidar_pasada_en_vuelo(s, eid)
    with pytest.raises(sync.BloqueoPerdido):
        sync._renovar(ej)
    with pytest.raises(sync.BloqueoPerdido):
        with sesion() as s:
            sync._exigir_bloqueo(s, ej)
    assert sync._tomar_ejecucion(eid) is not None  # otra pasada puede tomarla


def test_decision_de_soporte_durante_la_pasada_la_corta(cuenta, monkeypatch):
    c, eid = cuenta
    _guardar_clave(c)

    class SoporteDuranteLaBajada(ConectorSimulado):
        def descargar(self, *a):
            if not self.llamadas:
                assert admin.verificar_mandato(eid, quitar=True)
            return super().descargar(*a)

    assert sync.sincronizar_empresa(eid, SoporteDuranteLaBajada(respuestas=_sii().respuestas), periodos=[P]) == "en_curso"
    assert _documentos(eid) == []
    est = _estado(eid)
    assert est.en_curso_desde is None and not sync.mandato_verificado(est)
    with sesion() as s:
        assert s.get(SincronizacionSii, est.id).revision_mandato == 1
