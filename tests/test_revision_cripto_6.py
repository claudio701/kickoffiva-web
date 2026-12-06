"""Hallazgo 6. Los campos de tipo fecha copian el valor en el mensaje de la excepción («Invalid isoformat string:
'<valor>'»), y el manejador de errores 500 (app/main.py, `_interno`) registra la traza completa: la protección de
registros de app/db.py solo limpia errores de base de datos.
- Al asignar: un texto del cliente puesto en un campo de fecha queda en el registro.
- Al leer: `sellar()` no comprueba el tipo de los campos declarados, así que un sobre puede guardar texto en
  `plazo`; leer `c.plazo` lanza con el CONTENIDO DESCIFRADO en el mensaje.
Regla 8 del encargo: «ningún RUT, folio, monto, nombre … en una excepción que se registre». Las pruebas FALLAN.

Integración final (21-11-2026): copiada de /home/claude/rev/a-cripto/ENTREGA/pruebas/test_hallazgo_6.py; con la corrección 6 (app/sobre.py, app/db.py) aplicada, pasan."""

from __future__ import annotations

import logging
import uuid

import pytest

from app import main  # al importar, configura los registros (antes de que pytest ponga su captura)
from app.db import sesion
from app.modelos import Usuario
from app.prescripcion.modelo import CausaPrescripcion, DiagnosticoPrescripcion

DATO = "Juan Perez 12.345.678-5"


def _causa(s) -> CausaPrescripcion:
    u = Usuario(email_hash=uuid.uuid4().hex * 2)
    u.sellar({"nombre": "Prueba"})
    s.add(u)
    s.flush()
    d = DiagnosticoPrescripcion(usuario_id=u.id)
    s.add(d)
    s.flush()
    c = CausaPrescripcion(diagnostico_id=d.id, usuario_id=u.id)
    s.add(c)
    s.flush()
    return c


def test_asignar_una_fecha_invalida_no_debe_llevar_el_valor_al_registro(caplog):
    """Ruta de prueba agregada a la aplicación real: asigna a `plazo` lo que manda el cliente (como haría una ruta
    que recibe la fecha de un formulario). Se pasa por el manejo de errores real de FastAPI (500)."""
    from fastapi.testclient import TestClient

    def _ruta(cuerpo: dict):
        with sesion() as s:
            _causa(s).plazo = cuerpo["plazo"]
        return {"ok": True}

    main.app.add_api_route("/api/_rev_fecha", _ruta, methods=["POST"])
    cliente = TestClient(main.app, raise_server_exceptions=False)
    with caplog.at_level(logging.ERROR, logger="kickoffiva"):
        r = cliente.post("/api/_rev_fecha", json={"plazo": DATO})
    assert r.status_code == 500 and DATO not in r.text  # la respuesta HTTP no lo trae
    registro = "\n".join(logging.Formatter().format(x) for x in caplog.records)
    assert DATO not in registro, f"el registro del error 500 trae el dato del cliente: …{registro[-200:]}"


def test_sellar_no_debe_guardar_texto_en_un_campo_de_fecha_ni_leerlo_en_el_mensaje():
    with sesion() as s:
        c = _causa(s)
        try:
            c.sellar(c.abrir() | {"plazo": DATO})
        except (TypeError, ValueError):
            return  # sellar comprueba el tipo: es lo esperado
        with pytest.raises(Exception) as info:
            c.plazo
    assert DATO not in str(info.value), f"leer el campo lanza con el contenido del sobre: {info.value}"


def test_raise_from_none_dentro_de_una_solicitud_no_debe_devolver_el_mensaje_original_al_registro(caplog):
    """`raise Limpio(...) from None` es la forma que usa el código para no arrastrar un mensaje con datos
    (conector_sii.py:174, cifrado.py:261). Dentro de una solicitud web no sirve: CabecerasSeguridad es un
    BaseHTTPMiddleware de Starlette y su call_next vuelve a lanzar con `raise exc from exc.__cause__ or
    exc.__context__`, o sea, repone como causa la excepción que se quiso ocultar, y el manejador 500 la registra."""
    from fastapi.testclient import TestClient

    def _ruta():
        try:
            raise ValueError(f"respuesta del SII para {DATO}")
        except ValueError:
            raise RuntimeError("SII no disponible") from None

    main.app.add_api_route("/api/_rev_from_none", _ruta, methods=["GET"])
    cliente = TestClient(main.app, raise_server_exceptions=False)
    with caplog.at_level(logging.ERROR, logger="kickoffiva"):
        r = cliente.get("/api/_rev_from_none")
    assert r.status_code == 500
    registro = "\n".join(logging.Formatter().format(x) for x in caplog.records)
    assert DATO not in registro, f"«from None» no ocultó el mensaje original: …{registro[-260:]}"
