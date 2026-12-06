"""cifrado total, paso 2 de 2: contraer (elimina lo antiguo; no usa llaves)

La corre el migrador, sin llaves, días después del traspaso («cifrado-total ejecutar», «verificar» y «limpiar») y
con un respaldo nuevo. Después de esta migración no hay vuelta al programa antiguo: solo restauración.

Se niega a correr (sin cambiar nada) si queda algo sin traspasar: una fila sin sello, sin sobre v2 o sin huella
nueva; un valor en cualquier columna antigua o de resguardo (vaciar = NULL de SQL); una fila en lineas_asiento; un
documento con procedencia desconocida.

Elimina: las columnas antiguas en claro, las de resguardo (`*_v1`), usuarios.rol y usuarios.password_hash (viven en
el sobre de la cuenta), la tabla lineas_asiento con su disparador y su función (las líneas viven en el sobre del
asiento) y los índices por período en claro.

Vuelve obligatorios sello, sobres y huellas nuevas. En PostgreSQL deja las restricciones de formato definitivas:
toda columna de sobre solo admite un sobre v2.

Después hay que compactar («python -m app.admin compactar»): eliminar una columna no borra sus datos del disco.

Vuelta atrás: repone la FORMA de la 0014 (columnas antiguas vacías y opcionales, lineas_asiento vacía). Los datos
antiguos no vuelven: para eso está el respaldo.

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-21
"""
import os

from alembic import op
import sqlalchemy as sa


revision = '0015'
down_revision = '0014'
branch_labels = None
depends_on = None

SOBRES = {
    "usuarios": "datos_cifrados", "empresas": "datos_cifrados", "sincronizaciones_sii": "datos_cifrados",
    "documentos": "datos_cifrados", "cuentas": "nombre_cifrado", "asientos": "datos_cifrados",
    "remu_empresas": "datos_cifrados", "trabajadores": "datos_cifrados", "remuneraciones_mes": "datos_cifrados",
    "diagnosticos_prescripcion": "datos_cifrados", "causas_prescripcion": "datos_cifrados",
    "firmas": "datos_cifrados", "contactos": "datos_cifrados", "conversaciones": "historial_cifrado",
    "feedback_chat": "motivo_cifrado",
}
SOBRES_NUEVOS = ("documentos", "asientos", "cuentas", "feedback_chat", "remu_empresas", "sincronizaciones_sii")
RESGUARDOS = {
    "usuarios": "datos_v1", "empresas": "datos_v1", "firmas": "datos_v1", "contactos": "datos_v1",
    "trabajadores": "datos_v1", "remuneraciones_mes": "datos_v1", "diagnosticos_prescripcion": "datos_v1",
    "causas_prescripcion": "datos_v1", "conversaciones": "historial_v1",
}
HUELLAS = {"documentos": ("particion_hash",), "asientos": ("periodo_hash", "grupo_hash"),
           "remuneraciones_mes": ("periodo_hash",)}
ORIGENES = ("sii", "rcv_csv", "migrado")


