from dataclasses import replace
from sqlalchemy import select
from app.db import sesion
from app.modelos import Documento
from app.miva import carga, rcv
from tests.test_miva import COMPRAS
from tests.test_sincronizacion_sii import cuenta, P


def test_no_reutiliza_acuse_con_identidad_incompleta(cuenta):
    _, eid = cuenta
    _, lineas = rcv.leer(COMPRAS.encode())
    fila = replace(lineas[0], rut='')
    with sesion() as db:
        carga.cargar(db, eid, P, 'compras', [fila])
        q = select(Documento).where(Documento.empresa_id == eid)
        db.scalar(q).fecha_acuse = '2026-10-08 12:00:00'
        carga.cargar(db, eid, P, 'compras', [fila])
        assert db.scalar(q).fecha_acuse is None


def test_identicos_no_identificables_conservan_la_cuenta_elegida(cuenta):
    """Revisión de Claude (29-11): dos compras con el mismo tipo, folio y RUT (y una sin fecha) no son identificables,
    así que se rehacen al recargar el libro; aun así cada una conserva la cuenta que eligió la persona."""
    _, eid = cuenta
    _, lineas = rcv.leer(COMPRAS.encode())
    a = lineas[0]
    b = replace(a, neto=a.neto + 1, total=a.total + 1)  # misma clave, otro monto: la clave queda repetida
    sin_fecha = replace(a, folio='901', fecha=None)
    nueva = replace(a, folio='902')
    q = select(Documento).where(Documento.empresa_id == eid).order_by(Documento.id)
    with sesion() as db:
        carga.cargar(db, eid, P, 'compras', [a, b, sin_fecha])
        for d, cuenta_elegida in zip(db.scalars(q), ('5.1.01', '5.1.02', '5.1.03')):
            d.cuenta_codigo = cuenta_elegida
        db.flush()
        carga.cargar(db, eid, P, 'compras', [a, b, sin_fecha, nueva])  # el libro cambió: se recarga
        elegidas = {(d.folio, d.neto): d.cuenta_codigo for d in db.scalars(q)}
    assert elegidas[(a.folio, a.neto)] == '5.1.01' and elegidas[(b.folio, b.neto)] == '5.1.02'
    assert elegidas[('901', a.neto)] == '5.1.03' and len(elegidas) == 4


def test_no_traspasa_cuenta_con_rut_incompleto(cuenta):
    _, eid = cuenta
    _, lineas = rcv.leer(COMPRAS.encode())
    fila = replace(lineas[0], rut='')
    with sesion() as db:
        carga.cargar(db, eid, P, 'compras', [fila])
        q = select(Documento).where(Documento.empresa_id == eid)
        db.scalar(q).cuenta_codigo = 'cuenta-simulada'
        carga.cargar(db, eid, P, 'compras', [replace(fila, iva=fila.iva - 1)])
        assert db.scalar(q).cuenta_codigo != 'cuenta-simulada'
