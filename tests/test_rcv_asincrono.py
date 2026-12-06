"""Descarga asíncrona del RCV con un proveedor ficticio, sin red."""

import httpx
import pytest

from app.miva import rcv
from app.miva.conector_sii import (
    ConectorApi,
    ConectorSimulado,
    Credencial,
    ProveedorSinCupo,
    RcvAsincronoPendiente,
    RcvSobreLimite,
    SiiNoDisponible,
)

RUT_EMPRESA = "12345678-5"  # ejemplo de pruebas
PERIODO = "2026-10"
CRED = Credencial("clave", RUT_EMPRESA, "clave-ficticia")
BASE = "https://rcv.invalid"


class ProveedorAsincronoSimulado(ConectorSimulado):
    """Plantea casos para el adaptador y simula sus tres respuestas detrás de HTTPX."""

    pausas_estado = (2.0, 4.0)
    url_solicitud = BASE + "/solicitud"

    def __init__(self):
        super().__init__()
        self.referencia = "referencia-ficticia"
        self.estados = iter(("pendiente", "listo"))
        self.pedidos = []
        self.cantidad = ConectorApi.MAX_DOCUMENTOS_SINCRONO + 1
        self.filas = [
            {"detTipoDoc": None, "detRutDoc": 11111111, "detDvDoc": "1",
             "detNroDoc": folio, "detFchDoc": "01/10/2026",
             "detMntExe": 0, "detMntNeto": 1, "detMntIVA": 0, "detMntTotal": 1}
            for folio in range(1, self.cantidad + 1)
        ]
        self.respuestas_http = {}

    def responder(self, pedido):
        fase = pedido.url.path.strip("/")
        self.pedidos.append((fase, pedido.url.params.get("auth_cache")))
        if fase in self.respuestas_http:
            return self.respuestas_http[fase](pedido)
        if fase == "resumen":
            return httpx.Response(200, json={"data": [
                {"rsmnTipoDocInteger": 33, "rsmnLink": True, "rsmnTotDoc": self.cantidad,
                 "rsmnMntExe": 0, "rsmnMntNeto": self.cantidad, "rsmnMntIVA": 0, "rsmnMntTotal": self.cantidad}
            ]})
        if fase == "solicitud":
            return httpx.Response(200, json={"referencia": self.referencia})
        if fase == "estado":
            return httpx.Response(200, json={"estado": next(self.estados)})
        assert fase in ("detalle", "detalle-sincrono")
        return httpx.Response(200, json={"data": self.filas})

    def solicitar(self, consultar):
        return consultar(self.url_solicitud).get("referencia")

    def estado(self, referencia, consultar):
        assert referencia == self.referencia
        return consultar(BASE + "/estado").get("estado")

    def detalle(self, referencia, consultar):
        assert referencia == self.referencia
        return consultar(BASE + "/detalle").get("data")


@pytest.fixture
def proveedor():
    return ProveedorAsincronoSimulado()


@pytest.fixture
def conectar(proveedor):
    with httpx.Client(transport=httpx.MockTransport(proveedor.responder), trust_env=False) as cliente:
        def crear(*, flujo=True, dormir=None):
            return ConectorApi(BASE + "/detalle-sincrono", "token-ficticio", cliente=cliente,
                               url_resumen=BASE + "/resumen", flujo_asincrono=proveedor if flujo else None,
                               dormir=dormir)
        yield crear


def _fases(proveedor):
    return [fase for fase, _ in proveedor.pedidos]


def test_rcv_grande_simulado_espera_y_devuelve_el_libro_completo(conectar, proveedor):
    pausas = []
    api = conectar(dormir=pausas.append)
    contenido = api.descargar(CRED, RUT_EMPRESA, PERIODO, "compras")
    libro, lineas = rcv.leer(contenido)
    assert libro == "compras"
    assert len(lineas) == proveedor.cantidad
    assert _fases(proveedor) == ["resumen", "solicitud", "estado", "estado", "detalle"]
    assert pausas == [2.0]


def test_hasta_mil_documentos_sigue_el_camino_sincrono(conectar, proveedor):
    proveedor.cantidad = ConectorApi.MAX_DOCUMENTOS_SINCRONO
    proveedor.filas.pop()
    _, lineas = rcv.leer(conectar().descargar(CRED, RUT_EMPRESA, PERIODO, "compras"))
    assert len(lineas) == proveedor.cantidad
    assert _fases(proveedor) == ["resumen", "detalle-sincrono"]


def test_sin_adaptador_el_rcv_sobre_limite_no_pide_detalle(conectar, proveedor):
    with pytest.raises(RcvSobreLimite):
        conectar(flujo=False).descargar(CRED, RUT_EMPRESA, PERIODO, "compras")
    assert _fases(proveedor) == ["resumen"]


