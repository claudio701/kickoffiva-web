"""Clasificación de compras: reglas por proveedor y clasificación con IA (cliente simulado)."""

import dataclasses
import json
import uuid
from types import SimpleNamespace

import pytest

from app import clasificador
from app.miva import cuentas


@pytest.fixture()
def ia_encendida(monkeypatch):
    """CLASIFICADOR_IA=1 solo para la prueba que lo pide: por omisión está apagado y nada sale hacia la IA."""
    monkeypatch.setattr(clasificador, "config", dataclasses.replace(clasificador.config, clasificador_ia=True))


def _cliente_simulado(respuesta, llamado):
    class Mensajes:
        def create(self, **kw):
            llamado.append(kw)
            return SimpleNamespace(content=[SimpleNamespace(type="text", text=json.dumps(respuesta))])
    return SimpleNamespace(messages=Mensajes())


@pytest.mark.parametrize("proveedor,cuenta", [
    ("COMPAÑIA DE PETROLEOS DE CHILE COPEC S.A.", "5.2.06"),
    ("Enel Distribución Chile S.A.", "5.2.04"),
    ("Aguas Andinas S.A.", "5.2.04"),
    ("Inmobiliaria Los Robles Ltda", "5.2.03"),
    ("Distribuidora del Sur SpA", "5.1.01"),
    ("Banco de Chile", "5.3.01"),
    ("Panadería La Espiga", None),
])
def test_reglas(proveedor, cuenta):
    assert clasificador.por_reglas(proveedor) == cuenta


def test_ia_con_cliente_simulado(ia_encendida):
    llamado = []
    respuesta = {"clasificaciones": [{"id": 0, "cuenta": "5.2.05"}, {"id": 99, "cuenta": "5.2.01"},
                                     {"id": 1, "cuenta": "9.9.99"}, {"id": -1, "cuenta": "5.2.01"},
                                     {"id": True, "cuenta": "5.2.01"}]}
    r = clasificador.clasificar_con_ia([{"id": 1, "proveedor": "Estudio Pérez", "neto": 300000},
                                        {"id": 2, "proveedor": "X", "neto": 1}], cliente=_cliente_simulado(respuesta, llamado))
    assert r == {1: "5.2.05"}  # descarta órdenes ajenos y cuentas inválidas
    assert llamado[0]["output_config"]["format"]["type"] == "json_schema"
    assert "RUT" not in json.dumps(llamado[0]["messages"], ensure_ascii=False)


def test_ia_recibe_lo_minimo(ia_encendida):
    """Diseño h: cada proveedor una sola vez, con un número de orden local en vez del número del documento y un
    tramo en vez del monto; nunca RUT, folio ni fecha. La respuesta vale para todas las compras de ese proveedor."""
    llamado = []
    items = [{"id": 918273, "proveedor": "Estudio  Pérez Ltda", "neto": 347_911, "rut": "76086428-5", "folio": "4455"},
             {"id": 918274, "proveedor": "ESTUDIO PEREZ LTDA", "neto": 2_504_677},        # el mismo, escrito distinto
             {"id": 918275, "proveedor": "Ferretería El Clavo", "neto": 99_999},
             {"id": 918276, "proveedor": "Ferretería El Clavo", "neto": -45_001},         # nota de crédito
             {"id": 918277, "proveedor": "   ", "neto": 5},                               # sin nombre: no se envía
             {"id": 918278, "proveedor": "Máquinas del Sur", "neto": 1_000_000}]
    respuesta = {"clasificaciones": [{"id": 0, "cuenta": "5.2.05"}, {"id": 1, "cuenta": "5.2.01"}, {"id": 2, "cuenta": "1.2.01"}]}
    r = clasificador.clasificar_con_ia(items, cliente=_cliente_simulado(respuesta, llamado))
    assert r == {918273: "5.2.05", 918274: "5.2.05", 918275: "5.2.01", 918276: "5.2.01", 918278: "1.2.01"}
    assert len(llamado) == 1
    enviado = json.dumps({k: llamado[0][k] for k in ("system", "messages")}, ensure_ascii=False)
    contenido = llamado[0]["messages"][0]["content"]
    proveedores = json.loads(contenido[contenido.index("Proveedores (JSON):") + len("Proveedores (JSON):"):])
    assert proveedores == [{"id": 0, "proveedor": "Estudio Pérez Ltda", "tramo": "más de 1 millón"},
                           {"id": 1, "proveedor": "Ferretería El Clavo", "tramo": "hasta 100 mil"},
                           {"id": 2, "proveedor": "Máquinas del Sur", "tramo": "hasta 1 millón"}]
    for prohibido in ("9182", "347", "2504677", "2.504", "99999", "45001", "1000000", "76086428", "4455"):
        assert prohibido not in enviado  # ni números internos, ni montos, ni RUT, ni folio
    assert [clasificador.tramo(m) for m in (0, 100_000, 100_001, 1_000_000, 1_000_001, -3_000_000)] == [
        "hasta 100 mil", "hasta 100 mil", "hasta 1 millón", "hasta 1 millón", "más de 1 millón", "más de 1 millón"]


