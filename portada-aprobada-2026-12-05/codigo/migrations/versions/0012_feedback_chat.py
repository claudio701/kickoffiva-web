"""feedback_chat: votos «me sirvió / no me sirvió» del chat, sin datos personales

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-09
"""
from alembic import op
import sqlalchemy as sa


revision = '0012'
down_revision = '0011'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('feedback_chat',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('util', sa.Boolean(), nullable=False),
    sa.Column('motivo', sa.String(length=120), nullable=True),
    sa.Column('respuesta_id', sa.String(length=24), nullable=False),
    sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('feedback_chat', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_feedback_chat_creado'), ['creado'], unique=False)

    if op.get_bind().dialect.name == "postgresql":
        import os
        rol = os.environ.get("APP_DB_ROL", "").strip()
        if not rol:
            raise RuntimeError("Falta APP_DB_ROL")
        r = '"' + rol.replace('"', '""') + '"'
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON feedback_chat TO {r}")
        op.execute(f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {r}")


def downgrade() -> None:
    with op.batch_alter_table('feedback_chat', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_feedback_chat_creado'))
    op.drop_table('feedback_chat')
