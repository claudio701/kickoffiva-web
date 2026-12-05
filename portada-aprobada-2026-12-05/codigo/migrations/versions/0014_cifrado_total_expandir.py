"""cifrado total, paso 1 de 2: expandir (solo agrega; no usa llaves)

La corre el migrador, que no tiene llaves: aquí no se cifra ni se descifra nada. Deja la base lista para que el
programa nuevo y el trabajo «cifrado-total» (cuenta de la aplicación) llenen sellos, sobres v2 y huellas. Lo antiguo
no se toca: las columnas en claro siguen con sus datos hasta «cifrado-total limpiar» y se eliminan en la 0015.

Agrega:
- En las 15 tablas con sobre: `sello` (22 caracteres al azar, uno por fila) con índice único desde ya (admite
  vacíos), y `version` (control de escrituras cruzadas; `conversaciones` ya tenía la suya).
- Sobres nuevos: documentos.datos_cifrados, asientos.datos_cifrados, cuentas.nombre_cifrado,
  feedback_chat.motivo_cifrado, remu_empresas.datos_cifrados, sincronizaciones_sii.datos_cifrados.
- Huellas nuevas con sus índices: documentos.particion_hash, asientos.periodo_hash y grupo_hash,
  remuneraciones_mes.periodo_hash.
- Resguardo de las columnas ya cifradas que conservan su nombre (`datos_v1`, `historial_v1`): el traspaso copia
  ahí el valor antiguo antes de escribir el nuevo en la misma columna, para poder verificar y volver atrás.
  (La décima columna ya cifrada, documentos.contraparte_cifrada, no se convierte sobre sí misma: queda intacta.)
- sincronizaciones_sii: `mensaje_codigo` (se traduce desde las 8 frases fijas de `mensaje`), `en_curso_por` y
  `job_lanzado` (opcionales).
- Tabla `llaves_testigo` (la lee la autoprueba de arranque).
- PostgreSQL: restricciones de formato, disparador contra TRUNCATE en auditoria y consentimientos, permisos.

Relaja: las columnas antiguas obligatorias que el programa nuevo deja de escribir pasan a opcionales.

Vuelta atrás: quita lo agregado. Se niega si ya hay sobres v2 o resguardos con datos (primero «cifrado-total
revertir») o si alguna columna que debe volver a ser obligatoria tiene vacíos.

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-21
"""
import os

from alembic import op
import sqlalchemy as sa


revision = '0014'
down_revision = '0013'
branch_labels = None
depends_on = None

# tabla -> columna del sobre
SOBRES = {
    "usuarios": "datos_cifrados", "empresas": "datos_cifrados", "sincronizaciones_sii": "datos_cifrados",
    "documentos": "datos_cifrados", "cuentas": "nombre_cifrado", "asientos": "datos_cifrados",
    "remu_empresas": "datos_cifrados", "trabajadores": "datos_cifrados", "remuneraciones_mes": "datos_cifrados",
    "diagnosticos_prescripcion": "datos_cifrados", "causas_prescripcion": "datos_cifrados",
    "firmas": "datos_cifrados", "contactos": "datos_cifrados", "conversaciones": "historial_cifrado",
    "feedback_chat": "motivo_cifrado",
}
SOBRES_NUEVOS = ("documentos", "asientos", "cuentas", "feedback_chat", "remu_empresas", "sincronizaciones_sii")
# tabla -> columna de resguardo del valor v1 (columnas ya cifradas que conservan su nombre)
RESGUARDOS = {
    "usuarios": "datos_v1", "empresas": "datos_v1", "firmas": "datos_v1", "contactos": "datos_v1",
    "trabajadores": "datos_v1", "remuneraciones_mes": "datos_v1", "diagnosticos_prescripcion": "datos_v1",
    "causas_prescripcion": "datos_v1", "conversaciones": "historial_v1",
}
HUELLAS = {"documentos": ("particion_hash",), "asientos": ("periodo_hash", "grupo_hash"),
           "remuneraciones_mes": ("periodo_hash",)}
