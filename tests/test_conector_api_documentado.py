"""El conector del SII (ConectorApi) frente a las formas que el proveedor publica en su documentación (releída el
24-11-2026). Todo se prueba con respuestas inventadas que tienen esa forma: ninguna prueba sale a internet. Los RUT
son de ejemplo (76.086.428-5 y 12.345.678-5), las claves son textos inventados y los nombres dicen «Simulada».

Regla de estos cambios: aceptar la forma documentada sin dejar de aceptar la que el conector ya entendía. Las formas
anteriores tienen sus pruebas en tests/test_base_datos_2_0.py, tests/test_sincronizacion_sii.py y
tests/test_sii_completitud.py; aquí se repiten solo donde un cambio podía romperlas."""

import json
import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import select

from app import claves_sii
from app.db import sesion
from app.seguridad import VIAS_SII
from app.miva import conector_sii, cuentas, rcv, registros_sii
from app.miva import sincronizar_sii as sync
from app.miva.conector_sii import ClaveInvalida, ConectorApi, Credencial, SiiNoDisponible, SinPermiso
from app.miva.modelo_registros_sii import DeclaracionF29
from app.modelos import Auditoria, Empresa

RUT_EMPRESA = "76086428-5"
OTRO_RUT = "12345678-5"
P = "2026-10"
Q = "2026-09"

BASE = "https://proveedor.invalid/api/v2/sii"
DETALLE = BASE + "/rcv/{libro}/detalle/{rut}/{periodo}/{tipo}/{estado}?formato=json&tipo=rcv"
RESUMEN = BASE + "/rcv/{libro}/resumen/{rut}/{periodo}/{estado}?formato=json"
F29_ESTADOS = BASE + "/f29/obtener_estados"
F29_LISTADO = BASE + "/f29/declaraciones/listado/{periodo}"
F29_DETALLE = BASE + "/f29/detalles_declaracion/{folio}"
ALERTAS = BASE + "/misii/contribuyente/alertas"
DATOS = BASE + "/misii/contribuyente/datos"

# La empresa entra con su propio RUT y su clave, como en la primera prueba con el proveedor
CRED = Credencial("clave", RUT_EMPRESA, "ClaveInventada1")
MANDATARIO = Credencial("mandatario", OTRO_RUT, "ClaveInventada2")

REGISTRO = "kickoffiva.sii"  # el registrador del conector y del trabajo del SII


@pytest.fixture(autouse=True)
def _sin_freno_ni_ritmo_del_entorno(monkeypatch):
    """Cada ConectorApi toma su freno y su ritmo de SII_FRENO_402_429 y SII_RITMO_POR_MINUTO al crearse (arreglo C1),
    y estas pruebas cuentan con los valores por omisión (ConectorApi.FRENO_402_429 y RITMO_POR_MINUTO de la clase).
    Sin esto, un .env con SII_FRENO_402_429=4 (la receta de 1D.5) las haría fallar. Las que prueban esas variables
    las ponen ellas mismas."""
    monkeypatch.delenv("SII_FRENO_402_429", raising=False)
    monkeypatch.delenv("SII_RITMO_POR_MINUTO", raising=False)


class _Respuesta:
    def __init__(self, cuerpo, status=200, texto="", headers=None):
        self.status_code, self._cuerpo, self.text, self.headers = status, cuerpo, texto, headers or {}

    def json(self):
        return self._cuerpo


class _Cliente:
    """Proveedor de mentira: anota cada dirección pedida y responde lo que diga el manejador. No hay red."""

    def __init__(self, manejador):
        self.manejador, self.pedidos = manejador, []

    def post(self, url, headers=None, json=None):
        self.pedidos.append(url)
        return self.manejador(url)


def _api(manejador, url=DETALLE, tipos=None, **kw):
    cli = _Cliente(manejador)
    return ConectorApi(url, "token", cliente=cli, tipos=tipos or {"compras": (33,), "ventas": (33,)}, **kw), cli


def _error(codigo: int, detalle: str, ascii_puro: bool = False, cabeceras=None) -> _Respuesta:
    """Un error con la forma del proveedor: JSON con `detail`. `ascii_puro` = las tildes llegan escapadas."""
    cuerpo = {"status": 402, "code": "error", "detail": detalle} if codigo == 402 else {"code": codigo, "detail": detalle}
    return _Respuesta(cuerpo, codigo, texto=json.dumps(cuerpo, ensure_ascii=ascii_puro), headers=cabeceras)


def _sin_datos(texto_registro: str) -> bool:
    """Lo anotado en el registro no trae RUT, folios ni textos del proveedor."""
    return not any(x in texto_registro for x in ("76086428", "12345678", "8107267196", "ClaveInventada", "proveedor.invalid"))


# ================================================================ F29: el folio sale del listado

FILA_DECLARADA = {"periodo": 202610, "declarado": True, "estado": "Declaración sin observaciones."}
FILA_SIN_DECLARAR = {"periodo": 202609, "declarado": False, "estado": "Periodo sin declaración."}
LISTADO_UNA = [{"periodo": 202610, "folio": "8107267196", "rut": RUT_EMPRESA, "fecha": "2026-11-20", "estado": "Vigente"}]
DETALLE_VIGENTE = {"folio": "8107267196", "periodo": 202610, "fecha_hora": "20/11/2026 10:00:00", "estado": "Vigente",
                   "historial": [{"fecha": "20-11-2026 10:00:00", "descripcion": "Datos F29 enviados."}]}


def _proveedor_f29(estados, listado=None, detalle=None):
    def manejador(url):
        if "declaraciones/listado" in url:
            return listado if isinstance(listado, _Respuesta) else _Respuesta({"data": listado})
        if "detalles_declaracion" in url:
            return detalle if isinstance(detalle, _Respuesta) else _Respuesta({"data": detalle})
        return _Respuesta({"data": estados, "metadata": {"timestamp": "2026-11-24T10:00:00-03:00"}})
    return manejador


def _f29_limpio(filas):
    return {x["periodo"]: x for x in (registros_sii.normalizar_f29(f) for f in filas)}


def test_f29_documentado_el_folio_sale_del_listado_y_el_estado_del_mes_no_se_pisa():
    api, cli = _api(_proveedor_f29([FILA_DECLARADA, FILA_SIN_DECLARAR], LISTADO_UNA, DETALLE_VIGENTE),
                    urls_2_0={"f29": F29_ESTADOS, "f29_listado": F29_LISTADO, "f29_detalle": F29_DETALLE})
    f = _f29_limpio(api.f29(CRED, RUT_EMPRESA, [P, Q]))
    # tres consultas, en orden; el mes sin declaración no pide listado (no hay declaración que buscar)
    assert cli.pedidos == [F29_ESTADOS, BASE + "/f29/declaraciones/listado/202610",
                           BASE + "/f29/detalles_declaracion/8107267196"]
    # el «Vigente» del detalle no reemplaza al estado del mes
    assert f[P]["estado"] == "sin_observaciones" and f[P]["folio"] == "8107267196"
    assert f[P]["eventos"] == [{"fecha": "2026-11-20 10:00:00", "descripcion": "Datos F29 enviados."}]
    assert f[Q]["estado"] == "sin_declaracion" and f[Q]["folio"] is None and f[Q]["eventos"] == []


def test_f29_sin_la_direccion_del_listado_queda_como_antes():
    api, cli = _api(_proveedor_f29([FILA_DECLARADA], LISTADO_UNA, DETALLE_VIGENTE),
                    urls_2_0={"f29": F29_ESTADOS, "f29_detalle": F29_DETALLE})
    f = _f29_limpio(api.f29(CRED, RUT_EMPRESA, [P]))
    assert cli.pedidos == [F29_ESTADOS]
    assert f[P]["estado"] == "sin_observaciones" and f[P]["folio"] is None and f[P]["eventos"] == []


def test_f29_solo_con_el_listado_guarda_el_folio_sin_historial():
    api, cli = _api(_proveedor_f29([FILA_DECLARADA], LISTADO_UNA),
                    urls_2_0={"f29": F29_ESTADOS, "f29_listado": F29_LISTADO})
    f = _f29_limpio(api.f29(CRED, RUT_EMPRESA, [P]))
    assert cli.pedidos == [F29_ESTADOS, BASE + "/f29/declaraciones/listado/202610"]
    assert f[P]["estado"] == "sin_observaciones" and f[P]["folio"] == "8107267196" and f[P]["eventos"] == []


def test_f29_el_mes_del_listado_puede_viajar_con_guion_cambiando_solo_la_variable():
    """El ejemplo público del listado muestra «2025-01» y su texto dice «YYYYMM»: si resulta ser con guion, se
    arregla en la variable de entorno, sin tocar el programa."""
    api, cli = _api(_proveedor_f29([FILA_DECLARADA], LISTADO_UNA),
                    urls_2_0={"f29": F29_ESTADOS, "f29_listado": BASE + "/f29/declaraciones/listado/{anio}-{mes}"})
    assert _f29_limpio(api.f29(CRED, RUT_EMPRESA, [P]))[P]["folio"] == "8107267196"
    assert cli.pedidos[-1] == BASE + "/f29/declaraciones/listado/2026-10"


def test_f29_forma_anterior_con_folio_en_la_fila_no_pide_el_listado():
    """La forma que el conector ya entendía (y sus estados al revés de la documentación) sigue dando lo mismo."""
    estados = [{"periodo": "202610", "declarado": True, "estado": "Vigente", "folio": "55"}]
    detalle = {"folio": "55", "estado": "Declaración sin observaciones.",
               "historial": [{"fecha": "2026-11-20", "descripcion": "Recepción"}]}
    api, cli = _api(_proveedor_f29(estados, LISTADO_UNA, detalle),
                    urls_2_0={"f29": F29_ESTADOS, "f29_listado": F29_LISTADO, "f29_detalle": F29_DETALLE})
    f = _f29_limpio(api.f29(CRED, RUT_EMPRESA, [P]))
    assert cli.pedidos == [F29_ESTADOS, BASE + "/f29/detalles_declaracion/55"]
    assert f[P]["estado"] == "sin_observaciones" and f[P]["folio"] == "55"
    assert f[P]["eventos"] == [{"fecha": "2026-11-20", "descripcion": "Recepción"}]


def test_f29_con_varias_declaraciones_en_el_mes_no_adivina_el_folio():
    varias = LISTADO_UNA + [dict(LISTADO_UNA[0], folio="8107267197")]
    api, cli = _api(_proveedor_f29([FILA_DECLARADA], varias, DETALLE_VIGENTE),
                    urls_2_0={"f29": F29_ESTADOS, "f29_listado": F29_LISTADO, "f29_detalle": F29_DETALLE})
    f = _f29_limpio(api.f29(CRED, RUT_EMPRESA, [P]))
    assert cli.pedidos == [F29_ESTADOS, BASE + "/f29/declaraciones/listado/202610"]  # sin folio no se pide el detalle
    assert f[P]["estado"] == "sin_observaciones" and f[P]["folio"] is None
    # una declaración de otro mes dentro del listado no cuenta
    de_otro_mes = LISTADO_UNA + [dict(LISTADO_UNA[0], periodo=202609, folio="8107267197")]
    api, _ = _api(_proveedor_f29([FILA_DECLARADA], de_otro_mes), urls_2_0={"f29": F29_ESTADOS, "f29_listado": F29_LISTADO})
    assert _f29_limpio(api.f29(CRED, RUT_EMPRESA, [P]))[P]["folio"] == "8107267196"


@pytest.mark.parametrize("falla", ["listado", "detalle"])
def test_f29_si_el_listado_o_el_detalle_fallan_se_entregan_igual_los_estados(falla, caplog):
    """Antes de este cambio esas consultas no se alcanzaban; ahora que sí, su falla no hace perder los estados."""
    otra = {"periodo": 202609, "declarado": True, "estado": "Declaración con observaciones."}
    caido = _Respuesta({"code": 409}, 409)
    api, cli = _api(_proveedor_f29([FILA_DECLARADA, otra], caido if falla == "listado" else LISTADO_UNA,
                                   caido if falla == "detalle" else DETALLE_VIGENTE),
                    urls_2_0={"f29": F29_ESTADOS, "f29_listado": F29_LISTADO, "f29_detalle": F29_DETALLE})
    with caplog.at_level(logging.WARNING, logger=REGISTRO):
        f = _f29_limpio(api.f29(CRED, RUT_EMPRESA, [P, Q]))
    assert f[P]["estado"] == "sin_observaciones" and f[Q]["estado"] == "con_observaciones"
    assert f[P]["eventos"] == [] and f[Q]["folio"] is None
    assert f[P]["folio"] == (None if falla == "listado" else "8107267196")
    # después de la primera falla no se insiste con el otro mes
    assert len(cli.pedidos) == (2 if falla == "listado" else 3)
    # el registro dice cuál consulta falló y con qué frase fija, para saber si hay que cambiar la variable o esperar
    assert f"F29: falló el {falla} (HTTP 409); se entregan solo los estados" in caplog.text and _sin_datos(caplog.text)


