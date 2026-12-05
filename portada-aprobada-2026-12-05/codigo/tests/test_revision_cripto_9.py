"""Hallazgo 9. Copias «vivas» (decisión D1 de P1): un cambio por dentro se guarda solo... salvo en dos casos de
Python corriente, donde se pierde EN SILENCIO (ni se guarda ni lanza):
(a) `d.setdefault(clave, []).append(x)`: setdefault devuelve la lista nueva, pero la copia viva la reemplaza por
    otra al avisar; el append cae en una lista huérfana.
(b) `x = {...}; lista.append(x); x["ok"] = True`: lo que queda dentro es una copia; cambiar `x` no hace nada.
La regla de calidad es «preferir fallar fuerte a perder un dato en silencio». Las pruebas FALLAN.

Integración final (21-11-2026): copiada de /home/claude/rev/a-cripto/ENTREGA/pruebas/test_hallazgo_9.py; con la corrección 9 aplicada pasa (a); (b) es decisión del coordinador sobre D1: xfail estricto."""

from __future__ import annotations

import uuid

import pytest

from app.db import sesion
from app.miva.modelo_sii import SincronizacionSii
from app.modelos import Empresa, Usuario
from app.prescripcion.modelo import CausaPrescripcion, DiagnosticoPrescripcion


def _usuario(s) -> Usuario:
    u = Usuario(email_hash=uuid.uuid4().hex * 2)
    u.sellar({"nombre": "Prueba"})
    s.add(u)
    s.flush()
    return u


def test_setdefault_y_append_no_debe_perderse_en_silencio():
    with sesion() as s:
        u = _usuario(s)
        e = Empresa(usuario_id=u.id, rut_hash=uuid.uuid4().hex * 2)
        s.add(e)
        s.flush()
        est = SincronizacionSii(empresa_id=e.id)
        s.add(est)
        s.flush()
        sid = est.id
    with sesion() as s:
        try:
            s.get(SincronizacionSii, sid).huellas.setdefault("2026-10:ventas", []).append("a1b2")
        except Exception:
            return  # fallar fuerte también sirve
    with sesion() as s:
        assert s.get(SincronizacionSii, sid).huellas == {"2026-10:ventas": ["a1b2"]}, \
            f"se perdió en silencio: {s.get(SincronizacionSii, sid).huellas}"


@pytest.mark.xfail(strict=True, reason="revisión cripto, hallazgo 9b: el alias no tiene arreglo dentro de la decisión D1 "
                   "de P1 (copias vivas); la salida es que las lecturas lancen al modificarse por dentro (H06/H07): "
                   "decide el coordinador")
def test_modificar_lo_agregado_a_una_lista_viva_no_debe_perderse_en_silencio():
    with sesion() as s:
        u = _usuario(s)
        d = DiagnosticoPrescripcion(usuario_id=u.id)
        s.add(d)
        s.flush()
        c = CausaPrescripcion(diagnostico_id=d.id, usuario_id=u.id)
        s.add(c)
        s.flush()
        cid = c.id
    with sesion() as s:
        pauta = s.get(CausaPrescripcion, cid).pauta
        punto = {"id": 1, "texto": "Revisar el poder", "ok": False}
        pauta.append(punto)
        try:
            punto["ok"] = True
        except Exception:
            return
    with sesion() as s:
        assert s.get(CausaPrescripcion, cid).pauta == [{"id": 1, "texto": "Revisar el poder", "ok": True}], \
            f"se perdió en silencio: {s.get(CausaPrescripcion, cid).pauta}"
