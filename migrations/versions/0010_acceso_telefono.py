"""acceso con el celular: usuarios.telefono_hash, correo opcional y tabla codigos_acceso

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-08
"""
from alembic import op
import sqlalchemy as sa


revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('usuarios', schema=None) as batch_op:
        batch_op.alter_column('email_hash', existing_type=sa.String(length=64), nullable=True)
        batch_op.add_column(sa.Column('telefono_hash', sa.String(length=64), nullable=True))
        batch_op.create_index('ix_usuarios_telefono_hash', ['telefono_hash'], unique=True)

    op.create_table('codigos_acceso',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('telefono_hash', sa.String(length=64), nullable=False),
    sa.Column('codigo_hash', sa.String(length=64), nullable=False),
    sa.Column('registro_hash', sa.String(length=64), nullable=True),
    sa.Column('intentos', sa.Integer(), nullable=False),
    sa.Column('usado', sa.Boolean(), nullable=False),
    sa.Column('ip_hash', sa.String(length=64), nullable=True),
    sa.Column('vence', sa.DateTime(timezone=True), nullable=False),
    sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('codigos_acceso', schema=None) as batch_op:
        batch_op.create_index('ix_codigos_acceso_telefono_creado', ['telefono_hash', 'creado'], unique=False)
        batch_op.create_index('ix_codigos_acceso_registro_hash', ['registro_hash'], unique=False)

    if op.get_bind().dialect.name == "postgresql":
        import os
        rol = os.environ.get("APP_DB_ROL", "").strip()
        if not rol:
            raise RuntimeError("Falta APP_DB_ROL")
        r = '"' + rol.replace('"', '""') + '"'
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON codigos_acceso TO {r}")
        op.execute(f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {r}")


def downgrade() -> None:
    with op.batch_alter_table('codigos_acceso', schema=None) as batch_op:
        batch_op.drop_index('ix_codigos_acceso_registro_hash')
        batch_op.drop_index('ix_codigos_acceso_telefono_creado')
    op.drop_table('codigos_acceso')
    with op.batch_alter_table('usuarios', schema=None) as batch_op:
        batch_op.drop_index('ix_usuarios_telefono_hash')
        batch_op.drop_column('telefono_hash')
        batch_op.alter_column('email_hash', existing_type=sa.String(length=64), nullable=False)
