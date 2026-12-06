"""prescripcion: diagnósticos de deudas prescritas (datos cifrados)

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-08
"""
from alembic import op
import sqlalchemy as sa


revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('diagnosticos_prescripcion',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('usuario_id', sa.Integer(), nullable=False),
    sa.Column('categoria', sa.String(length=12), nullable=False),
    sa.Column('datos_cifrados', sa.Text(), nullable=False),
    sa.Column('total', sa.Integer(), nullable=False),
    sa.Column('prescritas', sa.Integer(), nullable=False),
    sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['usuario_id'], ['usuarios.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('diagnosticos_prescripcion', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_diagnosticos_prescripcion_usuario_id'), ['usuario_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_diagnosticos_prescripcion_creado'), ['creado'], unique=False)

    # Permisos mínimos de la app sobre la tabla nueva (ver 0002)
    if op.get_bind().dialect.name == "postgresql":
        import os
        rol = os.environ.get("APP_DB_ROL", "").strip()
        if not rol:
            raise RuntimeError("Falta APP_DB_ROL")
        r = '"' + rol.replace('"', '""') + '"'
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON diagnosticos_prescripcion TO {r}")
        op.execute(f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {r}")


def downgrade() -> None:
    with op.batch_alter_table('diagnosticos_prescripcion', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_diagnosticos_prescripcion_creado'))
        batch_op.drop_index(batch_op.f('ix_diagnosticos_prescripcion_usuario_id'))
    op.drop_table('diagnosticos_prescripcion')
