"""Hallazgo 4. Una fila YA GUARDADA cuya columna del sobre está vacía (NULL) se lee como un sobre vacío `{}`, sin
error: los montos salen 0, el período None y el libro None. Entre la 0014 y la 0015 la base lo admite
(documentos.datos_cifrados y sello son opcionales) y hay quien puede escribir así: el programa antiguo si se vuelve
atrás (f.4), cualquier trabajo con la imagen antigua (corrección P7.24) o una fila que «ejecutar» no alcanzó.
La regla del encargo es «prefiere fallar fuerte a perder un dato en silencio». La prueba exige que leer esa fila
falle, y hoy FALLA (devuelve ceros).

Integración final (21-11-2026): copiada de /home/claude/rev/a-cripto/ENTREGA/pruebas/test_hallazgo_4.py; con la corrección 4 (app/sobre.py) aplicada, pasa."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.modelos import Documento, Empresa, Usuario

RAIZ = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def base_0014():
    ruta = Path(tempfile.mkdtemp()) / "en_0014.db"
    url = f"sqlite:///{ruta}"
    entorno = dict(os.environ, DATABASE_URL=url)
    r = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "0014"], cwd=RAIZ, env=entorno,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-1500:]
    m = create_engine(url)
    yield sessionmaker(bind=m, expire_on_commit=False)
    m.dispose()


def test_fila_guardada_sin_sobre_no_debe_leerse_como_vacia(base_0014):
    with base_0014() as s:
        u = Usuario(email_hash=uuid.uuid4().hex * 2)
        u.sellar({"nombre": "Prueba"})
        s.add(u)
        s.flush()
        e = Empresa(usuario_id=u.id, rut_hash=uuid.uuid4().hex * 2)
        s.add(e)
        s.commit()
        eid = e.id
    with base_0014() as s:  # como escribe el programa antiguo: columnas en claro, sin sello ni sobre
        s.execute(text("INSERT INTO documentos (empresa_id, origen, periodo, libro, tipo_dte, folio, exento, neto, iva, "
                       "total, version) VALUES (:e, 'sii', '2026-10', 'ventas', 33, '991', 0, 1000000, 190000, 1190000, 1)"),
                  {"e": eid})
        s.commit()
        did = s.execute(text("SELECT max(id) FROM documentos")).scalar()
    with base_0014() as s:
        d = s.get(Documento, did)
        try:
            leido = (d.periodo, d.libro, d.neto, d.iva, d.total)
        except Exception:
            return  # falla fuerte: es lo esperado
        pytest.fail(f"la fila sin sobre se leyó en silencio como vacía: periodo, libro, neto, iva, total = {leido} "
                    "(en claro dice 2026-10, ventas, 1000000, 190000, 1190000)")