def _antiguas() -> dict[str, list[sa.Column]]:
    """Columnas que se eliminan, con el tipo que tenían (la vuelta atrás las repone vacías y opcionales)."""
    c = sa.Column
    return {
        "documentos": [c("periodo", sa.String(7)), c("libro", sa.String(8)), c("tipo_dte", sa.Integer()),
                       c("folio", sa.String(20)), c("fecha", sa.Date()), c("contraparte_cifrada", sa.Text()),
                       c("exento", sa.BigInteger()), c("neto", sa.BigInteger()), c("iva", sa.BigInteger()),
                       c("total", sa.BigInteger()), c("cuenta_codigo", sa.String(12))],
        "asientos": [c("fecha", sa.Date()), c("periodo", sa.String(7)), c("glosa", sa.String(200)),
                     c("origen", sa.String(12)), c("estado", sa.String(12))],
        "cuentas": [c("nombre", sa.String(80))],
        "feedback_chat": [c("motivo", sa.String(120))],
        "firmas": [c("region", sa.String(60)), c("revisar_caso", sa.Boolean()), c("noticias", sa.Boolean()),
                   c("ref", sa.String(40))],
        "contactos": [c("categoria", sa.String(40)), c("urgencia", sa.String(10))],
        "empresas": [c("tasa_ppm", sa.Numeric(precision=5, scale=3))],
        "remu_empresas": [c("datos", sa.JSON())],
        "remuneraciones_mes": [c("periodo", sa.String(7))],
        "diagnosticos_prescripcion": [c("categoria", sa.String(12)), c("total", sa.Integer()),
                                      c("prescritas", sa.Integer())],
        "causas_prescripcion": [c("categoria", sa.String(12)), c("documento", sa.String(12)), c("plazo", sa.Date()),
                                c("plazo_motivo", sa.String(160)), c("urgente", sa.Boolean()), c("pauta", sa.JSON()),
                                c("historial", sa.JSON()), c("presentada", sa.Date())],
        "sincronizaciones_sii": [c("mensaje", sa.String(200)), c("documentos", sa.Integer()), c("huellas", sa.JSON()),
                                 c("alertas", sa.JSON()), c("situacion", sa.JSON())],
        "usuarios": [c("rol", sa.String(20)), c("password_hash", sa.String(200))],
    }


# Índices por período en claro que desaparecen con sus columnas: (nombre, tabla, columnas)
INDICES_ANTIGUOS = (
    ("ix_documentos_empresa_periodo", "documentos", ("empresa_id", "periodo", "libro")),
    ("ix_asientos_empresa_periodo", "asientos", ("empresa_id", "periodo")),
    ("ix_remu_empresa_periodo", "remuneraciones_mes", ("empresa_id", "periodo")),
)
UNICO_REMU = "remuneraciones_mes_trabajador_id_periodo_key"  # nombre que PostgreSQL le dio en la 0005

V2 = r"'^v2\.[0-9a-f]{8}\.[A-Za-z0-9_-]{38,}$'"
# Largo de un sobre de app/cifrado.py: mínimo 732 (relleno mínimo de 512 bytes) y contenido rellenado (bytes
# descifrados - nonce - etiqueta) múltiplo de 256; igual que app/sobre.forma_de_sobre. Va aparte de la expresión:
# PostgreSQL no admite repeticiones de más de 255 (un {720,} rompe la migración).
LARGO_V2 = "char_length({c}) >= 732 AND ((char_length({c}) - 12) * 3 / 4 - 28) % 256 = 0"
V1_O_V2 = r"'^v[12]\.[0-9a-f]{8}\.[A-Za-z0-9_-]+$'"
V1 = r"'^v1\.[0-9a-f]{8}\.[A-Za-z0-9_-]+$'"


def _pg() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _contar(sql: str) -> int:
    return op.get_bind().execute(sa.text(sql)).scalar_one()


def _obligatorias(tabla: str) -> list[str]:
    """Columnas agregadas como opcionales en la 0014 que aquí pasan a obligatorias (los sobres que ya existían
    antes de la 0014 siempre lo fueron)."""
    return ["sello", *([SOBRES[tabla]] if tabla in SOBRES_NUEVOS else []), *HUELLAS.get(tabla, ())]