# (nombre, tabla, columnas, único)
INDICES = (
    ("ix_documentos_particion", "documentos", ("empresa_id", "particion_hash"), False),
    ("ix_asientos_periodo_hash", "asientos", ("empresa_id", "periodo_hash"), False),
    ("ix_asientos_grupo_hash", "asientos", ("empresa_id", "grupo_hash"), False),
    ("ix_remu_periodo_hash", "remuneraciones_mes", ("empresa_id", "periodo_hash"), False),
    ("uq_remu_trabajador_periodo_hash", "remuneraciones_mes", ("trabajador_id", "periodo_hash"), True),
)
# Columnas antiguas obligatorias que pasan a opcionales (el programa nuevo ya no las escribe)
RELAJAR = {
    "documentos": ("periodo", "libro", "tipo_dte", "folio", "contraparte_cifrada", "exento", "neto", "iva", "total"),
    "asientos": ("fecha", "periodo", "glosa", "origen", "estado"),
    "cuentas": ("nombre",),
    "firmas": ("region", "revisar_caso", "noticias"),
    "contactos": ("categoria",),
    "empresas": ("tasa_ppm",),
    "remu_empresas": ("datos",),
    "remuneraciones_mes": ("periodo",),
    "diagnosticos_prescripcion": ("categoria", "total", "prescritas"),
    "causas_prescripcion": ("categoria", "documento", "plazo_motivo", "urgente", "pauta", "historial"),
    "sincronizaciones_sii": ("documentos", "huellas"),
    "usuarios": ("password_hash",),
}
# Frases fijas que el programa guardaba en sincronizaciones_sii.mensaje (catálogo MENSAJES al 21-11-2026) -> clave
FRASES = {
    "pendiente": "Estamos trayendo tus datos del SII. Toma un par de minutos.",
    "sin_conector": "Recibimos tu conexión. Estamos activando la lectura automática de tu empresa: no tienes que "
                    "hacer nada.",
    "por_verificar": "Recibimos tu aviso. Antes de leer tus datos con el mandato confirmamos contigo que la empresa "
                     "es tuya; te contactamos por WhatsApp. Si prefieres, conéctate con tu clave del SII.",
    "clave_invalida": "El SII no aceptó tu clave. Si la cambiaste, escríbela de nuevo.",
    "sin_permiso": "Aún no vemos tu autorización en el SII, o venció. Revisa que Kickoff aparezca como tu Mandatario "
                   "Digital.",
    "sii_caido": "El SII no respondió. Lo intentamos de nuevo solos más tarde.",
    "archivo_raro": "El SII entregó un archivo que no pudimos leer. Ya estamos revisando.",
    "interno": "Tuvimos un problema al traer tus datos. Ya estamos revisando.",
}
ORIGENES = ("sii", "rcv_csv", "migrado")

V2 = r"'^v2\.[0-9a-f]{8}\.[A-Za-z0-9_-]{38,}$'"
# Largo de un sobre de app/cifrado.py: mínimo 732 (relleno mínimo de 512 bytes) y contenido rellenado (bytes
# descifrados - nonce - etiqueta) múltiplo de 256; igual que app/sobre.forma_de_sobre. Va aparte de la expresión:
# PostgreSQL no admite repeticiones de más de 255 (un {720,} rompe la migración).
LARGO_V2 = "char_length({c}) >= 732 AND ((char_length({c}) - 12) * 3 / 4 - 28) % 256 = 0"
V1 = r"'^v1\.[0-9a-f]{8}\.[A-Za-z0-9_-]+$'"
V1_O_V2 = r"'^v[12]\.[0-9a-f]{8}\.[A-Za-z0-9_-]+$'"
SELLO = "'^[A-Za-z0-9_-]{22}$'"
HUELLA = "'^[0-9a-f]{64}$'"


def _pg() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _rol(variable: str, obligatorio: bool) -> str | None:
    rol = os.environ.get(variable, "").strip()
    if not rol:
        if obligatorio:
            raise RuntimeError(f"Falta {variable}")
        return None
    return '"' + rol.replace('"', '""') + '"'


