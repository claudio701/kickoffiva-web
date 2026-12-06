"""Migración 0017 con filas cifradas y catálogos reales, en las bases aisladas de la suite."""
import os

import pytest
import sqlalchemy as sa
from alembic import command

from app import db, sobre
from app.miva.modelo_registros_sii import NotificacionSii
from app.modelos import Asiento, Auditoria, Documento, Empresa, Usuario
from tests.test_cifrado_total_migracion import base  # noqa: F401
from tests.test_sobre import comprobar_uno_de_cada_2_0, uno_de_cada_2_0


HUELLAS_0016 = {
    "rcv_documentos_estado": "particion_hash", "rcv_resumenes": "periodo_hash",
    "f29_declaraciones": "periodo_hash", "giros_sii": "folio_hash", "anotaciones_sii": "clave_hash",
    "cumplimiento_sii": "clave_hash", "contribuyentes_sii": None, "empresas_autorizadas_sii": "rut_hash",
}
REDUNDANTES = set(HUELLAS_0016) - {"rcv_documentos_estado", "contribuyentes_sii"}
CATEGORIAS = ("notificaciones", "mensajes", "revisiones_a_distancia", "transferencias_bancarias")


def _empresa(s):
    usuario = Usuario()
    usuario.sellar({"nombre": "Prueba de migración"})
    s.add(usuario)
    s.flush()
    empresa = Empresa(usuario_id=usuario.id, rut_hash=sobre.huella("empresa.prueba", usuario.id))
    empresa.sellar({"nombre": "Empresa de prueba"})
    s.add(empresa)
    s.flush()
    return empresa.id


def _contabilizar(s, eid):
    documento = Documento(empresa_id=eid, origen="sii", folio="735",
                          particion_hash=sobre.huella("documentos.particion", eid, "2026-11", "compras"))
    s.add(documento)
    s.flush()
    asiento = Asiento(empresa_id=eid, documento_id=documento.id,
                      periodo_hash=sobre.huella("asientos.periodo", eid, "2026-11"),
                      grupo_hash=sobre.huella("asientos.grupo", eid, "2026-11", "rcv", "compras"),
                      lineas=[["1.1.03", 150, 0], ["4.1.01", 0, 150]])
    s.add(asiento)
    s.flush()
    return documento.id, asiento.id


def _indices(con, en_0017):
    insp = sa.inspect(con)
    for tabla in REDUNDANTES:
        nombres = {i["name"] for i in insp.get_indexes(tabla)}
        assert (f"ix_{tabla}_empresa_id" in nombres) == (not en_0017), tabla
        assert ["empresa_id", HUELLAS_0016[tabla]] in [
            u["column_names"] for u in insp.get_unique_constraints(tabla)]
    indices = {i["name"]: i["column_names"] for i in insp.get_indexes("auditoria")}
    assert indices.get("ix_auditoria_evento_creado") == (["evento", "creado"] if en_0017 else None)
    assert insp.has_table("notificaciones_sii") == en_0017


def _catalogos_pg(con, en_0017):
    tipo = "bigint" if en_0017 else "integer"
    columnas = con.execute(sa.text("""
        SELECT table_name, column_name, data_type FROM information_schema.columns
        WHERE table_schema = current_schema() AND (table_name, column_name) IN
              (('documentos','id'), ('asientos','id'), ('asientos','documento_id'))
    """)).all()
    assert set(columnas) == {("documentos", "id", tipo), ("asientos", "id", tipo), ("asientos", "documento_id", tipo)}
    secuencias = con.execute(sa.text("""
        SELECT sequencename, data_type::text FROM pg_sequences WHERE schemaname = current_schema()
        AND sequencename IN ('documentos_id_seq','asientos_id_seq')
    """)).all()
    assert set(secuencias) == {("documentos_id_seq", tipo), ("asientos_id_seq", tipo)}

    indices = set(con.scalars(sa.text("SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()")))
    antiguos = {f"ix_{tabla}_empresa_id" for tabla in REDUNDANTES}
    assert indices & antiguos == (set() if en_0017 else antiguos)
    checks = set(con.scalars(sa.text("""
        SELECT conname FROM pg_constraint WHERE contype='c' AND convalidated
        AND connamespace = current_schema()::regnamespace
    """)))
    for tabla, huella in {**HUELLAS_0016, "notificaciones_sii": "clave_hash"}.items():
        assert (f"ck_{tabla}_sello" in checks) == en_0017
        if huella:
            assert (f"ck_{tabla}_{huella}" in checks) == en_0017
        assert (f"ck_{tabla}_datos_cifrados_v2" in checks) == (en_0017 or tabla != "notificaciones_sii")
    if en_0017:
        for rol in (os.environ["APP_DB_ROL"], os.environ["SII_DB_ROL"]):
            for permiso in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                assert con.scalar(sa.text("SELECT has_table_privilege(:r, 'notificaciones_sii', :p)"),
                                  {"r": rol, "p": permiso}) == (permiso != "TRUNCATE")
            assert con.scalar(sa.text("SELECT has_sequence_privilege(:r, 'notificaciones_sii_id_seq', 'USAGE')"),
                              {"r": rol})