def _pendientes() -> list[str]:
    """Lo que falta traspasar o limpiar. Solo cuenta filas: no lee ni muestra contenido."""
    p = []
    for tabla, col in SOBRES.items():
        n = _contar(f"SELECT count(*) FROM {tabla} WHERE sello IS NULL OR {col} IS NULL OR {col} NOT LIKE 'v2.%'")
        if n:
            p.append(f"{tabla}: {n} filas sin sello o sin sobre v2")
        for h in HUELLAS.get(tabla, ()):
            n = _contar(f"SELECT count(*) FROM {tabla} WHERE {h} IS NULL")
            if n:
                p.append(f"{tabla}.{h}: {n} filas sin huella")
        if tabla in RESGUARDOS:
            n = _contar(f"SELECT count(*) FROM {tabla} WHERE {RESGUARDOS[tabla]} IS NOT NULL")
            if n:
                p.append(f"{tabla}.{RESGUARDOS[tabla]}: {n} resguardos sin vaciar")
    for tabla, columnas in _antiguas().items():
        for c in columnas:
            n = _contar(f"SELECT count(*) FROM {tabla} WHERE {c.name} IS NOT NULL")
            if n:
                p.append(f"{tabla}.{c.name}: {n} valores antiguos sin vaciar")
    n = _contar("SELECT count(*) FROM lineas_asiento")
    if n:
        p.append(f"lineas_asiento: {n} filas")
    n = _contar("SELECT count(*) FROM documentos WHERE origen NOT IN (" + ", ".join(f"'{o}'" for o in ORIGENES) + ")")
    if n:
        p.append(f"documentos.origen: {n} filas con procedencia desconocida")
    return p


def upgrade() -> None:
    pendientes = _pendientes()
    if pendientes:
        raise RuntimeError("La 0015 no corre: queda algo sin traspasar. " + "; ".join(pendientes)
                           + ". Corre «cifrado-total ejecutar», «verificar» y «limpiar», y vuelve a intentar.")

    if _pg():
        op.execute("DROP TRIGGER IF EXISTS lineas_cuadradas ON lineas_asiento;")
    op.drop_table("lineas_asiento")
    if _pg():
        op.execute("DROP FUNCTION IF EXISTS asiento_cuadrado();")
        op.execute(f"ALTER TABLE remuneraciones_mes DROP CONSTRAINT IF EXISTS {UNICO_REMU}")

    antiguas = _antiguas()
    for tabla in SOBRES:
        with op.batch_alter_table(tabla, schema=None) as lote:
            for nombre, de_tabla, _ in INDICES_ANTIGUOS:
                if de_tabla == tabla:
                    lote.drop_index(nombre)
            for c in antiguas.get(tabla, ()):
                lote.drop_column(c.name)
            if tabla in RESGUARDOS:
                lote.drop_column(RESGUARDOS[tabla])
            for c in _obligatorias(tabla):
                lote.alter_column(c, nullable=False)
            if tabla != "conversaciones":
                # La versión la pone siempre el programa (1 al crear): la base ya no la inventa
                lote.alter_column("version", server_default=None, existing_type=sa.Integer(), existing_nullable=False)

    if not _pg():
        return
    for tabla, col in SOBRES.items():
        if tabla not in SOBRES_NUEVOS:  # las que admitían v1 durante el traspaso: desde ahora solo v2
            op.execute(f"ALTER TABLE {tabla} DROP CONSTRAINT IF EXISTS ck_{tabla}_{col}_formato")
            op.execute(f"ALTER TABLE {tabla} ADD CONSTRAINT ck_{tabla}_{col}_v2 CHECK ({col} ~ {V2} AND {LARGO_V2.format(c=col)})")
    op.execute("ALTER TABLE documentos VALIDATE CONSTRAINT ck_documentos_origen")


