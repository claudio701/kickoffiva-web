"""Hallazgo 1. El sobre está atado al SELLO de la fila, no a su identidad (id, huellas de búsqueda, vínculos).

En las tablas con dueño «-» (usuarios, firmas, contactos, conversaciones, feedback_chat) todas las filas comparten
dueño. Quien puede escribir en la base, sin ninguna llave, lleva el par (sello, sobre) y la huella del correo de SU
cuenta a la fila de la víctima: entra con su propia contraseña y queda con el id de la víctima, que es el dueño
(«u<id>») de sus empresas. Las empresas abren sin problema y la web le muestra todo en claro.

Lo que el código promete (app/modelos.py, clase Usuario): «El rol y la contraseña van dentro del sobre: nadie los
cambia ni los lee escribiendo o copiando la base». La prueba exige eso y hoy FALLA.

Se corre con el conftest del repositorio: copiar a kickoffiva-gcp/tests/ (ver correr.sh).

Integración final (21-11-2026): copiada de /home/claude/rev/a-cripto/ENTREGA/pruebas/test_hallazgo_1.py; con las correcciones 1a (app/sobre.py, app/modelos.py) y 1b (app/rutas/miva.py) aplicadas, pasan."""

from __future__ import annotations

import uuid

from sqlalchemy import text

import pytest

from app.db import sesion


@pytest.fixture()
def cliente():
    """Como el del conftest, pero un error 500 se ve como respuesta (bloquear con error también es defenderse)."""
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app, headers={"Origin": "http://testserver"}, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def _sin_limites():
    """Los límites por IP de registro e ingreso son de la web, no de lo que se prueba aquí."""
    from app.rutas import miva as rutas_miva

    rutas_miva._limite_registro._marcas.clear()
    rutas_miva._limite_login._marcas.clear()


def _rut_valido(cuerpo: int) -> str:
    suma, factor = 0, 2
    for d in reversed(str(cuerpo)):
        suma += int(d) * factor
        factor = 2 if factor == 7 else factor + 1
    r = 11 - suma % 11
    return f"{cuerpo}-" + {11: "0", 10: "K"}.get(r, str(r))


def _registrar(cliente, correo: str, clave: str, empresa: str | None, rut: str | None):
    cuerpo = {"nombre": "Persona Prueba", "email": correo, "password": clave, "consentimiento": {"terminos": True}}
    if empresa:
        cuerpo["empresa"] = {"nombre": empresa, "rut": rut, "regimen": "no_se"}
    r = cliente.post("/api/auth/register", json=cuerpo)
    assert r.status_code == 201, r.text
    return r.json()["user"]["id"]


def test_llevar_sello_y_sobre_de_mi_cuenta_a_la_fila_de_otra_no_debe_abrir_su_cuenta(cliente):
    sufijo = uuid.uuid4().hex[:8]
    correo_v, correo_a = f"victima-{sufijo}@ejemplo.cl", f"atacante-{sufijo}@ejemplo.cl"
    rut_v = _rut_valido(70000000 + int(sufijo[:6], 16) % 9000000)
    id_v = _registrar(cliente, correo_v, "clave-de-la-victima-1", "Panaderia de la Victima", rut_v)
    cliente.cookies.clear()
    id_a = _registrar(cliente, correo_a, "clave-del-atacante-1", None, None)
    cliente.cookies.clear()

    # Escritura directa en la base, SIN llaves: solo se copian valores que el atacante ya tiene en su propia fila.
    with sesion() as s:
        fila_a = s.execute(text("SELECT sello, datos_cifrados, email_hash, version FROM usuarios WHERE id = :i"),
                           {"i": id_a}).one()
        s.execute(text("UPDATE usuarios SET email_hash = NULL, sello = :tmp WHERE id = :i"),
                  {"tmp": "x" * 22, "i": id_a})
        s.execute(text("UPDATE usuarios SET sello = :se, datos_cifrados = :so, email_hash = :eh, version = :v "
                       "WHERE id = :i"),
                  {"se": fila_a.sello, "so": fila_a.datos_cifrados, "eh": fila_a.email_hash, "v": fila_a.version,
                   "i": id_v})

    # El atacante entra con SU correo y SU contraseña...
    r = cliente.post("/api/auth/login", json={"email": correo_a, "password": "clave-del-atacante-1"})
    entro = r.status_code == 200
    vio = None
    if entro:
        vio = cliente.get("/api/empresa").json()
    cliente.cookies.clear()
    # ...y no debería quedar dentro de la cuenta de la víctima ni ver su empresa.
    assert not (entro and r.json()["user"]["id"] == id_v), (
        f"toma de cuenta: entró como el usuario {id_v} (víctima) y la web le mostró su empresa en claro: {vio}")


