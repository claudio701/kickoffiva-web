"""permisos mínimos para el usuario de la aplicación (solo PostgreSQL)

La migración la corre la cuenta "migrador" (dueña de las tablas). La app se conecta con otra cuenta que:
- no puede crear, alterar ni borrar tablas (sin DDL);
- solo puede INSERT y SELECT en auditoria y consentimientos (además del trigger de solo-agregar);
- no ve ni toca tablas nuevas hasta que una migración se lo permita explícitamente.

El nombre del usuario de la app viene de APP_DB_ROL (ej. kickoffiva-app@kickoffiva-prod.iam).

Revision ID: 0002
Revises: 0001
"""
import os

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TABLAS_ESCRITURA = ("firmas", "contactos", "conversaciones", "mensajes_procesados")
TABLAS_SOLO_AGREGAR = ("auditoria", "consentimientos")


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    rol = os.environ.get("APP_DB_ROL", "").strip()
    if not rol:
        raise RuntimeError("Falta APP_DB_ROL (usuario IAM de la app) para asignar permisos mínimos")
    r = '"' + rol.replace('"', '""') + '"'
    op.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {r}")
    op.execute(f"GRANT USAGE ON SCHEMA public TO {r}")
    op.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {r}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {', '.join(TABLAS_ESCRITURA)} TO {r}")
    op.execute(f"GRANT SELECT, INSERT ON {', '.join(TABLAS_SOLO_AGREGAR)} TO {r}")
    op.execute(f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {r}")
    # Los límites por rol (statement_timeout, CONNECTION LIMIT) los fija el administrador una sola vez:
    # ver deploy/sql/roles.sql (ALTER ROLE requiere privilegios que el migrador no tiene, a propósito).


def downgrade() -> None:
    pass
