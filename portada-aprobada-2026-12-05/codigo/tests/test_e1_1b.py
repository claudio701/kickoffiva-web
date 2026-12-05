"""Etapa 1, lote 1B (PLAN-BASE-SII-2026-11-26.md): el conector del SII (app/miva/conector_sii.py).

Las que dicen «Invierte …» vienen de las pruebas de auditoría del 26-11-2026
(_archivo/pruebas-auditoria-sii-2026-11-26: auditoria_sii y verificador_sii) con la aserción invertida: allá pasaban
mientras el defecto existía; aquí exigen el resultado correcto. Las demás son nuevas. Datos inventados, RUT de
ejemplo, sin red."""

import dataclasses
import inspect
import threading
import time
from decimal import Decimal

import httpx
import pytest

from app.miva import conector_sii, rcv, registros_sii
from app.miva import sincronizar_sii as sync
from app.miva.conector_sii import (VACIO_CONFIRMADO, ConectorApi, ConectorSimulado, Credencial, RcvSobreLimite,
                                   SiiNoDisponible)
from tests.test_conector_api_documentado import CON_CABECERA, SESION_1, _error
from tests.test_conector_api_documentado import DETALLE as DOC_DETALLE
from tests.test_conector_api_documentado import _Cliente as _ClienteDoc
from tests.test_conector_api_documentado import _Respuesta as _RespuestaDoc
from tests.test_rcv_asincrono import BASE as ASINC
from tests.test_rcv_asincrono import CRED as CRED_ASINC
from tests.test_rcv_asincrono import RUT_EMPRESA as RUT_ASINC
from tests.test_rcv_asincrono import ProveedorAsincronoSimulado
from tests.test_sincronizacion_sii import (P, RUT_DUENA, RUT_EMPRESA, _api_completa, _fila_resumen,  # noqa: F401
                                           _guardar_clave, cuenta, sin_limites)

CRED = Credencial("clave", RUT_DUENA, "x")
BASE = "https://proveedor.example"
DETALLE = BASE + "/rcv/{libro}/detalle/{rut}/{periodo}/{tipo}/{estado}"
RESUMEN = BASE + "/rcv/{libro}/resumen/{rut}/{periodo}/{estado}"


def _cierre(c):
    r = c.get(f"/api/cierre/actual?periodo={P}")
    assert r.status_code == 200, r.text
    return r.json()


def _doc(tipo, folio, rut_num, dv, neto=0, iva=0, exe=0, total=None, **extra):
    return {"detTipoDoc": None, "detRutDoc": rut_num, "detDvDoc": dv, "detRznSoc": "Contraparte de Prueba",
            "detNroDoc": folio, "detFchDoc": "10/10/2026", "detMntExe": exe, "detMntNeto": neto, "detMntIVA": iva,
            "detMntTotal": total if total is not None else exe + neto + iva, **extra}


def _api(manejador, **kw):
    """Conector sin resumen (solo para probar el conector por dentro: obtener() ya no lo arma así)."""
    return ConectorApi(DETALLE, "token-de-prueba", cliente=httpx.Client(transport=httpx.MockTransport(manejador)), **kw)


@pytest.fixture()
def entorno_api(monkeypatch):
    """SII_CONECTOR=api con lo mínimo; ninguna otra variable SII_* del proveedor queda puesta."""
    for variable in ("SII_API_URL_RESUMEN", "SII_API_URL_OBSERVADOS", "SII_API_URL_SITUACION", "SII_API_EXIGIR_PROXY",
                     "SII_API_VENTAS_SIN_ESTADO", "SII_RITMO_POR_MINUTO", "SII_FRENO_402_429", "SII_SIMULADO_PERMITIDO",
                     *ConectorApi.URLS_2_0.values()):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("SII_CONECTOR", "api")
    monkeypatch.setenv("SII_API_TOKEN", "token-de-prueba")
    monkeypatch.setenv("SII_API_URL", DETALLE)
    return monkeypatch


def _obtener_sin_red(manejador=None):
    """obtener() tal cual; el cliente HTTP de verdad se cambia por uno de mentira antes de usarlo."""
    con = conector_sii.obtener()
    con.cliente.close()
    con.cliente = httpx.Client(transport=httpx.MockTransport(manejador or (lambda req: httpx.Response(500))))
    return con


def _en_produccion(monkeypatch):
    from app import config as modulo_config

    monkeypatch.setattr(modulo_config, "config", dataclasses.replace(modulo_config.config, entorno="produccion"))


# ================================================================ 1B.1 obtener()

