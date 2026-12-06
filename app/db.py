"""Conexión a la base de datos.

Producción: Cloud SQL para PostgreSQL con autenticación IAM (sin contraseña) por IP privada, usando el
Cloud SQL Python Connector (TLS automático). Desarrollo y pruebas: DATABASE_URL (SQLite o PostgreSQL local).
"""

from __future__ import annotations

import logging
import re
import sys
import traceback
from contextlib import contextmanager
from functools import lru_cache
from typing import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from .config import config

# Valores fuera de los errores y de los registros, en dos capas:
# 1. hide_parameters=True en todos los motores: SQLAlchemy deja de copiar los valores de la sentencia en sus
#    errores y en sus registros (RUT, folios, montos, sobres).
# 2. Eso no alcanza en PostgreSQL: el texto que escribe el propio servidor trae valores («Key (rut)=(…) already
#    exists», «Failing row contains (…)»). Por eso ningún error de base de datos llega al registro con su mensaje:
#    proteger_registros() lo reemplaza por resumen_error() (clase, código SQLSTATE, tabla, restricción y el camino
#    de llamadas, sin valores). Se instala al importar este módulo y vale para la web y para los trabajos.

_IDENTIFICADOR = re.compile(r"[A-Za-z0-9_]{1,63}")


def error_de_base(exc: BaseException | None) -> SQLAlchemyError | None:
    """El primer error de SQLAlchemy en la cadena de causas de `exc`, o None si no hay ninguno."""
    vistos: set[int] = set()
    while exc is not None and id(exc) not in vistos:
        if isinstance(exc, SQLAlchemyError):
            return exc
        vistos.add(id(exc))
        exc = exc.__cause__ or exc.__context__
    return None


def resumen_error(exc: BaseException) -> str | None:
    """Resumen sin valores de un error de base de datos: clase, código SQLSTATE, tabla y restricción (son
    nombres del esquema, no datos). Nunca el mensaje del servidor ni la sentencia. None si `exc` no trae un
    error de base de datos en su cadena de causas."""
    e = error_de_base(exc)
    if e is None:
        return None
    partes = ["error de base de datos", type(e).__name__]
    orig = getattr(e, "orig", None)
    if orig is not None:
        partes.append(type(orig).__name__)
        campos = orig.args[0] if getattr(orig, "args", None) and isinstance(orig.args[0], dict) else {}  # pg8000
        diag = getattr(orig, "diag", None)  # psycopg
        for etiqueta, valor in (("sqlstate", getattr(orig, "sqlstate", None) or campos.get("C")),
                                ("tabla", getattr(diag, "table_name", None) or campos.get("t")),
                                ("restriccion", getattr(diag, "constraint_name", None) or campos.get("n"))):
            if isinstance(valor, str) and _IDENTIFICADOR.fullmatch(valor):
                partes.append(f"{etiqueta}={valor}")
    return " ".join(partes)


def resumen_cualquiera(exc: BaseException) -> str:
    """Para registrar cualquier excepción sin su mensaje: el resumen sin valores si es de base de datos; si no, la
    clase de cada excepción de la cadena (también las «ocultas» con from None, que Starlette repone como causa)."""
    r = resumen_error(exc)
    if r is not None:
        return r
    tipos, vistos, e = [], set(), exc
    while e is not None and id(e) not in vistos:
        vistos.add(id(e))
        tipos.append(type(e).__name__)
        e = e.__cause__ or e.__context__
    return "error sin detalle (los mensajes no se registran): " + " <- ".join(tipos)


def _camino(tb) -> str:
    """Archivo, línea y función de cada llamada, sin el mensaje del error (las líneas de código no llevan datos)."""
    return "".join(traceback.format_tb(tb)).rstrip()


def _sin_valores(x):
    """Una excepción que arrastra un error de base de datos se registra como su resumen (también cuando viene
    dentro del diccionario de argumentos del mensaje)."""
    if isinstance(x, BaseException):
        return resumen_cualquiera(x)
    if isinstance(x, dict) and any(isinstance(v, BaseException) for v in x.values()):
        return {k: _sin_valores(v) if isinstance(v, BaseException) else v for k, v in x.items()}
    return x


_protegido = False


