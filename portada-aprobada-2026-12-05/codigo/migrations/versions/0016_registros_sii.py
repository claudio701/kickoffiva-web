"""base de datos 2.0: registros del SII que faltaban (8 tablas nuevas, todas con sobre cifrado)

Tablas: rcv_documentos_estado, rcv_resumenes, f29_declaraciones, giros_sii, anotaciones_sii, cumplimiento_sii,
contribuyentes_sii, empresas_autorizadas_sii (app/miva/modelo_registros_sii.py). Los campos 2.0 de los documentos
del Registro van dentro del sobre que `documentos` ya tiene: esa tabla no cambia.

Cada tabla nueva tiene solo: id, empresa_id (FK con borrado en cascada), una huella HMAC (salvo
contribuyentes_sii, que es una fila por empresa), sello, version, datos_cifrados y una marca de tiempo técnica.
En PostgreSQL la columna del sobre lleva desde el primer día la restricción de formato definitiva de la 0015 (solo
un sobre v2 con el largo de app/cifrado.py). No usa llaves ni importa la aplicación.

Permisos (PostgreSQL): la cuenta de la app (APP_DB_ROL) y la del trabajo del SII (SII_DB_ROL, si existe) reciben
SELECT, INSERT, UPDATE y DELETE, igual que en sincronizaciones_sii: el trabajo escribe; la app lee para mostrar,
vuelve a cifrar al rotar la llave (UPDATE) y borra al eliminar una cuenta (DELETE). El migrador es el dueño.

Vuelta atrás: elimina las 8 tablas y con ellas sus datos. La historia NO vuelve con la próxima sincronización: cada
pasada diaria pide solo el mes actual y el anterior, y el proveedor puede no entregar los meses viejos. Antes de bajar
hay que hacer un respaldo a pedido de Cloud SQL (`gcloud sql backups create`, como en deploy/GOOGLE-CLOUD.md 6.3),
que es lo único que permite recuperarla.

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-22
"""
import os

from alembic import op
import sqlalchemy as sa


revision = '0016'
down_revision = '0015'
branch_labels = None
depends_on = None

# tabla -> columna de huella (None: una fila por empresa) y si la huella es única por empresa
TABLAS = {
    "rcv_documentos_estado": ("particion_hash", False),
    "rcv_resumenes": ("periodo_hash", True),
    "f29_declaraciones": ("periodo_hash", True),
    "giros_sii": ("folio_hash", True),
    "anotaciones_sii": ("clave_hash", True),
    "cumplimiento_sii": ("clave_hash", True),
    "contribuyentes_sii": (None, False),
    "empresas_autorizadas_sii": ("rut_hash", True),
}
SOBRE = "datos_cifrados"
# Iguales a los de la 0015 (copiados: una migración no importa otra)
V2 = r"'^v2\.[0-9a-f]{8}\.[A-Za-z0-9_-]{38,}$'"
LARGO_V2 = "char_length({c}) >= 732 AND ((char_length({c}) - 12) * 3 / 4 - 28) % 256 = 0"


def _pg() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _rol(variable: str, obligatorio: bool) -> str | None:
    rol = os.environ.get(variable, "").strip()
    if not rol:
        if obligatorio:
            raise RuntimeError(f"Falta {variable}")
        return None
    return '"' + rol.replace('"', '""') + '"'


def upgrade() -> None:
    for tabla, (huella, unica) in TABLAS.items():
        columnas = [
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("empresa_id", sa.Integer(), nullable=False),
        ]
        if huella:
            columnas.append(sa.Column(huella, sa.String(length=64), nullable=False))
        columnas += [
            sa.Column("sello", sa.String(length=22), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column(SOBRE, sa.Text(), nullable=False),
            sa.Column("actualizada", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["empresa_id"], ["empresas.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        ]
        if huella and unica:
            columnas.append(sa.UniqueConstraint("empresa_id", huella))
        if not huella:
            columnas.append(sa.UniqueConstraint("empresa_id"))
        op.create_table(tabla, *columnas)
        with op.batch_alter_table(tabla, schema=None) as lote:
            lote.create_index(lote.f(f"ix_{tabla}_sello"), ["sello"], unique=True)
            if tabla == "rcv_documentos_estado":
                lote.create_index("ix_rcv_documentos_estado_particion", ["empresa_id", "particion_hash"], unique=False)
            elif huella:
                lote.create_index(lote.f(f"ix_{tabla}_empresa_id"), ["empresa_id"], unique=False)

    if not _pg():
        return
    for tabla in TABLAS:
        op.execute(f"ALTER TABLE {tabla} ADD CONSTRAINT ck_{tabla}_{SOBRE}_v2 "
                   f"CHECK ({SOBRE} ~ {V2} AND {LARGO_V2.format(c=SOBRE)})")
    lista = ", ".join(TABLAS)
    app = _rol("APP_DB_ROL", obligatorio=True)
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {lista} TO {app}")
    op.execute(f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {app}")
    sii = _rol("SII_DB_ROL", obligatorio=False)
    if sii:
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {lista} TO {sii}")
        op.execute(f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {sii}")


def downgrade() -> None:
    # Pierde la historia de las 8 tablas, que la próxima sincronización no trae de vuelta: antes, un respaldo a pedido
    # de Cloud SQL (ver la cabecera)
    for tabla in reversed(list(TABLAS)):
        op.drop_table(tabla)