def test_sin_resumen_obtener_falla_y_con_resumen_entran_boletas_y_din(cuenta, entorno_api):
    """Invierte test_sin_resumen_no_pide_boletas_ni_din_y_queda_ok: sin SII_API_URL_RESUMEN el conector api no
    arranca (antes quedaba «ok» sin boletas ni importaciones); con el resumen, las dos entran al cierre."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    with pytest.raises(RuntimeError, match="SII_API_URL_RESUMEN"):
        conector_sii.obtener()
    with pytest.raises(RuntimeError, match="SII_API_URL_RESUMEN"):
        sync.sincronizar_empresa(empresa_id, periodos=[P])  # el trabajo no parte: no se toca nada
    assert c.get("/api/sii/estado").json()["estado"] != "ok"

    venta = _doc(33, 101, 76086428, "5", neto=1_000_000, iva=190_000)
    din = _doc(914, 77, 60805000, "0", neto=5_000_000, iva=950_000)

    def manejador(req):
        p = req.url.path.split("/")  # ['', 'rcv', libro, recurso, rut, periodo, (tipo), (estado)]
        libro, recurso = p[2], p[3]
        if recurso == "resumen":
            estado = p[6] if len(p) > 6 else "REGISTRO"  # ventas no lleva estado en la ruta
            if estado != "REGISTRO":
                return httpx.Response(200, json={"data": []})
            if libro == "ventas":
                return httpx.Response(200, json={"data": [
                    _fila_resumen(33, True, 1, neto=1_000_000, iva=190_000, total=1_190_000),
                    _fila_resumen(39, False, 250, neto=2_000_000, iva=380_000, total=2_380_000)]})
            return httpx.Response(200, json={"data": [_fila_resumen(914, True, 1, neto=5_000_000, iva=950_000,
                                                                    total=5_950_000)]})
        datos = {("ventas", 33): [venta], ("compras", 914): [din]}.get((libro, int(p[6])), [])
        return httpx.Response(200, json={"data": datos})

    entorno_api.setenv("SII_API_URL_RESUMEN", RESUMEN)
    api = _obtener_sin_red(manejador)
    assert isinstance(api, ConectorApi) and api.url_resumen == RESUMEN
    assert sync.sincronizar_empresa(empresa_id, api, periodos=[P]) == "ok"
    cierre = _cierre(c)
    assert cierre["debitoFiscal"] == 190_000 + 380_000  # la factura y las boletas del mes
    assert cierre["creditoFiscal"] == 950_000  # la importación (DIN)


def test_m3_sin_resumen_obtener_falla_y_con_resumen_el_detalle_repetido_se_rechaza(entorno_api):
    """Invierte test_m3_sin_resumen_un_detalle_repetido_entra_doble: el conector sin resumen (donde una fila repetida
    entraba dos veces) ya no se puede armar con obtener(); con el resumen, el detalle repetido se rechaza."""
    with pytest.raises(RuntimeError, match="SII_API_URL_RESUMEN"):
        conector_sii.obtener()
    fila = _doc(33, 5, 11111111, "1", neto=100, iva=19)

    def manejador(req):
        p = req.url.path.split("/")
        if p[3] == "resumen":
            return httpx.Response(200, json={"data": [_fila_resumen(33, True, 1, neto=100, iva=19, total=119)]
                                             if p[-1] == "REGISTRO" else []})
        return httpx.Response(200, json={"data": [fila, fila]})

    entorno_api.setenv("SII_API_URL_RESUMEN", RESUMEN)
    with pytest.raises(SiiNoDisponible):
        _obtener_sin_red(manejador).descargar(CRED, RUT_EMPRESA, P, "compras")


def test_resumen_en_blanco_o_sin_https_tambien_falla(entorno_api):
    entorno_api.setenv("SII_API_URL_RESUMEN", "   ")
    with pytest.raises(RuntimeError, match="SII_API_URL_RESUMEN"):
        conector_sii.obtener()
    entorno_api.setenv("SII_API_URL_RESUMEN", "http://proveedor.example/rcv/{libro}/resumen/{rut}/{periodo}/{estado}")
    with pytest.raises(RuntimeError, match="SII_API_URL_RESUMEN debe usar https"):
        conector_sii.obtener()


def test_simulado_en_produccion_exige_sii_simulado_permitido(entorno_api, tmp_path):
    entorno_api.setenv("SII_CONECTOR", "simulado")
    entorno_api.setenv("SII_SIMULADO_DIR", str(tmp_path))
    # fuera de producción, como siempre
    assert isinstance(conector_sii.obtener(), ConectorSimulado)
    _en_produccion(entorno_api)
    with pytest.raises(RuntimeError, match="SII_SIMULADO_PERMITIDO=1"):
        conector_sii.obtener()
    entorno_api.setenv("SII_SIMULADO_PERMITIDO", "0")
    with pytest.raises(RuntimeError, match="SII_SIMULADO_PERMITIDO=1"):
        conector_sii.obtener()
    entorno_api.setenv("SII_SIMULADO_PERMITIDO", "si")  # un valor que no es 0 ni 1 no se lee como «no»: falla
    with pytest.raises(RuntimeError, match="SII_SIMULADO_PERMITIDO solo admite"):
        conector_sii.obtener()
    entorno_api.setenv("SII_SIMULADO_PERMITIDO", "1")
    con = conector_sii.obtener()
    assert isinstance(con, ConectorSimulado) and con.directorio == tmp_path
    # el conector api en producción no necesita el permiso, pero sí el resumen
    entorno_api.setenv("SII_CONECTOR", "api")
    entorno_api.delenv("SII_SIMULADO_PERMITIDO")
    entorno_api.setenv("SII_API_URL_RESUMEN", RESUMEN)
    assert isinstance(_obtener_sin_red(), ConectorApi)


# ================================================================ 1B.2 descargar(): VACIO_CONFIRMADO y RcvSobreLimite

@pytest.mark.parametrize("libro", conector_sii.LIBROS)
def test_libro_vacio_en_el_sii_devuelve_vacio_confirmado(libro):
    """Invierte la parte del conector de test_libro_que_queda_vacio_en_el_sii_conserva_documentos_viejos: el
    proveedor responde data: [] en todo y descargar ya no devuelve None («sin respuesta») sino VACIO_CONFIRMADO. Qué
    hace la sincronización con él es del lote 1A.5."""
    pedidos = []

    def vacio(req):
        pedidos.append(req.url.path)
        return httpx.Response(200, json={"data": []})

    assert _api_completa(vacio).descargar(CRED, RUT_EMPRESA, P, libro) is VACIO_CONFIRMADO
    assert len(pedidos) == 1  # solo el resumen: no hay tipos con detalle que pedir
    # sin resumen: vacío solo si cada tipo pedido respondió data: []
    pedidos.clear()
    assert _api(vacio).descargar(CRED, RUT_EMPRESA, P, libro) is VACIO_CONFIRMADO
    assert len(pedidos) == len(ConectorApi.TIPOS[libro])


def test_resumen_con_tipos_en_cero_tambien_es_vacio_confirmado():
    filas = [_fila_resumen(33, True, 0), _fila_resumen(39, False, 0)]
    api = _api_completa(lambda req: httpx.Response(200, json={"data": filas if "/resumen/" in req.url.path else []}))
    assert api.descargar(CRED, RUT_EMPRESA, P, "ventas") is VACIO_CONFIRMADO


def test_lo_que_no_es_data_vacia_no_es_vacio_confirmado():
    # un resumen con una fila sin documentos pero con un monto que no se usa: no se sabe si el libro está vacío
    raro = [_fila_resumen(33, False, 0)]
    raro[0]["rsmnMntIVANoRec"] = 500
    api = _api_completa(lambda req: httpx.Response(200, json={"data": raro if "/resumen/" in req.url.path else []}))
    assert api.descargar(CRED, RUT_EMPRESA, P, "compras") is None
    # forma «rcv_csv» sin resumen: trae documentos del mes, pero de otro tipo (boletas): no es un libro vacío
    boleta = {"dte": "39", "folio": "1", "rut": "66666666-6", "razon_social": "Cliente", "fecha": "2026-10-01",
              "exento": "0", "neto": "1000", "iva": "190", "total": "1190"}
    api = _api(lambda req: httpx.Response(200, json={"data": [boleta]}), tipos={"compras": (33,), "ventas": (33,)})
    assert api.descargar(CRED, RUT_EMPRESA, P, "ventas") is None
    # una falla nunca es un libro vacío
    with pytest.raises(SiiNoDisponible):
        _api(lambda req: httpx.Response(503)).descargar(CRED, RUT_EMPRESA, P, "ventas")


# Estados del SII que no dicen «bien» (conector_sii._estado_sii_bien): otro código, un código que no es 0 ni «0», sin
# código, un booleano u otra forma. Y resúmenes vacíos que sí lo dicen (codRespuesta 0) o que no traen estado.
ESTADOS_SII_QUE_NO_SON_0 = [
    {"codRespuesta": 2, "msgeRespuesta": "Mensaje del SII", "codError": None},
    {"codRespuesta": 99, "msgeRespuesta": None, "codError": 1}, {"codRespuesta": "1"}, {"codRespuesta": None}, {},
    {"codRespuesta": True}, "error"]
VACIOS_CON_ESTADO_0_O_SIN_ESTADO = [
    {"data": {"respEstado": {"codRespuesta": 0, "msgeRespuesta": None, "codError": None}, "data": []}},
    {"data": [], "respEstado": {"codRespuesta": 0}}, {"data": {"respEstado": {"codRespuesta": "0"}, "data": []}},
    {"data": []}]
VISTAS_FUERA_DEL_REGISTRO = ("PENDIENTE", "NO_INCLUIR", "RECLAMADO")


def _con_estado(estado, donde, filas=()):
    return ({"data": {"respEstado": estado, "data": list(filas)}} if donde == "envuelta"
            else {"data": list(filas), "respEstado": estado})


@pytest.mark.parametrize("estado", ESTADOS_SII_QUE_NO_SON_0)
@pytest.mark.parametrize("donde", ["envuelta", "raiz"])
def test_un_resumen_vacio_con_un_estado_del_sii_que_no_es_0_no_confirma_el_libro_vacio(estado, donde, caplog):
    """Revisión de 1B.2 (lote 1B, 28-11-2026). El SII dice en `respEstado.codRespuesta` si la consulta salió bien (0)
    o no; API Gateway lo entrega dentro de `data` y el SII, en la raíz. Un `data: []` que llega con un estado que no es
    0 no acredita que el mes no tenga documentos: VACIO_CONFIRMADO dejaría el libro en cero (lote 1A.5). Sale None,
    «no se sabe»: no se borra nada. Qué código trae un mes realmente sin documentos se confirma con la prueba real."""
    cuerpo = _con_estado(estado, donde)
    api = _api_completa(lambda req: httpx.Response(200, json=cuerpo))
    with caplog.at_level("WARNING", logger="kickoffiva.sii"):
        assert api.descargar(CRED, RUT_EMPRESA, P, "compras") is None
    assert "no se confirma el libro vacío" in caplog.text and "Mensaje del SII" not in caplog.text
    if estado == {"codRespuesta": 99, "msgeRespuesta": None, "codError": 1}:
        assert "(99)" in caplog.text  # el código numérico sí se anota: sirve para confirmar el contrato


@pytest.mark.parametrize("cuerpo", VACIOS_CON_ESTADO_0_O_SIN_ESTADO)
def test_un_resumen_vacio_con_estado_0_o_sin_estado_sigue_confirmando_el_libro_vacio(cuerpo):
    api = _api_completa(lambda req: httpx.Response(200, json=cuerpo))
    assert api.descargar(CRED, RUT_EMPRESA, P, "compras") is VACIO_CONFIRMADO


def test_un_resumen_con_documentos_y_un_estado_del_sii_que_no_es_0_no_arma_el_libro():
    """Revisión de Codex de lo integrado (28-11-2026), hallazgo 2. Antes el estado solo se miraba para confirmar un libro
    vacío y, con documentos, el libro se armaba igual. Pero el SII dice con ese estado que la consulta no salió bien: el
    resumen puede venir incompleto, su detalle cuadra con esa cantidad parcial y carga.cargar reemplaza el libro
    guardado (borra lo que no vino). Ahora sale SiiNoDisponible con una frase fija y no se pide el detalle."""
    fila = _doc(33, 5, 11111111, "1", neto=100, iva=19)
    pedidos = []

    def manejador(req):
        pedidos.append(req.url.path)
        estado = {"codRespuesta": 2}
        if "/resumen/" in req.url.path:
            filas = [_fila_resumen(33, True, 1, neto=100, iva=19, total=119)] if req.url.path.endswith("REGISTRO") else []
            return httpx.Response(200, json={"data": {"respEstado": estado, "data": filas}})
        return httpx.Response(200, json={"data": {"respEstado": estado, "data": [fila]}})

    with pytest.raises(SiiNoDisponible) as error:
        _api_completa(manejador).descargar(CRED, RUT_EMPRESA, P, "compras")
    assert conector_sii.motivo_registrable(error.value) == "resumen RCV con un estado del SII que no es 0"
    assert all("/resumen/" in ruta for ruta in pedidos)


@pytest.mark.parametrize("estado", ESTADOS_SII_QUE_NO_SON_0)
@pytest.mark.parametrize("donde", ["envuelta", "raiz"])
def test_una_vista_vacia_con_un_estado_del_sii_que_no_es_0_no_toca_lo_guardado(estado, donde, caplog):
    """Revisión de Opus del lote 1B (28-11-2026), hallazgo 1. La regla de 1B.2 estaba solo en `descargar`. Con el
    mismo resumen vacío y un estado del SII que no es 0, detalle_rcv de PENDIENTE, NO_INCLUIR o RECLAMADO entregaba [],
    y la sincronización (sincronizar_sii._registros_2_0) lo guarda con registros_sii.guardar_fuera_del_registro, que
    borra todo lo que no vino: la vista guardada quedaba vacía. resumen_rcv entregaba las cinco vistas como listas
    vacías (guardar_resumen reemplaza el resumen guardado por ceros) y alertas informaba 0 pendientes. Ahora las tres
    responden «no se sabe»: detalle_rcv y resumen_rcv, None; alertas, sin `pendientes`."""
    cuerpo = _con_estado(estado, donde)
    api = _api_completa(lambda req: httpx.Response(200, json=cuerpo))
    with caplog.at_level("WARNING", logger="kickoffiva.sii"):
        for vista in VISTAS_FUERA_DEL_REGISTRO:
            assert api.detalle_rcv(CRED, RUT_EMPRESA, P, "compras", vista) is None
        assert api.resumen_rcv(CRED, RUT_EMPRESA, P) is None
        alertas = api.alertas(CRED, RUT_EMPRESA, P)
    assert "pendientes" not in alertas and "observados" not in alertas
    assert "estado del SII que no es 0" in caplog.text and "Mensaje del SII" not in caplog.text


@pytest.mark.parametrize("cuerpo", VACIOS_CON_ESTADO_0_O_SIN_ESTADO)
def test_una_vista_vacia_con_estado_0_o_sin_estado_sigue_entregando_listas_vacias(cuerpo):
    api = _api_completa(lambda req: httpx.Response(200, json=cuerpo))
    for vista in VISTAS_FUERA_DEL_REGISTRO:
        assert api.detalle_rcv(CRED, RUT_EMPRESA, P, "compras", vista) == []
    assert api.resumen_rcv(CRED, RUT_EMPRESA, P) == {
        "compras": {"REGISTRO": [], "PENDIENTE": [], "NO_INCLUIR": [], "RECLAMADO": []}, "ventas": {"REGISTRO": []},
        "dcvFctProp": None}
    assert api.alertas(CRED, RUT_EMPRESA, P)["pendientes"] == {"documentos": 0, "iva": 0}


def test_una_vista_con_documentos_y_un_estado_del_sii_que_no_es_0_tampoco_se_entrega():
    """A diferencia de `descargar`, aquí el detalle no se contrasta con la cantidad del resumen (esa regla va con 3B y
    3D): un estado que no es 0 basta para no tocar lo guardado, venga vacío o con filas, y el detalle ni se pide."""
    pedidos = []

    def manejador(req):
        pedidos.append(req.url.path)
        if "/resumen/" in req.url.path:
            return httpx.Response(200, json=_con_estado({"codRespuesta": 2}, "envuelta",
                                                         [_fila_resumen(33, True, 1, neto=100, iva=19, total=119)]))
        return httpx.Response(200, json={"data": [_doc(33, 901, 11111111, "1", neto=100, iva=19)]})

    api = _api_completa(manejador)
    assert api.detalle_rcv(CRED, RUT_EMPRESA, P, "compras", "PENDIENTE") is None
    assert all("/resumen/" in ruta for ruta in pedidos)
    assert api.resumen_rcv(CRED, RUT_EMPRESA, P) is None
    assert "pendientes" not in api.alertas(CRED, RUT_EMPRESA, P)


def test_al_sincronizar_una_vista_con_un_estado_del_sii_que_no_es_0_conserva_lo_guardado(cuenta):
    """El hallazgo 1 de punta a punta: la primera sincronización guarda una compra pendiente y su resumen; en la
    segunda, el resumen de PENDIENTE llega vacío con codRespuesta 2. Antes la compra pendiente se borraba y el resumen
    de compras quedaba en cero; ahora los dos siguen como estaban."""
    from app.db import sesion

    c, empresa_id = cuenta
    _guardar_clave(c)
    estado_pendientes = [None]  # None: el SII responde bien; si no, el codRespuesta del resumen de PENDIENTE

    def manejador(req):
        p = req.url.path.split("/")  # ['', 'rcv', libro, recurso, rut, periodo, (tipo), estado]
        if p[3] == "resumen":
            if p[2] == "compras" and p[-1] == "PENDIENTE":
                if estado_pendientes[0] is not None:
                    return httpx.Response(200, json=_con_estado({"codRespuesta": estado_pendientes[0]}, "envuelta"))
                return httpx.Response(200, json={"data": [_fila_resumen(33, True, 1, neto=100, iva=19, total=119)]})
            if p[2] == "compras" and p[-1] == "REGISTRO":
                return httpx.Response(200, json={"data": [_fila_resumen(33, True, 1, neto=200, iva=38, total=238)]})
            return httpx.Response(200, json={"data": []})
        if p[3] == "observados":
            return httpx.Response(200, json={"data": []})
        if p[-1] == "PENDIENTE":  # con el tipo: guardar_fuera_del_registro salta las filas sin detTipoDoc
            return httpx.Response(200, json={"data": [_doc(33, 901, 11111111, "1", neto=100, iva=19, detTipoDoc=33)]})
        return httpx.Response(200, json={"data": [_doc(33, 900, 11111111, "1", neto=200, iva=38)]})

    def guardado():
        with sesion() as s:
            datos = registros_sii.leer(s, empresa_id)
        return datos["fuera_del_registro"], [r["compras"] for r in datos["resumenes"]]

    assert sync.sincronizar_empresa(empresa_id, _api_completa(manejador), periodos=[P]) == "ok"
    pendientes, resumen = guardado()
    assert [(d["estado"], d["folio"]) for d in pendientes] == [("pendiente", "901")]
    assert resumen[0]["pendiente"][0]["documentos"] == 1 and resumen[0]["registro"][0]["iva"] == 38
    assert c.get("/api/sii/estado").json()["alertas"]["pendientes"] == {"documentos": 1, "iva": 19}

    estado_pendientes[0] = 2
    assert sync.sincronizar_empresa(empresa_id, _api_completa(manejador), periodos=[P]) == "ok"
    assert guardado() == (pendientes, resumen)  # antes: ([], [{..., "pendiente": [], ...}])
    assert c.get("/api/sii/estado").json()["alertas"]["pendientes"] == {"documentos": 1, "iva": 19}


def test_mas_de_mil_documentos_lanza_rcv_sobre_limite():
    pedidos = []

    def manejador(req):
        pedidos.append(req.url.path)
        if "/resumen/" in req.url.path:
            return httpx.Response(200, json={"data": [_fila_resumen(33, True, 1500, neto=1, iva=1, total=2)]})
        raise AssertionError("no se pide el detalle de un tipo con más de 1.000 documentos")

    with pytest.raises(RcvSobreLimite) as error:
        _api_completa(manejador).descargar(CRED, RUT_EMPRESA, P, "compras")
    assert isinstance(error.value, SiiNoDisponible)  # donde no se captura aparte, sigue siendo «SII no disponible»
    assert str(error.value) == RcvSobreLimite.MOTIVO and conector_sii.motivo_registrable(error.value) == RcvSobreLimite.MOTIVO
    assert len(pedidos) == 1


# ================================================================ 1B.3 factor de proporcionalidad

@pytest.mark.parametrize("valor,esperado", [(0.6, 0.6), ("0.6000", 0.6), ("0.6", 0.6), (1.0, 1.0), ("1.0000", 1.0)])
def test_factor_con_punto_decimal_se_lee(valor, esperado):
    """Invierte test_factor_con_punto_decimal_se_descarta (5 casos)."""
    assert conector_sii.factor_proporcionalidad(" 0,6000") == Decimal("0.6")
    assert conector_sii.factor_proporcionalidad(valor) == (None if esperado is None else Decimal(str(esperado)))


@pytest.mark.parametrize("valor,esperado", [
    (" 1,0000", 1.0), ("0,4567", 0.4567), ("0", 0.0), (0, 0.0), (1, 1.0), ("1", 1.0), (" 0.25 ", 0.25),
    ("1.000", 1.0),  # sin coma el punto es decimal
    ("1.000,0", None),  # con coma el punto es de miles: 1000 queda fuera de rango
    ("1,5", None), (1.5, None), (-0.1, None), ("-0,1", None), (None, None), ("", None), ("abc", None),
    (True, None), (False, None), (float("nan"), None), (float("inf"), None), ("NaN", None), ("Infinity", None),
    ("1e-1", None), ("0,5,1", None), ("0.5.1", None), ([0.5], None), ({"v": 0.5}, None)])
def test_factor_formatos(valor, esperado):
    assert conector_sii.factor_proporcionalidad(valor) == (None if esperado is None else Decimal(str(esperado)))


def _api_uso_comun(factor):
    compra = _doc(33, 900, 11111111, "1", neto=1_000_000, iva=100_000, detIVAUsoComun=90_000, total=1_190_000)

    def manejador(req):
        p = req.url.path.split("/")
        if p[3] == "resumen":
            if p[2] == "compras" and p[-1] == "REGISTRO":
                return httpx.Response(200, json={
                    "data": [_fila_resumen(33, True, 1, neto=1_000_000, iva=100_000, uso=90_000, total=1_190_000)],
                    "dataCabecera": {"dcvFctProp": factor}})
            return httpx.Response(200, json={"data": []})
        if p[3] == "observados":
            return httpx.Response(200, json={"data": []})
        return httpx.Response(200, json={"data": [compra]})
    return _api_completa(manejador)


@pytest.mark.parametrize("factor", [" 0,6000", 0.6, "0.6000"])
def test_uso_comun_entra_con_el_factor_en_cualquier_formato(cuenta, factor):
    """Invierte test_uso_comun_se_pierde_si_el_factor_viene_con_punto: 154.000 en los dos formatos."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    assert sync.sincronizar_empresa(empresa_id, _api_uso_comun(factor), periodos=[P]) == "ok"
    assert _cierre(c)["creditoFiscal"] == 100_000 + 54_000  # 90.000 × 0,6
    assert c.get("/api/sii/estado").json()["estado"] == "ok"


