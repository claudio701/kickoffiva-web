"""Hallazgo 2 (riesgo residual DECLARADO en las correcciones, d.8 / H34: se confirma qué queda abierto).

El dato autenticado es (tabla, columna, dueño, sello): no lleva la versión de la fila. Quien escribe en la base y
guardó una copia vieja de la columna del sobre la repone tal cual y abre sin error. La columna `version` está en
claro y tampoco entra en el dato autenticado: se repone junto con el sobre (o se deja la actual, da igual).

Casos concretos que se demuestran (todos sin llaves):
- contraseña filtrada y cambiada: se repone el sobre anterior y la contraseña filtrada vuelve a servir;
- rol «abogado» quitado: vuelve;
- mandato verificado quitado (copia cifrada `verificado`, la única en que confía el trabajo del SII): vuelve.
Cada prueba exige que la reposición NO funcione y hoy FALLA.

Integración final (21-11-2026): copiada de /home/claude/rev/a-cripto/ENTREGA/pruebas/test_hallazgo_2.py; sin corrección: riesgo residual declarado, marcadas xfail estricto."""

from __future__ import annotations

import pytest

import uuid

from sqlalchemy import text

from app.db import sesion
from app.miva import cuentas
from app.miva.modelo_sii import SincronizacionSii
from app.modelos import Empresa, Usuario


def _usuario(s, **campos) -> Usuario:
    u = Usuario(email_hash=uuid.uuid4().hex * 2)
    u.sellar({"nombre": "Prueba", "email": "x@ejemplo.cl", **campos})
    s.add(u)
    s.flush()
    return u


def _copiar(s, tabla: str, columna: str, fila_id: int):
    return s.execute(text(f"SELECT {columna}, version FROM {tabla} WHERE id = :i"), {"i": fila_id}).one()


def _reponer(s, tabla: str, columna: str, fila_id: int, viejo) -> None:
    s.execute(text(f"UPDATE {tabla} SET {columna} = :v WHERE id = :i"), {"v": viejo[0], "i": fila_id})


@pytest.mark.xfail(strict=True, reason="riesgo residual declarado (H34, diseño d.8; revisión cripto, hallazgo 2): el "
                   "dato autenticado no lleva la versión de la fila y reponer un sobre anterior de ESA fila abre. Sin "
                   "corrección chica: pide un contador monótono fuera de la base")
def test_reponer_el_sobre_viejo_no_debe_revivir_una_contrasena_filtrada():
    with sesion() as s:
        uid = _usuario(s, password_hash=cuentas.hash_password("filtrada-123")).id
    with sesion() as s:
        viejo = _copiar(s, "usuarios", "datos_cifrados", uid)  # respaldo o lectura previa de la base
    with sesion() as s:
        s.get(Usuario, uid).password_hash = cuentas.hash_password("nueva-segura-456")  # la persona la cambia
    with sesion() as s:
        _reponer(s, "usuarios", "datos_cifrados", uid, viejo)
    with sesion() as s:
        u = s.get(Usuario, uid)
        assert not cuentas.verificar_password("filtrada-123", u.password_hash), \
            "la contraseña filtrada vuelve a abrir la cuenta tras reponer el sobre viejo"


@pytest.mark.xfail(strict=True, reason="riesgo residual declarado (H34, diseño d.8; revisión cripto, hallazgo 2): el "
                   "dato autenticado no lleva la versión de la fila y reponer un sobre anterior de ESA fila abre. Sin "
                   "corrección chica: pide un contador monótono fuera de la base")
def test_reponer_el_sobre_viejo_no_debe_devolver_el_rol_de_abogado():
    with sesion() as s:
        uid = _usuario(s, rol="abogado").id
    with sesion() as s:
        viejo = _copiar(s, "usuarios", "datos_cifrados", uid)
    with sesion() as s:
        s.get(Usuario, uid).rol = None  # Kickoff le quita el rol
    with sesion() as s:
        _reponer(s, "usuarios", "datos_cifrados", uid, viejo)
    with sesion() as s:
        assert s.get(Usuario, uid).rol != "abogado", "el rol de abogado volvió reponiendo el sobre viejo"


@pytest.mark.xfail(strict=True, reason="riesgo residual declarado (H34, diseño d.8; revisión cripto, hallazgo 2): el "
                   "dato autenticado no lleva la versión de la fila y reponer un sobre anterior de ESA fila abre. Sin "
                   "corrección chica: pide un contador monótono fuera de la base")
def test_reponer_el_sobre_viejo_no_debe_devolver_el_mandato_verificado():
    with sesion() as s:
        u = _usuario(s)
        e = Empresa(usuario_id=u.id, rut_hash=uuid.uuid4().hex * 2)
        s.add(e)
        s.flush()
        est = SincronizacionSii(empresa_id=e.id, verificado=True)
        s.add(est)
        s.flush()
        sid = est.id
    with sesion() as s:
        viejo = _copiar(s, "sincronizaciones_sii", "datos_cifrados", sid)
    with sesion() as s:
        s.get(SincronizacionSii, sid).verificado = False  # se revoca el mandato
    with sesion() as s:
        _reponer(s, "sincronizaciones_sii", "datos_cifrados", sid, viejo)
    with sesion() as s:
        assert s.get(SincronizacionSii, sid).verificado is not True, \
            "el mandato volvió a quedar verificado reponiendo el sobre viejo"