def test_mover_mi_fila_al_id_de_la_victima_no_debe_abrir_sus_empresas(cliente):
    """Variante sin tocar el sello: el atacante borra la fila de la víctima (después de colgar sus empresas de otra
    fila para que no caigan en cascada), cambia el id de SU fila al de la víctima y devuelve las empresas. El sobre de
    la cuenta (dueño «-») no depende del id; el de las empresas (dueño «u<id>») vuelve a abrir."""
    sufijo = uuid.uuid4().hex[:8]
    correo_v, correo_a = f"victima2-{sufijo}@ejemplo.cl", f"atacante2-{sufijo}@ejemplo.cl"
    rut_v = _rut_valido(71000000 + int(sufijo[:6], 16) % 9000000)
    id_v = _registrar(cliente, correo_v, "clave-de-la-victima-2", "Ferreteria de la Victima", rut_v)
    cliente.cookies.clear()
    id_a = _registrar(cliente, correo_a, "clave-del-atacante-2", None, None)
    cliente.cookies.clear()
    id_p = _registrar(cliente, f"puente-{sufijo}@ejemplo.cl", "clave-del-puente-2", None, None)  # fila de paso
    cliente.cookies.clear()

    with sesion() as s:
        s.execute(text("DELETE FROM sesiones WHERE usuario_id IN (:v, :a)"), {"v": id_v, "a": id_a})
        s.execute(text("UPDATE empresas SET usuario_id = :p WHERE usuario_id = :v"), {"p": id_p, "v": id_v})
        s.execute(text("DELETE FROM usuarios WHERE id = :v"), {"v": id_v})
        s.execute(text("UPDATE usuarios SET id = :v WHERE id = :a"), {"v": id_v, "a": id_a})
        s.execute(text("UPDATE empresas SET usuario_id = :v WHERE usuario_id = :p"), {"v": id_v, "p": id_p})
        activa = s.execute(text("SELECT id FROM empresas WHERE usuario_id = :v"), {"v": id_v}).scalar()
        s.execute(text("UPDATE usuarios SET empresa_activa_id = :e WHERE id = :v"), {"e": activa, "v": id_v})

    r = cliente.post("/api/auth/login", json={"email": correo_a, "password": "clave-del-atacante-2"})
    vio = cliente.get("/api/empresa").json() if r.status_code == 200 else None
    cliente.cookies.clear()
    assert not (vio and "Victima" in str(vio)), f"las empresas de la víctima abrieron para el atacante: {vio}"


def test_colgar_la_empresa_de_la_victima_de_mi_cuenta_no_debe_mostrarme_su_situacion_tributaria(cliente):
    """Variante sin tocar ningún sobre ni sello: dos columnas en claro (empresas.usuario_id y
    usuarios.empresa_activa_id). La autorización de la web es `e.usuario_id == u.id` (columna en claro) y las filas
    hijas tienen dueño «e<empresa_id>», que no cambió: abren. GET /api/sii/estado no abre el sobre de la empresa (el
    único que dejaría de abrir) y entrega la situación tributaria de la víctima."""
    from app.miva.modelo_sii import SincronizacionSii

    sufijo = uuid.uuid4().hex[:8]
    correo_v, correo_a = f"victima3-{sufijo}@ejemplo.cl", f"atacante3-{sufijo}@ejemplo.cl"
    rut_v = _rut_valido(72000000 + int(sufijo[:6], 16) % 9000000)
    id_v = _registrar(cliente, correo_v, "clave-de-la-victima-3", "Botilleria de la Victima", rut_v)
    cliente.cookies.clear()
    id_a = _registrar(cliente, correo_a, "clave-del-atacante-3", None, None)
    cliente.cookies.clear()
    with sesion() as s:  # lo que dejó el trabajo del SII para la víctima (sobre con dueño e<empresa>)
        eid = s.execute(text("SELECT id FROM empresas WHERE usuario_id = :v"), {"v": id_v}).scalar()
        s.add(SincronizacionSii(empresa_id=eid, estado="ok", situacion={
            "f29": [{"periodo": "2026-09", "estado": "vencido"}],
            "avisos": [{"texto": "Deuda girada de IVA por $4.312.900 (VICTIMA-SECRETO)"}]}))

    with sesion() as s:  # escritura directa, sin llaves: solo dos columnas en claro
        s.execute(text("UPDATE empresas SET usuario_id = :a WHERE id = :e"), {"a": id_a, "e": eid})
        s.execute(text("UPDATE usuarios SET empresa_activa_id = :e WHERE id = :a"), {"e": eid, "a": id_a})

    r = cliente.post("/api/auth/login", json={"email": correo_a, "password": "clave-del-atacante-3"})
    vio = cliente.get("/api/sii/estado")
    cliente.cookies.clear()
    assert "VICTIMA-SECRETO" not in vio.text, f"el atacante vio la situación tributaria de la víctima: {vio.text[:400]}"