def test_m6_factor_texto_con_punto():
    """Invierte la parte del factor de test_m6_valores (registros_sii.factor_texto usa factor_proporcionalidad)."""
    assert registros_sii.factor_texto("0.4567") == "0.4567"
    assert registros_sii.factor_texto(" 0,4567") == "0.4567"
    assert registros_sii.factor_texto(0.4567) == "0.4567"


# ================================================================ 1B.4 redondeo del IVA de uso común

def _uso(folio, uso, tipo=33, iva=0):
    return {"detTipoDoc": tipo, "detNroDoc": folio, "detRutDoc": 11111111, "detDvDoc": "1", "detMntExe": 0,
            "detMntNeto": 0, "detMntIVA": iva, "detIVAUsoComun": uso, "detMntTotal": 0}


def test_uso_comun_redondea_una_vez_y_mitad_hacia_arriba():
    """Invierte test_uso_comun_redondea_mitad_al_par_y_documento_por_documento: debe dar 3 y 2."""
    _, l = rcv.leer(conector_sii.a_csv([_uso(1, 5)], "compras", factor=0.5))
    assert l[0].iva == 3  # 5 × 0,5 = 2,5 → 3 (mitad hacia arriba)
    _, l = rcv.leer(conector_sii.a_csv([_uso(i, 1) for i in range(1, 4)], "compras", factor=0.5))
    assert sum(x.iva for x in l) == 2  # el mes: 3 × 0,5 = 1,5 → 2, una sola vez
    assert len(l) == 3  # se reparte entre los documentos: no se agrega una línea de ajuste


def test_uso_comun_el_reparto_calza_con_el_total_del_mes():
    docs = [_uso(1, 333, iva=1000), _uso(2, 333), _uso(3, 334), _uso(4, 0, iva=19), _uso(5, 7)]
    totales = [{"rsmnTipoDocInteger": 48, "rsmnMntIVA": 10, "rsmnIVAUsoComun": 3, "rsmnMntNeto": 0, "rsmnMntTotal": 0}]
    _, l = rcv.leer(conector_sii.a_csv(docs, "compras", totales, factor=0.3333))
    assert len(l) == len(docs) + len(totales)
    uso_mes = 333 + 333 + 334 + 0 + 7 + 3  # 1.010 × 0,3333 = 336,633 → 337
    assert sum(x.iva for x in l) == 1000 + 19 + 10 + 337
    # cada documento queda a menos de un peso de su parte exacta; el que no tiene uso común no recibe nada
    for x, uso, iva in zip(l, (333, 333, 334, 0, 7, 3), (1000, 0, 0, 19, 0, 10)):
        assert abs(x.iva - iva - uso * 0.3333) < 1
    assert l[3].iva == 19


def test_uso_comun_de_las_notas_de_credito_resta_antes_de_redondear():
    # factura y nota de crédito con el mismo uso común: el mes da 0, no 1 ni −1
    _, l = rcv.leer(conector_sii.a_csv([_uso(1, 5), _uso(2, 5, tipo=61)], "compras", factor=0.5))
    assert sum(x.iva for x in l) == 0 and len(l) == 2
    # la nota de crédito sigue restando lo suyo: 10 × 0,5 − 4 × 0,5 = 3
    _, l = rcv.leer(conector_sii.a_csv([_uso(1, 10, iva=100), _uso(2, 4, tipo=61, iva=50)], "compras", factor=0.5))
    assert [x.iva for x in l] == [105, -52]
    # mismo resultado si el proveedor manda la nota de crédito con montos negativos
    _, l = rcv.leer(conector_sii.a_csv([_uso(1, 10, iva=100), _uso(2, -4, tipo=61, iva=-50)], "compras", factor=0.5))
    assert [x.iva for x in l] == [105, -52]