def _columnas_nuevas(tabla: str) -> list[sa.Column]:
    cols = [sa.Column("sello", sa.String(length=22), nullable=True)]
    if tabla != "conversaciones":  # conversaciones ya tiene su propia versión
        cols.append(sa.Column("version", sa.Integer(), nullable=False, server_default="1"))
    if tabla in SOBRES_NUEVOS:
        cols.append(sa.Column(SOBRES[tabla], sa.Text(), nullable=True))
    for h in HUELLAS.get(tabla, ()):
        cols.append(sa.Column(h, sa.String(length=64), nullable=True))
    if tabla in RESGUARDOS:
        cols.append(sa.Column(RESGUARDOS[tabla], sa.Text(), nullable=True))
    if tabla == "sincronizaciones_sii":
        cols += [sa.Column("mensaje_codigo", sa.String(length=16), nullable=True),
                 sa.Column("en_curso_por", sa.String(length=22), nullable=True),
                 sa.Column("job_lanzado", sa.DateTime(timezone=True), nullable=True)]
    return cols


def _restricciones_pg() -> list[tuple[str, str, str, bool]]:
    """(tabla, nombre, condición, se valida contra lo existente)."""
    r = []
    for tabla, col in SOBRES.items():
        r.append((tabla, f"ck_{tabla}_sello", f"sello IS NULL OR sello ~ {SELLO}", True))
        if tabla in SOBRES_NUEVOS:
            r.append((tabla, f"ck_{tabla}_{col}_v2", f"{col} IS NULL OR ({col} ~ {V2} AND {LARGO_V2.format(c=col)})", True))
        else:
            # Columna que ya existía con valores v1: durante el traspaso admite v1 o v2 (y el texto vacío que el
            # programa antiguo ponía en causas). No se valida contra lo existente; la 0015 la cambia por «solo v2».
            vacio = f"{col} = '' OR " if tabla == "causas_prescripcion" else ""
            r.append((tabla, f"ck_{tabla}_{col}_formato", f"{vacio}{col} ~ {V1_O_V2}", False))
        for h in HUELLAS.get(tabla, ()):
            r.append((tabla, f"ck_{tabla}_{h}", f"{h} IS NULL OR {h} ~ {HUELLA}", True))
        if tabla in RESGUARDOS:
            v1 = RESGUARDOS[tabla]
            r.append((tabla, f"ck_{tabla}_{v1}", f"{v1} IS NULL OR {v1} = '' OR {v1} ~ {V1}", True))
    r.append(("documentos", "ck_documentos_origen",
              "origen IN (" + ", ".join(f"'{o}'" for o in ORIGENES) + ")", False))
    r.append(("sincronizaciones_sii", "ck_sincronizaciones_sii_mensaje_codigo",
              "mensaje_codigo IS NULL OR mensaje_codigo ~ '^[a-z_]{1,16}$'", True))
    r.append(("sincronizaciones_sii", "ck_sincronizaciones_sii_en_curso_por",
              f"en_curso_por IS NULL OR en_curso_por ~ {SELLO}", True))
    r.append(("llaves_testigo", "ck_llaves_testigo_sello", f"sello ~ {SELLO}", True))
    r.append(("llaves_testigo", "ck_llaves_testigo_sobre", f"sobre ~ {V2} AND {LARGO_V2.format(c='sobre')}", True))
    r.append(("llaves_testigo", "ck_llaves_testigo_huella", f"huella ~ {HUELLA}", True))
    return r


