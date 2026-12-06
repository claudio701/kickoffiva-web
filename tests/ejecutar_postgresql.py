"""Pruebas con PostgreSQL efímero y rol restringido, sin tocar Cloud ni la base local.

Uso: python tests/ejecutar_postgresql.py --bin RUTA_A_BIN_POSTGRESQL [--puerto N] [--carpeta DIR]
Los binarios deben ser de una distribución confiable. Solo escucha en loopback (sin socket local),
usa una clave aleatoria y se detiene al finalizar, incluso si las pruebas fallan.

Qué hace: crea un servidor temporal con una cuenta administradora y la cuenta restringida de la aplicación, aplica
todas las migraciones (esquema final, 0017), llena la fila testigo de las llaves, siembra unas filas con los
modelos (sobres v2, con `sellar`), comprueba
que por SQL directo no se lee nada de lo sembrado y corre las pruebas con la cuenta restringida. El paso por las
migraciones con datos en la forma antigua (0007 o 0013 → 0014 → traspaso → 0015) lo cubre
tests/test_cifrado_total_migracion.py, que entra en la lista y crea sus propias bases en este mismo servidor.

PostgreSQL no arranca como administrador del sistema (root): en ese caso hay que correr este archivo con un usuario
común que pueda escribir en --carpeta. La suite sii corre la sincronización con su propio rol restringido.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))


SEMBRADO = ("Persona Ficticia", "previo@example.invalid", "Empresa Ficticia", "99999999-9", "Contraparte Ficticia",
            "11111111-1", "QA-PREVIO")  # nada de esto puede leerse por SQL directo


# Estos recorridos preparan la empresa por la web y verifican los resultados después del trabajo.
PRUEBAS_SII = (
    "tests/test_base_datos_2_0.py::test_sincronizacion_simulada_guarda_todo_cifrado_y_el_cierre_no_cambia",
    "tests/test_base_datos_2_0.py::test_volver_a_sincronizar_lo_mismo_no_vuelve_a_cifrar_nada",
    "tests/test_sincronizacion_sii.py::test_periodo_sin_documentos_no_vacia_el_mes",
    "tests/test_sincronizacion_sii.py::test_sii_caido_guarda_error_y_no_borra_nada",
)


def trabajador() -> int:
    # conftest instala primero el entorno ficticio y deshabilita proveedores.
    import tests.conftest  # noqa: F401
    from alembic import command
    from alembic.config import Config as AlembicConfig
    from datetime import date, datetime, timedelta, timezone
    import pytest
    from sqlalchemy import MetaData, select, text
    from app import db, sobre
    from app.config import config

    def conectar(url):
        db.motor().dispose()
        db.motor.cache_clear()
        db._fabrica.cache_clear()
        object.__setattr__(config, "database_url", url)
        object.__setattr__(config, "cloud_sql_instancia", "")

    admin_url = os.environ.pop("KICKOFFIVA_QA_ADMIN_URL")
    tests.conftest.QA_ADMIN_URL = admin_url
    app_url = os.environ.pop("KICKOFFIVA_QA_APP_URL")
    sii_url = os.environ.pop("KICKOFFIVA_QA_SII_URL")

    class RolTareaSii:
        @pytest.fixture(autouse=True)
        def rol_en_la_sincronizacion(self, request, monkeypatch):
            archivo = request.node.path.relative_to(RAIZ).as_posix()
            if f"{archivo}::{request.node.name}" not in PRUEBAS_SII:
                yield
                return
            from app.miva import sincronizar_sii as sync

            sincronizar = sync.sincronizar_empresa
            llamadas = []

            def con_rol_sii(*args, **kwargs):
                llamadas.append(1)
                conectar(sii_url)
                try:
                    with db.motor().connect() as con:
                        assert con.scalar(text("SELECT current_user")) == "kio_qa_sii"
                        assert not con.scalar(text("SELECT has_schema_privilege(current_user, 'public', 'CREATE')"))
                        assert not con.scalar(text("SELECT has_table_privilege(current_user, 'usuarios', 'SELECT')"))
                    sync.comprobar_arranque()
                    return sincronizar(*args, **kwargs)
                finally:
                    conectar(app_url)

            monkeypatch.setattr(sync, "sincronizar_empresa", con_rol_sii)
            yield
            # Si la prueba llamara a la sincronización por otro camino, pasaría con la cuenta web sin probar nada.
            assert llamadas, f"{request.node.name}: la sincronización no corrió con el rol del SII"

    conectar(admin_url)
    cfg = AlembicConfig(str(RAIZ / "alembic.ini"))
    cfg.set_main_option("script_location", str(RAIZ / "migrations"))
    command.upgrade(cfg, "head")
    with db.motor().connect() as con:
        assert con.scalar(text("SELECT version_num FROM alembic_version")) == "0017"
    # Desde aquí, con la cuenta restringida de la aplicación: primero la fila testigo de las llaves (como la deja
    # «cifrado-total ejecutar» antes de sellar nada; sin ella, con sobres v2 en usuarios, la aplicación no arranca)
    # y después la siembra con los modelos, que sellan cada fila
    conectar(app_url)
    from app import cifrado
    from app.modelos import Documento, Empresa, LlaveTestigo, SesionUsuario, Usuario
    with db.sesion() as s:
        s.add(LlaveTestigo(**cifrado.testigo_nuevo()))
    ahora = datetime.now(timezone.utc)
    with db.sesion() as s:
        u = Usuario(email_hash="a" * 64)
        u.sellar({"nombre": "Persona Ficticia", "email": "previo@example.invalid", "telefono": "", "password_hash": "!"})
        s.add(u)
        s.flush()  # la cuenta tiene que existir antes de sellar su empresa
        e = Empresa(usuario_id=u.id, rut_hash="b" * 64)
        e.sellar({"nombre": "Empresa Ficticia", "rut": "99999999-9"})
        s.add(e)
        s.flush()
        u.empresa_activa_id = e.id
        s.add(SesionUsuario(token_hash="c" * 64, usuario_id=u.id, creada=ahora, vence=ahora + timedelta(days=1)))
        s.add(Documento(empresa_id=e.id, origen="rcv_csv", periodo="2026-11", libro="compras", tipo_dte=33,
                        particion_hash=sobre.huella("documentos.particion", e.id, "2026-11", "compras"),
                        folio="QA-PREVIO", fecha=date(2026, 11, 18), rut="11111111-1",
                        razon_social="Contraparte Ficticia", exento=0, neto=1000, iva=190, total=1190))
        uid, eid = u.id, e.id
    with db.sesion() as s:  # los modelos lo leen de vuelta
        u, e = s.get(Usuario, uid), s.get(Empresa, eid)
        d = s.scalars(select(Documento).where(Documento.empresa_id == eid)).one()
        assert (u.abrir()["email"], u.password_hash, e.abrir()["rut"], u.empresa_activa_id) == (
            "previo@example.invalid", "!", "99999999-9", eid)
        assert (d.folio, d.razon_social, d.neto, d.iva, d.total, d.fecha) == (
            "QA-PREVIO", "Contraparte Ficticia", 1000, 190, 1190, date(2026, 11, 18))
    metadata = MetaData()
    metadata.reflect(bind=db.motor(), only=("usuarios", "empresas", "sesiones", "documentos"))
    with db.motor().connect() as con:  # y por SQL directo solo hay sobres v2, huellas y columnas técnicas
        for tabla in metadata.tables.values():
            filas = con.execute(select(tabla)).all()
            assert len(filas) == 1, tabla.name
            crudo = " ".join(str(v) for v in filas[0])
            assert not [m for m in SEMBRADO if m in crudo], tabla.name
            if "sello" in tabla.c:
                columna = "datos_cifrados"
                assert con.scalar(select(tabla.c[columna])).startswith("v2."), tabla.name
    print("POSTGRES: esquema 0017; usuario, empresa, sesión y documento sembrados con sobres v2, releídos por los "
          "modelos e ilegibles por SQL directo.", flush=True)
    os.environ["KICKOFFIVA_QA_POSTGRES_ACTIVO"] = "1"
    archivos = [
        "tests/test_postgresql_rigor.py", "tests/test_registro_clasico_rigor.py",
        "tests/test_registro_codigo_rigor.py", "tests/test_registro_cifrado_rigor.py",
        "tests/test_registro_errores.py", "tests/test_acceso_correo.py", "tests/test_acceso_celular.py",
        "tests/test_cifrado_total_migracion.py", "tests/test_admin_cifrado.py",
        "tests/test_e3_3a.py",  # migración 0017: bigint, CHECK, índices y permisos solo se ven en PostgreSQL
    ]
    if os.environ.get("KICKOFFIVA_QA_SUITE") == "completa":
        archivos = ["tests"]
    elif os.environ.get("KICKOFFIVA_QA_SUITE") == "traspaso":
        archivos = ["tests/test_postgresql_rigor.py", "tests/test_cifrado_total_migracion.py", "tests/test_admin_cifrado.py"]
    elif os.environ.get("KICKOFFIVA_QA_SUITE") == "sii":
        archivos = list(PRUEBAS_SII)
    else:
        archivos.extend(PRUEBAS_SII)
        if (RAIZ / "tests/test_otp_concurrencia.py").exists():
            archivos.append("tests/test_otp_concurrencia.py")
    try:
        return pytest.main(["-q", "-p", "no:cacheprovider", "-ra", *archivos], plugins=[RolTareaSii()])
    finally:
        db.motor().dispose()


def principal(binarios: Path, driver: str, suite: str = "registro", puerto: int | None = None,
              base_carpeta: Path | None = None) -> int:
    import psycopg
    from psycopg import sql
    from sqlalchemy.engine import URL

    oculto = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    extension = ".exe" if os.name == "nt" else ""
    initdb, pg_ctl = (binarios / (nombre + extension) for nombre in ("initdb", "pg_ctl"))
    if not initdb.is_file() or not pg_ctl.is_file():
        raise SystemExit("Faltan initdb o pg_ctl en --bin.")
    with tempfile.TemporaryDirectory(prefix="kickoffiva-pg-pruebas-", dir=base_carpeta) as temporal:
        carpeta = Path(temporal)
        datos, log = carpeta / "datos", carpeta / "postgres.log"
        clave = secrets.token_hex(24)
        archivo_clave = carpeta / "clave-temporal"
        archivo_clave.write_text(clave, encoding="utf-8")
        if puerto is None:
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                puerto = s.getsockname()[1]
        subprocess.run([str(initdb), "-D", str(datos), "-U", "postgres", "-A", "scram-sha-256",
                        "--pwfile", str(archivo_clave), "--encoding=UTF8", "--no-locale"],
                       check=True, capture_output=True, timeout=60, **oculto)
        archivo_clave.unlink()
        print("POSTGRES: clúster temporal inicializado.", flush=True)
        try:
            # En Windows los procesos del servidor pueden heredar los pipes de
            # pg_ctl y mantener communicate() abierto aunque pg_ctl haya salido.
            # Sin socket local (unix_socket_directories vacío): solo TCP en loopback. Así no depende de poder
            # escribir en la carpeta de sockets del sistema.
            subprocess.run([str(pg_ctl), "-D", str(datos), "-l", str(log), "-w", "start", "-o",
                            f"-h 127.0.0.1 -p {puerto} -c unix_socket_directories="],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           stdin=subprocess.DEVNULL, timeout=45, **oculto)
            print("POSTGRES: servidor temporal iniciado.", flush=True)
            with psycopg.connect(host="127.0.0.1", port=puerto, user="postgres", password=clave,
                                 dbname="postgres", autocommit=True, connect_timeout=10) as con:
                con.execute(sql.SQL("CREATE ROLE kio_qa_app LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE")
                            .format(sql.Literal(clave)))
                con.execute(sql.SQL("CREATE ROLE kio_qa_sii LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE")
                            .format(sql.Literal(clave)))
                con.execute("CREATE DATABASE kickoffiva_qa")
                print("POSTGRES_TEMPORAL", con.execute("SHOW server_version").fetchone()[0], flush=True)
            # Los dos roles existen antes de Alembic. Solo las migraciones les otorgan permisos.
            # CANARIO_PG_DUMP: el pg_dump de los mismos binarios que levantan el servidor (misma versión). Sin esto,
            # el canario completo dependía de que pg_dump estuviera en el PATH y, si no estaba, se saltaba el volcado.
            entorno = dict(os.environ, PYTHON_DOTENV_DISABLED="1", KIKO_EVAL_REAL="0", SII_DB_ROL="kio_qa_sii",
                           APP_DB_ROL="kio_qa_app", PYTHONIOENCODING="utf-8", KICKOFFIVA_QA_SUITE=suite,
                           CANARIO_PG_DUMP=os.environ.get("CANARIO_PG_DUMP") or str(binarios / ("pg_dump" + extension)))
            for rol, variable in (("postgres", "KICKOFFIVA_QA_ADMIN_URL"),
                                  ("kio_qa_app", "KICKOFFIVA_QA_APP_URL"),
                                  ("kio_qa_sii", "KICKOFFIVA_QA_SII_URL")):
                entorno[variable] = URL.create("postgresql+" + driver, username=rol, password=clave,
                    host="127.0.0.1", port=puerto, database="kickoffiva_qa").render_as_string(hide_password=False)
            resultado = subprocess.run([sys.executable, "-B", "-u", str(Path(__file__)), "--worker"],
                cwd=RAIZ, env=entorno, timeout=3600 if suite == "completa" else 1500, capture_output=True, text=True,
                encoding="utf-8", errors="replace", **oculto)
            print(resultado.stdout, end="", flush=True)
            print(resultado.stderr, end="", file=sys.stderr, flush=True)
            print(f"POSTGRES: pruebas con {driver}, salida {resultado.returncode}.", flush=True)
            return resultado.returncode
        finally:
            if (datos / "postmaster.pid").exists():
                subprocess.run([str(pg_ctl), "-D", str(datos), "-m", "fast", "-w", "stop"],
                               check=True, capture_output=True, timeout=45, **oculto)
                print("POSTGRES_TEMPORAL_DETENIDO", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", type=Path)
    parser.add_argument("--driver", choices=("pg8000", "psycopg"), default="pg8000")
    parser.add_argument("--suite", choices=("registro", "traspaso", "sii", "completa"), default="registro",
                        help="registro: ingreso y traspaso (por omisión); traspaso: solo datos existentes y "
                             "administración; sii: sincronización con el rol de la tarea; completa: toda la batería")
    parser.add_argument("--puerto", type=int, help="puerto fijo en 127.0.0.1 (por omisión, uno libre)")
    parser.add_argument("--carpeta", type=Path, help="carpeta donde crear el servidor temporal (por omisión, la del sistema)")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    opciones = parser.parse_args()
    if not opciones.worker and opciones.bin is None:
        parser.error("--bin es obligatorio")
    raise SystemExit(trabajador() if opciones.worker else principal(
        opciones.bin.resolve(), opciones.driver, opciones.suite, opciones.puerto, opciones.carpeta))