def test_ia_tope_de_proveedores(ia_encendida):
    llamado = []
    items = [{"id": i, "proveedor": f"Proveedor {i:04d}", "neto": 10} for i in range(clasificador.MAX_PROVEEDORES + 30)]
    respuesta = {"clasificaciones": [{"id": i, "cuenta": "5.2.01"} for i in range(clasificador.MAX_PROVEEDORES + 30)]}
    r = clasificador.clasificar_con_ia(items, cliente=_cliente_simulado(respuesta, llamado))
    assert sorted(r) == list(range(clasificador.MAX_PROVEEDORES))  # el resto queda pendiente
    assert "Proveedor 0200" not in llamado[0]["messages"][0]["content"]


def test_ia_apagada_no_envia_nada():
    """Por omisión (CLASIFICADOR_IA sin definir) no se llama al proveedor, aunque alguien invoque la función."""
    assert clasificador.ia_encendida() is False
    llamado = []
    r = clasificador.clasificar_con_ia([{"id": 1, "proveedor": "Estudio Pérez", "neto": 300000}],
                                       cliente=_cliente_simulado({"clasificaciones": [{"id": 0, "cuenta": "5.2.05"}]}, llamado))
    assert r == {} and llamado == []


def test_ia_falla_sin_romper(ia_encendida, caplog):
    class Malo:
        def create(self, **kw):
            raise RuntimeError("sin red: Estudio Secreto Ltda")
    assert clasificador.clasificar_con_ia([{"id": 1, "proveedor": "Estudio Secreto Ltda", "neto": 1}],
                                          cliente=SimpleNamespace(messages=Malo())) == {}
    assert "RuntimeError" in caplog.text and "Secreto" not in caplog.text  # el registro no repite lo enviado


COMPRAS_IA = ("Nro;Tipo Doc;Tipo Compra;RUT Proveedor;Razon Social;Folio;Fecha Docto;Fecha Recepcion;Fecha Acuse;"
              "Monto Exento;Monto Neto;Monto IVA Recuperable;Monto Iva No Recuperable;Codigo IVA No Rec.;Monto Total\n"
              "1;33;Del Giro;99520000-7;COPEC S.A.;1;05/10/2026;05/10/2026;;0;100000;19000;0;;119000\n"
              "2;33;Del Giro;76086428-5;Estudio Contable Pérez;2;06/10/2026;06/10/2026;;0;200000;38000;0;;238000\n")


def _empresa_con_compras(cliente, monkeypatch, compras=COMPRAS_IA):
    from app.rutas import miva as rutas_miva
    rutas_miva._limite_registro._marcas.clear()
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    cliente.post("/api/auth/register", json={"nombre": "Clas", "email": f"cl-{uuid.uuid4().hex[:6]}@example.com",
                                             "password": "clave-segura-1", "consentimiento": {"terminos": True}})
    cliente.post("/api/empresas", json={"nombre": "Pyme Clasifica", "rut": "11.111.111-1"})
    assert cliente.post("/api/rcv?periodo=2026-10", files={"archivo": ("c.csv", compras.encode(), "text/csv")}).status_code == 200