def test_uso_comun_sin_factor_o_en_ventas_no_cambia():
    _, l = rcv.leer(conector_sii.a_csv([_uso(1, 5, iva=100)], "compras", factor=None))
    assert l[0].iva == 100
    venta = dict(_uso(1, 5, iva=100))
    _, l = rcv.leer(conector_sii.a_csv([venta], "ventas", factor=0.5))
    assert l[0].iva == 100


# ================================================================ 1B.5 alertas()

def test_alerta_de_pendientes_resta_el_iva_de_las_notas_de_credito():
    """Invierte test_alerta_de_pendientes_suma_el_iva_de_las_notas_de_credito: debe dar 0. Depende de
    rcv.TIPOS_RESTA (lote 1C); la 61 ya estaba ahí."""
    def manejador(req):
        p = req.url.path.split("/")
        if p[3] == "resumen" and p[-1] == "PENDIENTE":
            return httpx.Response(200, json={"data": [
                _fila_resumen(33, True, 1, neto=100_000, iva=19_000, total=119_000),
                _fila_resumen(61, True, 1, neto=100_000, iva=19_000, total=119_000)]})
        return httpx.Response(200, json={"data": []})
    r = _api_completa(manejador).alertas(CRED, RUT_EMPRESA, P)
    assert r["pendientes"] == {"documentos": 2, "iva": 0}


def test_alerta_de_observadas_tambien_resta_las_notas_de_credito():
    obs = [_doc(33, 1, 11111111, "1", neto=100_000, iva=19_000, detTipoDoc=33),
           _doc(61, 2, 11111111, "1", iva=4_000, detTipoDoc=61)]

    def manejador(req):
        if "/observados/" in req.url.path:
            return httpx.Response(200, json={"data": obs})
        return httpx.Response(200, json={"data": []})
    r = _api_completa(manejador).alertas(CRED, RUT_EMPRESA, P)
    assert r["observados"] == {"documentos": 2, "iva": 15_000}
    assert r["pendientes"] == {"documentos": 0, "iva": 0}


# ================================================================ 1B.6 caché del resumen