def proteger_registros() -> None:
    """Desde aquí ningún registro del proceso (propio, de SQLAlchemy o del servidor web) ni la traza de un
    error no atrapado lleva el mensaje de un error de base de datos. Se puede llamar más de una vez."""
    global _protegido
    if _protegido:
        return
    _protegido = True
    anterior = logging.getLogRecordFactory()

    def fabrica(name, level, fn, lno, msg, args, exc_info, func=None, sinfo=None, **kwargs):
        msg = _sin_valores(msg)
        args = tuple(_sin_valores(a) for a in args) if isinstance(args, tuple) else _sin_valores(args)
        resumen = resumen_cualquiera(exc_info[1]) if isinstance(exc_info, tuple) and exc_info[1] is not None else None
        if resumen is None:
            return anterior(name, level, fn, lno, msg, args, exc_info, func, sinfo, **kwargs)
        r = anterior(name, level, fn, lno, msg, args, None, func, sinfo, **kwargs)
        r.exc_text = f"{resumen} ({type(exc_info[1]).__name__})\n{_camino(exc_info[2])}"
        return r

    logging.setLogRecordFactory(fabrica)
    gancho_anterior = sys.excepthook

    def gancho(tipo, valor, tb):
        resumen = resumen_error(valor)
        if resumen is None:
            return gancho_anterior(tipo, valor, tb)
        print(f"{_camino(tb)}\n{tipo.__name__}: {resumen}", file=sys.stderr)

    sys.excepthook = gancho


proteger_registros()


def parametros_inicio() -> dict[str, str]:
    """Límites de cada conexión a PostgreSQL, enviados al abrirla: una consulta abusiva o una transacción
    olvidada no pueden tomar la base. Son los mismos de deploy/sql/roles.sql (ALTER ROLE), por si ese paso no
    se pudo ejecutar; en el job de migraciones se puede poner DB_TIMEOUT_CONSULTA_MS=0."""
    limites = {"statement_timeout": config.db_timeout_consulta_ms, "lock_timeout": config.db_timeout_bloqueo_ms,
               "idle_in_transaction_session_timeout": config.db_timeout_inactiva_ms}
    return {k: str(v) for k, v in limites.items() if v > 0}


def _motor_cloud_sql() -> Engine:
    from google.cloud.sql.connector import Connector, IPTypes

    conector = Connector(refresh_strategy="lazy")

    def conectar():
        return conector.connect(
            config.cloud_sql_instancia,
            "pg8000",
            user=config.cloud_sql_usuario,
            db=config.cloud_sql_base,
            enable_iam_auth=True,
            ip_type=IPTypes.PRIVATE if config.cloud_sql_ip_privada else IPTypes.PUBLIC,
            startup_params=parametros_inicio(),
        )

    # Conexiones por proceso: 3 + 2 de reserva. Con 2 procesos por instancia y hasta 10 instancias
    # (peak de TV) son 100 como máximo, bajo el CONNECTION LIMIT 120 del rol (deploy/sql/roles.sql).
    return create_engine(
        "postgresql+pg8000://",
        creator=conectar,
        pool_size=3,
        max_overflow=2,
        pool_timeout=10,
        pool_pre_ping=True,
        pool_recycle=1800,
        hide_parameters=True,
    )


@lru_cache(maxsize=1)
def motor() -> Engine:
    if config.cloud_sql_instancia:
        return _motor_cloud_sql()
    url = config.database_url
    if url.startswith("sqlite"):
        m = create_engine(url, connect_args={"check_same_thread": False}, hide_parameters=True)

        @event.listens_for(m, "connect")
        def _fk(conexion, _):
            conexion.execute("PRAGMA foreign_keys=ON")

        return m
    if url.startswith("postgresql+pg8000"):
        args = {"startup_params": parametros_inicio()}
    else:  # psycopg (Cloud SQL Auth Proxy o PostgreSQL local)
        args = {"options": " ".join(f"-c {k}={v}" for k, v in parametros_inicio().items())}
    return create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5, connect_args=args,
                         hide_parameters=True)


@lru_cache(maxsize=1)
def _fabrica() -> sessionmaker[Session]:
    return sessionmaker(bind=motor(), expire_on_commit=False)


@contextmanager
def sesion() -> Iterator[Session]:
    s = _fabrica()()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def es_postgres() -> bool:
    return motor().dialect.name == "postgresql"
