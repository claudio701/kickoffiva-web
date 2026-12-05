"""Alembic real sobre archivos SQLite temporales, sin usar la base de la app.

Las filas se insertan por SQL en la forma antigua (revisión 0009). Hasta la 0014 inclusive las migraciones solo
agregan y relajan: todo lo que existía conserva sus valores, y la tabla `lineas_asiento` sigue ahí con sus filas.
La 0015 elimina lo antiguo (también `lineas_asiento`) y por eso se niega a correr mientras los datos no hayan pasado
por «cifrado-total ejecutar», «verificar» y «limpiar»: ese camino completo, con las llaves, está en
tests/test_cifrado_total_migracion.py."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import event, inspect
from sqlalchemy.exc import IntegrityError

from app import db


RAIZ = Path(__file__).resolve().parents[1]


@pytest.fixture
def base_migraciones(tmp_path, monkeypatch):
    # Construye el motor real (incluido su PRAGMA por conexión) sin tocar su caché
    # ni la configuración/base compartida por el resto de la suite.
    monkeypatch.setattr(db, "config", SimpleNamespace(
        cloud_sql_instancia="", database_url=f"sqlite:///{tmp_path / 'migraciones.db'}",
    ))
    motor = db.motor.__wrapped__()
    monkeypatch.setattr(db, "motor", lambda: motor)
    configuracion = Config(str(RAIZ / "alembic.ini"))
    configuracion.set_main_option("script_location", str(RAIZ / "migrations"))
    try:
        yield motor, configuracion
    finally:
        motor.dispose()


def _poblar_0009(motor, configuracion):
    command.upgrade(configuracion, "0009")
    # Datos ficticios con valores reconocibles, incluida una cadena de cuatro
    # niveles: usuario -> empresa -> asiento -> líneas y sus cuentas/documento.
    sentencias = [
        """INSERT INTO usuarios
           (id, email_hash, datos_cifrados, password_hash, empresa_activa_id,
            intentos_fallidos, creado)
           VALUES (7, 'correo-ficticio', 'usuario-cifrado', 'hash-ficticio', 11,
                   2, '2026-11-18 10:00:00')""",
        """INSERT INTO empresas
           (id, usuario_id, rut_hash, datos_cifrados, tasa_ppm, creada)
           VALUES (11, 7, 'rut-ficticio', 'empresa-cifrada', 0.250,
                   '2026-11-18 10:00:00')""",
        """INSERT INTO sesiones (token_hash, usuario_id, creada, vence)
           VALUES ('sesion-ficticia', 7, '2026-11-18 10:00:00',
                   '2026-11-19 10:00:00')""",
        """INSERT INTO documentos
           (id, empresa_id, periodo, libro, tipo_dte, folio, fecha,
            contraparte_cifrada, exento, neto, iva, total, origen, cuenta_codigo)
           VALUES (13, 11, '2026-11', 'ventas', 33, '123', '2026-11-18',
                   'contraparte-cifrada', 0, 10000, 1900, 11900, 'manual', '1101')""",
        """INSERT INTO cuentas (id, empresa_id, codigo, nombre, tipo)
           VALUES (17, 11, '1101', 'Caja', 'activo'),
                  (18, 11, '2101', 'Cuenta de prueba', 'pasivo')""",
        """INSERT INTO asientos
           (id, empresa_id, fecha, periodo, glosa, origen, documento_id, estado, creado)
           VALUES (19, 11, '2026-11-18', '2026-11', 'Asiento de prueba',
                   'manual', 13, 'confirmado', '2026-11-18 10:00:00')""",
        """INSERT INTO lineas_asiento (id, asiento_id, cuenta_id, debe, haber)
           VALUES (23, 19, 17, 11900, 0), (24, 19, 18, 0, 11900)""",
        """INSERT INTO sincronizaciones_sii
           (id, empresa_id, estado, intentos_fallidos, documentos, huellas,
            creada, actualizada, alertas)
           VALUES (29, 11, 'pendiente', 0, 1, '{}', '2026-11-18 10:00:00',
                   '2026-11-18 10:00:00', '[]')""",
    ]
    with motor.begin() as conexion:
        for sentencia in sentencias:
            conexion.exec_driver_sql(sentencia)
        assert conexion.exec_driver_sql("PRAGMA foreign_key_check").all() == []


def _datos(conexion, columnas=None):
    if columnas is None:
        inspector = inspect(conexion)
        columnas = {
            tabla: [c["name"] for c in inspector.get_columns(tabla)]
            for tabla in inspector.get_table_names()
            if tabla != "alembic_version"
        }
    filas = {}
    for tabla, nombres in columnas.items():
        seleccion = ", ".join(f'"{nombre}"' for nombre in nombres)
        filas[tabla] = conexion.exec_driver_sql(
            f'SELECT {seleccion} FROM "{tabla}" ORDER BY rowid'
        ).all()
    return columnas, filas


def _esquema(conexion):
    return conexion.exec_driver_sql(
        "SELECT type, name, tbl_name, sql FROM sqlite_schema "
        "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
    ).all()


def _verificar_fk_activas(motor):
    # Primero comprueba la conexión devuelta al pool, luego una conexión física
    # nueva: no basta con mirar el PRAGMA de la sesión de Alembic.
    for nueva in (False, True):
        if nueva:
            motor.dispose()
        with motor.connect() as conexion:
            assert conexion.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
            with pytest.raises(IntegrityError, match="FOREIGN KEY constraint failed"):
                conexion.exec_driver_sql(
                    "INSERT INTO sesiones (token_hash, usuario_id, creada, vence) "
                    "VALUES ('huerfana', -999, '2026-11-18', '2026-11-19')"
                )
            conexion.rollback()


def test_upgrade_0009_0013_conserva_datos_esquema_y_fk(base_migraciones):
    motor, configuracion = base_migraciones
    _poblar_0009(motor, configuracion)
    with motor.connect() as conexion:
        columnas, antes = _datos(conexion)
        inspector = inspect(conexion)
        fks = {tabla: inspector.get_foreign_keys(tabla) for tabla in columnas}
        indices = {tabla: inspector.get_indexes(tabla) for tabla in columnas}
        unicos = {tabla: inspector.get_unique_constraints(tabla) for tabla in columnas}

    command.upgrade(configuracion, "0013")

    with motor.connect() as conexion:
        assert conexion.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0013"
        assert _datos(conexion, columnas)[1] == antes
        assert conexion.exec_driver_sql("PRAGMA foreign_key_check").all() == []
        inspector = inspect(conexion)
        assert set(inspector.get_table_names()) == set(columnas) | {
            "alembic_version", "codigos_acceso", "feedback_chat",
        }
        for tabla in columnas:
            assert inspector.get_foreign_keys(tabla) == fks[tabla]
            assert inspector.get_unique_constraints(tabla) == unicos[tabla]
            assert all(indice in inspector.get_indexes(tabla) for indice in indices[tabla])
        usuario = {c["name"]: c for c in inspector.get_columns("usuarios")}
        assert usuario["email_hash"]["nullable"] is True
        assert usuario["telefono_hash"]["nullable"] is True
        assert usuario["rol"]["nullable"] is True
        assert {"situacion", "mandatario_verificado"} <= {
            c["name"] for c in inspector.get_columns("sincronizaciones_sii")
        }

    _verificar_fk_activas(motor)
    with motor.begin() as conexion:
        # El nuevo acceso sin correo funciona y ambos índices únicos sobreviven.
        conexion.exec_driver_sql(
            "INSERT INTO usuarios (id, email_hash, telefono_hash, datos_cifrados, "
            "password_hash, intentos_fallidos, creado) "
            "VALUES (31, NULL, 'telefono-ficticio', 'cifrado', 'hash', 0, '2026-11-18')"
        )
        for columna, valor in (("email_hash", "correo-ficticio"),
                               ("telefono_hash", "telefono-ficticio")):
            with pytest.raises(IntegrityError, match="UNIQUE constraint failed"):
                conexion.exec_driver_sql(
                    f'INSERT INTO usuarios ("{columna}", datos_cifrados, '
                    "password_hash, intentos_fallidos, creado) "
                    "VALUES (?, 'cifrado', 'hash', 0, '2026-11-18')", (valor,),
                )
        # Conserva también la acción CASCADE para los borrados reales posteriores.
        conexion.exec_driver_sql("DELETE FROM usuarios WHERE id = 7")
        for tabla in ("empresas", "sesiones", "documentos", "cuentas", "asientos",
                      "lineas_asiento", "sincronizaciones_sii"):
            assert conexion.exec_driver_sql(f'SELECT COUNT(*) FROM "{tabla}"').scalar_one() == 0


def test_upgrade_0009_0014_conserva_todo_y_la_0015_se_niega_sin_traspaso(base_migraciones):
    """La 0014 (primer paso del cifrado total) no toca ningún valor existente: `lineas_asiento` existe hasta la 0014
    con sus filas, y las columnas nuevas llegan vacías. La 0015 no corre sobre datos sin traspasar y no cambia nada."""
    motor, configuracion = base_migraciones
    _poblar_0009(motor, configuracion)
    with motor.connect() as conexion:
        columnas, antes = _datos(conexion)
        inspector = inspect(conexion)
        fks = {tabla: inspector.get_foreign_keys(tabla) for tabla in columnas}

    command.upgrade(configuracion, "0014")

    with motor.connect() as conexion:
        assert conexion.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0014"
        assert _datos(conexion, columnas)[1] == antes  # cada columna que existía, con su valor, fila por fila
        assert conexion.exec_driver_sql("PRAGMA foreign_key_check").all() == []
        inspector = inspect(conexion)
        assert set(inspector.get_table_names()) == set(columnas) | {
            "alembic_version", "codigos_acceso", "feedback_chat", "llaves_testigo",
        }
        for tabla in columnas:  # las mismas llaves foráneas (al rehacer una tabla SQLite las puede listar en otro orden)
            orden = lambda fk: fk["constrained_columns"]  # noqa: E731
            assert sorted(inspector.get_foreign_keys(tabla), key=orden) == sorted(fks[tabla], key=orden)
        assert conexion.exec_driver_sql("SELECT asiento_id, cuenta_id, debe, haber FROM lineas_asiento ORDER BY id").all() \
            == [(19, 17, 11900, 0), (19, 18, 0, 11900)]
        # Lo nuevo llega vacío: sin sello, sin sobres nuevos, sin huellas, sin resguardos; la versión parte en 1
        assert conexion.exec_driver_sql(
            "SELECT sello, version, datos_v1, datos_cifrados FROM usuarios").all() == [(None, 1, None, "usuario-cifrado")]
        assert conexion.exec_driver_sql(
            "SELECT sello, version, datos_cifrados, particion_hash FROM documentos").all() == [(None, 1, None, None)]
        assert conexion.exec_driver_sql(
            "SELECT sello, version, datos_cifrados, periodo_hash, grupo_hash FROM asientos").all() == [(None, 1, None, None, None)]
        assert conexion.exec_driver_sql("SELECT count(*) FROM llaves_testigo").scalar_one() == 0
        # Las columnas antiguas que el programa nuevo deja de escribir pasan a opcionales (el antiguo las sigue llenando)
        opcionales = {c["name"] for c in inspector.get_columns("documentos") if c["nullable"]}
        assert {"periodo", "libro", "tipo_dte", "folio", "exento", "neto", "iva", "total"} <= opcionales
        esquema, datos = _esquema(conexion), _datos(conexion)

    with pytest.raises(RuntimeError, match="La 0015 no corre: queda algo sin traspasar"):
        command.upgrade(configuracion, "head")

    with motor.connect() as conexion:
        assert conexion.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0014"
        assert _esquema(conexion) == esquema and _datos(conexion) == datos  # la 0015 rechazada no cambió nada
    _verificar_fk_activas(motor)
    with motor.begin() as conexion:  # el borrado en cascada sigue llegando hasta las líneas
        conexion.exec_driver_sql("DELETE FROM usuarios WHERE id = 7")
        for tabla in ("empresas", "sesiones", "documentos", "cuentas", "asientos", "lineas_asiento",
                      "sincronizaciones_sii"):
            assert conexion.exec_driver_sql(f'SELECT COUNT(*) FROM "{tabla}"').scalar_one() == 0
    # Sin filas antiguas la 0015 sí corre, y con ella desaparece lineas_asiento (la 0016 de la base 2.0 sigue detrás)
    command.upgrade(configuracion, "head")
    with motor.connect() as conexion:
        assert conexion.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0017"
        assert "lineas_asiento" not in inspect(conexion).get_table_names()
    _verificar_fk_activas(motor)


def test_fk_rota_previa_aborta_sin_cambiar_datos_ni_esquema(base_migraciones):
    motor, configuracion = base_migraciones
    _poblar_0009(motor, configuracion)
    with motor.connect() as conexion:
        conexion.exec_driver_sql("PRAGMA foreign_keys=OFF")
        conexion.exec_driver_sql("UPDATE sesiones SET usuario_id = -999")
        conexion.commit()
        conexion.exec_driver_sql("PRAGMA foreign_keys=ON")
        esquema = _esquema(conexion)
        datos = _datos(conexion)

    with pytest.raises(RuntimeError, match="foreign_key_check"):
        command.upgrade(configuracion, "0013")

    with motor.connect() as conexion:
        assert conexion.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0009"
        assert _esquema(conexion) == esquema
        assert _datos(conexion) == datos
        assert len(conexion.exec_driver_sql("PRAGMA foreign_key_check").all()) == 1
    _verificar_fk_activas(motor)


@pytest.mark.parametrize("fallo", ["excepcion", "fk_rota"])
def test_fallo_tardio_revierte_todas_las_revisiones(base_migraciones, fallo):
    motor, configuracion = base_migraciones
    _poblar_0009(motor, configuracion)
    with motor.connect() as conexion:
        esquema = _esquema(conexion)
        datos = _datos(conexion)
    inyectado = []

    def fallar(conexion, cursor, sentencia, parametros, contexto, muchos):
        if sentencia.startswith("ALTER TABLE sincronizaciones_sii ADD COLUMN mandatario_verificado"):
            # Ya se ejecutaron 0010, 0011, 0012 y el último DDL de 0013.
            inyectado.append(True)
            if fallo == "excepcion":
                raise RuntimeError("fallo tardío inyectado")
            cursor.execute("UPDATE sesiones SET usuario_id = -999")

    event.listen(motor, "after_cursor_execute", fallar)
    try:
        mensaje = "foreign_key_check" if fallo == "fk_rota" else "fallo tardío inyectado"
        with pytest.raises(RuntimeError, match=mensaje):
            command.upgrade(configuracion, "0013")
    finally:
        event.remove(motor, "after_cursor_execute", fallar)

    assert inyectado == [True]
    with motor.connect() as conexion:
        assert conexion.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0009"
        assert _esquema(conexion) == esquema  # Sin tablas _alembic_tmp ni DDL parcial.
        assert _datos(conexion) == datos
        assert conexion.exec_driver_sql("PRAGMA foreign_key_check").all() == []
    _verificar_fk_activas(motor)

    # La misma base admite un reintento completo después del rollback.
    command.upgrade(configuracion, "0013")
    with motor.connect() as conexion:
        assert _datos(conexion, datos[0])[1] == datos[1]


def test_fallo_en_primer_ddl_no_deja_esquema_parcial(base_migraciones):
    motor, configuracion = base_migraciones
    inyectado = []

    def fallar(conexion, cursor, sentencia, parametros, contexto, muchos):
        if "CREATE TABLE auditoria" in sentencia:
            inyectado.append(True)
            raise RuntimeError("fallo inicial inyectado")

    event.listen(motor, "after_cursor_execute", fallar)
    try:
        with pytest.raises(RuntimeError, match="fallo inicial inyectado"):
            command.upgrade(configuracion, "0013")
    finally:
        event.remove(motor, "after_cursor_execute", fallar)
    assert inyectado == [True]
    with motor.connect() as conexion:
        assert _esquema(conexion) == []
        assert conexion.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1

    command.upgrade(configuracion, "0013")
    _verificar_fk_activas(motor)


def test_base_nueva_y_upgrade_repetido(base_migraciones):
    motor, configuracion = base_migraciones
    command.upgrade(configuracion, "0013")
    with motor.connect() as conexion:
        esquema = _esquema(conexion)
        datos = _datos(conexion)
    command.upgrade(configuracion, "0013")
    with motor.connect() as conexion:
        assert conexion.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0013"
        assert _esquema(conexion) == esquema
        assert _datos(conexion) == datos
        assert conexion.exec_driver_sql("PRAGMA foreign_key_check").all() == []
    _verificar_fk_activas(motor)
