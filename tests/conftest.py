"""Entorno de pruebas: SQLite temporal, llaves locales y sin red."""

import base64
import os
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

_tmp = tempfile.mkdtemp()
# La clave real de Anthropic (si existe) se guarda aparte: el entorno de pruebas la reemplaza por una falsa y solo el
# modo real de las evals (KIKO_EVAL_REAL=1, tests/test_kiko_evals.py) la usa.
if os.environ.get("ANTHROPIC_API_KEY") and not os.environ.get("KIKO_EVAL_ANTHROPIC_API_KEY"):
    os.environ["KIKO_EVAL_ANTHROPIC_API_KEY"] = os.environ["ANTHROPIC_API_KEY"]
os.environ.update({
    "ENTORNO": "pruebas",
    "DATABASE_URL": f"sqlite:///{_tmp}/pruebas.db",
    "LLAVES_MODO": "local",
    "LLAVE_DATOS": base64.b64encode(b"d" * 32).decode(),
    "LLAVE_HMAC": base64.b64encode(b"h" * 32).decode(),
    "LLAVE_SII": base64.b64encode(b"s" * 32).decode(),
    "RESEND_API_KEY": "",
    "WHATSAPP_APP_SECRET": "secreto-prueba",
    "WHATSAPP_VERIFY_TOKEN": "token-prueba",
    "ANTHROPIC_API_KEY": "sk-prueba",
    "SITIO": "http://testserver",
    "ORIGENES": "http://testserver",
    "CARGAS_CLIENTE": "rcv,certificado,asientos,prescripcion,remuneraciones",
})

import pytest  # noqa: E402

from app.db import motor  # noqa: E402
from app.modelos import Base  # noqa: E402

Base.metadata.create_all(motor())


def _llenar_testigo() -> None:
    """Fila testigo de las llaves, como la deja «cifrado-total ejecutar» antes de sellar la primera fila. Sin ella, la
    autoprueba de arranque no deja partir un proceso sobre una base que ya tiene sobres v2 (revisión criptográfica,
    hallazgo 7): las pruebas que lanzan la aplicación en un proceso aparte usan esta misma base."""
    from sqlalchemy import func, select

    from app import cifrado
    from app.db import sesion
    from app.modelos import LlaveTestigo

    with sesion() as s:
        if not s.scalar(select(func.count()).select_from(LlaveTestigo)):
            s.add(LlaveTestigo(**cifrado.testigo_nuevo()))
            s.commit()


_llenar_testigo()

# Solo el ejecutor efímero de PostgreSQL establece esta URL en memoria.
QA_ADMIN_URL = None


@pytest.fixture()
def sesion_administrativa():
    """La carga de indicadores pertenece al administrador, no al rol de la web."""
    from app.db import sesion
    if QA_ADMIN_URL is None:
        yield sesion
        return
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    motor_admin = create_engine(QA_ADMIN_URL)
    try:
        yield sessionmaker(bind=motor_admin, expire_on_commit=False).begin
    finally:
        motor_admin.dispose()


def pytest_terminal_summary(terminalreporter):
    """Lista de casos de evals que esperan revisión jurídica de Opus (solo si corrieron las evals)."""
    from tests.evals import informe

    if informe.REGISTRO:
        terminalreporter.write_sep("-", "evals de Kidzalito")
        for linea in informe.resumen_terminal():
            terminalreporter.write_line(linea)
    # Canario del cifrado total (solo si corrió): qué revisó y qué recorridos no llegaron al final, y por qué.
    # Un recorrido que espera a otro paquete nunca queda en silencio.
    from tests import canario

    if canario.RESUMEN:
        terminalreporter.write_sep("-", "canario del cifrado total")
        for linea in canario.resumen_terminal():
            terminalreporter.write_line(linea)


@pytest.fixture()
def cliente():
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app, headers={"Origin": "http://testserver"})