@pytest.mark.parametrize("falla,respuesta,motivo", [
    ("listado", lambda: _error(403, "No autorizado para este contribuyente"), "SinPermiso"),
    ("listado", lambda: _error(401, "Este recurso requiere certificado digital"), "SinPermiso"),
    ("listado", lambda: _Respuesta({"code": 404}, 404), "HTTP 404"),
    ("detalle", lambda: _error(403, "No autorizado para este contribuyente"), "SinPermiso"),
])
def test_f29_un_403_o_un_401_sin_senal_en_el_listado_o_el_detalle_no_botan_los_estados(falla, respuesta, motivo, caplog):
    """Un «sin permiso» en una consulta extra no hace perder el estado del mes, que ya llegó (antes salía la
    excepción y no se guardaba ningún F29 de esa pasada)."""
    api, _ = _api(_proveedor_f29([FILA_DECLARADA], respuesta() if falla == "listado" else LISTADO_UNA,
                                 respuesta() if falla == "detalle" else DETALLE_VIGENTE),
                  urls_2_0={"f29": F29_ESTADOS, "f29_listado": F29_LISTADO, "f29_detalle": F29_DETALLE})
    with caplog.at_level(logging.WARNING, logger=REGISTRO):
        filas = api.f29(CRED, RUT_EMPRESA, [P])
    assert len(filas) == 1 and filas[0]["extras_sin_leer"] is True
    assert _f29_limpio(filas)[P]["estado"] == "sin_observaciones"
    assert f"F29: falló el {falla} ({motivo}); se entregan solo los estados" in caplog.text and _sin_datos(caplog.text)
    assert "Créditos insuficientes" not in caplog.text  # el texto del proveedor no se copia


@pytest.mark.parametrize("falla", ["listado", "detalle"])
def test_f29_un_402_en_el_listado_o_el_detalle_entrega_los_estados_y_avisa_del_402(falla, caplog):
    """Un 402/429 en el listado o el detalle no bota los estados del mes (ya llegaron), pero tiene que llegar a la
    sincronización para que no pida las demás lecturas extra: los estados van dentro de un ProveedorSinCupoParcial."""
    sin_credito = _error(402, "Créditos insuficientes para realizar la consulta.")
    api, cli = _api(_proveedor_f29([FILA_DECLARADA], sin_credito if falla == "listado" else LISTADO_UNA,
                                   sin_credito if falla == "detalle" else DETALLE_VIGENTE),
                    urls_2_0={"f29": F29_ESTADOS, "f29_listado": F29_LISTADO, "f29_detalle": F29_DETALLE})
    with caplog.at_level(logging.WARNING, logger=REGISTRO), pytest.raises(conector_sii.ProveedorSinCupoParcial) as x:
        api.f29(CRED, RUT_EMPRESA, [P])
    assert isinstance(x.value, conector_sii.ProveedorSinCupo)
    assert str(x.value) == "HTTP 402: créditos insuficientes"
    assert conector_sii.motivo_registrable(x.value) == "HTTP 402: créditos insuficientes"
    filas = x.value.parcial
    assert len(filas) == 1 and filas[0]["extras_sin_leer"] is True
    assert _f29_limpio(filas)[P]["estado"] == "sin_observaciones"
    assert f"F29: falló el {falla} (HTTP 402: créditos insuficientes); se entregan solo los estados" in caplog.text
    assert _sin_datos(caplog.text) and "Créditos insuficientes" not in caplog.text
    assert api._seguidos_402_429 == 1


def test_f29_un_403_en_el_listado_no_borra_el_folio_ni_el_historial_ya_guardados(cuenta):
    _, empresa_id = cuenta
    urls = {"f29": F29_ESTADOS, "f29_listado": F29_LISTADO, "f29_detalle": F29_DETALLE}
    for proveedor in (_proveedor_f29([FILA_DECLARADA], LISTADO_UNA, DETALLE_VIGENTE),
                      _proveedor_f29([FILA_DECLARADA], _error(403, "No autorizado para este contribuyente"))):
        with sesion() as s:
            registros_sii.guardar_f29(s, empresa_id, _api(proveedor, urls_2_0=urls)[0].f29(CRED, RUT_EMPRESA, [P]))
    with sesion() as s:
        fila = s.scalars(select(DeclaracionF29).where(DeclaracionF29.empresa_id == empresa_id)).one()
    assert (fila.estado, fila.folio) == ("sin_observaciones", "8107267196") and len(fila.eventos) == 1


LISTADOS_SIN_FOLIO = [
    pytest.param([], "listado_sin_folio", id="lista_vacia"),
    pytest.param([dict(LISTADO_UNA[0], periodo=202609)], "listado_sin_folio", id="solo_otro_mes"),
    pytest.param([{"periodo": 202610, "numero": "8107267196"}], "listado_sin_folio", id="folio_con_otro_nombre"),
    pytest.param(None, "listado_forma", id="data_null"),
    pytest.param({"folio": "8107267196"}, "listado_forma", id="data_objeto"),
]


@pytest.mark.parametrize("listado,aviso", LISTADOS_SIN_FOLIO)
def test_f29_un_listado_sin_el_folio_del_mes_deja_aviso_y_no_pide_el_detalle(listado, aviso, caplog):
    """Si el proveedor responde «202610» con una lista vacía porque quiere «2026-10», queda dicho en el registro."""
    api, cli = _api(_proveedor_f29([FILA_DECLARADA], listado, DETALLE_VIGENTE),
                    urls_2_0={"f29": F29_ESTADOS, "f29_listado": F29_LISTADO, "f29_detalle": F29_DETALLE})
    with caplog.at_level(logging.WARNING, logger=REGISTRO):
        filas = api.f29(CRED, RUT_EMPRESA, [P])
    assert filas[0]["extras_sin_leer"] is True and not filas[0].get("folio")
    assert not any("detalles_declaracion" in u for u in cli.pedidos)
    assert conector_sii._AVISOS_F29[aviso] in caplog.text and _sin_datos(caplog.text)
    if aviso == "listado_sin_folio":
        assert "{anio}-{mes}" in caplog.text  # orienta qué probar


def test_f29_el_aviso_del_listado_sale_una_vez_por_pasada(caplog):
    otra = {"periodo": 202609, "declarado": True, "estado": "Declaración con observaciones."}
    api, _ = _api(_proveedor_f29([FILA_DECLARADA, otra], []), urls_2_0={"f29": F29_ESTADOS, "f29_listado": F29_LISTADO})
    with caplog.at_level(logging.WARNING, logger=REGISTRO):
        filas = api.f29(CRED, RUT_EMPRESA, [P, Q])
    assert all(f["extras_sin_leer"] is True for f in filas)
    assert caplog.text.count(conector_sii._AVISOS_F29["listado_sin_folio"]) == 1


@pytest.mark.parametrize("listado", [p.values[0] for p in LISTADOS_SIN_FOLIO])
def test_f29_un_listado_sin_folio_no_borra_el_folio_ni_el_historial_ya_guardados(cuenta, listado):
    _, empresa_id = cuenta
    urls = {"f29": F29_ESTADOS, "f29_listado": F29_LISTADO, "f29_detalle": F29_DETALLE}
    con_obs = dict(FILA_DECLARADA, estado="Declaración con observaciones.")
    for proveedor in (_proveedor_f29([FILA_DECLARADA], LISTADO_UNA, DETALLE_VIGENTE),
                      _proveedor_f29([con_obs], listado, DETALLE_VIGENTE)):
        with sesion() as s:
            registros_sii.guardar_f29(s, empresa_id, _api(proveedor, urls_2_0=urls)[0].f29(CRED, RUT_EMPRESA, [P]))
    with sesion() as s:
        fila = s.scalars(select(DeclaracionF29).where(DeclaracionF29.empresa_id == empresa_id)).one()
    assert fila.estado == "con_observaciones"  # el estado del mes sí se actualiza
    assert fila.folio == "8107267196" and len(fila.eventos) == 1


@pytest.mark.parametrize("detalle", [None, [], "texto"])
def test_f29_un_detalle_con_otra_forma_no_borra_el_historial(detalle, caplog):
    api, _ = _api(_proveedor_f29([FILA_DECLARADA], LISTADO_UNA, detalle),
                  urls_2_0={"f29": F29_ESTADOS, "f29_listado": F29_LISTADO, "f29_detalle": F29_DETALLE})
    with caplog.at_level(logging.WARNING, logger=REGISTRO):
        filas = api.f29(CRED, RUT_EMPRESA, [P])
    assert filas[0]["extras_sin_leer"] is True and filas[0]["folio"] == "8107267196" and "eventos" not in filas[0]
    assert conector_sii._AVISOS_F29["detalle_forma"] in caplog.text


def test_f29_con_varias_declaraciones_no_queda_marcado():
    """Con varias declaraciones en el mes el folio queda en blanco a propósito (no se adivina): no es una falla."""
    varias = LISTADO_UNA + [dict(LISTADO_UNA[0], folio="8107267197")]
    api, _ = _api(_proveedor_f29([FILA_DECLARADA], varias), urls_2_0={"f29": F29_ESTADOS, "f29_listado": F29_LISTADO})
    assert "extras_sin_leer" not in api.f29(CRED, RUT_EMPRESA, [P])[0]


@pytest.mark.parametrize("rut", [OTRO_RUT, "12.345.678-5", 12345678, "no es un rut"])
def test_f29_una_declaracion_de_otro_rut_en_el_listado_no_se_toma(rut, caplog):
    ajeno = [dict(LISTADO_UNA[0], rut=rut)]
    api, cli = _api(_proveedor_f29([FILA_DECLARADA], ajeno, DETALLE_VIGENTE),
                    urls_2_0={"f29": F29_ESTADOS, "f29_listado": F29_LISTADO, "f29_detalle": F29_DETALLE})
    with caplog.at_level(logging.WARNING, logger=REGISTRO):
        filas = api.f29(CRED, RUT_EMPRESA, [P])
    assert filas[0]["extras_sin_leer"] is True and not filas[0].get("folio")
    assert not any("detalles_declaracion" in u for u in cli.pedidos)
    assert conector_sii._AVISOS_F29["listado_otro_rut"] in caplog.text and _sin_datos(caplog.text)


@pytest.mark.parametrize("rut", ["76.086.428-5", 76086428, "76086428"])
def test_f29_el_rut_de_la_empresa_en_el_listado_se_acepta_escrito_de_varias_formas(rut):
    api, _ = _api(_proveedor_f29([FILA_DECLARADA], [dict(LISTADO_UNA[0], rut=rut)]),
                  urls_2_0={"f29": F29_ESTADOS, "f29_listado": F29_LISTADO})
    filas = api.f29(CRED, RUT_EMPRESA, [P])
    assert filas[0]["folio"] == "8107267196" and "extras_sin_leer" not in filas[0]


def test_f29_con_el_mandatario_no_se_pide():
    """obtener_estados no lleva el RUT de la empresa: con el mandatario serían los F29 de Kickoff."""
    api, cli = _api(_proveedor_f29([FILA_DECLARADA], LISTADO_UNA, DETALLE_VIGENTE),
                    urls_2_0={"f29": F29_ESTADOS, "f29_listado": F29_LISTADO, "f29_detalle": F29_DETALLE})
    assert api.f29(MANDATARIO, RUT_EMPRESA, [P]) is None and cli.pedidos == []  # None = no se toca lo guardado


ANTERIOR_CON_FOLIO = [{"periodo": "202610", "declarado": True, "estado": "Declaración sin observaciones.", "folio": "55"}]


@pytest.mark.parametrize("estados", [pytest.param([FILA_DECLARADA], id="forma_documentada"),
                                     pytest.param(ANTERIOR_CON_FOLIO, id="forma_anterior_con_folio")])
def test_f29_entrando_con_otro_rut_no_se_pide(estados, caplog):
    """Una persona autorizada que entra con su propio RUT recibiría sus propios F29: no se pide nada, venga la forma
    que venga, y lo guardado no se toca (None)."""
    persona = Credencial("clave", OTRO_RUT, "ClaveInventada2")
    api, cli = _api(_proveedor_f29(estados, LISTADO_UNA, DETALLE_VIGENTE),
                    urls_2_0={"f29": F29_ESTADOS, "f29_listado": F29_LISTADO, "f29_detalle": F29_DETALLE})
    with caplog.at_level(logging.INFO, logger=REGISTRO):
        assert api.f29(persona, RUT_EMPRESA, [P]) is None
    assert cli.pedidos == []  # ni los estados, ni el listado, ni el detalle
    assert "RUT distinto al de la empresa" in caplog.text and _sin_datos(caplog.text)
    # con el RUT de la empresa escrito de otra forma, es la empresa
    assert len(api.f29(Credencial("clave", "76.086.428-5", "ClaveInventada1"), RUT_EMPRESA, [P])) == 1


