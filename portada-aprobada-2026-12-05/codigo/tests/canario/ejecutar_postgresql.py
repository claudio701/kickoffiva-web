"""Corre el canario y las pruebas de copia contra PostgreSQL, con el esquema migrado y la cuenta sin privilegios de
la aplicación (como en producción).

    python tests/canario/ejecutar_postgresql.py --admin postgresql+psycopg://USUARIO@127.0.0.1:PUERTO/postgres [-- opciones de pytest]

Necesita un servidor PostgreSQL ya corriendo (solo en 127.0.0.1) y una cuenta de administración que pueda crear
bases y roles. No toca ninguna base existente:

1. crea un rol de aplicación sin privilegios, con una clave al azar que no se imprime, y una base de trabajo;
2. la migra con Alembic hasta la última revisión (las migraciones dan sus permisos mínimos a ese rol);
3. corre tests/test_sobre_aad.py sobre esa base (cada prueba dentro de una transacción que se deshace) y
   tests/test_canario_cifrado.py, que además crea, migra y borra su propia base aparte;
4. al terminar, pase lo que pase, borra la base de trabajo y el rol.

El ejecutor general del repositorio (tests/ejecutar_postgresql.py) también puede correr estos dos archivos: el
canario usa la cuenta de administración que ese ejecutor deja en tests.conftest.QA_ADMIN_URL."""

from __future__ import annotations

import argparse
import os
import secrets
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))
ARCHIVOS = ["tests/test_sobre_aad.py", "tests/test_canario_cifrado.py"]


def principal(admin: str, opciones: list[str]) -> int:
    import tests.conftest as conftest  # primero el entorno ficticio de las pruebas (llaves de prueba, sin red)
    import pytest
    from alembic import command
    from alembic.config import Config as AlembicConfig
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    from app import db
    from tests.canario.base import _conectar

    url_admin = make_url(admin)
    if url_admin.host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("Solo contra un PostgreSQL local de pruebas (127.0.0.1).")
    sufijo = secrets.token_hex(4)
    base, rol, clave = f"canario_pruebas_{sufijo}", f"kiva_canario_{sufijo}", secrets.token_hex(24)
    texto = lambda u: u.render_as_string(hide_password=False)  # noqa: E731
    admin_base = texto(url_admin.set(database=base))
    app_base = texto(url_admin.set(database=base, username=rol, password=clave))
    motor_admin = create_engine(admin, isolation_level="AUTOCOMMIT")
    os.chdir(RAIZ)
    try:
        with motor_admin.connect() as con:
            con.execute(text(f"CREATE ROLE {rol} LOGIN PASSWORD '{clave}' NOSUPERUSER NOCREATEDB NOCREATEROLE"))
            con.execute(text(f'CREATE DATABASE "{base}"'))
            version = con.execute(text("SHOW server_version")).scalar()
        os.environ["APP_DB_ROL"] = rol
        _conectar(admin_base)
        cfg = AlembicConfig(str(RAIZ / "alembic.ini"))
        cfg.set_main_option("script_location", str(RAIZ / "migrations"))
        command.upgrade(cfg, "head")
        _conectar(app_base)
        conftest.QA_ADMIN_URL = admin_base
        with db.motor().connect() as con:
            quien = con.execute(text("SELECT current_user")).scalar()
            super_ = con.execute(text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")).scalar()
        print(f"POSTGRESQL {version} · controlador {url_admin.drivername} · base migrada {base} · "
              f"la aplicación entra como {quien} (superusuario: {super_})", flush=True)
        return pytest.main(["-p", "no:cacheprovider", "-q", *ARCHIVOS, *opciones])
    finally:
        db.motor().dispose()
        with motor_admin.connect() as con:
            con.execute(text(f'DROP DATABASE IF EXISTS "{base}" WITH (FORCE)'))
            con.execute(text(f"DROP ROLE IF EXISTS {rol}"))
        motor_admin.dispose()
        print("POSTGRESQL: base de trabajo y rol borrados.", flush=True)


if __name__ == "__main__":
    analizador = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    analizador.add_argument("--admin", required=True, help="URL de SQLAlchemy de la cuenta de administración")
    analizador.add_argument("pytest", nargs="*", help="opciones adicionales para pytest (después de --)")
    argumentos = analizador.parse_args()
    raise SystemExit(principal(argumentos.admin, argumentos.pytest))