def _rechaza_formato(con, tabla, columna, valor):
    with pytest.raises(sa.exc.DBAPIError) as fallo, con.begin_nested():
        con.execute(sa.text(f"UPDATE {tabla} SET {columna} = :valor"), {"valor": valor})
    original = fallo.value.orig
    # pg8000 entrega los campos del servidor en un diccionario; psycopg los expone en diag.
    if isinstance(original.args[0], dict):
        codigo, restriccion = original.args[0]["C"], original.args[0]["n"]
    else:
        codigo, restriccion = original.sqlstate, original.diag.constraint_name
    sufijo = "datos_cifrados_v2" if columna == "datos_cifrados" else columna
    assert (codigo, restriccion) == ("23514", f"ck_{tabla}_{sufijo}")


def test_ida_y_vuelta_con_datos(base, monkeypatch):
    base.subir("0016")
    with base.sesiones().begin() as s:
        eid = _empresa(s)
        did, aid = _contabilizar(s, eid)
        ids = uno_de_cada_2_0(s, eid)
        s.add(Auditoria(evento="prueba_0017", actor="prueba", detalle={}))
    tablas = {t: list(base_tabla.c.keys()) for t, base_tabla in base.tablas().items() if t != "alembic_version"}
    antes = base.volcar(tablas)
    for revision in ("0017", "0016", "0017"):
        en_0017 = revision == "0017"
        (base.subir if en_0017 else base.bajar)(revision)
        assert base.revision() == revision and base.volcar(tablas) == antes
        with base.migrador.connect() as con:
            _indices(con, en_0017)
            if base.pg:
                _catalogos_pg(con, en_0017)
            elif en_0017:
                for tabla in (*HUELLAS_0016, "notificaciones_sii"):
                    assert sa.inspect(con).get_check_constraints(tabla) == []
        with base.sesiones()() as s:
            assert s.get(Documento, did).folio == "735" and s.get(Asiento, aid).documento_id == did
            comprobar_uno_de_cada_2_0(s, ids)
    with monkeypatch.context() as m:
        m.setattr(db, "motor", lambda: base.migrador)
        command.check(base._cfg)
    with base.sesiones().begin() as s:
        nuevo_did, nuevo_aid = _contabilizar(s, eid)
        assert nuevo_did > did and nuevo_aid > aid
    if base.pg:
        with base.app.begin() as con:
            for tabla, huella in HUELLAS_0016.items():
                _rechaza_formato(con, tabla, "sello", "!" * 22)
                if huella:
                    _rechaza_formato(con, tabla, huella, "g" * 64)


def test_notificaciones_cifradas_y_bajada_sin_perdida(base):
    base.subir("0017")
    with base.sesiones().begin() as s:
        eid = _empresa(s)
        for tipo in CATEGORIAS:
            s.add(NotificacionSii(empresa_id=eid, clave_hash=sobre.huella("notificaciones_sii.clave", eid, tipo, "7"),
                                  tipo=tipo, contenido={"texto": "aviso privado", "id": "7"}))
    with pytest.raises(RuntimeError, match="hay filas"):
        base.bajar("0016")
    assert base.revision() == "0017"
    if base.pg:
        with base.app.begin() as con:
            for col, valor in (("sello", "!"), ("clave_hash", "z" * 64), ("datos_cifrados", "texto"),
                               ("datos_cifrados", "v2.01234567." + "A" * 724)):
                _rechaza_formato(con, "notificaciones_sii", col, valor)
    with base.sesiones().begin() as s:
        filas = s.scalars(sa.select(NotificacionSii)).all()
        assert {f.tipo for f in filas} == set(CATEGORIAS)
        assert all(f.contenido == {"texto": "aviso privado", "id": "7"} for f in filas)
        tabla = NotificacionSii.__table__
        assert set(tabla.c.keys()) == {"id", "empresa_id", "sello", "clave_hash", "datos_cifrados", "version", "actualizada"}
        for crudo in s.execute(sa.select(tabla)).mappings():
            assert sobre.forma_de_sobre(crudo["datos_cifrados"]) and "aviso privado" not in str(crudo)
        with pytest.raises(sa.exc.IntegrityError), s.begin_nested():
            s.add(NotificacionSii(empresa_id=eid, clave_hash=filas[0].clave_hash, tipo="mensajes", contenido={}))
            s.flush()
        s.execute(sa.delete(Empresa).where(Empresa.id == eid))
        assert not s.scalars(sa.select(NotificacionSii.id)).all()
    base.bajar("0016")
    assert base.revision() == "0016"


def test_pg_genera_ids_de_64_bits_y_rechaza_una_bajada_que_desborda(base):
    if not base.pg:
        pytest.skip("comprueba secuencias y la conversión de bigint a integer en PostgreSQL")
    base.subir("0017")
    with base.migrador.begin() as con:
        for tabla in ("documentos", "asientos"):
            con.execute(sa.text(f"ALTER SEQUENCE {tabla}_id_seq RESTART WITH 2147483648"))
    with base.sesiones().begin() as s:
        did, aid = _contabilizar(s, _empresa(s))
        assert did == aid == 2**31
    with pytest.raises(sa.exc.DBAPIError):
        base.bajar("0016")
    assert base.revision() == "0017"
    with base.sesiones()() as s:
        assert s.get(Asiento, aid).documento_id == did and s.get(Documento, did).folio == "735"