def downgrade() -> None:
    antiguas = _antiguas()
    for tabla in SOBRES:
        with op.batch_alter_table(tabla, schema=None) as lote:
            for c in antiguas.get(tabla, ()):
                lote.add_column(sa.Column(c.name, c.type, nullable=True))
            if tabla in RESGUARDOS:
                lote.add_column(sa.Column(RESGUARDOS[tabla], sa.Text(), nullable=True))
            for c in _obligatorias(tabla):
                lote.alter_column(c, nullable=True)
            if tabla != "conversaciones":
                lote.alter_column("version", server_default="1", existing_type=sa.Integer(), existing_nullable=False)
    for nombre, tabla, columnas in INDICES_ANTIGUOS:
        op.create_index(nombre, tabla, list(columnas), unique=False)
    with op.batch_alter_table("remuneraciones_mes", schema=None) as lote:
        lote.create_unique_constraint(UNICO_REMU, ["trabajador_id", "periodo"])

    op.create_table(
        "lineas_asiento",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("asiento_id", sa.Integer(), nullable=False),
        sa.Column("cuenta_id", sa.Integer(), nullable=False),
        sa.Column("debe", sa.BigInteger(), nullable=False),
        sa.Column("haber", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["asiento_id"], ["asientos.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["cuenta_id"], ["cuentas.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_lineas_asiento_asiento_id"), "lineas_asiento", ["asiento_id"], unique=False)
    op.create_index(op.f("ix_lineas_asiento_cuenta_id"), "lineas_asiento", ["cuenta_id"], unique=False)

    if not _pg():
        return
    for tabla, col in SOBRES.items():
        if tabla not in SOBRES_NUEVOS:
            op.execute(f"ALTER TABLE {tabla} DROP CONSTRAINT IF EXISTS ck_{tabla}_{col}_v2")
            vacio = f"{col} = '' OR " if tabla == "causas_prescripcion" else ""
            op.execute(f"ALTER TABLE {tabla} ADD CONSTRAINT ck_{tabla}_{col}_formato "
                       f"CHECK ({vacio}{col} ~ {V1_O_V2}) NOT VALID")
        if tabla in RESGUARDOS:
            v1 = RESGUARDOS[tabla]
            op.execute(f"ALTER TABLE {tabla} ADD CONSTRAINT ck_{tabla}_{v1} "
                       f"CHECK ({v1} IS NULL OR {v1} = '' OR {v1} ~ {V1})")
    # La procedencia de documentos vuelve a quedar sin validar contra lo existente, como la dejó la 0014
    op.execute("ALTER TABLE documentos DROP CONSTRAINT IF EXISTS ck_documentos_origen")
    op.execute("ALTER TABLE documentos ADD CONSTRAINT ck_documentos_origen CHECK (origen IN ("
               + ", ".join(f"'{o}'" for o in ORIGENES) + ")) NOT VALID")
    # Partida doble de lineas_asiento, igual que en la 0004
    op.execute("""
        CREATE OR REPLACE FUNCTION asiento_cuadrado() RETURNS trigger AS $$
        DECLARE a integer := COALESCE(NEW.asiento_id, OLD.asiento_id); d bigint; h bigint;
        BEGIN
          SELECT COALESCE(SUM(debe),0), COALESCE(SUM(haber),0) INTO d, h FROM lineas_asiento WHERE asiento_id = a;
          IF d <> h THEN
            RAISE EXCEPTION 'Asiento % descuadrado: debe % / haber %', a, d, h;
          END IF;
          RETURN NULL;
        END;
        $$ LANGUAGE plpgsql;
    """)
    op.execute("CREATE CONSTRAINT TRIGGER lineas_cuadradas AFTER INSERT OR UPDATE OR DELETE ON lineas_asiento "
               "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION asiento_cuadrado();")
    op.execute("ALTER TABLE lineas_asiento ADD CONSTRAINT lineas_no_negativas CHECK (debe >= 0 AND haber >= 0)")
    rol = os.environ.get("APP_DB_ROL", "").strip()
    if not rol:
        raise RuntimeError("Falta APP_DB_ROL")
    r = '"' + rol.replace('"', '""') + '"'
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON lineas_asiento TO {r}")
    op.execute(f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {r}")
    sii = os.environ.get("SII_DB_ROL", "").strip()
    if sii:
        q = '"' + sii.replace('"', '""') + '"'
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON lineas_asiento TO {q}")
        op.execute(f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {q}")
