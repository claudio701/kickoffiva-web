"""Integración PostgreSQL. Ejecutar con tests/ejecutar_postgresql.py."""

from concurrent.futures import ThreadPoolExecutor
import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db import motor
from app.main import app
from app.rutas import miva

pytestmark = pytest.mark.skipif(os.environ.get("KICKOFFIVA_QA_POSTGRES_ACTIVO") != "1",
                                reason="requiere el PostgreSQL temporal del ejecutor dedicado")


def test_rol_app_restringido_y_triggers():
    with motor().connect() as con:
        assert con.dialect.name == "postgresql"
        assert con.scalar(text("SELECT current_user")) == "kio_qa_app"
        assert not con.scalar(text("SELECT has_schema_privilege(current_user, 'public', 'CREATE')"))
        for tabla in ("auditoria", "consentimientos"):
            assert not con.scalar(text("SELECT has_table_privilege(current_user, :tabla, 'UPDATE')"), {"tabla": tabla})
            assert not con.scalar(text("SELECT has_table_privilege(current_user, :tabla, 'DELETE')"), {"tabla": tabla})
            # Desde la 0014 tampoco se pueden vaciar de una vez (ni por permiso ni por el disparador)
            assert not con.scalar(text("SELECT has_table_privilege(current_user, :tabla, 'TRUNCATE')"), {"tabla": tabla})
        triggers = set(con.scalars(text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")))
        assert {"auditoria_solo_agregar", "consentimientos_solo_agregar", "auditoria_sin_truncate",
                "consentimientos_sin_truncate"} <= triggers
        # Después de la 0015 la partida doble ya no la cuida un disparador: la tabla lineas_asiento no existe y cada
        # asiento lleva sus líneas dentro de su sobre (la valida el modelo cada vez que se sella)
        assert "lineas_cuadradas" not in triggers
        assert con.scalar(text("SELECT to_regclass('public.lineas_asiento')")) is None
        assert con.scalar(text("SELECT to_regprocedure('public.asiento_cuadrado()')")) is None
        # Fila testigo de las llaves: la aplicación la lee, la crea y la rehace, pero no la borra
        permisos = {p: con.scalar(text("SELECT has_table_privilege(current_user, 'llaves_testigo', :p)"), {"p": p})
                    for p in ("SELECT", "INSERT", "UPDATE", "DELETE")}
        assert permisos == {"SELECT": True, "INSERT": True, "UPDATE": True, "DELETE": False}
        # En las columnas de sobre no entra texto legible: la base misma lo rechaza
        restricciones = set(con.scalars(text("SELECT conname FROM pg_constraint WHERE contype = 'c' AND convalidated")))
        assert {"ck_usuarios_datos_cifrados_v2", "ck_documentos_datos_cifrados_v2", "ck_asientos_datos_cifrados_v2",
                "ck_cuentas_nombre_cifrado_v2", "ck_feedback_chat_motivo_cifrado_v2", "ck_usuarios_sello",
                "ck_documentos_particion_hash", "ck_asientos_grupo_hash"} <= restricciones
        assert con.scalar(text("SHOW statement_timeout")) == "15s"
    with motor().connect() as con:
        with pytest.raises(DBAPIError) as fallo:
            con.execute(text("UPDATE usuarios SET datos_cifrados = 'texto legible'"))
            con.execute(text("INSERT INTO feedback_chat (util, sello, version, motivo_cifrado, respuesta_id, creado) "
                             "VALUES (true, 'abcdefghijklmnopqrstuv', 1, 'me pareció lento', 'a-1', now())"))
        original = fallo.value.orig
        campos = original.args[0] if original.args else None
        assert (campos.get("C") if isinstance(campos, dict) else getattr(original, "sqlstate", None)) == "23514"  # check_violation
        con.rollback()
    with motor().connect() as con:
        with pytest.raises(DBAPIError) as fallo:
            con.execute(text("CREATE TABLE qa_no_debe_crearse (id integer)"))
        original = fallo.value.orig
        campos = original.args[0] if original.args else None
        codigo = campos.get("C") if isinstance(campos, dict) else getattr(original, "sqlstate", None)
        assert codigo == "42501"  # insufficient_privilege, no otro error SQL.
        con.rollback()
        assert con.scalar(text("SELECT to_regclass('public.qa_no_debe_crearse')")) is None


def test_doce_altas_con_tres_clientes_y_aislamiento():
    def alta(numero):
        with TestClient(app, headers={"Origin": "http://testserver"}) as cliente:
            correo = f"qa-pg-{uuid4().hex}@example.invalid"
            datos = {"nombre": "Persona Ficticia", "email": correo, "password": "Clave-Ficticia-2026",
                     "consentimiento": {"terminos": True},
                     "empresa": {"nombre": "Empresa Ficticia SpA", "rut": "99.999.999-9"}}
            respuesta = cliente.post("/api/auth/register", json=datos)
            assert respuesta.status_code == 201, respuesta.text
            cuerpo = respuesta.json()
            assert cliente.get("/api/auth/yo").json()["user"]["id"] == cuerpo["user"]["id"]
            return cuerpo["user"]["id"], cuerpo["empresa"]["id"]

    registros = []
    with ThreadPoolExecutor(max_workers=3) as grupo:
        for tanda in range(4):
            miva._limite_registro._marcas.clear()
            registros.extend(grupo.map(alta, range(tanda * 3, tanda * 3 + 3)))
    assert len({u for u, _ in registros}) == len({e for _, e in registros}) == 12
    with motor().connect() as con:
        for uid, eid in registros:
            assert con.scalar(text("SELECT usuario_id FROM empresas WHERE id = :id"), {"id": eid}) == uid
            assert con.scalar(text("SELECT count(*) FROM sesiones WHERE usuario_id = :id"), {"id": uid}) == 1
