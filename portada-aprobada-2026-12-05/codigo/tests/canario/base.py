"""Base aparte para el canario: mientras dura, la aplicación trabaja sobre una base nueva y vacía; al salir vuelve
la de siempre, intacta. Así el canario busca solo entre sus propios datos, puede exigir el formato de cada columna
en todas las filas, y no deja nada en la base que comparten las demás pruebas.

- SQLite: un archivo nuevo, creado con los modelos (igual que tests/conftest.py).
- PostgreSQL: una base nueva creada y migrada con la cuenta de administración (tests.conftest.QA_ADMIN_URL, la
  misma que usa el ejecutor de PostgreSQL), usada con la cuenta de la aplicación y borrada al terminar. Sin cuenta
  de administración no se puede crear: se sigue en la base compartida y `limpia` queda en falso.
"""

from __future__ import annotations

import os
import secrets
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url

RAIZ = Path(__file__).resolve().parents[2]


@dataclass
class BaseAparte:
    limpia: bool  # verdadero: la base es nueva y solo tiene lo que escriba esta prueba
    motor_lectura: Engine  # con qué mirar TODA la base (administración en PostgreSQL; el mismo motor en SQLite)
    url_volcado: str | None = None  # PostgreSQL: con qué URL correr pg_dump

    @property
    def dialecto(self) -> str:
        return self.motor_lectura.dialect.name


def _conectar(url: str) -> None:
    """Apunta la aplicación a otra base (mismo mecanismo que tests/ejecutar_postgresql.py)."""
    from app import db
    from app.config import config

    db.motor().dispose()
    db.motor.cache_clear()
    db._fabrica.cache_clear()
    object.__setattr__(config, "database_url", url)
    object.__setattr__(config, "cloud_sql_instancia", "")


def _texto(url) -> str:
    return url.render_as_string(hide_password=False)


def _testigo() -> None:
    """La fila testigo de las llaves, como la deja «cifrado-total ejecutar» en una base nueva antes de sellar nada:
    sin ella, con sobres v2 en `usuarios`, los trabajos y las órdenes no arrancan (revisión criptográfica, 7)."""
    from app import cifrado
    from app.db import sesion
    from app.modelos import LlaveTestigo

    with sesion() as s:
        s.add(LlaveTestigo(**cifrado.testigo_nuevo()))
        s.commit()


@contextmanager
def base_aparte():
    from app import db
    from app.config import config
    from app.modelos import Base

    anterior, instancia = config.database_url, config.cloud_sql_instancia
    actual = db.motor()
    if actual.dialect.name == "sqlite":
        carpeta = tempfile.mkdtemp(prefix="canario-")
        _conectar(f"sqlite:///{carpeta}/canario.db")
        try:
            Base.metadata.create_all(db.motor())
            _testigo()
            yield BaseAparte(True, db.motor())
        finally:
            _conectar(anterior)
            object.__setattr__(config, "cloud_sql_instancia", instancia)
        return

    import tests.conftest as conftest

    admin = conftest.QA_ADMIN_URL
    if actual.dialect.name != "postgresql" or not admin:
        yield BaseAparte(False, actual)  # sin administración: base compartida, tal como está
        return
    from alembic import command
    from alembic.config import Config as AlembicConfig

    nombre = "canario_" + secrets.token_hex(6)
    url_admin, url_app = make_url(admin), actual.url
    motor_admin = create_engine(admin, isolation_level="AUTOCOMMIT")
    admin_nueva, app_nueva = _texto(url_admin.set(database=nombre)), _texto(url_app.set(database=nombre))
    rol_previo = os.environ.get("APP_DB_ROL")
    lectura = None
    try:
        with motor_admin.connect() as c:
            c.execute(text(f'CREATE DATABASE "{nombre}"'))
        os.environ["APP_DB_ROL"] = url_app.username  # las migraciones dan a esta cuenta sus permisos mínimos
        _conectar(admin_nueva)
        cfg = AlembicConfig(str(RAIZ / "alembic.ini"))
        cfg.set_main_option("script_location", str(RAIZ / "migrations"))
        command.upgrade(cfg, "head")
        _conectar(app_nueva)
        _testigo()
        conftest.QA_ADMIN_URL = admin_nueva  # la carga de indicadores (sesion_administrativa) va a la base nueva
        lectura = create_engine(admin_nueva)
        yield BaseAparte(True, lectura, admin_nueva)
    finally:
        conftest.QA_ADMIN_URL = admin
        if rol_previo is None:
            os.environ.pop("APP_DB_ROL", None)
        else:
            os.environ["APP_DB_ROL"] = rol_previo
        if lectura is not None:
            lectura.dispose()
        _conectar(anterior)
        object.__setattr__(config, "cloud_sql_instancia", instancia)
        with motor_admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{nombre}" WITH (FORCE)'))
        motor_admin.dispose()