def test_f29_los_meses_que_quedaron_sin_extras_salen_marcados_y_los_completos_no():
    otra = {"periodo": 202609, "declarado": True, "estado": "Declaración con observaciones."}
    completo = _proveedor_f29([FILA_DECLARADA, otra], LISTADO_UNA, DETALLE_VIGENTE)

    def manejador(url):  # el listado de octubre responde; el de septiembre está caído
        return _Respuesta({"code": 409}, 409) if url.endswith("/listado/202609") else completo(url)

    api, _ = _api(manejador, urls_2_0={"f29": F29_ESTADOS, "f29_listado": F29_LISTADO, "f29_detalle": F29_DETALLE})
    filas = {f["periodo"]: f for f in api.f29(CRED, RUT_EMPRESA, [P, Q])}
    assert "extras_sin_leer" not in filas[202610] and filas[202610]["folio"] == "8107267196"
    assert filas[202609]["extras_sin_leer"] is True and "folio" not in filas[202609]
    # la marca es solo un aviso para quien guarda: no entra en lo que se guarda
    assert "extras_sin_leer" not in registros_sii.normalizar_f29(filas[202609])


def test_f29_una_falla_del_listado_no_borra_el_folio_ni_el_historial_ya_guardados(cuenta):
    """Con la forma documentada un mes necesita tres consultas. Si en una pasada posterior falla una de las extras,
    el estado del mes se actualiza y el folio y el historial que ya estaban guardados se quedan."""
    _, empresa_id = cuenta
    urls = {"f29": F29_ESTADOS, "f29_listado": F29_LISTADO, "f29_detalle": F29_DETALLE}

    def pasada(api):
        with sesion() as s:
            registros_sii.guardar_f29(s, empresa_id, api.f29(CRED, RUT_EMPRESA, [P]))
        with sesion() as s:
            return s.scalars(select(DeclaracionF29).where(DeclaracionF29.empresa_id == empresa_id)).one()

    primera = pasada(_api(_proveedor_f29([FILA_DECLARADA], LISTADO_UNA, DETALLE_VIGENTE), urls_2_0=urls)[0])
    assert (primera.estado, primera.folio) == ("sin_observaciones", "8107267196")
    assert primera.eventos == [{"fecha": "2026-11-20 10:00:00", "descripcion": "Datos F29 enviados."}]
    # segunda pasada: el SII ahora dice «con observaciones» y el listado está caído
    con_obs = dict(FILA_DECLARADA, estado="Declaración con observaciones.")
    caido = _Respuesta({"code": 409}, 409)
    segunda = pasada(_api(_proveedor_f29([con_obs], caido, DETALLE_VIGENTE), urls_2_0=urls)[0])
    assert segunda.estado == "con_observaciones"
    assert segunda.folio == "8107267196" and segunda.eventos == primera.eventos
    # lo mismo si lo que falla es el detalle: el folio llega del listado y el historial guardado se queda
    tercera = pasada(_api(_proveedor_f29([FILA_DECLARADA], LISTADO_UNA, caido), urls_2_0=urls)[0])
    assert (tercera.estado, tercera.folio) == ("sin_observaciones", "8107267196") and tercera.eventos == primera.eventos
    # Una respuesta que no informa el folio ni el historial conserva los últimos conocidos.
    cuarta = pasada(_api(_proveedor_f29([con_obs]), urls_2_0={"f29": F29_ESTADOS})[0])
    assert cuarta.estado == "con_observaciones" and cuarta.folio == "8107267196" and cuarta.eventos == primera.eventos


def test_f29_una_clave_rechazada_en_el_listado_no_se_tapa():
    api, _ = _api(_proveedor_f29([FILA_DECLARADA], _error(401, "#612 Contraseña incorrecta")),
                  urls_2_0={"f29": F29_ESTADOS, "f29_listado": F29_LISTADO})
    with pytest.raises(ClaveInvalida):
        api.f29(CRED, RUT_EMPRESA, [P])


def test_f29_un_folio_con_forma_rara_no_viaja_en_la_direccion():
    raro = [dict(LISTADO_UNA[0], folio="55/../otra?x=1")]
    api, cli = _api(_proveedor_f29([FILA_DECLARADA], raro, DETALLE_VIGENTE),
                    urls_2_0={"f29": F29_ESTADOS, "f29_listado": F29_LISTADO, "f29_detalle": F29_DETALLE})
    assert len(api.f29(CRED, RUT_EMPRESA, [P])) == 1
    assert not any("detalles_declaracion" in u for u in cli.pedidos)


def test_normalizar_f29_usa_el_estado_del_detalle_solo_si_el_del_mes_no_se_reconoce():
    limpio = registros_sii.normalizar_f29
    documentada = {"periodo": 202610, "estado": "Declaración sin observaciones.", "estado_detalle": "Vigente"}
    anterior = {"periodo": 202610, "estado": "Vigente", "estado_detalle": "Declaración con observaciones."}
    assert limpio(documentada)["estado"] == "sin_observaciones"
    assert limpio(anterior)["estado"] == "con_observaciones"
    assert limpio({"periodo": 202610, "estado": "Vigente", "estado_detalle": "Vigente"}) is None  # ante la duda, nada
    assert limpio({"periodo": 202610, "estado": "Vigente"}) is None


# ================================================================ variables de entorno

@pytest.fixture()
def entorno_api(monkeypatch):
    for variable in ("SII_API_URL_RESUMEN", "SII_API_URL_OBSERVADOS", "SII_API_URL_SITUACION", "SII_API_EXIGIR_PROXY",
                     "SII_API_VENTAS_SIN_ESTADO", *ConectorApi.URLS_2_0.values()):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("SII_CONECTOR", "api")
    monkeypatch.setenv("SII_API_TOKEN", "token")
    monkeypatch.setenv("SII_API_URL", DETALLE)
    return monkeypatch


def _obtener_sin_red(cli=None):
    api = conector_sii.obtener()
    api.cliente.close()  # el cliente HTTP de verdad nunca se usa
    api.cliente = cli
    return api


def test_la_direccion_del_listado_del_f29_se_lee_del_entorno_y_exige_https(entorno_api):
    entorno_api.setenv("SII_API_URL_RESUMEN", RESUMEN)
    assert _obtener_sin_red().urls_2_0 == {}
    entorno_api.setenv("SII_API_URL_F29_LISTADO", F29_LISTADO)
    assert _obtener_sin_red().urls_2_0 == {"f29_listado": F29_LISTADO}
    entorno_api.setenv("SII_API_URL_F29_LISTADO", "http://proveedor.invalid/listado/{periodo}")
    with pytest.raises(RuntimeError, match="SII_API_URL_F29_LISTADO debe usar https"):
        conector_sii.obtener()


# ================================================================ anotaciones (alertas de MiSII)

ANOTACION = {"codigo": "50", "cantidad": 1, "fecha_activacion": "2020-05-01",
             "descripcion": "Descripción y efectos de la anotación.",
             "accion": "Acción requerida para solucionar la anotación."}


def _alertas(anotaciones):
    return {"data": {"transferencias_bancarias": [], "mensajes": [], "notificaciones": [],
                     "anotaciones": anotaciones, "revisiones_a_distancia": []}}


def test_anotaciones_con_los_campos_documentados():
    api, cli = _api(lambda url: _Respuesta(_alertas([ANOTACION, dict(ANOTACION, codigo=61, fecha_activacion="2021-03-01")])),
                    urls_2_0={"alertas_misii": ALERTAS})
    limpias = [registros_sii.normalizar_anotacion(a) for a in api.anotaciones(CRED, RUT_EMPRESA)]
    assert cli.pedidos == [ALERTAS]
    assert limpias[0] == {"anotacion": "50", "cantidad": 1, "fecha_activacion": date(2020, 5, 1),
                          "descripcion": "Descripción y efectos de la anotación.",
                          "accion_requerida": "Acción requerida para solucionar la anotación."}
    assert limpias[1]["anotacion"] == "61" and limpias[1]["fecha_activacion"] == date(2021, 3, 1)  # código como número


def test_anotaciones_los_nombres_anteriores_siguen_valiendo():
    anterior = {"anotacion": "Anotación simulada", "cantidad": 2, "fecha": "2026-01-02", "efectos": "Efecto simulado",
                "accion_requerida": "Acción simulada", "codigo": "50"}
    api, _ = _api(lambda url: _Respuesta(_alertas([anterior])), urls_2_0={"alertas_misii": ALERTAS})
    assert registros_sii.normalizar_anotacion(api.anotaciones(CRED, RUT_EMPRESA)[0]) == {
        "anotacion": "Anotación simulada", "cantidad": 2, "fecha_activacion": date(2026, 1, 2),
        "descripcion": "Efecto simulado", "accion_requerida": "Acción simulada"}
    api, _ = _api(lambda url: _Respuesta(_alertas([])), urls_2_0={"alertas_misii": ALERTAS})
    assert api.anotaciones(CRED, RUT_EMPRESA) == []  # sin anotaciones vigentes: lista vacía, no None


def test_anotaciones_con_el_mandatario_no_se_piden():
    """MiSII entrega las alertas de quien entra: con el mandatario serían las de Kickoff, no las de la empresa."""
    api, cli = _api(lambda url: _Respuesta(_alertas([ANOTACION])), urls_2_0={"alertas_misii": ALERTAS})
    assert api.anotaciones(MANDATARIO, RUT_EMPRESA) is None  # None = no se toca lo guardado
    assert cli.pedidos == []


def test_anotaciones_con_una_forma_desconocida_no_borran_lo_guardado(caplog):
    api, _ = _api(lambda url: _Respuesta(_alertas([{"otro_nombre": "x", "cantidad": 1}])),
                  urls_2_0={"alertas_misii": ALERTAS})
    with caplog.at_level(logging.WARNING, logger=REGISTRO):
        assert api.anotaciones(CRED, RUT_EMPRESA) is None  # una lista vacía borraría las guardadas
    assert "no se reconoce" in caplog.text and _sin_datos(caplog.text)


@pytest.mark.parametrize("anotaciones", [
    pytest.param([ANOTACION], id="forma_documentada"), pytest.param([], id="lista_vacia"),
    pytest.param([{"anotacion": "Anotación simulada", "cantidad": 1, "fecha": "2026-01-02",
                   "accion_requerida": "Acción simulada"}], id="nombres_anteriores")])
def test_anotaciones_entrando_con_otro_rut_no_se_piden(anotaciones, caplog):
    """MiSII entrega las alertas de quien entra: una persona autorizada con su propio RUT recibiría las suyas. No se
    piden, venga la forma que venga, y lo guardado no se toca (None)."""
    persona = Credencial("clave", OTRO_RUT, "ClaveInventada2")
    api, cli = _api(lambda url: _Respuesta(_alertas(anotaciones)), urls_2_0={"alertas_misii": ALERTAS})
    with caplog.at_level(logging.INFO, logger=REGISTRO):
        assert api.anotaciones(persona, RUT_EMPRESA) is None  # None = no se toca lo guardado
    assert cli.pedidos == []
    assert "RUT distinto al de la empresa" in caplog.text and _sin_datos(caplog.text)
    # con el RUT de la empresa escrito de otra forma, es la empresa
    api, _ = _api(lambda url: _Respuesta(_alertas(anotaciones)), urls_2_0={"alertas_misii": ALERTAS})
    assert api.anotaciones(Credencial("clave", "76.086.428-5", "ClaveInventada1"), RUT_EMPRESA) is not None


# ================================================================ datos del contribuyente (MiSII)

def _datos_documentados(**contribuyente):
    return {"data": {
        "datos": {"codigoError": 0, "descripcionError": None, "sysdate": "2026-11-24 10:00:00.0",
                  "contribuyente": {"rut": 76086428, "dv": "5", "razonSocial": "Empresa Simulada SpA",
                                    "fechaConstitucion": "2015-03-10 00:00:00.0",
                                    "fechaInicioActividades": "2019-05-02 00:00:00.0", **contribuyente},
                  "direcciones": [{"codigo": 1, "tipoDomicilioDescripcion": "DOMICILIO", "calle": "CALLE SIMULADA",
                                   "numero": "123", "bloque": None, "departamento": "45", "villaPoblacion": "",
                                   "comunaDescripcion": "PROVIDENCIA", "ciudad": "SANTIAGO",
                                   "fechaModiRegistro": "2024-01-15"}],
                  "atributos": [{"atrCodigo": "1", "descAtrCodigo": "Atributo simulado", "fechaInicio": "02-05-2019",
                                 "fechaTermino": None, "eliminado": None}],
                  "representantes": [], "socios": [], "timbrajes": []},
        "actividades_economicas": [{"codigoError": 0, "descripcionError": None, "codigo": "1111111",
                                    "descripcion": "ACTIVIDAD ECONOMICA GLOSA", "categoriaTributaria": "2",
                                    "afectoIva": "N", "fechaInicio": "02-05-2000"}]},
        "metadata": {"timestamp": "2026-11-24T10:00:00-03:00"}}