def test_rcv_asincrono_pendiente_agota_las_consultas_sin_pedir_detalle(conectar, proveedor):
    proveedor.estados = iter(("pendiente", "pendiente", "pendiente"))
    pausas = []
    api = conectar(dormir=pausas.append)
    # arreglo A4 (28-11-2026): RcvAsincronoPendiente, que hereda de RcvSobreLimite (y este de SiiNoDisponible)
    with pytest.raises(RcvAsincronoPendiente, match="sigue pendiente"):
        api.descargar(CRED, RUT_EMPRESA, PERIODO, "compras")
    assert pausas == [2.0, 4.0]
    assert _fases(proveedor) == ["resumen", "solicitud", "estado", "estado", "estado"]
    assert api.detalle_rcv(CRED, RUT_EMPRESA, PERIODO, "compras") is None


@pytest.mark.parametrize("estado", ["fallido", "estado-ajeno", None])
def test_rcv_asincrono_rechaza_estado_no_exitoso(conectar, proveedor, estado):
    proveedor.estados = iter((estado,))
    with pytest.raises(SiiNoDisponible, match="no completada"):
        conectar().descargar(CRED, RUT_EMPRESA, PERIODO, "compras")
    assert _fases(proveedor) == ["resumen", "solicitud", "estado"]


def test_rcv_asincrono_rechaza_solicitud_sin_referencia(conectar, proveedor):
    proveedor.referencia = None
    with pytest.raises(SiiNoDisponible, match="sin referencia válida"):
        conectar().descargar(CRED, RUT_EMPRESA, PERIODO, "compras")
    assert _fases(proveedor) == ["resumen", "solicitud"]


@pytest.mark.parametrize("alteracion,motivo", [
    ("faltante", "no coincide con la cantidad"),
    ("tipo", "tipo distinto"),
    ("forma", "sin lista de documentos válida"),
])
def test_rcv_asincrono_no_entrega_un_libro_incompleto_o_invalido(conectar, proveedor, alteracion, motivo):
    proveedor.estados = iter(("listo",))
    if alteracion == "faltante":
        proveedor.filas.pop()
    elif alteracion == "tipo":
        proveedor.filas[-1]["detTipoDoc"] = 61
    else:
        proveedor.filas = [{"detalle": []}, None]
    api = conectar()
    with pytest.raises(SiiNoDisponible, match=motivo):
        api.descargar(CRED, RUT_EMPRESA, PERIODO, "compras")
    assert api.detalle_rcv(CRED, RUT_EMPRESA, PERIODO, "compras") is None


@pytest.mark.parametrize("fase,codigo", [("solicitud", 402), ("estado", 429), ("detalle", 402)])
def test_rcv_asincrono_corta_ante_un_rechazo_del_proveedor(conectar, proveedor, fase, codigo):
    proveedor.estados = iter(("listo",))
    proveedor.respuestas_http[fase] = lambda pedido: httpx.Response(codigo)
    api = conectar()
    with pytest.raises(ProveedorSinCupo, match=f"HTTP {codigo}"):
        api.descargar(CRED, RUT_EMPRESA, PERIODO, "compras")
    orden = ["resumen", "solicitud", "estado", "detalle"]
    assert _fases(proveedor) == orden[:orden.index(fase) + 1]


def test_rcv_asincrono_reusa_la_reparacion_de_sesion(conectar, proveedor):
    def estado(pedido):
        if pedido.url.params.get("auth_cache") == "0":
            return httpx.Response(200, json={"estado": "listo"})
        return httpx.Response(401, headers={"X-Auth-Session-Problem": "1"})

    proveedor.respuestas_http["estado"] = estado
    assert conectar().descargar(CRED, RUT_EMPRESA, PERIODO, "compras")
    assert proveedor.pedidos == [
        ("resumen", None), ("solicitud", None), ("estado", None), ("estado", "0"), ("detalle", None),
    ]


def test_rcv_asincrono_rechaza_http_antes_de_enviar(conectar, proveedor):
    proveedor.url_solicitud = "http://rcv.invalid/solicitud"
    with pytest.raises(RuntimeError, match="debe usar https://"):
        conectar().descargar(CRED, RUT_EMPRESA, PERIODO, "compras")
    assert _fases(proveedor) == ["resumen"]


@pytest.mark.parametrize("pausa", [-1, float("inf"), float("nan")])
def test_rcv_asincrono_exige_pausas_validas(conectar, proveedor, pausa):
    proveedor.pausas_estado = (pausa,)
    with pytest.raises(ValueError, match="pausas finitas y no negativas"):
        conectar()
    assert proveedor.pedidos == []

