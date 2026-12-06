"""Hallazgo 7. La fila testigo no garantiza que se arranque con LAS llaves de la base.
(a) Si la llave de datos correcta está solo en LLAVES_DATOS_ANTERIORES y LLAVE_DATOS trae otra (una versión
    equivocada del secreto, una llave de otro entorno), el testigo abre con la anterior y la autoprueba pasa. Desde
    ahí todo lo nuevo se sella con la llave equivocada; si esa versión del secreto se borra, esos datos se pierden.
(b) Con la tabla testigo vacía la autoprueba solo avisa y deja arrancar con cualquier llave de huellas, aunque la
    base ya tenga datos sellados con otra: es exactamente el caso de H13 (búsquedas que no calzan, documentos y
    cuentas duplicados en silencio). La corrección P0.6 pidió «avisar y seguir»; se deja demostrado el efecto.
Las pruebas exigen que no arranque y hoy FALLAN.

Integración final (21-11-2026): copiada de /home/claude/rev/a-cripto/ENTREGA/pruebas/test_hallazgo_7.py; con la corrección 7 aplicada pasa (b); (a) no se distingue de una rotación: xfail estricto."""

from __future__ import annotations

import base64
import dataclasses

import pytest
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session

from app import cifrado
from app.modelos import Base, LlaveTestigo, Usuario

b64 = lambda x: base64.b64encode(x).decode()  # noqa: E731


def _base(con_testigo: bool, con_datos: bool):
    m = create_engine("sqlite://")
    Base.metadata.create_all(m, tables=[LlaveTestigo.__table__, Usuario.__table__])
    s = Session(m)
    if con_testigo:
        s.execute(insert(LlaveTestigo).values(**cifrado.testigo_nuevo()))
    if con_datos:
        u = Usuario(email_hash=cifrado.cifrador().indice("persona@ejemplo.cl", "email"))
        u.sellar({"nombre": "Persona"})
        s.add(u)
    s.commit()
    return s


@pytest.mark.xfail(strict=True, reason="revisión cripto, hallazgo 7a: no se distingue del paso 2 de una rotación (e.3); "
                   "la corrección solo deja un error en el registro")
def test_llave_de_datos_equivocada_con_la_buena_como_anterior_no_debe_arrancar():
    s = _base(con_testigo=True, con_datos=False)
    buena = cifrado.config.llave_datos
    cfg = dataclasses.replace(cifrado.config, llave_datos=b64(b"Z" * 32), llaves_anteriores=[buena])
    otro = cifrado.Cifrador(cfg)
    assert otro.id_activa != cifrado.cifrador().id_activa
    with pytest.raises(RuntimeError):
        otro.autoprueba(s)


def test_testigo_vacio_con_datos_ya_sellados_no_debe_arrancar_con_otra_llave_de_huellas():
    s = _base(con_testigo=False, con_datos=True)
    cfg = dataclasses.replace(cifrado.config, llave_hmac=b64(b"Q" * 32))
    otro = cifrado.Cifrador(cfg)
    assert otro.indice("persona@ejemplo.cl", "email") != cifrado.cifrador().indice("persona@ejemplo.cl", "email")
    with pytest.raises(RuntimeError):
        otro.autoprueba(s)