def _contribuyente(cuerpo, cred=CRED):
    api, cli = _api(lambda url: _Respuesta(cuerpo), urls_2_0={"contribuyente": DATOS})
    return api.contribuyente(cred, RUT_EMPRESA), cli


def test_contribuyente_con_la_forma_documentada():
    crudo, cli = _contribuyente(_datos_documentados())
    assert cli.pedidos == [DATOS]
    assert registros_sii.normalizar_contribuyente(crudo) == {
        "razon_social": "Empresa Simulada SpA", "regimen": None, "categoria_tributaria": None,
        "fecha_constitucion": date(2015, 3, 10), "inicio_actividades": date(2019, 5, 2),
        "actividades": [{"codigo": "1111111", "descripcion": "ACTIVIDAD ECONOMICA GLOSA", "categoria": "2",
                         "afecta_iva": False, "desde": "2000-05-02"}],
        # la dirección se arma con las partes que traen valor; la fecha de modificación no se usa como «desde»
        "sucursales": [{"codigo": "1", "tipo": "DOMICILIO", "direccion": "CALLE SIMULADA 123 45 PROVIDENCIA SANTIAGO"}],
        "caracteristicas": [{"descripcion": "Atributo simulado", "desde": "2019-05-02"}]}


def test_contribuyente_la_forma_anterior_sigue_igual_y_un_false_no_se_pierde():
    anterior = {"data": {
        "contribuyente": {"razon_social": "Empresa Simulada SpA", "regimen": "Pro Pyme General",
                          "fecha_constitucion": "2015-03-10", "inicio_actividades": "2019-05-02"},
        "actividades_economicas": [{"codigo": "479100", "glosa": "Actividad simulada", "categoria": "1",
                                    "afecta_iva": False, "afectoIva": "S", "desde": "2019-05-02"}],
        "direcciones": [{"codigo": "1", "tipo": "Casa matriz", "direccion": "Calle Simulada 123", "calle": "OTRA",
                         "desde": "2019-05-02"}],
        "atributos": [{"descripcion": "Atributo simulado", "fecha": "2020-01-01"}]}}
    d = registros_sii.normalizar_contribuyente(_contribuyente(anterior)[0])
    assert d["razon_social"] == "Empresa Simulada SpA" and d["regimen"] == "Pro Pyme General"
    assert d["fecha_constitucion"] == date(2015, 3, 10) and d["inicio_actividades"] == date(2019, 5, 2)
    assert d["actividades"] == [{"codigo": "479100", "descripcion": "Actividad simulada", "categoria": "1",
                                 "afecta_iva": False, "desde": "2019-05-02"}]
    assert d["sucursales"] == [{"codigo": "1", "tipo": "Casa matriz", "direccion": "Calle Simulada 123",
                                "desde": "2019-05-02"}]
    assert d["caracteristicas"] == [{"descripcion": "Atributo simulado", "desde": "2020-01-01"}]


@pytest.mark.parametrize("rut,dv", [(76086428, "5"), ("76086428", "5"), ("76.086.428", "5"), ("76086428-5", "5")])
def test_contribuyente_acepta_el_rut_de_la_empresa_escrito_de_varias_formas(rut, dv):
    crudo, _ = _contribuyente(_datos_documentados(rut=rut, dv=dv))
    assert crudo["razon_social"] == "Empresa Simulada SpA"


@pytest.mark.parametrize("rut,dv", [(12345678, "5"), ("12.345.678", "5"), (76086428, "K"), ("no es un rut", "5")])
def test_contribuyente_de_otro_rut_no_se_guarda(rut, dv, caplog):
    """MiSII entrega los datos de quien entra. Si la respuesta dice que son de otro RUT, no van bajo la empresa."""
    with caplog.at_level(logging.WARNING, logger=REGISTRO):
        crudo, _ = _contribuyente(_datos_documentados(rut=rut, dv=dv))
    assert crudo is None  # None = no se guarda ni se toca nada
    assert "no es del RUT de la empresa" in caplog.text and _sin_datos(caplog.text) and "Simulada" not in caplog.text


def test_contribuyente_con_el_mandatario_no_se_pide():
    crudo, cli = _contribuyente(_datos_documentados(), cred=MANDATARIO)
    assert crudo is None and cli.pedidos == []


def _sin_dv(**contribuyente):
    cuerpo = _datos_documentados(razonSocial="Otra Persona Simulada")
    c = cuerpo["data"]["datos"]["contribuyente"]
    c.pop("dv")
    c.update(contribuyente)
    return cuerpo


@pytest.mark.parametrize("cuerpo", [
    pytest.param(_sin_dv(rut="12345678-5"), id="rut_con_digito_pegado"),
    pytest.param(_sin_dv(rut=12345678), id="rut_sin_digito"),
    pytest.param(_sin_dv(rut=12345678, dv=None), id="digito_null"),
    pytest.param(_sin_dv(rut="no es un rut"), id="rut_ilegible"),
])
def test_contribuyente_de_otro_rut_no_se_guarda_aunque_falte_el_digito(cuerpo):
    crudo, _ = _contribuyente(cuerpo)
    assert crudo is None


@pytest.mark.parametrize("rut", ["76086428-5", 76086428, "76.086.428"])
def test_contribuyente_de_la_empresa_sin_digito_aparte_se_acepta(rut):
    crudo, _ = _contribuyente(_sin_dv(rut=rut, razonSocial="Empresa Simulada SpA"))
    assert crudo["razon_social"] == "Empresa Simulada SpA"


def test_contribuyente_entrando_con_otro_rut_no_se_pide():
    """MiSII entrega los datos de quien entra, y pueden venir sin RUT o con otro nombre: no se piden."""
    persona = Credencial("clave", OTRO_RUT, "ClaveInventada2")
    sin_rut = _datos_documentados()
    sin_rut["data"]["datos"]["contribuyente"] = {"rutContribuyente": OTRO_RUT, "razonSocial": "Otra Persona Simulada"}
    crudo, cli = _contribuyente(sin_rut, cred=persona)
    assert crudo is None and cli.pedidos == []


# ================================================================ resumen: dónde llega (o no) el factor

FILA_RESUMEN = {"rsmnTipoDocInteger": 33, "rsmnLink": True, "rsmnTotDoc": 1, "rsmnMntExe": 0, "rsmnMntNeto": 1000000,
                "rsmnMntIVA": 100000, "rsmnIVAUsoComun": 90000, "rsmnMntIVANoRec": 0, "rsmnMntTotal": 1190000}
COMPRA_USO_COMUN = {"detTipoDoc": None, "detRutDoc": 12345678, "detDvDoc": "5", "detRznSoc": "Proveedor Simulado Ltda",
                    "detNroDoc": 900, "detFchDoc": "05/10/2026", "detMntExe": 0, "detMntNeto": 1000000,
                    "detMntIVA": 100000, "detIVAUsoComun": 90000, "detMntTotal": 1190000}
ESTADO_OK = {"codRespuesta": 0, "msgeRespuesta": None, "codError": None}
MARCA = {"timestamp": "2026-09-24T18:41:50-03:00"}


def _con_resumen(resumen):
    api, _ = _api(lambda url: _Respuesta(resumen if "/resumen/" in url else {"data": [COMPRA_USO_COMUN]}),
                  url_resumen=RESUMEN)
    return api


def _credito(api):
    return rcv.leer(api.descargar(CRED, RUT_EMPRESA, P, "compras"))[1][0].iva


@pytest.mark.parametrize("resumen", [
    pytest.param({"data": {"respEstado": ESTADO_OK, "data": [FILA_RESUMEN]}, "metadata": MARCA}, id="documentada_envuelta"),
    pytest.param({"data": [FILA_RESUMEN]}, id="lista_directa"),
    pytest.param({"data": {"respEstado": ESTADO_OK, "data": [FILA_RESUMEN], "dataCabecera": None}}, id="cabecera_null"),
])
def test_resumen_sin_factor_no_falla_y_el_uso_comun_no_se_suma(resumen, caplog):
    api = _con_resumen(resumen)
    with caplog.at_level(logging.WARNING, logger=REGISTRO):
        assert _credito(api) == 100_000  # mejor un crédito de menos que uno de más
    assert api.resumen_rcv(CRED, RUT_EMPRESA, P)["dcvFctProp"] is None
    # queda dicho en el registro, sin montos, para explicar la diferencia con el SII
    assert "sin factor de proporcionalidad" in caplog.text and "90000" not in caplog.text and _sin_datos(caplog.text)


@pytest.mark.parametrize("resumen", [
    pytest.param({"data": {"respEstado": ESTADO_OK, "data": [FILA_RESUMEN], "dataCabecera": {"dcvFctProp": " 0,6000"}},
                  "metadata": MARCA}, id="cabecera_dentro_de_data"),
    pytest.param({"data": [FILA_RESUMEN], "dataCabecera": {"dcvFctProp": " 0,6000"}}, id="cabecera_en_la_raiz"),
    pytest.param({"data": {"respEstado": ESTADO_OK, "data": [FILA_RESUMEN], "dataCabecera": {"dcvFctProp": "0,1"}},
                  "dataCabecera": {"dcvFctProp": " 0,6000"}}, id="si_viene_en_los_dos_manda_la_raiz"),
])
def test_resumen_con_factor_en_la_raiz_o_dentro_de_data(resumen, caplog):
    api = _con_resumen(resumen)
    with caplog.at_level(logging.WARNING, logger=REGISTRO):
        assert _credito(api) == 154_000  # 100.000 + 90.000 x 0,6
    assert api.resumen_rcv(CRED, RUT_EMPRESA, P)["dcvFctProp"] == " 0,6000"
    assert "sin factor" not in caplog.text


@pytest.mark.parametrize("cabecera", [[], "incorrecta", 1])
def test_resumen_con_cabecera_envuelta_invalida_se_rechaza_como_la_de_la_raiz(cabecera):
    api = _con_resumen({"data": {"respEstado": ESTADO_OK, "data": [FILA_RESUMEN], "dataCabecera": cabecera}})
    with pytest.raises(SiiNoDisponible, match="cabecera"):
        api.descargar(CRED, RUT_EMPRESA, P, "compras")


# ================================================================ ventas no lleva estado en la dirección

VENTA = {"detTipoDoc": None, "detNroDoc": 1, "detRutDoc": 12345678, "detDvDoc": "5", "detRznSoc": "Cliente Simulado",
         "detFchDoc": "01/10/2026", "detMntExe": 0, "detMntNeto": 100, "detMntIVA": 19, "detMntTotal": 119}
FILA_VENTA = {"rsmnTipoDocInteger": 33, "rsmnLink": True, "rsmnTotDoc": 1, "rsmnMntExe": 0, "rsmnMntNeto": 100,
              "rsmnMntIVA": 19, "rsmnMntTotal": 119}


def test_ventas_sin_estado_rige_por_omision_en_resumen_y_detalle(entorno_api):
    entorno_api.setenv("SII_API_URL_RESUMEN", RESUMEN)
    detalle = {"data": {"respEstado": ESTADO_OK, "data": [VENTA]}, "metadata": MARCA}
    resumen = {"data": {"respEstado": ESTADO_OK, "data": [FILA_VENTA]}, "metadata": MARCA}
    rutas = {  # solo las direcciones documentadas responden; cualquier otra, 404
        BASE + "/rcv/ventas/resumen/76086428-5/202610?formato=json": resumen,
        BASE + "/rcv/ventas/detalle/76086428-5/202610/33?formato=json&tipo=rcv": detalle,
        BASE + "/rcv/compras/resumen/76086428-5/202610/REGISTRO?formato=json": resumen,
        BASE + "/rcv/compras/detalle/76086428-5/202610/33/REGISTRO?formato=json&tipo=rcv": detalle}
    cli = _Cliente(lambda url: _Respuesta(rutas[url]) if url in rutas else _Respuesta({}, 404))
    api = _obtener_sin_red(cli)  # la variable SII_API_VENTAS_SIN_ESTADO no está definida
    assert api.descargar(CRED, RUT_EMPRESA, P, "ventas") and api.descargar(CRED, RUT_EMPRESA, P, "compras")
    assert cli.pedidos == list(rutas)
    # con la variable vacía o en 1 es lo mismo; solo el 0 vuelve a la forma anterior (ventas con estado)
    for valor, sin_estado in (("", True), ("1", True), ("0", False)):
        entorno_api.setenv("SII_API_VENTAS_SIN_ESTADO", valor)
        assert _obtener_sin_red().ventas_sin_estado is sin_estado
    api = _obtener_sin_red(cli)
    with pytest.raises(SiiNoDisponible, match="HTTP 404"):
        api.descargar(CRED, RUT_EMPRESA, P, "ventas")
    assert cli.pedidos[-1] == BASE + "/rcv/ventas/resumen/76086428-5/202610/REGISTRO?formato=json"


