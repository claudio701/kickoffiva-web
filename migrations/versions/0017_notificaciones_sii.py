"""Amplía los identificadores contables y agrega las notificaciones cifradas del SII.

En PostgreSQL, cambiar el ancho de los enteros reescribe documentos y asientos.
La vuelta a 0016 requiere que las notificaciones estén vacías y que los id y
las secuencias vuelvan a caber en integer. La migración es transaccional.
"""
import os

import sqlalchemy as sa
from alembic import op


revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

# La restricción única (empresa_id, huella) ya cubre la búsqueda por empresa.
INDICES_REDUNDANTES = {
    "rcv_resumenes": "periodo_hash",
    "f29_declaraciones": "periodo_hash",
    "giros_sii": "folio_hash",
    "anotaciones_sii": "clave_hash",
    "cumplimiento_sii": "clave_hash",
    "empresas_autorizadas_sii": "rut_hash",
}
HUELLAS = {
    **INDICES_REDUNDANTES,
    "rcv_documentos_estado": "particion_hash",
    "contribuyentes_sii": None,  # una fila por empresa
    "notificaciones_sii": "clave_hash",
}


def _comprobaciones():
    for tabla, huella in HUELLAS.items():
        yield tabla, f"ck_{tabla}_sello", "sello ~ '^[A-Za-z0-9_-]{22}$'"
        if huella:
            yield tabla, f"ck_{tabla}_{huella}", f"{huella} ~ '^[0-9a-f]{{64}}$'"


def _ancho_contable(tipo: str) -> None:
    # Agrupar las dos columnas de asientos evita reescribir la tabla dos veces.
    op.execute(f"ALTER TABLE documentos ALTER COLUMN id TYPE {tipo}")
    op.execute(f"ALTER TABLE asientos ALTER COLUMN id TYPE {tipo}, ALTER COLUMN documento_id TYPE {tipo}")
    for tabla in ("documentos", "asientos"):
        op.execute(f"ALTER SEQUENCE {tabla}_id_seq AS {tipo}")


def _permisos() -> None:
    app = os.environ.get("APP_DB_ROL", "").strip()
    if not app:
        raise RuntimeError("Falta APP_DB_ROL")
    citar = op.get_bind().dialect.identifier_preparer.quote_identifier
    for rol in (app, os.environ.get("SII_DB_ROL", "").strip()):
        if rol:
            op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON notificaciones_sii TO {citar(rol)}")
            op.execute(f"GRANT USAGE ON SEQUENCE notificaciones_sii_id_seq TO {citar(rol)}")


def upgrade() -> None:
    op.create_table(
        "notificaciones_sii",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("empresa_id", sa.Integer(), sa.ForeignKey("empresas.id", ondelete="CASCADE"), nullable=False),
        sa.Column("clave_hash", sa.String(64), nullable=False),
        sa.Column("sello", sa.String(22), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("datos_cifrados", sa.Text(), nullable=False),
        sa.Column("actualizada", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("empresa_id", "clave_hash"),
    )
    op.create_index("ix_notificaciones_sii_sello", "notificaciones_sii", ["sello"], unique=True)
    for tabla in INDICES_REDUNDANTES:
        op.drop_index(f"ix_{tabla}_empresa_id", table_name=tabla)
    op.create_index("ix_auditoria_evento_creado", "auditoria", ["evento", "creado"])

    if op.get_bind().dialect.name == "postgresql":
        _ancho_contable("bigint")
        for tabla, nombre, condicion in _comprobaciones():
            op.create_check_constraint(nombre, tabla, condicion)
        # Formato y longitud del sobre v2 de las revisiones 0015 y 0016.
        op.create_check_constraint(
            "ck_notificaciones_sii_datos_cifrados_v2", "notificaciones_sii",
            r"datos_cifrados ~ '^v2\.[0-9a-f]{8}\.[A-Za-z0-9_-]{38,}$' "
            "AND char_length(datos_cifrados) >= 732 "
            "AND ((char_length(datos_cifrados) - 12) * 3 / 4 - 28) % 256 = 0",
        )
        _permisos()


def downgrade() -> None:
    conexion = op.get_bind()
    pg = conexion.dialect.name == "postgresql"
    if pg:
        # Evita inserciones entre la comprobación y el DROP; SQLite ya usa BEGIN IMMEDIATE.
        op.execute("LOCK TABLE notificaciones_sii IN ACCESS EXCLUSIVE MODE")
    if conexion.scalar(sa.text("SELECT 1 FROM notificaciones_sii LIMIT 1")):
        raise RuntimeError("La 0016 carece de notificaciones_sii: hay filas que se perderían al bajar.")
    if pg:
        _ancho_contable("integer")
        for tabla, nombre, _ in _comprobaciones():
            if tabla != "notificaciones_sii":
                op.drop_constraint(nombre, tabla, type_="check")
    op.drop_index("ix_auditoria_evento_creado", table_name="auditoria")
    for tabla in INDICES_REDUNDANTES:
        op.create_index(f"ix_{tabla}_empresa_id", tabla, ["empresa_id"])
    # También desaparecen la secuencia propia, los permisos y las restricciones de la tabla.
    op.drop_table("notificaciones_sii")
