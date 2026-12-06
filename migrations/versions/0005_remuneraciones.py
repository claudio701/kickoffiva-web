"""remuneraciones: parámetros mensuales, trabajadores, liquidaciones y datos del empleador para Previred

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-08
"""
import json
from datetime import datetime, timezone
from pathlib import Path

from alembic import op
import sqlalchemy as sa


revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    parametros = op.create_table(
        'parametros_mensuales',
        sa.Column('periodo', sa.String(length=7), nullable=False),
        sa.Column('datos', sa.JSON(), nullable=False),
        sa.Column('fuente', sa.String(length=300), nullable=False),
        sa.Column('actualizado', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('periodo'),
    )
    op.create_table(
        'remu_empresas',
        sa.Column('empresa_id', sa.Integer(), nullable=False),
        sa.Column('datos', sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(['empresa_id'], ['empresas.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('empresa_id'),
    )
    op.create_table(
        'trabajadores',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('empresa_id', sa.Integer(), nullable=False),
        sa.Column('rut_hash', sa.String(length=64), nullable=False),
        sa.Column('datos_cifrados', sa.Text(), nullable=False),
        sa.Column('activo', sa.Boolean(), nullable=False),
        sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['empresa_id'], ['empresas.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('empresa_id', 'rut_hash'),
    )
    with op.batch_alter_table('trabajadores', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_trabajadores_empresa_id'), ['empresa_id'], unique=False)
    op.create_table(
        'remuneraciones_mes',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('empresa_id', sa.Integer(), nullable=False),
        sa.Column('trabajador_id', sa.Integer(), nullable=False),
        sa.Column('periodo', sa.String(length=7), nullable=False),
        sa.Column('datos_cifrados', sa.Text(), nullable=False),
        sa.Column('actualizado', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['empresa_id'], ['empresas.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['trabajador_id'], ['trabajadores.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('trabajador_id', 'periodo'),
    )
    with op.batch_alter_table('remuneraciones_mes', schema=None) as batch_op:
        batch_op.create_index('ix_remu_empresa_periodo', ['empresa_id', 'periodo'], unique=False)

    # Indicadores iniciales (septiembre y octubre 2026) desde el JSON versionado junto al código
    archivo = Path(__file__).resolve().parents[2] / "app" / "remuneraciones" / "parametros_previred.json"
    contenido = json.loads(archivo.read_text(encoding="utf-8"))
    ahora = datetime.now(timezone.utc)
    op.bulk_insert(parametros, [
        {"periodo": p["periodo"], "datos": {k: v for k, v in p.items() if k not in ("periodo", "fuente")},
         "fuente": p.get("fuente", "")[:300], "actualizado": ahora} for p in contenido["periodos"]])

    if op.get_bind().dialect.name == "postgresql":
        import os
        rol = os.environ.get("APP_DB_ROL", "").strip()
        if not rol:
            raise RuntimeError("Falta APP_DB_ROL")
        r = '"' + rol.replace('"', '""') + '"'
        # la app lee los indicadores; solo el job de administración los carga
        op.execute(f"GRANT SELECT ON parametros_mensuales TO {r}")
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON remu_empresas, trabajadores, remuneraciones_mes TO {r}")
        op.execute(f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {r}")


def downgrade() -> None:
    with op.batch_alter_table('remuneraciones_mes', schema=None) as batch_op:
        batch_op.drop_index('ix_remu_empresa_periodo')
    op.drop_table('remuneraciones_mes')
    with op.batch_alter_table('trabajadores', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_trabajadores_empresa_id'))
    op.drop_table('trabajadores')
    op.drop_table('remu_empresas')
    op.drop_table('parametros_mensuales')