@pytest.mark.parametrize("cola", ["", "?formato=json&tipo=rcv"])
def test_ventas_sin_estado_quita_tambien_un_registro_escrito_a_mano(cola):
    url = BASE + "/rcv/{libro}/detalle/{rut}/{periodo}/{tipo}/REGISTRO" + cola
    api, cli = _api(lambda u: _Respuesta({"data": [VENTA]}), url=url, ventas_sin_estado=True)
    api.descargar(CRED, RUT_EMPRESA, P, "ventas")
    assert cli.pedidos[-1] == BASE + "/rcv/ventas/detalle/76086428-5/202610/33" + cola
    api.descargar(CRED, RUT_EMPRESA, P, "compras")
    assert cli.pedidos[-1] == BASE + "/rcv/compras/detalle/76086428-5/202610/33/REGISTRO" + cola
    # sin la opción (como parte el constructor) nada cambia: ventas conserva el estado
    api, cli = _api(lambda u: _Respuesta({"data": [VENTA]}), url=url)
    api.descargar(CRED, RUT_EMPRESA, P, "ventas")
    assert cli.pedidos[-1] == BASE + "/rcv/ventas/detalle/76086428-5/202610/33/REGISTRO" + cola


def _fila_venta_documentada(tipo, nombre, documentos, neto, iva, total):
    """Una fila del resumen de ventas con los campos del ejemplo público, tal cual: sin `rsmnLink`."""
    return {"dcvCodigo": 1, "dcvNombreTipoDoc": nombre, "dcvTipoIngresoDoc": "ELE", "rsmnCodigo": 1, "rsmnMntExe": 0,
            "rsmnMntNeto": neto, "rsmnMntIVA": iva, "rsmnMntTotal": total, "rsmnTotDoc": documentos,
            "rsmnTipoDocInteger": tipo}


RESUMEN_VENTAS_DOCUMENTADO = [_fila_venta_documentada(33, "Factura Electronica", 1, 100, 19, 119),
                              _fila_venta_documentada(39, "Boleta Electronica", 25, 10000, 1900, 11900)]


def test_resumen_de_ventas_sin_rsmnlink_arma_el_libro_con_facturas_y_boletas(caplog):
    """El ejemplo público del resumen de ventas no trae `rsmnLink`. Sin él, las boletas van como total del mes y las
    facturas se piden con su detalle (antes el libro de ventas completo se rechazaba)."""
    resumen = {"data": {"respEstado": ESTADO_OK, "data": RESUMEN_VENTAS_DOCUMENTADO}, "metadata": MARCA}
    detalle = {"data": {"respEstado": ESTADO_OK, "data": [VENTA]}, "metadata": MARCA}
    api, cli = _api(lambda url: _Respuesta(resumen if "/resumen/" in url else detalle), url_resumen=RESUMEN,
                    ventas_sin_estado=True)
    with caplog.at_level(logging.WARNING, logger=REGISTRO):
        libro, lineas = rcv.leer(api.descargar(CRED, RUT_EMPRESA, P, "ventas"))
    assert libro == "ventas"
    assert [(x.tipo_dte, x.folio, x.iva) for x in lineas] == [(33, "1", 19), (39, conector_sii.FOLIO_TOTAL, 1900)]
    assert [u for u in cli.pedidos if "/detalle/" in u] == [BASE + "/rcv/ventas/detalle/76086428-5/202610/33?formato=json&tipo=rcv"]
    assert "sin «rsmnLink»" in caplog.text and _sin_datos(caplog.text)


@pytest.mark.parametrize("filas", [
    pytest.param([dict(RESUMEN_VENTAS_DOCUMENTADO[0], rsmnLink=True), RESUMEN_VENTAS_DOCUMENTADO[1]], id="unas_si_otras_no"),
    pytest.param([dict(f, rsmnLink=None) for f in RESUMEN_VENTAS_DOCUMENTADO], id="link_null"),
    pytest.param([dict(f, rsmnLink="si") for f in RESUMEN_VENTAS_DOCUMENTADO], id="link_texto"),
])
def test_resumen_con_rsmnlink_a_medias_o_ilegible_se_sigue_rechazando(filas):
    api, cli = _api(lambda url: _Respuesta({"data": filas}), url_resumen=RESUMEN, ventas_sin_estado=True)
    with pytest.raises(SiiNoDisponible, match="indicador de detalle"):
        api.descargar(CRED, RUT_EMPRESA, P, "ventas")
    assert not any("/detalle/" in u for u in cli.pedidos)  # un resumen inválido no se usa para pedir el detalle


def test_resumen_sin_rsmnlink_que_no_calza_con_el_detalle_rechaza_el_libro():
    """Si la suposición falla (el proveedor no tiene detalle por documento para un tipo), la cantidad no coincide y el
    libro completo se rechaza: nunca se arma a medias."""
    resumen = {"data": [_fila_venta_documentada(33, "Factura Electronica", 2, 200, 38, 238)]}
    api, _ = _api(lambda url: _Respuesta(resumen if "/resumen/" in url else {"data": [VENTA]}), url_resumen=RESUMEN,
                  ventas_sin_estado=True)
    with pytest.raises(SiiNoDisponible, match="no coincide"):
        api.descargar(CRED, RUT_EMPRESA, P, "ventas")


# ================================================================ detalle sin «tipo=rcv»: la forma «rcv_csv»

def _csv(dte, folio, neto, iva, total, **extra):
    """Una fila con la forma «rcv_csv» de la documentación: otros nombres, todo como texto, RUT con su dígito."""
    return {"dte": dte, "tipo_transaccion": "Del Giro", "rut": OTRO_RUT, "razon_social": "PROVEEDOR SIMULADO SPA",
            "folio": folio, "fecha": "2026-10-23", "fecha_recepcion": "2026-10-23 11:37:20", "fecha_acuse": None,
            "exento": "0", "neto": neto, "iva": iva, "iva_no_recuperable_monto": "", "iva_no_recuperable_codigo": "",
            "total": total, "monto_activo_fijo": "", "monto_iva_activo_fijo": "", "iva_uso_comun": "",
            "impuesto_sin_credito": "", "iva_no_retenido": "0", "impuesto_adicional": [], **extra}


MES_CSV = [_csv("33", "123", "10000", "1900", "11900"), _csv("61", "7", "1000", "190", "1190")]
SIN_PARAMETROS = BASE + "/rcv/{libro}/detalle/{rut}/{periodo}/{tipo}/{estado}"


def test_detalle_rcv_csv_arma_el_libro_y_no_toca_los_campos_2_0(caplog):
    # cada respuesta trae TODOS los tipos del mes, aunque se pida uno
    api, cli = _api(lambda url: _Respuesta({"data": MES_CSV, "metadata": MARCA}), url=SIN_PARAMETROS,
                    tipos={"compras": (33, 61), "ventas": ()})
    with caplog.at_level(logging.WARNING, logger=REGISTRO):
        libro, lineas = rcv.leer(api.descargar(CRED, RUT_EMPRESA, P, "compras"))
    assert libro == "compras" and len(cli.pedidos) == 2
    assert [(x.tipo_dte, x.folio, x.rut, x.neto, x.iva, x.total) for x in lineas] == [
        (33, "123", OTRO_RUT, 10000, 1900, 11900), (61, "7", OTRO_RUT, -1000, -190, -1190)]
    assert lineas[0].fecha == date(2026, 10, 23) and lineas[0].razon_social == "PROVEEDOR SIMULADO SPA"
    # esta forma trae menos campos: no se entrega a la base 2.0 (no pisa lo guardado) y queda un aviso sin datos
    assert api.detalle_rcv(CRED, RUT_EMPRESA, P, "compras") is None
    assert "rcv_csv" in caplog.text and "formato=json&tipo=rcv" in caplog.text and _sin_datos(caplog.text)


def test_detalle_rcv_csv_calza_con_la_cantidad_del_resumen_despues_de_filtrar_el_tipo():
    def con_cantidades(n33, n61):
        filas = [dict(FILA_VENTA, rsmnTotDoc=n33, rsmnMntNeto=10000, rsmnMntIVA=1900, rsmnMntTotal=11900),
                 dict(FILA_VENTA, rsmnTipoDocInteger=61, rsmnTotDoc=n61, rsmnMntNeto=1000, rsmnMntIVA=190,
                      rsmnMntTotal=1190)]
        return _api(lambda url: _Respuesta({"data": filas if "/resumen/" in url else MES_CSV}), url=SIN_PARAMETROS,
                    url_resumen=RESUMEN)[0]

    _, lineas = rcv.leer(con_cantidades(1, 1).descargar(CRED, RUT_EMPRESA, P, "compras"))
    assert [(x.tipo_dte, x.folio) for x in lineas] == [(33, "123"), (61, "7")]
    with pytest.raises(SiiNoDisponible, match="no coincide"):
        con_cantidades(2, 1).descargar(CRED, RUT_EMPRESA, P, "compras")


@pytest.mark.parametrize("cambio", [{"neto": ""}, {"total": None}, {"iva": "1900,5"}, {"dte": "factura"}, {"folio": ""},
                                    {"iva_uso_comun": "mucho"}])
def test_detalle_rcv_csv_con_un_valor_ilegible_rechaza_el_libro_completo(cambio):
    """Mismo rigor que con la forma det*: no se inventan ceros ni se arma un libro a medias."""
    filas = [_csv("33", "123", "10000", "1900", "11900"), dict(_csv("33", "124", "10000", "1900", "11900"), **cambio)]
    api, _ = _api(lambda url: _Respuesta({"data": filas}), url=SIN_PARAMETROS)
    with pytest.raises(SiiNoDisponible):
        api.descargar(CRED, RUT_EMPRESA, P, "compras")
    assert api.detalle_rcv(CRED, RUT_EMPRESA, P, "compras") is None


def test_detalle_rcv_csv_suma_el_uso_comun_cuando_hay_factor():
    resumen = {"data": [dict(FILA_RESUMEN, rsmnMntNeto=10000, rsmnMntIVA=900, rsmnIVAUsoComun=1000, rsmnMntTotal=11900)],
               "dataCabecera": {"dcvFctProp": " 0,5000"}}
    fila = _csv("33", "123", "10000", "900", "11900", iva_uso_comun="1000")
    api, _ = _api(lambda url: _Respuesta(resumen if "/resumen/" in url else {"data": [fila]}), url=SIN_PARAMETROS,
                  url_resumen=RESUMEN)
    assert _credito(api) == 900 + 500


def test_una_vista_fuera_del_registro_con_forma_rcv_csv_no_toca_lo_guardado(caplog):
    resumen = {"data": [dict(FILA_VENTA)]}
    api, _ = _api(lambda url: _Respuesta(resumen if "/resumen/" in url else {"data": [MES_CSV[0]]}), url=SIN_PARAMETROS,
                  url_resumen=RESUMEN)
    with caplog.at_level(logging.WARNING, logger=REGISTRO):
        assert api.detalle_rcv(CRED, RUT_EMPRESA, P, "compras", "PENDIENTE") is None  # None = no se toca lo guardado
    assert "rcv_csv" in caplog.text and _sin_datos(caplog.text)
    # con los nombres det* la vista se entrega como siempre, con el tipo consultado donde el SII lo trae en null
    # (revisión de Codex de lo integrado, hallazgo 4)
    api, _ = _api(lambda url: _Respuesta(resumen if "/resumen/" in url else {"data": [VENTA]}), url_resumen=RESUMEN)
    assert api.detalle_rcv(CRED, RUT_EMPRESA, P, "compras", "PENDIENTE") == [
        {**VENTA, "detTipoDoc": FILA_VENTA["rsmnTipoDocInteger"]}]


def test_el_detalle_con_nombres_det_se_sigue_entregando_a_la_base_2_0():
    api, _ = _api(lambda url: _Respuesta({"data": {"respEstado": ESTADO_OK, "data": [VENTA]}}))
    assert api.descargar(CRED, RUT_EMPRESA, P, "ventas")
    assert api.detalle_rcv(CRED, RUT_EMPRESA, P, "ventas")[0]["detNroDoc"] == 1


# ================================================================ qué significan de verdad el 401 y el 402