def upgrade() -> None:
    for tabla in SOBRES:
        with op.batch_alter_table(tabla, schema=None) as lote:
            for columna in _columnas_nuevas(tabla):
                lote.add_column(columna)
            for antigua in RELAJAR.get(tabla, ()):
                lote.alter_column(antigua, nullable=True)
        op.create_index(f"ix_{tabla}_sello", tabla, ["sello"], unique=True)
    for nombre, tabla, columnas, unico in INDICES:
        op.create_index(nombre, tabla, list(columnas), unique=unico)

    op.create_table(
        "llaves_testigo",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("sello", sa.String(length=22), nullable=False),
        sa.Column("sobre", sa.Text(), nullable=False),
        sa.Column("huella", sa.String(length=64), nullable=False),
        sa.Column("creada", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id"),
    )

    # El texto para la persona deja de guardarse: queda la clave del catálogo. Una frase que no calce queda sin clave.
    sii = sa.table("sincronizaciones_sii", sa.column("mensaje", sa.String), sa.column("mensaje_codigo", sa.String))
    op.execute(sii.update().where(sii.c.mensaje.is_not(None)).values(
        mensaje_codigo=sa.case(*[(sii.c.mensaje == frase, clave) for clave, frase in FRASES.items()], else_=None)))

    if not _pg():
        return

    for tabla, nombre, condicion, validar in _restricciones_pg():
        op.execute(f"ALTER TABLE {tabla} ADD CONSTRAINT {nombre} CHECK ({condicion})"
                   + ("" if validar else " NOT VALID"))

    # Auditoría y consentimientos: el disparador por fila (0001) rechaza UPDATE y DELETE, pero la cuenta dueña podía
    # vaciar la tabla completa con TRUNCATE. No toca ninguna fila.
    for tabla in ("auditoria", "consentimientos"):
        op.execute(f"CREATE TRIGGER {tabla}_sin_truncate BEFORE TRUNCATE ON {tabla} "
                   "FOR EACH STATEMENT EXECUTE FUNCTION solo_agregar();")

    app = _rol("APP_DB_ROL", obligatorio=True)
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON llaves_testigo TO {app}")
    op.execute(f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {app}")
    # Cuenta del trabajo del SII: hasta hoy solo la 0008 le daba permisos, y solo si la variable venía ese día.
    sii_rol = _rol("SII_DB_ROL", obligatorio=False)
    if sii_rol:
        op.execute(f"GRANT USAGE ON SCHEMA public TO {sii_rol}")
        op.execute(f"GRANT SELECT ON empresas, llaves_testigo TO {sii_rol}")
        op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON documentos, cuentas, asientos, lineas_asiento, "
                   f"sincronizaciones_sii TO {sii_rol}")
        op.execute(f"GRANT SELECT, INSERT ON auditoria TO {sii_rol}")
        op.execute(f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {sii_rol}")


def _contar(sql: str) -> int:
    return op.get_bind().execute(sa.text(sql)).scalar_one()


def downgrade() -> None:
    # Nada se quita si con eso se pierde algo o el programa anterior queda sin poder leer.
    problemas = []
    for tabla, v1 in RESGUARDOS.items():
        col = SOBRES[tabla]
        if _contar(f"SELECT count(*) FROM {tabla} WHERE {v1} IS NOT NULL"):
            problemas.append(f"{tabla}.{v1} tiene resguardos")
        if _contar(f"SELECT count(*) FROM {tabla} WHERE {col} LIKE 'v2.%'"):
            problemas.append(f"{tabla}.{col} tiene sobres v2")
    for tabla in SOBRES_NUEVOS:
        if _contar(f"SELECT count(*) FROM {tabla} WHERE {SOBRES[tabla]} IS NOT NULL"):
            problemas.append(f"{tabla}.{SOBRES[tabla]} tiene sobres v2")
    if _contar("SELECT count(*) FROM llaves_testigo"):
        problemas.append("llaves_testigo tiene filas")
    for tabla, columnas in RELAJAR.items():
        for c in columnas:
            if _contar(f"SELECT count(*) FROM {tabla} WHERE {c} IS NULL"):
                problemas.append(f"{tabla}.{c} tiene vacíos y debe volver a ser obligatoria")
    if problemas:
        raise RuntimeError("No se puede volver a la 0013: " + "; ".join(problemas)
                           + ". Corre antes «python -m app.admin cifrado-total revertir» y comprueba que termine bien.")

    if _pg():
        for tabla in ("auditoria", "consentimientos"):
            op.execute(f"DROP TRIGGER IF EXISTS {tabla}_sin_truncate ON {tabla};")
        for tabla, nombre, _, _ in _restricciones_pg():
            if tabla != "llaves_testigo":
                op.execute(f"ALTER TABLE {tabla} DROP CONSTRAINT IF EXISTS {nombre}")
    op.drop_table("llaves_testigo")
    for nombre, tabla, _, _ in INDICES:
        op.drop_index(nombre, table_name=tabla)
    for tabla in SOBRES:
        op.drop_index(f"ix_{tabla}_sello", table_name=tabla)
        with op.batch_alter_table(tabla, schema=None) as lote:
            for columna in _columnas_nuevas(tabla):
                lote.drop_column(columna.name)
            for antigua in RELAJAR.get(tabla, ()):
                lote.alter_column(antigua, nullable=False)
