"""causas_prescripcion: bandeja del abogado de Kickoff para tramitar las deudas prescritas

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-08
"""
from alembic import op
import sqlalchemy as sa


revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('causas_prescripcion',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('diagnostico_id', sa.Integer(), nullable=False),
    sa.Column('usuario_id', sa.Integer(), nullable=False),
    sa.Column('categoria', sa.String(length=12), nullable=False),
    sa.Column('documento', sa.String(length=12), nullable=False),
    sa.Column('estado', sa.String(length=12), nullable=False),
    sa.Column('plazo', sa.Date(), nullable=True),
    sa.Column('plazo_motivo', sa.String(length=160), nullable=False),
    sa.Column('urgente', sa.Boolean(), nullable=False),
    sa.Column('pauta', sa.JSON(), nullable=False),
    sa.Column('historial', sa.JSON(), nullable=False),
    sa.Column('datos_cifrados', sa.Text(), nullable=False),
    sa.Column('presentada', sa.Date(), nullable=True),
    sa.Column('creada', sa.DateTime(timezone=True), nullable=False),
    sa.Column('actualizada', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['diagnostico_id'], ['diagnosticos_prescripcion.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['usuario_id'], ['usuarios.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('causas_prescripcion', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_causas_prescripcion_diagnostico_id'), ['diagnostico_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_causas_prescripcion_usuario_id'), ['usuario_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_causas_prescripcion_estado'), ['estado'], unique=False)

    if op.get_bind().dialect.name == "postgresql":
        import os
        rol = os.environ.get("APP_DB_ROL", "").strip()
        if not rol:
            raise RuntimeError("Falta APP_DB_ROL")
        r = '"' + rol.replace('"', '""') + '"'
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON causas_prescripcion TO {r}")
        op.execute(f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {r}")


def downgrade() -> None:
    with op.batch_alter_table('causas_prescripcion', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_causas_prescripcion_estado'))
        batch_op.drop_index(batch_op.f('ix_causas_prescripcion_usuario_id'))
        batch_op.drop_index(batch_op.f('ix_causas_prescripcion_diagnostico_id'))
    op.drop_table('causas_prescripcion')
