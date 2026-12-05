"""sincronizaciones_sii.alertas: compras pendientes de acuse y facturas observadas del mes

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-08
"""
from alembic import op
import sqlalchemy as sa


revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Los permisos sobre la tabla ya los dio la 0008 (la app y la cuenta del Job): una columna nueva no los cambia.
    with op.batch_alter_table('sincronizaciones_sii', schema=None) as batch_op:
        batch_op.add_column(sa.Column('alertas', sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('sincronizaciones_sii', schema=None) as batch_op:
        batch_op.drop_column('alertas')
