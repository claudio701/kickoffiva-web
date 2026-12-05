"""sincronizaciones_sii.situacion: estado de los F29 y de las declaraciones juradas (sin montos)

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-08
"""
from alembic import op
import sqlalchemy as sa


revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Los permisos sobre la tabla ya los dio la 0008: una columna nueva no los cambia.
    with op.batch_alter_table('sincronizaciones_sii', schema=None) as batch_op:
        batch_op.add_column(sa.Column('situacion', sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('sincronizaciones_sii', schema=None) as batch_op:
        batch_op.drop_column('situacion')
