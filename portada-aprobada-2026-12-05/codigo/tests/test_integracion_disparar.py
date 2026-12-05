"""app/miva/disparar.py lo corrigieron dos trabajos a la vez y aquí se prueban juntos, por el camino real:

- defecto 9 del 18-11: ocho pedidos no lanzan ocho Jobs (se reserva el lanzamiento en la base antes de lanzar);
- auditoría del 21-11, A-04: el Job se lanza sin sobrescribir sus argumentos (la web solo necesita run.invoker).

Las pruebas de cada trabajo reemplazan la mitad del otro: las del defecto 9 cambian `_lanzar_job` completo y la del
A-04 llama a `_lanzar_job` sin pasar por la reserva. Aquí solo se simula la API de Google: ruta de la aplicación,
reserva y lanzamiento son los de verdad. Como el Job ya no recibe la empresa, tiene que encontrarla en la cola.

Con el cifrado total la reserva queda además en la fila de estado (`job_lanzado`, columna en claro) y el detalle de
los eventos de auditoría es solo el número de la empresa.
"""

from __future__ import annotations

import threading
import types
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.db import sesion
from app.miva import cuentas, disparar
from app.miva import sincronizar_sii as sync
from app.modelos import Auditoria
from app.rutas import miva
from tests.ayuda_disparar import sin_reservas
from tests.ayuda_sms import con_sms  # noqa: E402

JOB = "projects/qa-ficticio/locations/qa/jobs/sii-ficticio"
EMPRESA = {"nombre": "Empresa Ficticia Unida SpA", "rut": "99.999.999-9"}


@pytest.fixture
def google(monkeypatch):
    """La API de Cloud Run de mentira: anota cada lanzamiento y responde lo que diga `estado`."""
    import google.auth
    import google.auth.transport.requests  # noqa: F401
    import httpx

    llamadas = types.SimpleNamespace(enviados=[], estado=200, candado=threading.Lock())

    def post(url, **kw):
        with llamadas.candado:
            llamadas.enviados.append((url, kw))
        return types.SimpleNamespace(status_code=llamadas.estado)

    monkeypatch.setattr(google.auth, "default", lambda scopes=None: (types.SimpleNamespace(token="t", refresh=lambda _: None), "p"))
    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setenv("SII_JOB_INMEDIATO", JOB)
    monkeypatch.setenv("SII_SINCRONIZAR_LOCAL", "0")
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    miva._limite_registro._marcas.clear()
    # Lote 1D.4: un Job lanzado hace menos de ESPERA_JOB o una ejecución en curso, para cualquier empresa, frena los
    # demás, y la base se comparte entre pruebas: se parte y se termina sin reservas (tests/ayuda_disparar.py; las que
    # dejaron otras pruebas son de Jobs de mentira)
    sin_reservas()
    yield llamadas
    sin_reservas()


def _alta(cliente) -> int:
    r = cliente.post("/api/auth/register", json={
        "nombre": "Persona Ficticia", "email": f"unida-{uuid4().hex}@example.invalid", "password": "clave-ficticia-1",
        "consentimiento": {"terminos": True}, "empresa": EMPRESA})
    assert r.status_code == 201, r.text
    return r.json()["empresa"]["id"]


def _conectar(cliente):
    r = con_sms(cliente).put("/api/empresa/sii", json={"rutSii": EMPRESA["rut"], "claveSii": "clave-sii-ficticia"})
    assert r.status_code == 200, r.text


def _eventos(empresa_id, evento):
    with sesion() as s:
        return [a for a in s.scalars(select(Auditoria).where(Auditoria.evento == evento))
                if a.detalle.get("empresa") == empresa_id]


def _reserva(empresa_id):
    with sesion() as s:
        return sync.estado_de(s, empresa_id).job_lanzado


def _sin_overrides(llamada, empresa_id):
    url, kw = llamada
    assert url == f"https://run.googleapis.com/v2/{JOB}:run"
    assert kw["json"] == {} and "overrides" not in str(kw) and "args" not in str(kw["json"])


def test_ocho_pedidos_lanzan_un_solo_job_y_sin_overrides(cliente, google):
    eid = _alta(cliente)
    _conectar(cliente)  # primer pedido: lanza el Job
    for _ in range(8):  # «Actualizar ahora» ocho veces más
        assert cliente.post("/api/sii/sincronizar").status_code == 202
    assert len(google.enviados) == 1  # defecto 9: un solo Job
    _sin_overrides(google.enviados[0], eid)  # A-04: sin argumentos propios
    assert [a.detalle for a in _eventos(eid, disparar.EVENTO_LANZADO)] == [{"empresa": eid}]
    assert _reserva(eid) is not None  # la reserva del lanzamiento quedó en la fila de estado
    # el Job lanzado así no sabe para qué empresa es: la encuentra porque el pedido sigue en la cola de pendientes
    assert eid in sync.empresas_a_sincronizar(solo_pendientes=True)


def test_ocho_pedidos_simultaneos_hacen_una_sola_llamada_a_google(cliente, google):
    eid = _alta(cliente)
    with sesion() as s:
        sync.estado_de(s, eid)
    partida = threading.Barrier(8)

    def pedir(_):
        partida.wait(timeout=10)
        return disparar.sincronizar_ya(eid)

    with ThreadPoolExecutor(max_workers=8) as hilos:
        resultados = list(hilos.map(pedir, range(8)))
    assert resultados.count(True) == 1 and len(google.enviados) == 1
    _sin_overrides(google.enviados[0], eid)


def test_si_google_rechaza_el_lanzamiento_el_pedido_siguiente_reintenta_tambien_sin_overrides(cliente, google):
    eid = _alta(cliente)
    google.estado = 403  # p. ej. a la cuenta de la web le falta run.invoker sobre el Job
    _conectar(cliente)
    assert len(google.enviados) == 1 and len(_eventos(eid, disparar.EVENTO_NO_LANZADO)) == 1
    assert _reserva(eid) is None  # el lanzamiento no salió: su reserva se borra para poder reintentar
    assert eid in sync.empresas_a_sincronizar(solo_pendientes=True)  # el pedido no se pierde: queda en la cola
    google.estado = 200
    assert cliente.post("/api/sii/sincronizar").status_code == 202  # reintenta de inmediato
    assert cliente.post("/api/sii/sincronizar").status_code == 202  # y ya lanzado, no repite
    assert len(google.enviados) == 2 and _reserva(eid) is not None
    for llamada in google.enviados:
        _sin_overrides(llamada, eid)