SESION_1 = "Se debe volver a autenticar al usuario, problema con la sesión del SII (HTTP200)."
SESION_2 = "El SII está solicitando volver a autenticar al usuario (HTTP200)."
CLAVE_MALA = ("En la respuesta del SII se obtuvo el código de error #612. Descripción del error oficial del SII: "
              "Contraseña incorrecta.")
CON_CABECERA = {"X-Auth-Session-Problem": "1"}


@pytest.mark.parametrize("ascii_puro", [False, True])  # el JSON puede llegar con tildes o con las tildes escapadas
@pytest.mark.parametrize("detalle,cabeceras,error,motivo", [
    # no son problemas de la persona: «SII no disponible» (la empresa queda en error y se reintenta en la próxima
    # pasada que la incluya)
    (SESION_1, CON_CABECERA, SiiNoDisponible, "sesión del SII caída"),
    (SESION_1, {}, SiiNoDisponible, "sesión del SII caída"),  # la cabecera «puede venir», no siempre
    (SESION_2, {}, SiiNoDisponible, "sesión del SII caída"),
    (SESION_1.replace("HTTP200", "HTTP302"), {}, SiiNoDisponible, "sesión del SII caída"),
    ("Otro texto del proveedor", CON_CABECERA, SiiNoDisponible, "sesión del SII caída"),
    ("Token de conexión inválido", {}, SiiNoDisponible, "token o conexión del proveedor"),
    ("La conexión está inactiva", {}, SiiNoDisponible, "token o conexión del proveedor"),
    ("El usuario propietario de esta conexión está inactivo", {}, SiiNoDisponible, "token o conexión del proveedor"),
    ("Las credenciales de autenticación no se proveyeron", {}, SiiNoDisponible, "token o conexión del proveedor"),
    # la clave manda: nunca se reintenta, aunque venga la cabecera de sesión
    (CLAVE_MALA, {}, ClaveInvalida, None),
    ("#612 Contraseña incorrecta", CON_CABECERA, ClaveInvalida, None),
    ("Contraseña incorrecta", {}, ClaveInvalida, None),
    ("Clave incorrecta", {}, ClaveInvalida, None),  # forma anterior: igual que antes
    ("Credenciales inválidas", {}, ClaveInvalida, None),  # forma anterior: igual que antes
    # «credenciales» es la clave aunque venga con una señal de sesión o de conexión: no se reintenta cada 15 minutos
    ("Credenciales del SII incorrectas", CON_CABECERA, ClaveInvalida, None),
    ("Credenciales inválidas", CON_CABECERA, ClaveInvalida, None),
    ("Credenciales incorrectas, se debe volver a autenticar", {}, ClaveInvalida, None),
    ("Las credenciales del SII son incorrectas; la conexión queda inactiva", {}, ClaveInvalida, None),
    # sin señal conocida: igual que antes
    ("No autorizado para este contribuyente", {}, SinPermiso, None),
    ("Este recurso requiere certificado digital", {}, SinPermiso, None),
])
def test_401_distingue_clave_sesion_y_conexion_del_proveedor(detalle, cabeceras, error, motivo, ascii_puro):
    api, cli = _api(lambda url: _error(401, detalle, ascii_puro, cabeceras))
    with pytest.raises(conector_sii.ErrorSII) as x:
        api.descargar(CRED, RUT_EMPRESA, P, "compras")
    assert type(x.value) is error
    assert detalle not in str(x.value)  # el texto del proveedor nunca se copia
    if motivo:
        assert str(x.value) == "HTTP 401: " + motivo
    # solo la sesión caída se repite, una vez y con auth_cache=0; lo demás no se repite nunca
    if motivo == "sesión del SII caída":
        assert len(cli.pedidos) == 2 and cli.pedidos[1] == cli.pedidos[0] + "&auth_cache=0"
    else:
        assert len(cli.pedidos) == 1 and "auth_cache" not in cli.pedidos[0]


@pytest.mark.parametrize("detalle,error", [
    ("Token de conexión inválido", SinPermiso),  # los casos nuevos están documentados solo para el 401
    ("No autorizado para este contribuyente", SinPermiso), ("Clave incorrecta", ClaveInvalida),
    ("Credenciales inválidas", ClaveInvalida),
    ("Las credenciales de autenticación no se proveyeron", ClaveInvalida)])  # la excepción del token es solo del 401
def test_403_se_clasifica_igual_que_antes(detalle, error):
    api, _ = _api(lambda url: _error(403, detalle, cabeceras=CON_CABECERA))
    with pytest.raises(conector_sii.ErrorSII) as x:
        api.descargar(CRED, RUT_EMPRESA, P, "compras")
    assert type(x.value) is error


def test_401_del_token_queda_en_el_registro_sin_datos(caplog):
    api, _ = _api(lambda url: _error(401, "Token de conexión inválido"))
    with caplog.at_level(logging.WARNING, logger=REGISTRO), pytest.raises(SiiNoDisponible):
        api.descargar(CRED, RUT_EMPRESA, P, "compras")
    assert "token o conexión del proveedor" in caplog.text and "Token de conexión inválido" not in caplog.text
    assert _sin_datos(caplog.text)


# ---------------------------------------------------------------- sesión del SII caída: un solo auth_cache=0

COMPRA = {"detTipoDoc": None, "detNroDoc": 1, "detRutDoc": 12345678, "detDvDoc": "5", "detRznSoc": "Proveedor Simulado",
          "detFchDoc": "01/10/2026", "detMntExe": 0, "detMntNeto": 100, "detMntIVA": 19, "detMntTotal": 119}


def test_sesion_caida_se_repara_repitiendo_la_consulta_una_vez_con_auth_cache_0(caplog):
    """El proveedor documenta que la sesión caída se repara pidiendo esa consulta con `auth_cache=0`."""
    def manejador(url):
        if "auth_cache=0" in url:
            return _Respuesta({"data": {"respEstado": ESTADO_OK, "data": [COMPRA]}})
        return _error(401, SESION_1, cabeceras=CON_CABECERA)

    api, cli = _api(manejador)
    with caplog.at_level(logging.WARNING, logger=REGISTRO):
        assert rcv.leer(api.descargar(CRED, RUT_EMPRESA, P, "compras"))[0] == "compras"
    primera = BASE + "/rcv/compras/detalle/76086428-5/202610/33/REGISTRO?formato=json&tipo=rcv"
    assert cli.pedidos == [primera, primera + "&auth_cache=0"]  # la misma consulta, una sola vez más
    assert "se repite la consulta una vez con auth_cache=0" in caplog.text and _sin_datos(caplog.text)


def test_sesion_que_sigue_caida_no_se_repite_mas(caplog):
    api, cli = _api(lambda url: _error(401, SESION_2))
    with caplog.at_level(logging.WARNING, logger=REGISTRO), pytest.raises(SiiNoDisponible) as x:
        api.descargar(CRED, RUT_EMPRESA, P, "compras")
    assert str(x.value) == "HTTP 401: sesión del SII caída" and not isinstance(x.value, conector_sii.ProveedorSinCupo)
    assert len(cli.pedidos) == 2 and cli.pedidos[1].endswith("&auth_cache=0")
    # si el ingreso nuevo tampoco sirvió, con esa persona no se fuerza otro en lo que queda del proceso: la consulta
    # siguiente se envía una vez y, como vuelve con la sesión caída, sale sin repetirse
    with pytest.raises(SiiNoDisponible, match="sesión del SII caída"):
        api.descargar(CRED, RUT_EMPRESA, P, "compras")
    assert len(cli.pedidos) == 3 and "auth_cache" not in cli.pedidos[2]
    assert "esta consulta no se repite más" in caplog.text
    assert _sin_datos(caplog.text) and SESION_2 not in caplog.text
    # otra persona (otra sesión del SII) sí tiene su único reintento
    with pytest.raises(SiiNoDisponible):
        api.descargar(MANDATARIO, RUT_EMPRESA, P, "compras")
    assert len(cli.pedidos) == 5 and cli.pedidos[4].endswith("&auth_cache=0")


@pytest.mark.parametrize("segunda,error", [
    pytest.param(lambda: _error(401, CLAVE_MALA), ClaveInvalida, id="clave_rechazada"),
    pytest.param(lambda: _error(401, "Token de conexión inválido"), SiiNoDisponible, id="token"),
    pytest.param(lambda: _error(402, "Créditos insuficientes para realizar la consulta."), conector_sii.ProveedorSinCupo,
                 id="sin_creditos"),
])
def test_el_reintento_con_auth_cache_0_se_lee_como_cualquier_respuesta(segunda, error):
    """Si al repetir con auth_cache=0 llega otra cosa, se lee igual que siempre y no hay un tercer intento."""
    api, cli = _api(lambda url: segunda() if "auth_cache=0" in url else _error(401, SESION_1, cabeceras=CON_CABECERA))
    with pytest.raises(error):
        api.descargar(CRED, RUT_EMPRESA, P, "compras")
    assert len(cli.pedidos) == 2
    assert api._seguidos_402_429 == (1 if error is conector_sii.ProveedorSinCupo else 0)  # el 402 cuenta para el freno


@pytest.mark.parametrize("sin_respuesta", [False, True], ids=["http_503", "timeout"])
def test_una_reparacion_no_confirmada_no_vuelve_a_forzar_el_ingreso(sin_respuesta, caplog):
    import httpx

    def manejador(url):
        if "auth_cache=0" in url:
            if sin_respuesta:
                raise httpx.ReadTimeout(f"Consulta interrumpida en {url}")
            return _error(503, "Proveedor temporalmente no disponible")
        return _error(401, SESION_1, cabeceras=CON_CABECERA)

    api, cli = _api(manejador)
    with pytest.raises(SiiNoDisponible) as primera:
        api._pedir(CRED, RUT_EMPRESA, P, "compras", 33)
    assert str(primera.value) == ("ReadTimeout" if sin_respuesta else "HTTP 503")
    with pytest.raises(SiiNoDisponible, match="HTTP 401: sesión del SII caída"):
        api._pedir(CRED, RUT_EMPRESA, P, "compras", 33)
    assert len(cli.pedidos) == 3
    assert sum("auth_cache=0" in url for url in cli.pedidos) == 1
    assert _sin_datos(caplog.text)


@pytest.mark.parametrize("url,esperada", [
    ("https://proveedor.invalid/f29/obtener_estados", "https://proveedor.invalid/f29/obtener_estados?auth_cache=0"),
    ("https://proveedor.invalid/rcv?formato=json&tipo=rcv",
     "https://proveedor.invalid/rcv?formato=json&tipo=rcv&auth_cache=0"),
    ("https://proveedor.invalid/rcv?auth_cache=1&formato=json", "https://proveedor.invalid/rcv?formato=json&auth_cache=0"),
    ("https://proveedor.invalid/rcv?formato=json&auth_cache=1", "https://proveedor.invalid/rcv?formato=json&auth_cache=0"),
])
def test_auth_cache_0_se_agrega_a_la_direccion_sin_duplicarse(url, esperada):
    assert conector_sii._con_auth_cache_0(url) == esperada


def test_las_lecturas_2_0_tambien_tienen_su_unico_reintento():
    respuestas = iter([_error(401, SESION_1), _Respuesta({"data": [FILA_DECLARADA]})])
    api, cli = _api(lambda url: next(respuestas), urls_2_0={"f29": F29_ESTADOS})
    assert len(api.f29(CRED, RUT_EMPRESA, [P])) == 1
    assert cli.pedidos == [F29_ESTADOS, F29_ESTADOS + "?auth_cache=0"]