def test_el_resumen_se_pide_una_vez_por_mes_libro_y_estado(cuenta):
    """Antes una sincronización de un mes pedía 11 resúmenes (el de compras del Registro dos veces, el de pendientes
    tres, el de no incluir y el de reclamados dos, el de ventas dos); ahora 5 o 6 menos: uno por (libro, estado)."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    resumenes = []

    def manejador(req):
        p = req.url.path.split("/")
        if p[3] == "resumen":
            resumenes.append((p[2], p[-1]))
            if p[2] == "compras" and p[-1] == "REGISTRO":
                return httpx.Response(200, json={"data": [_fila_resumen(33, True, 1, neto=100, iva=19, total=119)]})
            if p[-1] == "PENDIENTE":
                return httpx.Response(200, json={"data": [_fila_resumen(33, True, 1, neto=100, iva=19, total=119)]})
            return httpx.Response(200, json={"data": []})
        if p[3] == "observados":
            return httpx.Response(200, json={"data": []})
        return httpx.Response(200, json={"data": [_doc(33, 900 if p[-1] == "REGISTRO" else 901, 11111111, "1",
                                                        neto=100, iva=19)]})

    assert sync.sincronizar_empresa(empresa_id, _api_completa(manejador), periodos=[P]) == "ok"
    esperados = {("compras", e) for e in ("REGISTRO", "PENDIENTE", "NO_INCLUIR", "RECLAMADO")} | {("ventas", "REGISTRO")}
    assert sorted(resumenes) == sorted(esperados)  # cada uno una sola vez
    assert c.get("/api/sii/estado").json()["alertas"]["pendientes"] == {"documentos": 1, "iva": 19}


def test_la_cache_del_resumen_es_por_credencial_y_no_guarda_errores():
    pedidos, respuestas = [], [httpx.Response(503)]

    def manejador(req):
        pedidos.append(req.url.path)
        return respuestas.pop(0) if respuestas else httpx.Response(200, json={"data": [_fila_resumen(33, True, 1)]})

    api = _api_completa(manejador)
    with pytest.raises(SiiNoDisponible):
        api.resumen(CRED, RUT_EMPRESA, P, "compras")
    assert api.resumen(CRED, RUT_EMPRESA, P, "compras")["data"][0]["rsmnTotDoc"] == 1  # el error no quedó guardado
    assert len(pedidos) == 2
    primero = api.resumen(CRED, RUT_EMPRESA, P, "compras")
    assert len(pedidos) == 2  # de la memoria
    primero["data"].clear()  # lo que se entrega es una copia: cambiarla no toca lo guardado
    assert api.resumen(CRED, RUT_EMPRESA, P, "compras")["data"]
    # otra persona (u otra clave) no recibe lo que bajó la primera: el proveedor tiene que aceptar su ingreso
    api.resumen(Credencial("clave", RUT_EMPRESA, "y"), RUT_EMPRESA, P, "compras")
    api.resumen(Credencial("clave", RUT_DUENA, "otra"), RUT_EMPRESA, P, "compras")
    assert len(pedidos) == 4
    # otro estado, otro libro u otro mes es otra consulta
    api.resumen(CRED, RUT_EMPRESA, P, "compras", estado="PENDIENTE")
    api.resumen(CRED, RUT_EMPRESA, P, "ventas")
    api.resumen(CRED, RUT_EMPRESA, "2026-09", "compras")
    assert len(pedidos) == 7


def test_la_cache_del_resumen_tiene_tope():
    pedidos = []

    def manejador(req):
        pedidos.append(req.url.path)
        return httpx.Response(200, json={"data": []})

    api = _api_completa(manejador)
    api.MAX_RESUMENES_EN_MEMORIA = 2
    for periodo in ("2026-08", "2026-09", "2026-10"):
        api.resumen(CRED, RUT_EMPRESA, periodo, "compras")
    api.resumen(CRED, RUT_EMPRESA, "2026-10", "compras")
    assert len(pedidos) == 3  # el último sigue en memoria
    api.resumen(CRED, RUT_EMPRESA, "2026-08", "compras")
    assert len(pedidos) == 4  # el más antiguo salió


# ================================================================ 1B.7 ritmo

class _Cliente:
    def __init__(self):
        self.pedidos = []

    def post(self, url, headers=None, json=None):
        self.pedidos.append(url)
        return httpx.Response(200, json={"data": []})


def test_el_ritmo_se_lee_de_sii_ritmo_por_minuto(monkeypatch):
    monkeypatch.setenv("SII_RITMO_POR_MINUTO", "3")
    t, dormido = [0.0], []

    def dormir(segundos):
        dormido.append(segundos)
        t[0] += segundos

    api = ConectorApi(DETALLE, "t", cliente=_Cliente(), reloj=lambda: t[0], dormir=dormir)
    assert api.RITMO_POR_MINUTO == 3
    for _ in range(3):
        api._pedir(CRED, RUT_EMPRESA, P, "compras", 33)
    assert dormido == []
    api._pedir(CRED, RUT_EMPRESA, P, "compras", 33)  # la cuarta del mismo minuto espera
    assert dormido == [pytest.approx(60)]
    monkeypatch.delenv("SII_RITMO_POR_MINUTO")
    assert ConectorApi(DETALLE, "t", cliente=_Cliente()).RITMO_POR_MINUTO == 50 == ConectorApi.RITMO_POR_MINUTO
    assert ConectorApi(DETALLE, "t", cliente=_Cliente(), ritmo=20).RITMO_POR_MINUTO == 20
    for malo in (0, 61, "30", True):
        with pytest.raises(RuntimeError, match="ritmo"):
            ConectorApi(DETALLE, "t", cliente=_Cliente(), ritmo=malo)


def test_obtener_toma_el_ritmo_del_entorno_y_no_parte_con_uno_invalido(entorno_api):
    entorno_api.setenv("SII_API_URL_RESUMEN", RESUMEN)
    assert _obtener_sin_red().RITMO_POR_MINUTO == 50
    entorno_api.setenv("SII_RITMO_POR_MINUTO", "20")
    assert _obtener_sin_red().RITMO_POR_MINUTO == 20
    entorno_api.setenv("SII_RITMO_POR_MINUTO", "61")
    with pytest.raises(RuntimeError, match="SII_RITMO_POR_MINUTO"):
        conector_sii.obtener()


# ================================================================ 1B.8 defensa doble y comentarios

AUTORIZADAS = BASE + "/misii/empresas_autorizadas"


def test_empresas_autorizadas_solo_si_entra_la_propia_empresa():
    """Defensa doble (la sincronización también lo revisa, lote 1A.7): la consulta entrega las empresas de QUIEN
    ENTRA. Con la clave de un tercero o con el Mandatario Digital no se pide nada y se responde None (no se toca lo
    guardado)."""
    cli = _Cliente()
    cli.post = lambda url, headers=None, json=None: (cli.pedidos.append(url) or httpx.Response(
        200, json={"data": [{"usrEmpRut": 76086428, "usrEmpDv": "5"}]}))
    api = ConectorApi(DETALLE, "t", cliente=cli, urls_2_0={"empresas_autorizadas": AUTORIZADAS})
    assert api.empresas_autorizadas(CRED, RUT_EMPRESA) is None  # entra 11.111.111-1, la empresa es otra
    assert api.empresas_autorizadas(Credencial("mandatario", "22222222-2", "x"), RUT_EMPRESA) is None
    assert cli.pedidos == []
    propia = Credencial("clave", "76.086.428-5", "x")
    assert api.empresas_autorizadas(propia, RUT_EMPRESA) == [{"usrEmpRut": 76086428, "usrEmpDv": "5"}]
    assert cli.pedidos == [AUTORIZADAS]
    # sin dirección configurada, nada, entre quien entre
    assert ConectorApi(DETALLE, "t", cliente=_Cliente()).empresas_autorizadas(propia, RUT_EMPRESA) is None


def test_comentarios_del_conector_apuntan_a_lo_que_existe():
    texto = inspect.getdoc(ConectorApi)
    assert "DEMO-PROVEEDOR-SII.md" in texto and "SMS-Y-APIGATEWAY" not in texto
    assert "lo exige el proveedor, no el SII" in " ".join(texto.split())


# ================================================================ Codex ítem 1: RCV asíncrono (arreglos A1-A5)
# PLAN-INTEGRACION-CODEX-ETAPA1-2026-11-28.md, B.1. Las sondas S1, S2a-c, S3 y S6 de la revisión del 28-11-2026
# (_archivo/pruebas-auditoria-sii-2026-11-26/sondas-revision-codex-28-11/test_sonda_revision_asinc.py) pasaban mientras
# el defecto existía; aquí van con la aserción invertida. El flujo asíncrono sigue apagado: obtener() no entrega
# adaptador (sonda S4). Proveedor de mentira detrás de httpx.MockTransport: no sale nada a la red.

def _asincrono(proveedor, dormir=None, **kw):
    """Conector con el adaptador de prueba; `capturas` guarda cada pedido que llegó al transporte."""
    capturas = []

    def transporte(pedido):
        capturas.append(pedido)
        return proveedor.responder(pedido)

    cliente = httpx.Client(transport=httpx.MockTransport(transporte), trust_env=False)
    api = ConectorApi(ASINC + "/detalle-sincrono", "token-ficticio", cliente=cliente, url_resumen=ASINC + "/resumen",
                      flujo_asincrono=proveedor, dormir=dormir or (lambda s: None), **kw)
    return api, capturas


def _rutas(capturas):
    return [p.url.path for p in capturas]


@pytest.mark.parametrize("url", [
    "https://otro-host.invalid/solicitud",  # otro host, p. ej. una dirección que el adaptador leyó de una respuesta
    "https://rcv.invalid:8443/solicitud",  # el mismo host en otro puerto
    "https://rcv.invalid@otro-host.invalid/solicitud",  # el host de verdad es el que va después de la @
    "https://usuario@rcv.invalid/solicitud",  # usuario y clave no van en la dirección
    "https://{rut}.rcv.invalid/solicitud",  # un host armado con un marcador
])
def test_a1_la_consulta_asincrona_solo_va_al_origen_de_sii_api_url(url):
    """Invierte la sonda S1 (test_s1_consultar_no_fija_el_host): el adaptador podía mandar el token del proveedor y la
    clave del contribuyente a cualquier host https. Ahora `consultar` acepta solo el origen de SII_API_URL (esquema,
    host y puerto) y, si no calza, lanza RuntimeError antes de enviar."""
    proveedor = ProveedorAsincronoSimulado()
    proveedor.url_solicitud = url
    api, capturas = _asincrono(proveedor)
    with pytest.raises(RuntimeError, match="mismo origen que SII_API_URL"):
        api.descargar(CRED_ASINC, RUT_ASINC, P, "compras")
    assert _rutas(capturas) == ["/resumen"]  # no salió nada más: ni el token ni la clave
    assert {p.url.host for p in capturas} == {"rcv.invalid"}


@pytest.mark.parametrize("url", ["https://RCV.invalid/solicitud", "https://rcv.invalid:443/solicitud"])
def test_a1_el_mismo_origen_escrito_de_otra_forma_se_acepta(url):
    proveedor = ProveedorAsincronoSimulado()
    proveedor.url_solicitud = url
    api, capturas = _asincrono(proveedor)
    _, lineas = rcv.leer(api.descargar(CRED_ASINC, RUT_ASINC, P, "compras"))
    assert len(lineas) == proveedor.cantidad
    assert _rutas(capturas) == ["/resumen", "/solicitud", "/estado", "/estado", "/detalle"]


class _PegaLaReferencia(ProveedorAsincronoSimulado):
    """Adaptador que no cumple el contrato: pega la referencia en la plantilla en vez de usar {referencia}."""

    def estado(self, referencia, consultar):
        return consultar(ASINC + "/estado/" + referencia).get("estado")


def test_a2_una_referencia_con_llaves_pegada_en_la_plantilla_no_revienta_ni_sale():
    """Invierte la sonda S2a (test_s2a_referencia_con_llaves_revienta_con_keyerror): «lote{x}» pegada en la plantilla
    reventaba con KeyError dentro de `_pedir`. Ahora `consultar` la rechaza antes de enviar."""
    proveedor = _PegaLaReferencia()
    proveedor.referencia = "lote{x}"
    api, capturas = _asincrono(proveedor)
    with pytest.raises(RuntimeError, match=r"solo por el marcador \{referencia\}"):
        api.descargar(CRED_ASINC, RUT_ASINC, P, "compras")
    assert _rutas(capturas) == ["/resumen", "/solicitud"]


@pytest.mark.parametrize("referencia", ["{rut}/../x?y=1", "{rut}", "../x", "a/b", "a?b=1", "a#b", "50%", "a b"])
def test_a2_una_referencia_pegada_que_cambiaria_la_direccion_se_rechaza_antes_de_enviar(referencia):
    """Invierte la primera parte de la sonda S2b (test_s2b_referencia_sin_escapar_se_formatea_y_altera_la_url): pegada
    en la plantilla, «{rut}» se expandía con el RUT de la empresa y «/», «?» o «..» cambiaban la ruta."""
    proveedor = _PegaLaReferencia()
    proveedor.referencia = referencia
    api, capturas = _asincrono(proveedor)
    with pytest.raises(RuntimeError, match=r"solo por el marcador \{referencia\}"):
        api.descargar(CRED_ASINC, RUT_ASINC, P, "compras")
    assert _rutas(capturas) == ["/resumen", "/solicitud"]


def test_a2_una_referencia_sin_caracteres_especiales_pegada_da_lo_mismo_que_el_marcador():
    proveedor = _PegaLaReferencia()
    proveedor.referencia = "Lote-7.A_b~"  # quote() no la cambia: pegarla o usar el marcador es lo mismo

    def responder(pedido, original=proveedor.responder):
        if pedido.url.path.startswith("/estado/"):
            return httpx.Response(200, json={"estado": "listo"})
        return original(pedido)

    proveedor.responder = responder
    api, capturas = _asincrono(proveedor)
    assert api.descargar(CRED_ASINC, RUT_ASINC, P, "compras")
    assert _rutas(capturas) == ["/resumen", "/solicitud", "/estado/Lote-7.A_b~", "/detalle"]


@pytest.mark.parametrize("referencia,tramo", [
    ("{rut}/../x?y=1", "%7Brut%7D%2F..%2Fx%3Fy%3D1"), ("{rut}", "%7Brut%7D"), ("a#b c", "a%23b%20c"),
    ("50%", "50%25"), ("Lote-7.A_b~", "Lote-7.A_b~")])
def test_a2_la_referencia_entra_por_el_marcador_escapada_en_un_solo_tramo(referencia, tramo):
    """Invierte la segunda parte de la sonda S2b: por el marcador {referencia} la referencia queda escapada con
    quote(referencia, safe="") en un solo tramo de la ruta. No cambia la ruta, no agrega parámetros y «{rut}» no se
    expande con el RUT."""
    vistos = []

    class Adaptador(ProveedorAsincronoSimulado):
        def responder(self, pedido):
            ruta = pedido.url.path
            if ruta.startswith(("/estado/", "/detalle/")):
                vistos.append(pedido.url.raw_path.decode("ascii"))
                if ruta.startswith("/estado/"):
                    return httpx.Response(200, json={"estado": "listo"})
                return httpx.Response(200, json={"data": self.filas})
            return super().responder(pedido)

        def estado(self, referencia, consultar):
            return consultar(ASINC + "/estado/{referencia}", referencia=referencia).get("estado")

        def detalle(self, referencia, consultar):
            return consultar(ASINC + "/detalle/{referencia}?libro={libro}", referencia=referencia).get("data")

    proveedor = Adaptador()
    proveedor.referencia = referencia
    api, _ = _asincrono(proveedor)
    _, lineas = rcv.leer(api.descargar(CRED_ASINC, RUT_ASINC, P, "compras"))
    assert len(lineas) == proveedor.cantidad
    assert vistos == ["/estado/" + tramo, "/detalle/" + tramo + "?libro=compras"]
    assert RUT_ASINC not in "".join(vistos)


@pytest.mark.parametrize("plantilla", [
    "/solicitud/{x}", "/solicitud/{referencia}",  # un marcador desconocido; {referencia} antes de tener una
    "/solicitud/{rut.__class__}", "/solicitud/{rut[0]}", "/solicitud/{rut!r}", "/solicitud/{rut:>40}",  # más que un nombre
    "/solicitud/{}", "/solicitud/{0}", "/solicitud/{", "/solicitud/}"])  # posicionales o llaves sueltas
def test_a2_la_plantilla_solo_admite_los_marcadores_conocidos(plantilla):
    proveedor = ProveedorAsincronoSimulado()
    proveedor.url_solicitud = ASINC + plantilla
    api, capturas = _asincrono(proveedor)
    with pytest.raises(RuntimeError, match="marcadores"):
        api.descargar(CRED_ASINC, RUT_ASINC, P, "compras")
    assert _rutas(capturas) == ["/resumen"]


@pytest.mark.parametrize("fase", ["solicitar", "estado", "detalle"])
def test_a2_un_error_propio_del_adaptador_sale_como_sii_no_disponible_con_frase_fija(fase, caplog):
    """Invierte la sonda S2c (test_s2c_error_propio_del_adaptador_no_se_traduce): un adaptador que falla con su propio
    error (aquí un KeyError por un campo que no vino) ya no sale tal cual: sale SiiNoDisponible con la frase fija
    «consulta asíncrona RCV con error del adaptador», sin arrastrar el error original ni su texto."""
    class Adaptador(ProveedorAsincronoSimulado):
        def solicitar(self, consultar):
            respuesta = consultar(self.url_solicitud)
            return respuesta["campo-76086428-que-no-vino"] if fase == "solicitar" else respuesta["referencia"]

        def estado(self, referencia, consultar):
            respuesta = consultar(ASINC + "/estado")
            return respuesta["campo-76086428-que-no-vino"] if fase == "estado" else respuesta["estado"]

        def detalle(self, referencia, consultar):
            respuesta = consultar(ASINC + "/detalle")
            return respuesta["campo-76086428-que-no-vino"] if fase == "detalle" else respuesta["data"]

    proveedor = Adaptador()
    proveedor.estados = iter(("listo",))
    api, _ = _asincrono(proveedor)
    frase = "consulta asíncrona RCV con error del adaptador"
    with caplog.at_level("WARNING", logger="kickoffiva.sii"), pytest.raises(SiiNoDisponible) as error:
        api.descargar(CRED_ASINC, RUT_ASINC, P, "compras")
    assert type(error.value) is SiiNoDisponible and str(error.value) == frase
    assert conector_sii.motivo_registrable(error.value) == frase
    assert error.value.__cause__ is None and error.value.__suppress_context__  # el KeyError no viaja con él
    assert "KeyError" in caplog.text and "76086428" not in caplog.text
    assert api.detalle_rcv(CRED_ASINC, RUT_ASINC, P, "compras") is None


@pytest.mark.parametrize("forma", ["tapado", "envuelto", "como_error_del_sii"])
def test_a2_un_rechazo_de_consultar_no_se_pierde_aunque_el_adaptador_lo_tape(forma):
    """Lo que `consultar` se niega a enviar es un error de programación del adaptador: sale como RuntimeError aunque el
    adaptador lo tape o lo envuelva (también en un error del SII), y después de eso `consultar` no envía nada más."""
    class Adaptador(ProveedorAsincronoSimulado):
        def solicitar(self, consultar):
            try:
                consultar("https://otro-host.invalid/solicitud")
            except RuntimeError as rechazo:
                if forma == "envuelto":
                    raise ValueError("otra cosa") from rechazo
                if forma == "como_error_del_sii":
                    raise SiiNoDisponible("consulta asíncrona RCV no completada") from rechazo
            return consultar(self.url_solicitud).get("referencia")

    api, capturas = _asincrono(Adaptador())
    with pytest.raises(RuntimeError, match="mismo origen que SII_API_URL"):
        api.descargar(CRED_ASINC, RUT_ASINC, P, "compras")
    assert _rutas(capturas) == ["/resumen"]


@pytest.mark.parametrize("otra", [7, ".", "..", "a\nb", "a\x00b", "x" * 513, "   ", ""])
def test_a2_una_referencia_que_no_es_valida_en_consultar_se_rechaza(otra):
    """Revisión de Opus del lote 1B, hallazgo 4: la referencia que el adaptador pasa a `consultar(referencia=...)` se
    revisaba solo como texto. Una distinta de la de `solicitar` (por ejemplo un id que vino en la respuesta de estado)
    podía ser «..»: quote() la deja igual y httpx la normaliza como tramo de la ruta, así que «/estado/{referencia}»
    terminaba en «/» con el token y la clave en el cuerpo. Ahora pasa la misma revisión que la de `solicitar`
    (_referencia_valida) y, si no la cumple, `consultar` lanza RuntimeError antes de enviar."""
    class Adaptador(ProveedorAsincronoSimulado):
        def estado(self, referencia, consultar):
            return consultar(ASINC + "/estado/{referencia}", referencia=otra).get("estado")

    api, capturas = _asincrono(Adaptador())
    with pytest.raises(RuntimeError, match="referencia válida"):
        api.descargar(CRED_ASINC, RUT_ASINC, P, "compras")
    assert _rutas(capturas) == ["/resumen", "/solicitud"]


@pytest.mark.parametrize("pausas", [(86400.0,), (600.5,), (300.0, 300.5), (0.0,) * 11])
def test_a3_las_pausas_del_flujo_tienen_tope_al_crear_el_conector(pausas):
    """Invierte la sonda S3 (test_s3_pausas_sin_tope): un adaptador con una pausa de un día dormía 86.400 s, muy por
    sobre el bloqueo de la empresa (30 minutos, sincronizar_sii.BLOQUEO), que se renueva recién después de descargar.
    Ahora la suma de pausas_estado no puede pasar de 600 s ni haber más de 10 pausas (cada pausa es una consulta de
    estado más): ValueError al crear el conector, sin pedir nada."""
    proveedor = ProveedorAsincronoSimulado()
    proveedor.pausas_estado = pausas
    with pytest.raises(ValueError, match="pausas"):
        _asincrono(proveedor)
    assert proveedor.pedidos == []


def _reloj_que_avanza_al_dormir():
    """(reloj, dormir, dormido): `dormir` anota la pausa y mueve el reloj lo mismo, como time.monotonic y time.sleep."""
    t, dormido = [0.0], []

    def dormir(segundos):
        dormido.append(segundos)
        t[0] += segundos

    return (lambda: t[0]), dormir, dormido, t


def test_a3_un_flujo_con_sus_pausas_al_tope_cabe_en_el_tope_de_la_descarga():
    """Un tipo sobre 1.000 con las pausas al tope del adaptador (600 s) cabe en el tope de tiempo de un `descargar`
    (MAX_ASINCRONO_SEGUNDOS), que es la mitad del bloqueo de la empresa (sincronizar_sii.BLOQUEO)."""
    assert ConectorApi.MAX_PAUSAS_ESTADO_SEGUNDOS == 600 and ConectorApi.MAX_PAUSAS_ESTADO == 10
    assert ConectorApi.MAX_PAUSAS_ESTADO_SEGUNDOS < ConectorApi.MAX_ASINCRONO_SEGUNDOS
    assert ConectorApi.MAX_ASINCRONO_SEGUNDOS <= sync.BLOQUEO.total_seconds() / 2
    for pausas in ((600.0,), (300.0, 300.0), (0.0,) * 10, ()):
        proveedor = ProveedorAsincronoSimulado()
        proveedor.pausas_estado = pausas
        proveedor.estados = iter(("pendiente",) * len(pausas) + ("listo",))
        reloj, dormir, dormido, _ = _reloj_que_avanza_al_dormir()
        api, _ = _asincrono(proveedor, dormir=dormir, reloj=reloj)
        assert api.descargar(CRED_ASINC, RUT_ASINC, P, "compras")
        assert dormido == list(pausas)


class _DosTiposSobreMil(ProveedorAsincronoSimulado):
    """Facturas (33) y facturas exentas (34) con más de 1.000 documentos cada una en el mismo libro."""

    pausas_estado = (300.0, 300.0)

    def responder(self, pedido):
        if pedido.url.path == "/resumen":
            self.pedidos.append(("resumen", None))
            return httpx.Response(200, json={"data": [
                {"rsmnTipoDocInteger": t, "rsmnLink": True, "rsmnTotDoc": self.cantidad, "rsmnMntExe": 0,
                 "rsmnMntNeto": self.cantidad, "rsmnMntIVA": 0, "rsmnMntTotal": self.cantidad} for t in (33, 34)]})
        return super().responder(pedido)


def test_a3_el_tope_de_tiempo_es_por_descarga_aunque_haya_dos_tipos_sobre_mil():
    """Revisión de Opus del lote 1B, hallazgo 3: el tope de 600 s era por flujo (por tipo). Con dos tipos sobre 1.000
    en el mismo libro, un solo `descargar` dormía 1.200 s, y el bloqueo de la empresa se renueva recién después de
    descargar. Ahora cada `descargar` tiene MAX_ASINCRONO_SEGUNDOS en total, medidos con el reloj del conector: antes
    de una pausa que lo pasaría sale RcvAsincronoPendiente (la sincronización la saca de la cola de 15 minutos)."""
    proveedor = _DosTiposSobreMil()
    proveedor.estados = iter(("pendiente", "pendiente", "listo") * 2)
    reloj, dormir, dormido, _ = _reloj_que_avanza_al_dormir()
    api, capturas = _asincrono(proveedor, dormir=dormir, reloj=reloj)
    with pytest.raises(conector_sii.RcvAsincronoPendiente):
        api.descargar(CRED_ASINC, RUT_ASINC, P, "compras")
    assert sum(dormido) < ConectorApi.MAX_ASINCRONO_SEGUNDOS  # antes: 1.200 s y el libro completo
    # el segundo tipo alcanza a pedir su solicitud y su primer estado (en 600 s); su primera pausa llegaría al tope
    assert dormido == [300.0, 300.0]
    assert _rutas(capturas) == ["/resumen", "/solicitud", "/estado", "/estado", "/estado", "/detalle",
                                "/solicitud", "/estado"]
    assert api.detalle_rcv(CRED_ASINC, RUT_ASINC, P, "compras") is None  # nada a medias


def test_a3_el_tope_de_la_descarga_cuenta_tambien_lo_que_tardan_las_consultas():
    """El tope se mide con el reloj del conector, no sumando pausas: si el proveedor tarda, la descarga corta antes.
    Una consulta asíncrona tampoco sale cuando el tope ya se cumplió."""
    proveedor = ProveedorAsincronoSimulado()
    proveedor.pausas_estado = (300.0, 300.0)
    proveedor.estados = iter(("pendiente", "pendiente", "listo"))
    reloj, dormir, dormido, t = _reloj_que_avanza_al_dormir()

    def responder(pedido, original=proveedor.responder):
        t[0] += 150  # cada consulta tarda 150 s
        return original(pedido)

    proveedor.responder = responder
    api, capturas = _asincrono(proveedor, dormir=dormir, reloj=reloj)
    with pytest.raises(conector_sii.RcvAsincronoPendiente):
        api.descargar(CRED_ASINC, RUT_ASINC, P, "compras")
    # resumen (150), solicitud (300), estado (450), la primera pausa (750) y otro estado (900): la segunda pausa
    # llegaría a 1.200. Contando solo las pausas (600 s) habría cabido.
    assert dormido == [300.0] and _rutas(capturas) == ["/resumen", "/solicitud", "/estado", "/estado"]

    proveedor = ProveedorAsincronoSimulado()
    proveedor.estados = iter(("listo",))
    reloj, dormir, dormido, t = _reloj_que_avanza_al_dormir()

    def lento(pedido, original=proveedor.responder):
        t[0] += 450
        return original(pedido)

    proveedor.responder = lento
    api, capturas = _asincrono(proveedor, dormir=dormir, reloj=reloj)
    with pytest.raises(conector_sii.RcvAsincronoPendiente):
        api.descargar(CRED_ASINC, RUT_ASINC, P, "compras")
    # resumen (450) y solicitud (900): el estado ya no sale
    assert dormido == [] and _rutas(capturas) == ["/resumen", "/solicitud"]


def test_a4_si_sigue_pendiente_sale_rcv_asincrono_pendiente():
    """Antes salía un SiiNoDisponible común y la empresa quedaba en la cola de 15 minutos, pidiendo una solicitud nueva
    cada vez. RcvAsincronoPendiente hereda de RcvSobreLimite: la sincronización (lote 1A.4), que captura solo
    RcvSobreLimite, la saca de esa cola sin cambiar nada más."""
    proveedor = ProveedorAsincronoSimulado()
    proveedor.estados = iter(("pendiente",) * 3)
    api, capturas = _asincrono(proveedor)
    with pytest.raises(conector_sii.RcvAsincronoPendiente) as error:
        api.descargar(CRED_ASINC, RUT_ASINC, P, "compras")
    assert isinstance(error.value, RcvSobreLimite) and isinstance(error.value, SiiNoDisponible)
    assert str(error.value) == conector_sii.RcvAsincronoPendiente.MOTIVO == "consulta asíncrona RCV sigue pendiente"
    assert conector_sii.motivo_registrable(error.value) == conector_sii.RcvAsincronoPendiente.MOTIVO
    assert _rutas(capturas) == ["/resumen", "/solicitud", "/estado", "/estado", "/estado"]  # sin pedir el detalle


@pytest.mark.parametrize("estado", ["fallido", "otro", None])
def test_a4_un_estado_que_no_es_listo_ni_pendiente_sigue_siendo_sii_no_disponible(estado):
    proveedor = ProveedorAsincronoSimulado()
    proveedor.estados = iter((estado,))
    api, _ = _asincrono(proveedor)
    with pytest.raises(SiiNoDisponible, match="no completada") as error:
        api.descargar(CRED_ASINC, RUT_ASINC, P, "compras")
    assert not isinstance(error.value, RcvSobreLimite)  # reintentar sí puede servir


def test_a5_la_solicitud_asincrona_no_se_repite_con_auth_cache_0(caplog):
    """Invierte la sonda S6 (test_s6_solicitud_se_repite_con_auth_cache_0): con un 401 de sesión caída, la solicitud,
    que no es idempotente (cada una puede abrir un trámite nuevo y cobrarse), se repetía con auth_cache=0. Ahora el
    flujo le pasa a `solicitar` una variante de `consultar` que no repara la sesión: sale «HTTP 401: sesión del SII
    caída» sin repetirse, y la persona conserva su único auth_cache=0 para las consultas que sí se pueden repetir."""
    sesion_caida = httpx.Response(401, headers={"X-Auth-Session-Problem": "1"})
    proveedor = ProveedorAsincronoSimulado()
    proveedor.respuestas_http["solicitud"] = lambda pedido: sesion_caida
    api, _ = _asincrono(proveedor)
    with caplog.at_level("WARNING", logger="kickoffiva.sii"), pytest.raises(SiiNoDisponible) as error:
        api.descargar(CRED_ASINC, RUT_ASINC, P, "compras")
    assert type(error.value) is SiiNoDisponible and str(error.value) == "HTTP 401: sesión del SII caída"
    assert proveedor.pedidos == [("resumen", None), ("solicitud", None)]
    assert "la solicitud asíncrona RCV no se repite" in caplog.text
    assert api._identidad_credencial(CRED_ASINC) not in api._sesion_sin_arreglo  # no se intentó ninguna reparación
    # el estado sí se puede repetir: usa la reparación de siempre (una vez, con auth_cache=0)
    del proveedor.respuestas_http["solicitud"]
    proveedor.pedidos.clear()
    proveedor.respuestas_http["estado"] = lambda pedido: (httpx.Response(200, json={"estado": "listo"})
                                                         if pedido.url.params.get("auth_cache") == "0" else sesion_caida)
    assert api.descargar(CRED_ASINC, RUT_ASINC, P, "compras")
    assert proveedor.pedidos == [("solicitud", None), ("estado", None), ("estado", "0"), ("detalle", None)]


def test_a5_el_protocolo_dice_que_el_contrato_esta_por_confirmar():
    doc = " ".join(conector_sii.FlujoAsincronoRCV.__doc__.split())
    assert doc.startswith("Adapta las tres operaciones del flujo asíncrono (contrato por confirmar).")
    assert "confirmadas por el proveedor" not in doc


def test_el_flujo_asincrono_sigue_apagado_en_obtener(entorno_api):
    """La sonda S4 (test_s4_obtener_no_conecta_el_flujo) describe lo que se quiere hasta la prueba real: obtener() no
    entrega adaptador, así que en producción más de 1.000 documentos siempre es RcvSobreLimite."""
    entorno_api.setenv("SII_API_URL_RESUMEN", RESUMEN)
    api = _obtener_sin_red()
    assert isinstance(api, ConectorApi) and api._flujo_asincrono is None and api._pausas_estado == ()


@pytest.mark.parametrize("referencia", [".", "..", "a\nb", "a\x00b", "x" * 513, "   ", ""])
def test_a2_una_referencia_que_no_sirve_como_tramo_de_la_ruta_se_rechaza(referencia):
    """«.» y «..» pasan sin cambio por quote() y, como tramo de la ruta, la acortan; una referencia con caracteres de
    control o enorme tampoco es una referencia opaca razonable."""
    proveedor = ProveedorAsincronoSimulado()
    proveedor.referencia = referencia
    api, capturas = _asincrono(proveedor)
    with pytest.raises(SiiNoDisponible, match="sin referencia válida"):
        api.descargar(CRED_ASINC, RUT_ASINC, P, "compras")
    assert _rutas(capturas) == ["/resumen", "/solicitud"]


# ================================================================ Codex ítem 3: reintentos y registro (arreglos C1-C4)
# PLAN-INTEGRACION, B.1. Sondas de la revisión: _archivo/pruebas-auditoria-sii-2026-11-26/sondas-revision-codex-28-11/
# test_rev_item3.py. Las 6 pruebas de Codex de este ítem están en test_conector_api_documentado.py.

class _Rechazos:
    """Proveedor de mentira que responde siempre `codigo` y lleva la racha de 402/429 en el orden en que los atiende
    (la que cuenta para su bloqueo de 24 horas a las 10 seguidas). Lo pueden compartir varios conectores: es la misma
    conexión del proveedor."""

    def __init__(self, codigo=429):
        self.codigo, self.pedidos, self.racha = codigo, [], 0

    def post(self, url, headers=None, json=None):
        self.pedidos.append(url)
        self.racha = self.racha + 1 if self.codigo in (402, 429) else 0
        return httpx.Response(self.codigo)


def _hasta_el_freno(api):
    """Consulta hasta que el freno propio corta; devuelve cuántos rechazos del proveedor recibió el conector."""
    rechazos = 0
    while True:
        try:
            api._pedir(CRED, RUT_EMPRESA, P, "compras", 33)
        except conector_sii.ProveedorSinCupo as error:
            if str(error).startswith("freno:"):
                return rechazos
            rechazos += 1


def test_c1_el_freno_del_conector_sale_de_sii_freno_402_429(monkeypatch):
    """Contrato 0.5: SII_FRENO_402_429 (de 1 a 8, 8 sin valor) ya no solo se lee: es el freno que usa el conector."""
    monkeypatch.setenv("SII_FRENO_402_429", "4")
    cli = _Rechazos()
    api = ConectorApi(DETALLE, "t", cliente=cli)
    assert api.FRENO_402_429 == 4 and ConectorApi.FRENO_402_429 == 8  # el de la clase sigue siendo el por omisión
    assert _hasta_el_freno(api) == 4 and len(cli.pedidos) == 4
    # con argumento manda el argumento
    cli = _Rechazos(402)
    assert _hasta_el_freno(ConectorApi(DETALLE, "t", cliente=cli, freno=2)) == 2 and len(cli.pedidos) == 2
    monkeypatch.delenv("SII_FRENO_402_429")
    cli = _Rechazos()
    assert _hasta_el_freno(ConectorApi(DETALLE, "t", cliente=cli)) == 8 == ConectorApi.FRENO_402_429


def test_c1_obtener_toma_el_freno_del_entorno_y_no_parte_con_uno_invalido(entorno_api):
    entorno_api.setenv("SII_API_URL_RESUMEN", RESUMEN)
    assert _obtener_sin_red().FRENO_402_429 == 8
    entorno_api.setenv("SII_FRENO_402_429", "4")
    assert _obtener_sin_red().FRENO_402_429 == 4
    entorno_api.setenv("SII_FRENO_402_429", "9")
    with pytest.raises(RuntimeError, match="SII_FRENO_402_429"):
        conector_sii.obtener()


def test_c1_dos_jobs_con_freno_4_no_llegan_a_los_10_rechazos_del_proveedor(monkeypatch):
    """Convierte la sonda test_rev_dos_procesos_sobre_la_misma_conexion_suman_16_rechazos: el Job diario y el de
    pendientes sobre la misma conexión sumaban 2 × 8 = 16 rechazos seguidos, sobre los 10 que la bloquean 24 horas. Con
    la receta de 1D.5 (SII_FRENO_402_429=4 en cada uno) suman 8."""
    monkeypatch.setenv("SII_FRENO_402_429", "4")
    proveedor = _Rechazos(402)
    diario, pendientes = ConectorApi(DETALLE, "t", cliente=proveedor), ConectorApi(DETALLE, "t", cliente=proveedor)
    assert _hasta_el_freno(diario) + _hasta_el_freno(pendientes) == 8
    assert proveedor.racha == 8 < 10


def test_c3_el_conector_advierte_que_el_freno_no_garantiza_quedar_bajo_10():
    """Codex borró la advertencia al agregar la reserva de cupo, pero sigue siendo cierta: las sondas
    test_rev_un_200_que_llega_tarde_reinicia_el_freno_y_el_proveedor_llega_a_10 y test_rev_dos_procesos_… lo muestran
    (una respuesta buena que llega tarde deja la cuenta en cero; dos procesos suman los suyos)."""
    texto = " ".join(inspect.getdoc(ConectorApi).split())
    assert "no garantiza quedar bajo 10" in texto
    assert "SII_FRENO_402_429" in texto and "4 y 4" in texto


def _en_un_hilo(funcion, segundos=5):
    """Corre `funcion` en un hilo aparte y devuelve (sigue_viva, error): si el conector quedara girando, la prueba
    falla en vez de colgarse."""
    resultado = {}

    def correr():
        try:
            funcion()
        except Exception as e:  # noqa: BLE001 - se compara afuera
            resultado["error"] = e

    hilo = threading.Thread(target=correr, daemon=True)
    hilo.start()
    hilo.join(segundos)
    return hilo.is_alive(), resultado.get("error")


def test_c4_un_reloj_quieto_con_un_dormir_que_no_duerme_no_queda_girando():
    """Invierte la sonda test_rev_reloj_quieto_y_dormir_vacio_quedan_girando: con un reloj que no avanza y un `dormir`
    que no hace nada (algo común en pruebas), la espera del ritmo quedaba girando para siempre. Ahora, si después de
    dormir el reloj no se movió, lanza RuntimeError («reloj y dormir no avanzan») sin enviar nada más."""
    llamadas = []
    cli = _Cliente()
    api = ConectorApi(DETALLE, "t", cliente=cli, reloj=lambda: 0.0, dormir=llamadas.append, ritmo=1)
    sigue, error = _en_un_hilo(lambda: [api._pedir(CRED, RUT_EMPRESA, P, "compras", 33) for _ in range(2)])
    assert not sigue
    assert type(error) is RuntimeError and "reloj y dormir no avanzan" in str(error)
    assert llamadas == [60.0] and len(cli.pedidos) == 1


def test_c4_esperas_cortas_sin_avance_tambien_cortan_al_sumar_un_segundo():
    marcas = iter([0.0])
    llamadas = []
    cli = _Cliente()
    api = ConectorApi(DETALLE, "t", cliente=cli, reloj=lambda: next(marcas, 59.75), dormir=llamadas.append, ritmo=1)
    sigue, error = _en_un_hilo(lambda: [api._pedir(CRED, RUT_EMPRESA, P, "compras", 33) for _ in range(2)])
    assert not sigue and type(error) is RuntimeError and "reloj y dormir no avanzan" in str(error)
    assert llamadas == [0.25] * 4 and len(cli.pedidos) == 1


def test_c4_un_reloj_que_avanza_poco_a_poco_no_corta():
    t = [0.0]

    def dormir(segundos):
        t[0] += min(segundos, 0.5)  # duerme menos de lo pedido, pero el reloj se mueve

    cli = _Cliente()
    api = ConectorApi(DETALLE, "t", cliente=cli, reloj=lambda: t[0], dormir=dormir, ritmo=1)
    sigue, error = _en_un_hilo(lambda: [api._pedir(CRED, RUT_EMPRESA, P, "compras", 33) for _ in range(2)])
    assert not sigue and error is None and len(cli.pedidos) == 2 and t[0] >= 60


MANDATARIO_DOC = Credencial("mandatario", "12345678-5", "ClaveInventada2")
EMPRESA_X, EMPRESA_Y = "76086428-5", "11111111-1"


def _api_url(manejador, **kw):
    """Conector con el proveedor de mentira de test_conector_api_documentado (responde según la dirección)."""
    cli = _ClienteDoc(manejador)
    return ConectorApi(DOC_DETALLE, "token", cliente=cli, tipos={"compras": (33,), "ventas": (33,)}, **kw), cli


def test_c2_un_403_en_la_reparacion_confirma_el_ingreso_y_quien_esperaba_repite_una_vez():
    """Invierte la sonda test_rev_403_en_la_reparacion_corta_el_reintento_simple_de_quien_esperaba. El Mandatario
    Digital (una persona para varias empresas) pierde la sesión en dos consultas a la vez. La de la empresa X repara
    (auth_cache=0) y recibe 403: el ingreso nuevo SÍ funcionó, pero esa persona no tiene permiso sobre X. La de la
    empresa Y esperaba el resultado: antes salía como «sesión caída» sin repetirse; ahora el 403 cuenta como ingreso
    confirmado y Y repite su consulta una vez, sin auth_cache=0 (no fuerza otro ingreso)."""
    y_llego, x_respondio = threading.Event(), threading.Event()
    veces_y = [0]
    resultado = {}

    def manejador(url):
        if "auth_cache=0" in url:  # la reparación de la empresa X
            assert y_llego.wait(10)
            x_respondio.set()
            return _error(403, "Sin permisos sobre el contribuyente")
        if EMPRESA_Y in url:
            veces_y[0] += 1
            if veces_y[0] == 1:
                y_llego.set()
                assert x_respondio.wait(10)
                return _error(401, SESION_1, cabeceras=CON_CABECERA)
            return _RespuestaDoc({"data": []})  # la sesión ya es nueva: responde bien
        if not hilo_y.is_alive() and "y" not in resultado:  # X sale primero; Y sale mientras X repara
            hilo_y.start()
        return _error(401, SESION_1, cabeceras=CON_CABECERA)

    api, cli = _api_url(manejador)

    def empresa_y():
        try:
            resultado["y"] = api._pedir(MANDATARIO_DOC, EMPRESA_Y, P, "compras", 33)
        except Exception as e:  # noqa: BLE001 - se compara abajo
            resultado["y"] = e

    hilo_y = threading.Thread(target=empresa_y)
    with pytest.raises(conector_sii.SinPermiso):
        api._pedir(MANDATARIO_DOC, EMPRESA_X, P, "compras", 33)
    hilo_y.join(10)
    assert resultado["y"] == []  # antes: SiiNoDisponible("HTTP 401: sesión del SII caída")
    assert sum("auth_cache=0" in u for u in cli.pedidos) == 1 and len(cli.pedidos) == 4
    assert api._sesion_generacion == {api._identidad_credencial(MANDATARIO_DOC): 1} and not api._sesion_sin_arreglo


@pytest.mark.parametrize("respuesta", [
    pytest.param(lambda: _error(403, "Clave incorrecta para el contribuyente"), id="403_de_la_clave"),
    pytest.param(lambda: _error(404, "No encontrado"), id="404"),
    pytest.param(lambda: _error(401, SESION_1, cabeceras=CON_CABECERA), id="sigue_caida")])
def test_c2_otra_respuesta_en_la_reparacion_no_confirma_el_ingreso(respuesta):
    api, cli = _api_url(lambda url: respuesta() if "auth_cache=0" in url else _error(401, SESION_1,
                                                                                         cabeceras=CON_CABECERA))
    with pytest.raises(conector_sii.ErrorSII):
        api._pedir(MANDATARIO_DOC, EMPRESA_X, P, "compras", 33)
    assert api._sesion_generacion == {} and api._sesion_sin_arreglo == {api._identidad_credencial(MANDATARIO_DOC)}


@pytest.mark.parametrize("codigo", [402, 429])
def test_c2_un_402_o_429_en_la_reparacion_no_gasta_la_reparacion_de_la_persona(codigo):
    """La sonda test_rev_429_en_la_reparacion_deja_a_la_persona_sin_mas_reparaciones mostraba que un 429 en el
    auth_cache=0 dejaba a la persona sin reparaciones por el resto del proceso. Un 402 o un 429 es una respuesta del
    proveedor que dice que no atendió la consulta: no llegó a intentar el ingreso. Sale ProveedorSinCupo (cuenta para
    el freno) y la persona conserva su reparación para la próxima sesión caída."""
    api, cli = _api_url(lambda url: _error(codigo, "Demasiadas consultas") if "auth_cache=0" in url
                        else _error(401, SESION_1, cabeceras=CON_CABECERA))
    for vuelta in (1, 2):
        with pytest.raises(conector_sii.ProveedorSinCupo, match=f"HTTP {codigo}"):
            api._pedir(MANDATARIO_DOC, EMPRESA_X, P, "compras", 33)
        assert sum("auth_cache=0" in u for u in cli.pedidos) == vuelta  # la segunda vez vuelve a intentar reparar
    assert not api._sesion_sin_arreglo and api._sesion_generacion == {}
    assert api._seguidos_402_429 == 1  # el rechazo contó; el 401 de la vuelta siguiente dejó la racha en cero


@pytest.mark.parametrize("freno", [4, 8])
def test_c2_un_429_en_la_reparacion_no_hace_que_cada_hilo_que_esperaba_fuerce_la_suya(freno):
    """Revisión de Opus del lote 1B, hallazgo 2 (regresión de C2 con varios hilos). El Mandatario Digital pierde la
    sesión en 4 empresas a la vez (la sincronización usa 4 hilos) y el auth_cache=0 recibe 429. Como C2 ya no marcaba a
    la persona, cada hilo que esperaba forzaba después su propio auth_cache=0: 4 rechazos seguidos, y con la receta 4 y
    4 de 1D.5 eso tomaba el freno del proceso. Ahora los que esperaban ese intento no fuerzan otro: sale 1 auth_cache=0,
    1 «HTTP 429» y 3 «HTTP 401: sesión del SII caída», como antes de C2. Una consulta que salga después sí repara."""
    empresas = [EMPRESA_X, EMPRESA_Y, "22222222-2", "33333333-3"]
    juntos = threading.Barrier(len(empresas), timeout=10)
    candado, pedidos = threading.Lock(), []

    class Proveedor:
        def post(self, url, headers=None, json=None):
            with candado:
                pedidos.append(url)
                primeras = sum("auth_cache=0" not in u for u in pedidos) <= len(empresas)
            if "auth_cache=0" in url:
                # Como en el proveedor, el 429 llega después de los cuatro 401: se responde cuando el conector ya leyó
                # las otras tres respuestas (solo esta consulta sigue en vuelo).
                hasta = time.monotonic() + 10
                while api._en_vuelo > 1 and time.monotonic() < hasta:
                    time.sleep(0.005)
                return httpx.Response(429, text="Demasiadas consultas")
            if primeras:
                juntos.wait()  # las 4 consultas salen antes de que vuelva la primera
            return httpx.Response(401, text="Se debe volver a autenticar en el SII",
                                  headers={"X-Auth-Session-Problem": "1"})

    api = ConectorApi(DETALLE, "t", cliente=Proveedor(), freno=freno, ritmo=60)
    errores, guardar = [], threading.Lock()

    def una(rut):
        try:
            api._pedir(MANDATARIO_DOC, rut, P, "compras", 33)
        except Exception as e:  # noqa: BLE001 - se compara abajo
            with guardar:
                errores.append(str(e))

    hilos = [threading.Thread(target=una, args=(rut,), daemon=True) for rut in empresas]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join(10)
    assert not any(hilo.is_alive() for hilo in hilos)
    assert sum("auth_cache=0" in u for u in pedidos) == 1  # antes: 4
    assert sorted(errores) == ["HTTP 401: sesión del SII caída"] * 3 + ["HTTP 429"]
    assert api._seguidos_402_429 == 1 and not api._sesion_sin_arreglo and api._sesion_generacion == {}
    # la persona conserva su reparación (C2): una consulta posterior vuelve a forzar el ingreso, y el freno no saltó
    with pytest.raises(conector_sii.ProveedorSinCupo, match="^HTTP 429$"):
        api._pedir(MANDATARIO_DOC, EMPRESA_X, P, "compras", 33)
    assert sum("auth_cache=0" in u for u in pedidos) == 2


def test_c2_quien_salio_mientras_viajaba_la_reparacion_tampoco_fuerza_otra():
    """La consulta de la empresa Y sale cuando el auth_cache=0 de la empresa X ya viaja y vuelve con su 401 antes de
    que X reciba el 429. Ese intento ocurrió mientras la consulta de Y viajaba: Y no fuerza otro y sale como «sesión
    caída». Lo que cuenta es cuántos auth_cache=0 de la persona terminaron mientras la consulta viajaba."""
    reparando, y_recibio = threading.Event(), threading.Event()

    def manejador(url):
        if "auth_cache=0" in url:  # la reparación de X
            reparando.set()
            assert y_recibio.wait(10)
            return _error(429, "Demasiadas consultas")
        if EMPRESA_Y in url:
            y_recibio.set()
        return _error(401, SESION_1, cabeceras=CON_CABECERA)

    api, cli = _api_url(manejador, freno=8, ritmo=60)
    resultado = {}

    def empresa_x():
        try:
            api._pedir(MANDATARIO_DOC, EMPRESA_X, P, "compras", 33)
        except Exception as e:  # noqa: BLE001 - se compara abajo
            resultado["x"] = e

    hilo_x = threading.Thread(target=empresa_x, daemon=True)
    hilo_x.start()
    assert reparando.wait(10)
    with pytest.raises(SiiNoDisponible, match="^HTTP 401: sesión del SII caída$"):
        api._pedir(MANDATARIO_DOC, EMPRESA_Y, P, "compras", 33)
    hilo_x.join(10)
    assert isinstance(resultado["x"], conector_sii.ProveedorSinCupo) and str(resultado["x"]) == "HTTP 429"
    assert sum("auth_cache=0" in u for u in cli.pedidos) == 1 and len(cli.pedidos) == 3
