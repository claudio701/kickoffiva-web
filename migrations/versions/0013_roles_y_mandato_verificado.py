"""roles explícitos y mandato verificado (revisión de seguridad 09-11-2026)

- usuarios.rol: «abogado» lo asigna Kickoff con `python -m app.admin abogado CORREO`; ya no basta con registrarse
  con un correo de la lista ABOGADOS_KICKOFF (nadie verifica que el correo sea de quien lo escribe).
- sincronizaciones_sii.mandatario_verificado: Kickoff confirmó que la cuenta es de verdad de esa empresa. Sin eso,
  el Job no usa la clave del Mandatario Digital (si no, cualquiera podría registrar el RUT de un cliente ajeno).

Columnas nuevas y opcionales: `add_column` simple, sin recrear tablas (en SQLite recrear `usuarios` dispararía los
ON DELETE CASCADE). Los permisos por tabla de Postgres cubren las columnas nuevas.

Revision ID: 0013
Revises: 0012
Create Date: 2026-11-09
"""
from alembic import op
import sqlalchemy as sa


revision = '0013'
down_revision = '0012'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('usuarios', sa.Column('rol', sa.String(length=20), nullable=True))
    op.add_column('sincronizaciones_sii', sa.Column('mandatario_verificado', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column('sincronizaciones_sii', 'mandatario_verificado')
    op.drop_column('usuarios', 'rol')