@pytest.mark.parametrize("se_arregla", [False, True], ids=["sigue_caida", "se_arregla"])
def test_con_varios_hilos_una_sola_consulta_fuerza_el_ingreso_nuevo_de_la_persona(se_arregla, caplog):
    """La sincronización comparte el conector entre varios hilos (SII_PARALELO) y el Mandatario Digital es la misma
    persona para todas las empresas. Si su sesión cae, los cuatro hilos reciben el 401 a la vez: uno solo repite con
    auth_cache=0 y los demás esperan su resultado. Si sirvió, cada uno repite su consulta una vez sin el parámetro."""
    import threading

    n = 4
    juntos = threading.Barrier(n, timeout=10)  # las cuatro primeras consultas reciben el 401 al mismo tiempo
    primeras, arreglada = [], threading.Event()

    def manejador(url):
        if "auth_cache=0" in url:
            if se_arregla:
                arreglada.set()
                return _Respuesta({"data": []})
            return _error(401, SESION_1, cabeceras=CON_CABECERA)
        if arreglada.is_set():
            return _Respuesta({"data": []})
        primeras.append(url)
        if len(primeras) <= n:
            juntos.wait()
        return _error(401, SESION_1, cabeceras=CON_CABECERA)

    api, cli = _api(manejador)
    resultados = []

    def trabajar():
        try:
            resultados.append(api.descargar(MANDATARIO, RUT_EMPRESA, P, "compras"))
        except conector_sii.ErrorSII as x:
            resultados.append(x)

    hilos = [threading.Thread(target=trabajar) for _ in range(n)]
    with caplog.at_level(logging.WARNING, logger=REGISTRO):
        for h in hilos:
            h.start()
        for h in hilos:
            h.join(30)
    assert not any(h.is_alive() for h in hilos) and len(resultados) == n
    assert len([u for u in cli.pedidos if "auth_cache=0" in u]) == 1  # un solo ingreso nuevo para esa persona
    if se_arregla:
        assert all(r is conector_sii.VACIO_CONFIRMADO for r in resultados)
        assert len(cli.pedidos) == n + 1 + (n - 1)  # las otras tres repiten su consulta una sola vez, sin auth_cache
        assert "otra consulta ya forzó un ingreso nuevo" in caplog.text
    else:
        assert all(type(x) is SiiNoDisponible and str(x) == "HTTP 401: sesión del SII caída" for x in resultados)
        assert len(cli.pedidos) == n + 1  # nadie más repite
    assert _sin_datos(caplog.text)


# ---------------------------------------------------------------- 402 y 429: frase fija y espera

@pytest.mark.parametrize("ascii_puro", [False, True])
@pytest.mark.parametrize("detalle,motivo", [
    ("Créditos insuficientes para realizar la consulta. Créditos disponibles: 0.101, costo de esta operación: 0.6",
     ": créditos insuficientes"),
    ("No está permitido realizar consultas desde la IP 203.0.113.99, ya que se encuentra en uso por otra conexión...",
     ": IP en uso por otra conexión"),
    ("Otro motivo que no conocemos", "")])
def test_402_dice_si_son_creditos_o_la_ip_sin_copiar_el_texto_y_cuenta_para_el_freno(detalle, motivo, ascii_puro, caplog):
    api, cli = _api(lambda url: _error(402, detalle, ascii_puro))
    with caplog.at_level(logging.WARNING, logger=REGISTRO), pytest.raises(SiiNoDisponible) as x:
        api.descargar(CRED, RUT_EMPRESA, P, "compras")
    assert str(x.value) == "HTTP 402" + motivo and isinstance(x.value, conector_sii.ProveedorSinCupo)
    assert conector_sii.motivo_registrable(x.value) == "HTTP 402" + motivo  # la frase fija sí pasa al registro
    assert len(cli.pedidos) == 1 and api._seguidos_402_429 == 1
    for lugar in (str(x.value), caplog.text):  # ni el saldo ni la IP salen del conector
        assert "203.0.113.99" not in lugar and "0.101" not in lugar
    assert "HTTP 402" + motivo in caplog.text


def test_el_freno_sigue_cortando_antes_de_los_10_rechazos_seguidos():
    api, cli = _api(lambda url: _error(402, "Créditos insuficientes para realizar la consulta."))
    for _ in range(ConectorApi.FRENO_402_429):
        with pytest.raises(SiiNoDisponible, match="créditos insuficientes"):
            api.descargar(CRED, RUT_EMPRESA, P, "compras")
    with pytest.raises(conector_sii.ProveedorSinCupo, match="freno"):
        api.descargar(CRED, RUT_EMPRESA, P, "compras")
    assert len(cli.pedidos) == ConectorApi.FRENO_402_429 < 10


def test_el_freno_reserva_cupo_para_respuestas_en_vuelo():
    ultima_en_vuelo = threading.Event()
    liberar = threading.Event()
    salio_otra = threading.Event()
    registrar = threading.Lock()
    empezar = threading.Barrier(5, timeout=10)
    fin_de_racha = False

    def manejador(_url):
        if fin_de_racha:
            with registrar:
                if ultima_en_vuelo.is_set():
                    salio_otra.set()
                ultima_en_vuelo.set()
            assert liberar.wait(10)
        return _error(429, "Demasiadas consultas")

    api, cli = _api(manejador)
    for _ in range(ConectorApi.FRENO_402_429 - 1):
        with pytest.raises(conector_sii.ProveedorSinCupo, match="HTTP 429"):
            api._pedir(CRED, RUT_EMPRESA, P, "compras", 33)
    fin_de_racha = True

    def consulta():
        empezar.wait()
        with pytest.raises(conector_sii.ProveedorSinCupo) as rechazo:
            api._pedir(CRED, RUT_EMPRESA, P, "compras", 33)
        return str(rechazo.value)

    with ThreadPoolExecutor(max_workers=4) as hilos:
        consultas = [hilos.submit(consulta) for _ in range(4)]
        try:
            empezar.wait()
            assert ultima_en_vuelo.wait(10)
            assert not salio_otra.wait(0.5)
        finally:
            liberar.set()
        motivos = [consulta.result(timeout=10) for consulta in consultas]

    assert len(cli.pedidos) == ConectorApi.FRENO_402_429
    assert motivos.count("HTTP 429") == 1
    assert sum(motivo.startswith("freno:") for motivo in motivos) == 3


def test_el_ritmo_se_vuelve_a_comprobar_si_varios_hilos_despiertan_juntos(monkeypatch):
    momento = 0.0
    salidas = []
    candado_reloj = threading.Lock()
    juntos = threading.Barrier(2, timeout=10)
    segunda_salida = threading.Event()

    def dormir(segundos):
        nonlocal momento
        al_pedir = momento
        if al_pedir == 0:
            juntos.wait()
        else:
            assert segunda_salida.wait(10)
        with candado_reloj:
            momento = max(momento, al_pedir + segundos)

    def manejador(_url):
        with candado_reloj:
            salidas.append(momento)
            if len(salidas) == 2:
                segunda_salida.set()
        return _Respuesta({"data": []})

    api, _ = _api(manejador, reloj=lambda: momento, dormir=dormir)
    monkeypatch.setattr(api, "RITMO_POR_MINUTO", 1)
    api._pedir(CRED, RUT_EMPRESA, P, "compras", 33)
    with ThreadPoolExecutor(max_workers=2) as hilos:
        consultas = [hilos.submit(api._pedir, CRED, RUT_EMPRESA, P, "compras", 33) for _ in range(2)]
        assert [consulta.result(timeout=10) for consulta in consultas] == [[], []]
    assert salidas == [0, 60, 120]


def test_un_reintento_que_despierta_con_el_freno_activo_no_sale(monkeypatch):
    momento = 0.0

    def dormir(segundos):
        nonlocal momento
        momento += segundos
        # Durante esta espera, las consultas que ya viajaban completaron la racha de rechazos.
        with api._candado:
            api._seguidos_402_429 = api.FRENO_402_429

    api, cli = _api(lambda _url: _error(401, SESION_1, cabeceras=CON_CABECERA),
                    reloj=lambda: momento, dormir=dormir)
    monkeypatch.setattr(api, "RITMO_POR_MINUTO", 1)
    with pytest.raises(conector_sii.ProveedorSinCupo, match="freno:"):
        api._pedir(CRED, RUT_EMPRESA, P, "compras", 33)
    assert momento == 60 and len(cli.pedidos) == 1
    assert "auth_cache=0" not in cli.pedidos[0]


def test_un_429_tambien_es_proveedor_sin_cupo():
    api, _ = _api(lambda url: _Respuesta({"code": 429}, 429, texto='{"detail": "Demasiadas consultas"}'))
    with pytest.raises(conector_sii.ProveedorSinCupo) as x:
        api.descargar(CRED, RUT_EMPRESA, P, "compras")
    assert str(x.value) == "HTTP 429" and api._seguidos_402_429 == 1


def test_el_conector_silencia_trazas_http_solo_durante_su_consulta(caplog):
    import httpx

    def manejador(peticion):
        # MockTransport omite httpcore. Simula aquí la traza del transporte con la URL de la consulta.
        logging.getLogger("httpcore.http11").debug("Consulta a %s", peticion.url)
        return httpx.Response(200, json={"data": []})

    caplog.set_level(logging.INFO, logger="httpx")
    caplog.set_level(logging.DEBUG, logger="httpcore.http11")
    with httpx.Client(transport=httpx.MockTransport(manejador)) as cliente_http:
        api = ConectorApi(DETALLE, "token-ficticio", cliente=cliente_http)
        assert api._pedir(CRED, RUT_EMPRESA, P, "compras", 33) == []
        cliente_http.get("https://auxiliar.invalid/control")

    assert _sin_datos(caplog.text)
    assert caplog.text.count("auxiliar.invalid/control") == 2


# ---------------------------------------------------------------- qué motivo puede ir al registro

def test_todas_las_frases_de_sii_no_disponible_del_conector_pasan_al_registro():
    """Cada `raise SiiNoDisponible("…")` del conector tiene su frase en la lista de las que pueden ir al registro: si
    alguien agrega una y se olvida, se anotaría solo el nombre de la clase (seguro, pero sin diagnóstico)."""
    import re
    from pathlib import Path

    fuente = Path(conector_sii.__file__).read_text(encoding="utf-8")
    frases = re.findall(r'raise (?:SiiNoDisponible|ProveedorSinCupo)\("([^"…]+)"\)', fuente)
    assert len(frases) >= 10
    for frase in frases:
        assert conector_sii.motivo_registrable(SiiNoDisponible(frase)) == frase, frase
    # las que se arman con el código HTTP o con el nombre del error de red
    for frase in ("HTTP 404", "HTTP 409", "HTTP 429", "HTTP 402: créditos insuficientes",
                  "HTTP 402: IP en uso por otra conexión", "HTTP 401: sesión del SII caída",
                  "HTTP 401: token o conexión del proveedor", "ReadTimeout", "ConnectError"):
        assert conector_sii.motivo_registrable(SiiNoDisponible(frase)) == frase


@pytest.mark.parametrize("texto", [
    "", "Rosa Díaz", "76086428-5", "HTTP 402: Créditos disponibles: 0.101", "HTTP 401 Token abc123",
    "Token abc123", "ClaveInventada1", "HTTP 4020", "Exception", "ReadTimeout 76086428-5",
    '{"detail": "No está permitido realizar consultas desde la IP 203.0.113.99"}'])
def test_un_texto_que_no_es_frase_fija_se_anota_solo_con_la_clase(texto):
    assert conector_sii.motivo_registrable(SiiNoDisponible(texto)) == "SiiNoDisponible"
    assert conector_sii.motivo_registrable(conector_sii.ProveedorSinCupo(texto)) == "ProveedorSinCupo"


# ---------------------------------------------------------------- lo mismo, visto por la persona

@pytest.fixture()
def cuenta(cliente, monkeypatch):
    from app.rutas import miva as rutas_miva

    rutas_miva._limite_registro._marcas.clear()
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    r = cliente.post("/api/auth/register", json={
        "nombre": "Rosa Díaz", "email": f"d-{uuid.uuid4().hex[:6]}@example.com", "password": "clave-segura-1",
        "consentimiento": {"terminos": True},
        "empresa": {"nombre": "Almacén Rosa SpA", "rut": "76.086.428-5", "regimen": "propyme_general"}})
    assert r.status_code == 201, r.text
    return cliente, r.json()["empresa"]["id"]


def _guardar_clave_por_consola(empresa_id: int) -> None:
    """Lo que hace el guion del paso 5 de DEMO-PROVEEDOR-SII.md: cifra la clave y la deja en la base, sin la
    pantalla. Aquí además queda pedida, como cuando la persona la guarda en la web."""
    with sesion() as s:
        e = s.get(Empresa, empresa_id)
        e.sii_rut_cifrado = claves_sii.cifrar(RUT_EMPRESA, e.id, "rut")
        e.sii_clave_cifrada = claves_sii.cifrar("ClaveInventada1", e.id, "clave")
        e.sii_actualizada = datetime.now(timezone.utc)
        est = sync.estado_de(s, e.id, para_escribir=True)
        est.estado, est.mensaje_codigo, est.solicitada = "pendiente", "pendiente", sync.ahora()


def _ultimo_evento(empresa_id: int) -> str:
    """Nombre del último evento de auditoría de la sincronización de la empresa (solo lleva empresa, estado y, desde el
    lote 2A.3, la vía como código cerrado)."""
    with sesion() as s:
        filas = [a for a in s.scalars(select(Auditoria).where(Auditoria.evento.like("sii_sincronizacion%"))
                                      .order_by(Auditoria.id)) if a.detalle.get("empresa") == empresa_id]
    assert all(set(a.detalle) - {"via"} == {"empresa", "estado"} and a.detalle.get("via", "mandatario") in VIAS_SII
               for a in filas)
    return filas[-1].evento


