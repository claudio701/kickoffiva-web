"""sincronizaciones_sii: estado de la conexión automática con el SII por empresa

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-08
"""
from alembic import op
import sqlalchemy as sa


revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('sincronizaciones_sii',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('empresa_id', sa.Integer(), nullable=False),
    sa.Column('mandatario_avisado', sa.DateTime(timezone=True), nullable=True),
    sa.Column('via', sa.String(length=12), nullable=True),
    sa.Column('estado', sa.String(length=16), nullable=False),
    sa.Column('mensaje', sa.String(length=200), nullable=True),
    sa.Column('ultimo_intento', sa.DateTime(timezone=True), nullable=True),
    sa.Column('ultima_ok', sa.DateTime(timezone=True), nullable=True),
    sa.Column('intentos_fallidos', sa.Integer(), nullable=False),
    sa.Column('documentos', sa.Integer(), nullable=False),
    sa.Column('solicitada', sa.DateTime(timezone=True), nullable=True),
    sa.Column('en_curso_desde', sa.DateTime(timezone=True), nullable=True),
    sa.Column('huellas', sa.JSON(), nullable=False),
    sa.Column('creada', sa.DateTime(timezone=True), nullable=False),
    sa.Column('actualizada', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['empresa_id'], ['empresas.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('empresa_id')
    )
    with op.batch_alter_table('sincronizaciones_sii', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_sincronizaciones_sii_estado'), ['estado'], unique=False)
        batch_op.create_index(batch_op.f('ix_sincronizaciones_sii_solicitada'), ['solicitada'], unique=False)

    if op.get_bind().dialect.name == "postgresql":
        import os
        rol = os.environ.get("APP_DB_ROL", "").strip()
        if not rol:
            raise RuntimeError("Falta APP_DB_ROL")
        r = '"' + rol.replace('"', '""') + '"'
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON sincronizaciones_sii TO {r}")
        op.execute(f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {r}")
        # Cuenta del Job que se conecta al SII (opcional hasta que se cree; ver docs/SINCRONIZACION-SII.md).
        # Solo lo que necesita: leer empresas, reemplazar documentos, rehacer asientos y anotar el estado.
        sii = os.environ.get("SII_DB_ROL", "").strip()
        if sii:
            q = '"' + sii.replace('"', '""') + '"'
            op.execute(f"GRANT USAGE ON SCHEMA public TO {q}")
            op.execute(f"GRANT SELECT ON empresas TO {q}")
            op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON documentos, cuentas, asientos, lineas_asiento, "
                       f"sincronizaciones_sii TO {q}")
            op.execute(f"GRANT SELECT, INSERT ON auditoria TO {q}")
            op.execute(f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {q}")


def downgrade() -> None:
    with op.batch_alter_table('sincronizaciones_sii', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_sincronizaciones_sii_solicitada'))
        batch_op.drop_index(batch_op.f('ix_sincronizaciones_sii_estado'))
    op.drop_table('sincronizaciones_sii')
