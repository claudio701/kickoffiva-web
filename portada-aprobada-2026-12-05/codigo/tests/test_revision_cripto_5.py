"""Hallazgo 5. Las guardas de formato no distinguen un sobre cifrado de texto legible.
(a) `sobre.FORMATO_SOBRE` (y las CHECK de PostgreSQL, que usan la misma expresión: guion_check_legible_pg.sql)
    aceptan «v2.0badf00d.Claudio_Carrasco_Lobos-RUT-…» y un JSON solo codificado en base64url.
(b) La protección de la columna (escucha «set») solo cubre la asignación por el ORM: `update(Modelo).values(
    <columna del sobre>=…)` e `insert(Modelo)` del núcleo escriben cualquier texto, también en SQLite.
Promesa (diseño e.4.2): «Los CHECK de formato impiden que entre texto legible en una columna de sobre».
Las pruebas exigen el rechazo y hoy FALLAN.

Integración final (21-11-2026): copiada de /home/claude/rev/a-cripto/ENTREGA/pruebas/test_hallazgo_5.py; con la corrección 5 aplicada pasa (a); (b) solo la frena la CHECK de PostgreSQL: xfail en SQLite."""

from __future__ import annotations

import base64
import json
import uuid

import pytest
from sqlalchemy import text, update

from app import sobre
from app.db import sesion
from app.modelos import Usuario

LEGIBLE = "v2.0badf00d.Claudio_Carrasco_Lobos-RUT-12345678-5-deuda-1500000-clave-Hola123"
BASE64 = "v2.00000000." + base64.urlsafe_b64encode(json.dumps(
    {"nombre": "Juan Perez", "rut": "12345678-5", "rol": "abogado"}).encode()).decode().rstrip("=")


@pytest.mark.parametrize("valor", [LEGIBLE, BASE64], ids=["legible", "base64_sin_cifrar"])
def test_la_forma_de_sobre_no_debe_aceptar_texto_sin_cifrar(valor):
    assert sobre.FORMATO_SOBRE.fullmatch(valor) is None, f"FORMATO_SOBRE acepta como sobre: {valor}"


def test_update_del_nucleo_no_debe_poder_escribir_texto_legible_en_la_columna_del_sobre():
    from app.db import motor

    if motor().dialect.name == "sqlite":
        pytest.xfail("SQLite no tiene CHECK con expresiones regulares: la barrera es la CHECK de PostgreSQL (0014/0015); "
                     "con tests/ejecutar_postgresql.py esta prueba corre y tiene que pasar")
    with sesion() as s:
        u = Usuario(email_hash=uuid.uuid4().hex * 2)
        u.sellar({"nombre": "Prueba"})
        s.add(u)
        s.flush()
        uid = u.id
    try:
        with sesion() as s:
            s.execute(update(Usuario).where(Usuario.id == uid).values(datos_cifrados=LEGIBLE))
    except Exception:
        return  # rechazado: es lo esperado
    with sesion() as s:
        guardado = s.execute(text("SELECT datos_cifrados FROM usuarios WHERE id = :i"), {"i": uid}).scalar()
    pytest.fail(f"quedó texto legible en usuarios.datos_cifrados: {guardado}")