def test_rcv_clasifica_y_endpoint(cliente, monkeypatch, ia_encendida):
    _empresa_con_compras(cliente, monkeypatch)
    b = cliente.get("/api/contabilidad/balance?desde=2026-10&hasta=2026-10").json()
    assert next(c for c in b["cuentas"] if c["codigo"] == "5.2.06")["perdida"] == 100_000  # por regla

    vistos = []
    monkeypatch.setattr(clasificador, "clasificar_con_ia", lambda items: vistos.extend(items) or {i["id"]: "5.2.05" for i in items})
    r = cliente.post("/api/contabilidad/clasificar?periodo=2026-10").json()
    assert r == {"pendientes": 1, "clasificadas": 1, "total": 2}
    # la ruta entrega al clasificador solo el número interno, el nombre del proveedor y el monto: nunca el RUT
    assert [sorted(i) for i in vistos] == [["id", "neto", "proveedor"]]
    assert vistos[0]["proveedor"] == "Estudio Contable Pérez" and vistos[0]["neto"] == 200_000
    b = cliente.get("/api/contabilidad/balance?desde=2026-10&hasta=2026-10").json()
    assert next(c for c in b["cuentas"] if c["codigo"] == "5.2.05")["perdida"] == 200_000
    assert b["cuadra"] is True
    # ya no queda nada pendiente: no se vuelve a llamar
    vistos.clear()
    assert cliente.post("/api/contabilidad/clasificar?periodo=2026-10").json() == {"pendientes": 0, "clasificadas": 0, "total": 2}
    assert vistos == []
    assert cliente.post("/api/contabilidad/clasificar?periodo=2026-13").status_code == 422


def test_endpoint_con_ia_de_punta_a_punta_envia_lo_minimo(cliente, monkeypatch, ia_encendida):
    """Con el interruptor encendido, lo que sale por la ruta real es solo el nombre del proveedor y un tramo."""
    _empresa_con_compras(cliente, monkeypatch)
    llamado = []
    from kiko import agente
    monkeypatch.setattr(agente, "_anthropic", lambda: _cliente_simulado({"clasificaciones": [{"id": 0, "cuenta": "5.2.05"}]}, llamado))
    assert cliente.post("/api/contabilidad/clasificar?periodo=2026-10").json() == {"pendientes": 1, "clasificadas": 1, "total": 2}
    enviado = json.dumps({k: llamado[0][k] for k in ("system", "messages")}, ensure_ascii=False)
    assert "Estudio Contable Pérez" in enviado and "hasta 1 millón" in enviado
    for prohibido in ("76086428", "99520000", "200000", "238000", "38000", "COPEC", "Pyme Clasifica", "11111111", "2026"):
        assert prohibido not in enviado  # ni RUT, ni montos, ni lo ya clasificado por regla, ni la empresa, ni la fecha
    b = cliente.get("/api/contabilidad/balance?desde=2026-10&hasta=2026-10").json()
    assert next(c for c in b["cuentas"] if c["codigo"] == "5.2.05")["perdida"] == 200_000


def test_endpoint_apagado_por_omision_responde_403_y_no_llama(cliente, monkeypatch):
    _empresa_con_compras(cliente, monkeypatch)
    llamadas = []
    monkeypatch.setattr(clasificador, "clasificar_con_ia", lambda items: llamadas.append(items) or {})
    r = cliente.post("/api/contabilidad/clasificar?periodo=2026-10")
    assert r.status_code == 403 and r.json()["error"] == clasificador.MENSAJE_APAGADO
    assert llamadas == []
    # las reglas siguen ordenando sin IA, y lo no reconocido queda en gastos generales
    b = cliente.get("/api/contabilidad/balance?desde=2026-10&hasta=2026-10").json()
    assert next(c for c in b["cuentas"] if c["codigo"] == "5.2.06")["perdida"] == 100_000
    assert next(c for c in b["cuentas"] if c["codigo"] == "5.2.01")["perdida"] == 200_000
