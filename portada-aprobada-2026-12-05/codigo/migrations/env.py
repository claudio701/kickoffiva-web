"""Alembic usa la misma conexión que la app (Cloud SQL con IAM en producción)."""

from alembic import context
from sqlalchemy.engine import Connection

from app.db import motor
from app.modelos import Base

target_metadata = Base.metadata


def _comprobar_fk_sqlite(conexion: Connection) -> None:
    with conexion.exec_driver_sql("PRAGMA foreign_key_check") as resultado:
        infraccion = resultado.first()
    if infraccion is not None:
        raise RuntimeError(
            "Migración SQLite cancelada: foreign_key_check detectó una referencia "
            f"inválida (tabla={infraccion[0]}, fila={infraccion[1]}, "
            f"referenciada={infraccion[2]}, fk={infraccion[3]})."
        )


def _migrar_sqlite(conexion: Connection) -> None:
    # El batch de Alembic elimina y reconstruye tablas: con FK activas, DROP
    # TABLE usuarios dispara CASCADE. El PRAGMA debe cambiar fuera de BEGIN.
    try:
        conexion.exec_driver_sql("PRAGMA foreign_keys=OFF")
        if conexion.exec_driver_sql("PRAGMA foreign_keys").scalar_one() != 0:
            raise RuntimeError("No se pudieron suspender las FK para migrar SQLite.")
        conexion.commit()  # Cierra el autobegin lógico de SQLAlchemy por los PRAGMA.

        with conexion.begin():
            # sqlite3 no inicia transacciones para DDL en su modo legacy.
            # BEGIN explícito incluye esquema, datos y alembic_version en el
            # rollback; IMMEDIATE impide escrituras entre las dos validaciones.
            conexion.exec_driver_sql("BEGIN IMMEDIATE")
            _comprobar_fk_sqlite(conexion)
            context.configure(
                connection=conexion,
                target_metadata=target_metadata,
                render_as_batch=True,
                transactional_ddl=True,
            )
            # Alembic reconoce la transacción externa y no confirma cada revisión.
            with context.begin_transaction():
                context.run_migrations()
            _comprobar_fk_sqlite(conexion)
    finally:
        try:
            conexion.rollback()
            conexion.exec_driver_sql("PRAGMA foreign_keys=ON")
            if conexion.exec_driver_sql("PRAGMA foreign_keys").scalar_one() != 1:
                raise RuntimeError("No se pudieron reactivar las FK de SQLite.")
            conexion.commit()
        except BaseException:
            # Nunca devolver al pool una conexión con la integridad desactivada.
            conexion.invalidate()
            raise


def run_migrations_online() -> None:
    with motor().connect() as conexion:
        if conexion.dialect.name == "sqlite":
            _migrar_sqlite(conexion)
            return
        context.configure(connection=conexion, target_metadata=target_metadata, render_as_batch=False)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    context.configure(url=str(motor().url), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    run_migrations_online()