@pytest.mark.parametrize("respuesta,pedidos,en_espera,motivo", [
    pytest.param(lambda: _error(401, "Token de conexión inválido"), 1, False, "HTTP 401: token o conexión del proveedor",
                 id="token_invalido"),
    pytest.param(lambda: _error(401, "La conexión está inactiva"), 1, False, "HTTP 401: token o conexión del proveedor",
                 id="conexion_inactiva"),
    # la sesión caída se repite una vez con auth_cache=0; si sigue caída, queda en error y (con su pedido pendiente) en
    # la cola de 15 minutos
    pytest.param(lambda: _error(401, SESION_1, cabeceras=CON_CABECERA), 2, False, "HTTP 401: sesión del SII caída",
                 id="sesion_del_sii_caida"),
    pytest.param(lambda: _Respuesta({"code": 409}, 409), 1, False, "HTTP 409", id="sii_caido_409"),
    # 402 y 429: reintentar cada 15 minutos repetiría el rechazo y acercaría el bloqueo de 24 horas
    pytest.param(lambda: _error(402, "Créditos insuficientes para realizar la consulta."), 1, True,
                 "HTTP 402: créditos insuficientes", id="sin_creditos"),
    pytest.param(lambda: _error(402, "No está permitido realizar consultas desde la IP 203.0.113.99, ya que se "
                                     "encuentra en uso por otra conexión..."), 1, True,
                 "HTTP 402: IP en uso por otra conexión", id="ip_en_uso"),
    pytest.param(lambda: _Respuesta({"code": 429}, 429), 1, True, "HTTP 429", id="demasiadas_consultas"),
])
def test_un_problema_del_proveedor_no_culpa_a_la_clave_ni_habla_del_mandatario(cuenta, caplog, respuesta, pedidos,
                                                                                en_espera, motivo):
    c, empresa_id = cuenta
    _guardar_clave_por_consola(empresa_id)
    api, cli = _api(lambda url: respuesta())
    with caplog.at_level(logging.WARNING, logger=REGISTRO):
        assert sync.sincronizar_empresa(empresa_id, api, periodos=[P]) == "error"
    e = c.get("/api/sii/estado").json()
    assert e["estado"] == "error" and e["mensaje"] == sync.MENSAJES["sii_caido"] and e["accion"] is None
    assert "Mandatario" not in e["mensaje"] and "clave" not in e["mensaje"].lower()
    assert len(cli.pedidos) == pedidos
    # el registro dice el motivo técnico con la frase fija del conector, sin RUT, clave, token ni texto del proveedor
    assert f"Empresa={empresa_id}" in caplog.text and motivo in caplog.text
    assert _sin_datos(caplog.text) and "203.0.113.99" not in caplog.text and "Token de conexión" not in caplog.text
    # la clave sigue sirviendo: la pasada diaria la vuelve a probar
    assert empresa_id in sync.empresas_a_sincronizar(solo_pendientes=False)
    if en_espera:
        # 402/429: sale de la cola de 15 minutos y espera la pasada diaria; la auditoría lo marca
        assert empresa_id not in sync.empresas_a_sincronizar(solo_pendientes=True)
        assert "en espera hasta la pasada diaria" in caplog.text and "sigue en la cola" not in caplog.text
    else:
        # tenía su pedido pendiente (la clave recién guardada): se reintenta sola en 15 minutos
        assert empresa_id in sync.empresas_a_sincronizar(solo_pendientes=True)
        assert "sigue en la cola de 15 minutos" in caplog.text
    assert _ultimo_evento(empresa_id) == (sync.EVENTO_ESPERA if en_espera else sync.EVENTO)


def test_el_freno_tambien_deja_la_empresa_en_espera(cuenta, caplog):
    _, empresa_id = cuenta
    _guardar_clave_por_consola(empresa_id)
    api, cli = _api(lambda url: _Respuesta({"code": 429}, 429))
    api._seguidos_402_429 = ConectorApi.FRENO_402_429  # otras empresas de esta misma pasada ya juntaron los rechazos
    with caplog.at_level(logging.WARNING, logger=REGISTRO):
        assert sync.sincronizar_empresa(empresa_id, api, periodos=[P]) == "error"
    assert cli.pedidos == []  # el freno cortó antes de pedir
    assert "en espera hasta la pasada diaria" in caplog.text and "freno: demasiados 402/429 seguidos" in caplog.text
    assert empresa_id not in sync.empresas_a_sincronizar(solo_pendientes=True)


def test_despues_de_la_espera_la_pasada_diaria_la_deja_al_dia(cuenta):
    _, empresa_id = cuenta
    _guardar_clave_por_consola(empresa_id)
    sin_creditos, _ = _api(lambda url: _error(402, "Créditos insuficientes para realizar la consulta."))
    assert sync.sincronizar_empresa(empresa_id, sin_creditos, periodos=[P]) == "error"
    with sesion() as s:
        est = sync.estado_de(s, empresa_id)
        assert (est.estado, est.mensaje_codigo, est.solicitada, est.intentos_fallidos) == ("error", "sii_caido", None, 1)
    # al día siguiente (ya con créditos) la pasada diaria la toma y queda al día
    api, cli = _api(lambda url: _Respuesta({"data": {"respEstado": ESTADO_OK, "data": [COMPRA]}}))
    assert sync.sincronizar_empresa(empresa_id, api, periodos=[P]) == "ok" and cli.pedidos


def test_un_402_en_las_lecturas_extra_corta_las_que_faltan_y_la_empresa_queda_al_dia(cuenta, caplog):
    """Los créditos se acaban justo después de bajar los libros. Sin el corte, cada vista, cada resumen y cada lectura
    de MiSII sumaba otro 402 hasta el freno (8), la empresa quedaba «ok» y la ejecución siguiente partía de cero: con
    dos rechazos más el proveedor llega a 10 seguidos y bloquea la conexión 24 horas."""
    _, empresa_id = cuenta
    _guardar_clave_por_consola(empresa_id)

    def manejador(url):  # el Registro responde; todo lo demás (vistas, MiSII, F29) ya no tiene créditos
        if "/REGISTRO" in url and "/resumen/" in url:
            return _Respuesta({"data": [dict(FILA_VENTA)]})
        if "/REGISTRO" in url:
            return _Respuesta({"data": {"respEstado": ESTADO_OK, "data": [COMPRA]}})
        return _error(402, "Créditos insuficientes para realizar la consulta.")

    api, cli = _api(manejador, url_resumen=RESUMEN,
                    urls_2_0={"f29": F29_ESTADOS, "alertas_misii": ALERTAS, "contribuyente": DATOS})
    with caplog.at_level(logging.WARNING, logger=REGISTRO):
        assert sync.sincronizar_empresa(empresa_id, api, periodos=[P]) == "ok"
    rechazos = [u for u in cli.pedidos if "/REGISTRO" not in u]
    assert len(rechazos) == 1 and "/PENDIENTE" in rechazos[0]  # el primer 402, y nada más
    assert len(cli.pedidos) == 5  # resumen y detalle de compras y de ventas, más ese único rechazo
    assert api._seguidos_402_429 == 1
    assert "Proveedor sin cupo en la lectura detalle_rcv (HTTP 402: créditos insuficientes)" in caplog.text
    assert _sin_datos(caplog.text)
    # los libros quedaron cargados: la empresa está al día y fuera de la cola (no es una espera)
    with sesion() as s:
        est = sync.estado_de(s, empresa_id)
        assert (est.estado, est.solicitada, est.documentos) == ("ok", None, 2)
    assert _ultimo_evento(empresa_id) == sync.EVENTO


def test_un_402_en_el_listado_del_f29_corta_las_demas_lecturas_extra_y_guarda_los_estados(cuenta, caplog):
    """El 402 cae justo en el listado del F29 (créditos que se acaban entre obtener_estados y el listado). Antes, el
    F29 lo tragaba como «falló el listado» y la sincronización seguía pidiendo anotaciones y datos: un segundo 402 por
    empresa. Ahora el estado del mes se guarda igual y no se pide nada más de esa empresa."""
    _, empresa_id = cuenta
    _guardar_clave_por_consola(empresa_id)
    sin_credito = "Créditos insuficientes para realizar la consulta."

    def manejador(url):
        if "/declaraciones/listado/" in url or url.startswith((ALERTAS, DATOS)):
            return _error(402, sin_credito)
        if url.startswith(F29_ESTADOS):
            return _Respuesta({"data": [FILA_DECLARADA]})
        if "/resumen/" in url:
            return _Respuesta({"data": [dict(FILA_VENTA)] if "/REGISTRO" in url else []})
        if "/REGISTRO" in url:
            return _Respuesta({"data": {"respEstado": ESTADO_OK, "data": [COMPRA]}})
        return _Respuesta({"data": {"respEstado": ESTADO_OK, "data": []}})

    api, cli = _api(manejador, url_resumen=RESUMEN,
                    urls_2_0={"f29": F29_ESTADOS, "f29_listado": F29_LISTADO, "alertas_misii": ALERTAS,
                              "contribuyente": DATOS})
    with caplog.at_level(logging.WARNING, logger=REGISTRO):
        assert sync.sincronizar_empresa(empresa_id, api, periodos=[P]) == "ok"
    assert len([u for u in cli.pedidos if "/listado/" in u]) == 1 and "/listado/" in cli.pedidos[-1]
    assert not any(u.startswith((ALERTAS, DATOS)) for u in cli.pedidos)  # ni anotaciones, ni datos, ni avisos
    assert api._seguidos_402_429 == 1
    assert "Proveedor sin cupo en la lectura f29 (HTTP 402: créditos insuficientes)" in caplog.text
    assert _sin_datos(caplog.text) and sin_credito not in caplog.text
    with sesion() as s:
        fila = s.scalars(select(DeclaracionF29).where(DeclaracionF29.empresa_id == empresa_id)).one()
        assert fila.estado == "sin_observaciones"
        est = sync.estado_de(s, empresa_id)
        assert (est.estado, est.solicitada) == ("ok", None)


def test_una_clave_rechazada_de_verdad_sigue_sin_reintentarse(cuenta):
    c, empresa_id = cuenta
    _guardar_clave_por_consola(empresa_id)
    api, _ = _api(lambda url: _error(401, CLAVE_MALA, ascii_puro=True))
    assert sync.sincronizar_empresa(empresa_id, api, periodos=[P]) == "clave_invalida"
    assert c.get("/api/sii/estado").json()["accion"] == "reingresar_clave"
    assert empresa_id not in sync.empresas_a_sincronizar(solo_pendientes=False)


# ================================================================ proxy: cabecera X-Source-Proxy

def test_proxy_exigido_cabecera_documentada_y_diagnostico_http():
    cuerpo = {"data": {"respEstado": ESTADO_OK, "data": [VENTA]}}
    # documentado: X-Source-Proxy = 1 si la consulta usó el proxy, 0 si no
    api, _ = _api(lambda url: _Respuesta(cuerpo, headers={"X-Source-Proxy": "1"}), exigir_proxy=True)
    assert api.descargar(CRED, RUT_EMPRESA, P, "compras")
    for cabeceras in ({"X-Source-Proxy": "0"}, {}):
        api, _ = _api(lambda url: _Respuesta(cuerpo, headers=cabeceras), exigir_proxy=True)
        with pytest.raises(SiiNoDisponible, match="proxy"):
            api.descargar(CRED, RUT_EMPRESA, P, "compras")
    # sin exigirlo (como en la primera prueba con el proveedor) la cabecera no impide leer
    api, _ = _api(lambda url: _Respuesta(cuerpo, headers={"X-Source-Proxy": "0"}))
    assert api.descargar(CRED, RUT_EMPRESA, P, "compras")


@pytest.mark.parametrize("codigo", [400, 404, 409, 500, 503])
def test_proxy_exigido_un_error_http_conserva_su_diagnostico(codigo):
    """Sin proxy el proveedor tiende a demorar o a responder 400: eso debe verse como «HTTP 400», no como «proxy»."""
    api, _ = _api(lambda url: _Respuesta({"code": codigo}, codigo), exigir_proxy=True)
    with pytest.raises(SiiNoDisponible) as x:
        api.descargar(CRED, RUT_EMPRESA, P, "compras")
    assert str(x.value) == f"HTTP {codigo}"


def test_proxy_exigido_no_cambia_la_lectura_de_401_ni_402():
    api, _ = _api(lambda url: _error(401, CLAVE_MALA), exigir_proxy=True)
    with pytest.raises(ClaveInvalida):
        api.descargar(CRED, RUT_EMPRESA, P, "compras")
    api, _ = _api(lambda url: _error(402, "Créditos insuficientes para realizar la consulta."), exigir_proxy=True)
    with pytest.raises(SiiNoDisponible, match="HTTP 402: créditos insuficientes"):
        api.descargar(CRED, RUT_EMPRESA, P, "compras")
