"""Base de datos 2.0: los registros del SII que faltaban, cifrados dentro de su sobre, traídos por el conector
SIMULADO de punta a punta; la migración 0016 de ida y vuelta; y la verificación por SMS antes de guardar la clave.
Ningún dato es real: RUT de ejemplo y razones sociales «Simulado»."""

import logging
import re
import uuid
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic import command
from alembic.config import Config
from cryptography.exceptions import InvalidTag
from sqlalchemy import inspect, select, text, update

from app import db, sobre
from app.db import motor, sesion
from app.miva import conector_sii, cuentas, registros_sii, verificacion_sms
from app.miva import modelo_registros_sii as m2
from app.miva import sincronizar_sii as sync
from app.miva.conector_sii import ConectorApi, ConectorSimulado, SiiNoDisponible
from app.modelos import Auditoria, CodigoAcceso, Documento, Usuario
from tests.ayuda_sms import CELULAR_PRUEBA, con_sms, verificar_sms

from .test_miva import COMPRAS, VENTAS

RAIZ = Path(__file__).resolve().parents[1]
RUT_EMPRESA = "76086428-5"
P = "2026-10"
Q = "2026-09"


@pytest.fixture(autouse=True)
def sin_limites():
    from app.rutas import miva as rutas_miva
    for limite in (rutas_miva._limite_registro, rutas_miva._limite_login, rutas_miva._limite_sms,
                   rutas_miva._limite_sms_verificar):
        limite._marcas.clear()


@pytest.fixture(autouse=True)
def _sin_freno_ni_ritmo_del_entorno(monkeypatch):
    """Cada ConectorApi toma su freno y su ritmo de SII_FRENO_402_429 y SII_RITMO_POR_MINUTO al crearse (arreglo C1),
    y estas pruebas cuentan con los valores por omisión de la clase. Sin esto, un .env con SII_FRENO_402_429=4 (la
    receta de 1D.5) las haría fallar."""
    monkeypatch.delenv("SII_FRENO_402_429", raising=False)
    monkeypatch.delenv("SII_RITMO_POR_MINUTO", raising=False)


@pytest.fixture()
def cuenta(cliente, monkeypatch):
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    r = cliente.post("/api/auth/register", json={
        "nombre": "Rosa Díaz", "email": f"r-{uuid.uuid4().hex[:6]}@example.com", "password": "clave-segura-1",
        "consentimiento": {"terminos": True},
        "empresa": {"nombre": "Almacén Rosa SpA", "rut": "76.086.428-5", "regimen": "propyme_general"}})
    assert r.status_code == 201, r.text
    return cliente, r.json()["empresa"]["id"], r.json()["user"]["id"]


def _sii(**kw) -> ConectorSimulado:
    return ConectorSimulado(respuestas={(RUT_EMPRESA, P, "ventas"): VENTAS.encode("latin-1"),
                                        (RUT_EMPRESA, P, "compras"): COMPRAS.encode()}, **kw)


def _conectar(c, rut="11.111.111-1"):
    assert con_sms(c).put("/api/empresa/sii", json={"rutSii": rut, "claveSii": "ClaveInventada1"}).status_code == 200


def _filas(Modelo, empresa_id):
    with sesion() as s:
        return list(s.scalars(select(Modelo).where(Modelo.empresa_id == empresa_id).order_by(Modelo.id)))


def _crudo(tabla, empresa_id) -> str:
    """Las filas de la empresa leídas por SQL directo, como texto, sin las columnas con azar. Esas columnas a veces
    contienen una marca corta por pura coincidencia («ACD» en base64url): se comprueba su forma exacta aquí y quedan
    fuera de la búsqueda de marcas (el mismo arreglo de tests/test_sobre.py). Son el sobre (datos_cifrados), el sello
    (22 caracteres base64url) y las huellas *_hash (HMAC-SHA256 en hexadecimal)."""
    with motor().connect() as con:
        filas = con.execute(text(f"SELECT * FROM {tabla} WHERE empresa_id = :e"), {"e": empresa_id}).mappings().all()
    planas = []
    for fila in filas:
        assert sobre.FORMATO_SOBRE.fullmatch(fila["datos_cifrados"]), (tabla, "datos_cifrados")
        assert re.fullmatch(r"[A-Za-z0-9_-]{22}", fila["sello"]), (tabla, "sello")
        huellas = {k for k in fila.keys() if k.endswith("_hash")}
        for k in huellas:
            assert fila[k] is None or re.fullmatch(r"[0-9a-f]{64}", fila[k]), (tabla, k)
        azar = {"datos_cifrados", "sello", *huellas}
        planas.append(repr({k: v for k, v in fila.items() if k not in azar}))
    return "\n".join(planas)


def _versiones(empresa_id) -> dict:
    with motor().connect() as con:
        salida = {t: con.execute(text(f"SELECT id, version FROM {t} WHERE empresa_id = :e ORDER BY id"),
                                 {"e": empresa_id}).all() for t in (*m2.TABLAS_2_0, "documentos")}
    return salida


# ================================================================ modelos

def test_las_tablas_nuevas_son_modelos_con_sobre_de_la_empresa():
    assert len(m2.MODELOS_2_0) == 8 and all(m in sobre.REGISTRO for m in m2.MODELOS_2_0)
    for m in m2.MODELOS_2_0:
        assert m.__dueno__ == ("e", "empresa_id") and m.__sobre__ == "datos_cifrados"
        columnas = set(m.__table__.c.keys())
        # en claro solo lo estructural: id, vínculo, una huella, sello, versión, marca de tiempo
        assert columnas - {"id", "empresa_id", "sello", "version", "datos_cifrados", "actualizada"} <= \
            {"particion_hash", "periodo_hash", "folio_hash", "clave_hash", "rut_hash"}, m.__tablename__
        fk = next(iter(m.__table__.c.empresa_id.foreign_keys))
        assert fk.column.table.name == "empresas" and fk.ondelete == "CASCADE"


def test_la_tabla_documentos_no_cambio_los_campos_nuevos_van_en_el_sobre():
    assert set(Documento.__table__.c.keys()) == {"id", "empresa_id", "origen", "sello", "version", "particion_hash",
                                                 "datos_cifrados"}
    assert set(registros_sii.CAMPOS_DOCUMENTO_2_0) <= set(Documento.__campos__)
    with pytest.raises(TypeError, match="vive dentro del sobre"):
        select(Documento).where(Documento.fecha_acuse == "2026-10-01")
    with pytest.raises(TypeError, match="vive dentro del sobre"):
        select(m2.DeclaracionF29).where(m2.DeclaracionF29.estado == "con_observaciones")


def test_un_sobre_de_la_2_0_no_abre_en_otra_empresa(cuenta, cliente):
    _, eid, _ = cuenta
    with sesion() as s:
        g = m2.GiroSii(empresa_id=eid, folio_hash=sobre.huella("giros_sii.folio", eid, "1"), folio="1", saldo=5)
        s.add(g)
        s.flush()
        gid = g.id
    r = cliente.post("/api/empresas", json={"nombre": "Otra SpA", "rut": "22.222.222-2"})
    otra = r.json()["id"] if r.status_code in (200, 201) else None
    assert otra and otra != eid
    with sesion() as s:  # se copia el sobre a una fila de otra empresa: el dueño entra en el dato autenticado
        g2 = m2.GiroSii(empresa_id=otra, folio_hash=sobre.huella("giros_sii.folio", otra, "1"), folio="x")
        s.add(g2)
        s.flush()
        gid2 = g2.id
    with motor().begin() as con:
        con.execute(text("UPDATE giros_sii SET datos_cifrados = (SELECT datos_cifrados FROM giros_sii WHERE id = :a), "
                         "sello = sello WHERE id = :b"), {"a": gid, "b": gid2})
    with sesion() as s:
        with pytest.raises(InvalidTag):
            s.get(m2.GiroSii, gid2).abrir()


def test_validaciones_del_sobre():
    with pytest.raises(ValueError, match="pendiente, no_incluir o reclamado"):
        sobre.sellar_suelto(m2.DocumentoRcvEstado, 1, sobre.nuevo_sello(), {"estado": "registro", "libro": "compras"})
    with pytest.raises(ValueError, match="5 estados"):
        sobre.sellar_suelto(m2.DeclaracionF29, 1, sobre.nuevo_sello(), {"estado": "objetado"})


# ================================================================ limpieza de lo que entrega el conector

def test_valores_raros_se_descartan_y_los_textos_quedan_planos():
    assert registros_sii.entero("12") == 12 and registros_sii.entero("1.5") is None and registros_sii.entero(True) is None
    assert registros_sii.fecha_hora("05/10/2026 14:03:09") == "2026-10-05 14:03:09"
    assert registros_sii.fecha_hora("2026-10-05") == "2026-10-05" and registros_sii.fecha_hora("ayer") is None
    assert registros_sii.texto("<b>Hola</b>\n  mundo<script>x</script>") == "Hola mundo x"
    assert registros_sii.rut(76086428, "5") == "76086428-5" and registros_sii.rut("76.086.428", "k") == "76086428-K"
    assert registros_sii.rut(None, "5") is None and registros_sii.rut(1, "Z") is None
    assert registros_sii.booleano("A") is True and registros_sii.booleano(None) is None
    assert registros_sii.factor_texto(" 0,6000") == "0.6000" and registros_sii.factor_texto("2,5") is None
    c = registros_sii.campos_2_0({"detMntIVANoRec": "x", "detFecAcuse": "06/10/2026 10:00:00", "detAnulado": "A",
                                  "detEventoReceptorLeyenda": "<i>Acepta</i>", "detTpoImp": 15, "detTasaImp": "19"})
    assert c["iva_no_recuperable"] is None and c["fecha_acuse"] == "2026-10-06 10:00:00" and c["anulado"] is True
    assert c["evento_receptor_leyenda"] == "Acepta" and c["otros_impuestos_detalle"] == [{"tipo": 15, "tasa": "19"}]


@pytest.mark.parametrize("numero", [1, 2, 3, 4, 5])
def test_los_cinco_estados_del_f29_se_reconocen_por_su_texto_y_por_su_numero(numero):
    from app.miva import sii_simulado_2_0 as sim

    por_texto = registros_sii.normalizar_f29({"periodo": "202610", "estado": sim.TEXTOS_F29[numero]})
    por_numero = registros_sii.normalizar_f29({"periodo": "2026-10", "estado": numero})
    assert por_texto["estado_numero"] == por_numero["estado_numero"] == numero
    assert por_texto["estado"] == por_numero["estado"] in m2.ESTADOS_F29 and por_texto["periodo"] == "2026-10"
    assert registros_sii.normalizar_f29({"periodo": "2026-13", "estado": 1}) is None
    assert registros_sii.normalizar_f29({"periodo": "2026-10", "estado": "otro"}) is None


# ================================================================ sincronización simulada de punta a punta

def test_sincronizacion_simulada_guarda_todo_cifrado_y_el_cierre_no_cambia(cuenta, caplog):
    c, eid, _ = cuenta
    # entra con la clave de la propia empresa: solo así se piden las empresas autorizadas (lote 1A.7); con la de otra
    # persona se guarda una lista vacía y la tabla quedaría sin filas que revisar
    _conectar(c, rut="76.086.428-5")
    with caplog.at_level(logging.DEBUG):
        assert sync.sincronizar_empresa(eid, _sii(), periodos=[P, Q]) == "ok"
    # el cierre de IVA es el de siempre: los pendientes, reclamados y «no incluir» no entran
    cierre = c.get(f"/api/cierre/actual?periodo={P}").json()
    assert cierre["documentos"] == 4 and cierre["debitoFiscal"] == 266_000 and cierre["creditoFiscal"] == 380_000

    # 1. documentos del Registro con sus campos 2.0
    docs = [d for d in _filas(Documento, eid)]
    assert len(docs) == 4 and {d.estado_rcv for d in docs} == {"registro"}
    compra = next(d for d in docs if d.libro == "compras")
    assert compra.fecha_recepcion.startswith("2026-10-0") and compra.fecha_acuse and compra.evento_receptor == "ACD"
    assert (compra.neto_activo_fijo, compra.iva_activo_fijo) == (2_000_000, 380_000)  # subconjunto, no cambia montos
    nota = next(d for d in docs if d.tipo_dte == 61)
    assert nota.tipo_doc_referencia == 33 and nota.folio_doc_referencia
    assert all(d.iva_no_recuperable == 0 and d.iva_retenido_total == 0 for d in docs)

    # 2. resumen por tipo de documento: calza con los documentos (Registro y las otras vistas)
    resumenes = {r.periodo: r for r in _filas(m2.ResumenRcv, eid)}
    assert P in resumenes
    if Q in resumenes:  # septiembre no tiene libros simulados: a lo más compras fuera del Registro
        assert not resumenes[Q].ventas.get("registro") and not resumenes[Q].compras.get("registro")
    r = resumenes[P]
    assert r.factor_proporcionalidad == "1.0000"
    assert {f["tipo_dte"]: f["documentos"] for f in r.ventas["registro"]} == {33: 2, 61: 1}
    assert r.compras["registro"] == [{"tipo_dte": 33, "documentos": 1, "exento": 0, "neto": 2_000_000, "iva": 380_000,
                                      "iva_uso_comun": 0, "iva_no_recuperable": 0, "total": 2_380_000, "con_detalle": True}]
    otros = _filas(m2.DocumentoRcvEstado, eid)
    for estado in m2.ESTADOS_FUERA_DEL_REGISTRO:
        del_estado = [d for d in otros if d.estado == estado and d.periodo == P]
        assert sum(f["documentos"] for f in r.compras.get(estado, [])) == len(del_estado), estado
        assert all(d.libro == "compras" and d.total == d.neto + d.iva for d in del_estado if estado != "no_incluir")
    assert all(d.fecha_reclamo for d in otros if d.estado == "reclamado")
    assert all(not d.fecha_acuse for d in otros if d.estado == "pendiente")
    assert r.observados == []  # una sola compra: el simulado no marca observadas

    # 3. F29 de los dos períodos pedidos, con uno de los 5 estados
    f29 = {f.periodo: f for f in _filas(m2.DeclaracionF29, eid)}
    assert set(f29) == {P, Q} and all(f.estado in m2.ESTADOS_F29 for f in f29.values())
    for f in f29.values():
        assert f.estado_numero == m2.ESTADOS_F29[f.estado]
        if f.estado == "con_observaciones":
            assert f.monto_observado > 0 and f.observaciones and f.eventos

    # 4 a 8. giros, anotaciones, cumplimiento, contribuyente y empresas autorizadas (entró con la clave de la empresa)
    assert all(g.folio and g.formulario == "21" for g in _filas(m2.GiroSii, eid))
    assert len(_filas(m2.CumplimientoSii, eid)) == 4
    contrib = _filas(m2.ContribuyenteSii, eid)
    assert len(contrib) == 1 and contrib[0].actividades[0]["afecta_iva"] is True and contrib[0].inicio_actividades
    autorizadas = _filas(m2.EmpresaAutorizadaSii, eid)
    assert RUT_EMPRESA in {a.rut for a in autorizadas}

    # en la base no se lee nada: ni nombres, ni RUT, ni folios, ni períodos, ni estados
    for tabla in m2.TABLAS_2_0:
        crudo = _crudo(tabla, eid)
        for marca in ("Simulad", "76086428", P, "2026-10", "Registro", "pendiente", "Cumple", "Pro Pyme", "ACD",
                      "observaciones", "Pesos", "CONSULTA"):
            assert marca not in crudo, (tabla, marca)
    assert "ACD" not in _crudo("documentos", eid) and "2026-10-0" not in _crudo("documentos", eid)
    # y los registros (logs) no traen datos del SII
    registrado = "\n".join(x.getMessage() for x in caplog.records)
    for marca in ("Simulad", "Proveedor", "76086428", "11111111", "2380000", "Cliente Uno"):
        assert marca not in registrado, marca


def test_volver_a_sincronizar_lo_mismo_no_vuelve_a_cifrar_nada(cuenta):
    c, eid, _ = cuenta
    _conectar(c)
    sii = _sii()
    assert sync.sincronizar_empresa(eid, sii, periodos=[P]) == "ok"
    antes = _versiones(eid)
    assert sync.sincronizar_empresa(eid, sii, periodos=[P]) == "ok"
    assert _versiones(eid) == antes


def test_un_proveedor_que_solo_trae_el_rcv_no_escribe_nada_2_0(cuenta):
    c, eid, _ = cuenta
    _conectar(c)
    assert sync.sincronizar_empresa(eid, _sin_2_0(), periodos=[P]) == "ok"
    assert all(not _filas(m, eid) for m in m2.MODELOS_2_0)
    assert {d.estado_rcv for d in _filas(Documento, eid)} == {None}  # documentos cargados como antes


def _sin_2_0() -> ConectorSimulado:
    c = _sii()
    c.datos_2_0 = False
    return c


def test_una_lectura_2_0_que_falla_no_tumba_la_sincronizacion(cuenta, caplog):
    c, eid, _ = cuenta
    _conectar(c)

    class Falla(ConectorSimulado):
        def giros(self, credencial, rut_empresa):
            raise SiiNoDisponible("HTTP 500")

        def anotaciones(self, credencial, rut_empresa):
            dato = "Proveedor" + " Secreto"  # el camino de llamadas muestra líneas de código, no valores
            raise RuntimeError(dato)

    sii = Falla(respuestas=_sii().respuestas)
    with caplog.at_level(logging.WARNING):
        assert sync.sincronizar_empresa(eid, sii, periodos=[P]) == "ok"
    assert _filas(m2.DeclaracionF29, eid) and not _filas(m2.GiroSii, eid)
    texto_ = "\n".join(x.getMessage() for x in caplog.records)
    assert "Sin giros del SII: SiiNoDisponible" in texto_
    # un error inesperado sale de la sincronización sin su mensaje (que podría traer datos)
    assert "Proveedor Secreto" not in texto_


def test_anotaciones_vacias_y_giros_se_conservan(cuenta):
    c, eid, _ = cuenta
    _conectar(c)
    sii = _sii()
    sii.registros_2_0 = {
        ("anotaciones", RUT_EMPRESA): [{"anotacion": "Anotación simulada", "cantidad": 1, "fecha_activacion": "2026-03-01"}],
        ("giros", RUT_EMPRESA): [{"folio": "123", "estado": "Pendiente", "saldo": 1000, "fecha_emision": "01/10/2026"}],
    }
    sync.sincronizar_empresa(eid, sii, periodos=[P])
    assert [a.anotacion for a in _filas(m2.AnotacionSii, eid)] == ["Anotación simulada"]
    g = _filas(m2.GiroSii, eid)
    assert [(x.folio, x.saldo, x.fecha_emision) for x in g] == [("123", 1000, date(2026, 10, 1))]
    sii.registros_2_0 = {("anotaciones", RUT_EMPRESA): [], ("giros", RUT_EMPRESA): [{"folio": "123", "estado": "Pagado", "saldo": 0}]}
    sync.sincronizar_empresa(eid, sii, periodos=[P])
    assert len(_filas(m2.AnotacionSii, eid)) == 1  # el vacío no acredita que dejó de existir
    g = _filas(m2.GiroSii, eid)
    assert [(x.folio, x.estado, x.saldo) for x in g] == [("123", "Pagado", 0)]  # misma fila, estado nuevo
    # el proveedor deja de ofrecer los giros (None): lo guardado queda
    sii.registros_2_0 = {("giros", RUT_EMPRESA): None}
    sync.sincronizar_empresa(eid, sii, periodos=[P])
    assert len(_filas(m2.GiroSii, eid)) == 1


def test_con_el_mandatario_no_se_guardan_empresas_autorizadas(cuenta, monkeypatch):
    c, eid, _ = cuenta
    c.post("/api/sii/mandatario")
    with sesion() as s:  # Kickoff verificó el mandato (como python -m app.admin verificar-mandato)
        est = sync.estado_de(s, eid, para_escribir=True)
        est.mandatario_verificado, est.verificado, est.titularidad = sync.ahora(), True, True
    monkeypatch.setenv("SII_MANDATARIO_RUT", "22222222-2")
    monkeypatch.setenv("SII_MANDATARIO_CLAVE", "ClaveDelMandatarioDeEjemplo")
    with sesion() as s:  # lo que hubiera de antes (por ejemplo, de cuando entraba con su clave) se borra
        s.add(m2.EmpresaAutorizadaSii(empresa_id=eid, rut_hash=sobre.huella("empresas_autorizadas_sii.rut", eid, "1-9"),
                                      rut="1-9"))
    sii = _sii()
    assert sync.sincronizar_empresa(eid, sii, periodos=[P]) == "ok"
    assert {v for _, v, *_ in sii.llamadas_2_0} == {"mandatario"}
    assert "empresas_autorizadas" not in {m for m, *_ in sii.llamadas_2_0}
    assert _filas(m2.EmpresaAutorizadaSii, eid) == []
    assert _filas(m2.DeclaracionF29, eid)  # lo demás sí


def test_eliminar_la_cuenta_borra_los_registros_2_0_y_los_codigos_sms(cuenta):
    c, eid, uid = cuenta
    _conectar(c)
    sync.sincronizar_empresa(eid, _sii(), periodos=[P])
    assert _filas(m2.ResumenRcv, eid)
    assert c.post("/api/cuenta/eliminar", json={"password": "clave-segura-1"}).status_code == 200
    assert all(not _filas(m, eid) for m in m2.MODELOS_2_0)
    with sesion() as s:
        assert s.scalar(select(CodigoAcceso).where(CodigoAcceso.telefono_hash == verificacion_sms._huella_numero(
            uid, "56987654321"))) is None


# ================================================================ conector: solo lectura y mapeo preparado

PROHIBIDAS = ("rectific", "pagar", "pago", "aceptar", "reclamar", "emitir", "declarar", "cambiar", "agregar",
              "subir", "set_", "enviar", "escribir", "anular", "evento")  # «descargar» es lectura


@pytest.mark.parametrize("clase", [ConectorSimulado, ConectorApi, conector_sii.ConectorNinguno])
def test_ningun_conector_tiene_algo_que_escriba_en_el_sii(clase):
    publicos = [n for n in dir(clase) if not n.startswith("_")]
    assert not [n for n in publicos if any(p in n.lower() for p in PROHIBIDAS)]
    if clase is not conector_sii.ConectorNinguno:
        assert set(conector_sii.LECTURAS_2_0) <= set(publicos)


class _Respuesta:
    def __init__(self, cuerpo, status=200):
        self.status_code, self._cuerpo, self.text = status, cuerpo, ""

    def json(self):
        return self._cuerpo


class _Cliente:
    def __init__(self, manejador):
        self.manejador, self.pedidos = manejador, []

    def post(self, url, headers=None, json=None):
        self.pedidos.append(url)
        return self.manejador(url)


def test_conector_api_sin_urls_2_0_responde_none_y_no_pide_nada():
    cli = _Cliente(lambda url: _Respuesta({"data": []}))
    api = ConectorApi("https://proveedor.invalid/rcv/{libro}/{rut}/{periodo}/{tipo}", "token", cliente=cli)
    cred = conector_sii.Credencial("clave", "11111111-1", "x")
    for nombre in ("f29", "giros", "anotaciones", "cumplimiento", "contribuyente", "empresas_autorizadas"):
        args = ([P],) if nombre == "f29" else ()
        assert getattr(api, nombre)(cred, RUT_EMPRESA, *args) is None
    assert api.resumen_rcv(cred, RUT_EMPRESA, P) is None and api.observados_rcv(cred, RUT_EMPRESA, P) is None
    assert api.detalle_rcv(cred, RUT_EMPRESA, P, "compras", "PENDIENTE") is None  # la URL no lleva {estado}
    assert cli.pedidos == []
    with pytest.raises(RuntimeError, match="https"):
        ConectorApi("https://x.invalid/{tipo}", "t", cliente=cli, urls_2_0={"giros": "http://x.invalid/giros"})
    with pytest.raises(RuntimeError, match="desconocida"):
        ConectorApi("https://x.invalid/{tipo}", "t", cliente=cli, urls_2_0={"pagar_giro": "https://x.invalid"})


def test_conector_api_entrega_el_detalle_ya_bajado_y_las_lecturas_configuradas():
    def manejador(url):
        if "giros" in url:
            return _Respuesta({"data": [{"folio": "9", "saldo": 10}]})
        return _Respuesta({"data": [{"detTipoDoc": None, "detNroDoc": 900, "detRutDoc": 11111111, "detDvDoc": "1",
                                     "detRznSoc": "Proveedor Ltda", "detFchDoc": "05/10/2026", "detMntExe": 0,
                                     "detMntNeto": 100, "detMntIVA": 19, "detMntTotal": 119,
                                     "detFecAcuse": "06/10/2026 10:00:00"}]})
    cli = _Cliente(manejador)
    api = ConectorApi("https://proveedor.invalid/rcv/{libro}/{rut}/{periodo}/{tipo}", "token", cliente=cli,
                      tipos={"compras": (33,), "ventas": ()}, urls_2_0={"giros": "https://proveedor.invalid/giros/{rut}"})
    cred = conector_sii.Credencial("clave", "11111111-1", "x")
    assert api.descargar(cred, RUT_EMPRESA, P, "compras")
    pedidos = len(cli.pedidos)
    detalle = api.detalle_rcv(cred, RUT_EMPRESA, P, "compras")
    assert len(cli.pedidos) == pedidos and detalle[0]["detFecAcuse"] == "06/10/2026 10:00:00"  # sin pedir de nuevo
    assert api.detalle_rcv(cred, RUT_EMPRESA, P, "compras") is None  # se entrega una sola vez
    assert api.giros(cred, RUT_EMPRESA) == [{"folio": "9", "saldo": 10}]
    assert cli.pedidos[-1] == "https://proveedor.invalid/giros/76086428-5"


class _RespuestaH(_Respuesta):
    def __init__(self, cuerpo, status=200, texto="", headers=None):
        super().__init__(cuerpo, status)
        self.text, self.headers = texto, headers or {}


def _api(manejador, **kw):
    cli = _Cliente(manejador)
    plantilla = "https://proveedor.invalid/api/v2/sii/rcv/{libro}/detalle/{rut}/{periodo}/{tipo}/{estado}?formato=json&tipo=rcv"
    return ConectorApi(plantilla, "token", cliente=cli, tipos={"compras": (33,), "ventas": (33,)}, **kw), cli


CRED = conector_sii.Credencial("clave", "11111111-1", "x")


def test_api_gateway_401_612_es_clave_invalida_y_409_es_sii_caido():
    api, _ = _api(lambda url: _RespuestaH({"code": 401}, 401, texto='{"code":401,"detail":"#612 Contraseña incorrecta"}'))
    with pytest.raises(conector_sii.ClaveInvalida):
        api.descargar(CRED, RUT_EMPRESA, P, "compras")
    api, _ = _api(lambda url: _RespuestaH({"code": 409}, 409))
    with pytest.raises(SiiNoDisponible):
        api.descargar(CRED, RUT_EMPRESA, P, "compras")


def test_api_gateway_freno_ante_402_429_seguidos_deja_de_pedir():
    api, cli = _api(lambda url: _RespuestaH({"code": 429}, 429))
    for _ in range(ConectorApi.FRENO_402_429):
        with pytest.raises(SiiNoDisponible):
            api.descargar(CRED, RUT_EMPRESA, P, "compras")
    pedidos = len(cli.pedidos)
    assert pedidos == ConectorApi.FRENO_402_429 < 10  # nunca llega a las 10 que bloquean 24 h
    with pytest.raises(SiiNoDisponible, match="freno"):
        api.descargar(CRED, RUT_EMPRESA, P, "compras")
    assert len(cli.pedidos) == pedidos


def test_api_gateway_ritmo_por_minuto():
    t = 0.0
    dormido = []

    def dormir(segundos):
        nonlocal t
        dormido.append(segundos)
        t += segundos

    api, _ = _api(lambda url: _RespuestaH({"data": []}), reloj=lambda: t, dormir=dormir)
    for _ in range(ConectorApi.RITMO_POR_MINUTO + 1):
        api._pedir(CRED, RUT_EMPRESA, P, "compras", 33)
    assert dormido and dormido[0] == pytest.approx(60)


def test_api_gateway_ventas_sin_estado_detalle_envuelto_y_proxy():
    cuerpo = {"data": {"respEstado": {"codRespuesta": 0}, "data": [
        {"detTipoDoc": None, "detNroDoc": 1, "detRutDoc": 22222222, "detDvDoc": "2", "detRznSoc": "Cliente",
         "detFchDoc": "01/10/2026", "detMntExe": 0, "detMntNeto": 100, "detMntIVA": 19, "detMntTotal": 119}]}}
    api, cli = _api(lambda url: _RespuestaH(cuerpo, headers={"X-Source-Proxy": "1"}), exigir_proxy=True,
                    ventas_sin_estado=True)
    assert api.descargar(CRED, RUT_EMPRESA, P, "ventas")
    assert cli.pedidos[-1] == ("https://proveedor.invalid/api/v2/sii/rcv/ventas/detalle/76086428-5/202610/33"
                               "?formato=json&tipo=rcv")
    api.descargar(CRED, RUT_EMPRESA, P, "compras")
    assert cli.pedidos[-1].endswith("/202610/33/REGISTRO?formato=json&tipo=rcv")
    api, _ = _api(lambda url: _RespuestaH(cuerpo), exigir_proxy=True, ventas_sin_estado=True)  # sin la cabecera
    with pytest.raises(SiiNoDisponible, match="proxy"):
        api.descargar(CRED, RUT_EMPRESA, P, "ventas")


def test_api_gateway_mas_de_mil_documentos_pide_el_flujo_asincrono():
    def manejador(url):
        return _RespuestaH({"data": [{"rsmnTipoDocInteger": 33, "rsmnTotDoc": 1500, "rsmnLink": True, "rsmnMntExe": 0,
                                      "rsmnMntNeto": 1, "rsmnMntIVA": 1, "rsmnMntTotal": 2}]})
    api, _ = _api(manejador, url_resumen="https://proveedor.invalid/resumen/{libro}/{rut}/{periodo}/{estado}")
    with pytest.raises(SiiNoDisponible, match="asíncrona"):
        api.descargar(CRED, RUT_EMPRESA, P, "compras")


def test_api_gateway_anotaciones_salen_de_las_alertas_y_el_f29_con_su_historial():
    """MiSII y obtener_estados entregan los datos de QUIEN ENTRA: la empresa entra con su propio RUT."""
    def manejador(url):
        if "alertas" in url:
            return _RespuestaH({"data": {"mensajes": [], "anotaciones": [
                {"anotacion": "Anotación de ejemplo", "cantidad": 1, "fecha": "2026-01-02", "accion_requerida": "x"}]}})
        if "detalles_declaracion" in url:
            return _RespuestaH({"data": {"folio": "55", "estado": "Declaración sin observaciones.",
                                         "historial": [{"fecha": "2026-11-20", "descripcion": "Recepción"}]}})
        return _RespuestaH({"data": [{"periodo": "202610", "declarado": True, "estado": "Vigente", "folio": "55"},
                                     {"periodo": "202501", "declarado": True, "estado": "Vigente"}]})
    api, cli = _api(manejador, urls_2_0={"alertas_misii": "https://proveedor.invalid/misii/alertas",
                                        "f29": "https://proveedor.invalid/f29/obtener_estados",
                                        "f29_detalle": "https://proveedor.invalid/f29/detalles_declaracion/{folio}"})
    la_empresa = conector_sii.Credencial("clave", RUT_EMPRESA, "x")
    an = api.anotaciones(la_empresa, RUT_EMPRESA)
    assert registros_sii.normalizar_anotacion(an[0])["fecha_activacion"] == date(2026, 1, 2)
    f = api.f29(la_empresa, RUT_EMPRESA, [P])
    assert len(f) == 1 and registros_sii.normalizar_f29(f[0])["estado"] == "sin_observaciones"
    assert registros_sii.normalizar_f29(f[0])["eventos"] == [{"fecha": "2026-11-20", "descripcion": "Recepción"}]
    # una persona autorizada que entra con su propio RUT recibiría sus anotaciones y sus F29: ni se piden
    pedidos = len(cli.pedidos)
    assert api.anotaciones(CRED, RUT_EMPRESA) is None and api.f29(CRED, RUT_EMPRESA, [P]) is None
    assert len(cli.pedidos) == pedidos


# ================================================================ migración 0016 de ida y vuelta

@pytest.fixture
def base_migraciones(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "config", SimpleNamespace(cloud_sql_instancia="",
                                                      database_url=f"sqlite:///{tmp_path / 'm16.db'}"))
    m = db.motor.__wrapped__()
    monkeypatch.setattr(db, "motor", lambda: m)
    cfg = Config(str(RAIZ / "alembic.ini"))
    cfg.set_main_option("script_location", str(RAIZ / "migrations"))
    try:
        yield m, cfg
    finally:
        m.dispose()


def test_migracion_0016_ida_y_vuelta(base_migraciones):
    m, cfg = base_migraciones
    command.upgrade(cfg, "0015")
    with m.connect() as con:
        antes = set(inspect(con).get_table_names())
    assert not set(m2.TABLAS_2_0) & antes
    command.upgrade(cfg, "0016")
    with m.connect() as con:
        insp = inspect(con)
        assert set(m2.TABLAS_2_0) <= set(insp.get_table_names())
        for t in m2.TABLAS_2_0:
            columnas = {c["name"]: c for c in insp.get_columns(t)}
            assert not columnas["datos_cifrados"]["nullable"] and not columnas["sello"]["nullable"]
            assert any(i["unique"] and i["column_names"] == ["sello"] for i in insp.get_indexes(t)), t
            assert insp.get_foreign_keys(t)[0]["options"].get("ondelete") == "CASCADE"
        assert con.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0016"
    command.downgrade(cfg, "0015")
    with m.connect() as con:
        assert set(inspect(con).get_table_names()) == antes
        assert con.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0015"
    command.upgrade(cfg, "head")
    command.check(cfg)  # los modelos describen la revisión final
    with m.connect() as con:
        assert set(m2.TABLAS_2_0) <= set(inspect(con).get_table_names())


def test_la_migracion_0016_no_usa_llaves_y_da_permisos_a_la_app_y_al_trabajo_del_sii():
    fuente = (RAIZ / "migrations" / "versions" / "0016_registros_sii.py").read_text(encoding="utf-8")
    for prohibido in ("app.cifrado", "from app", "import app", "LLAVE_DATOS", "LLAVE_HMAC", "cifrador("):
        assert prohibido not in fuente
    assert 'GRANT SELECT, INSERT, UPDATE, DELETE ON {lista} TO {app}' in fuente
    assert 'GRANT SELECT, INSERT, UPDATE, DELETE ON {lista} TO {sii}' in fuente
    assert "ck_{tabla}_{SOBRE}_v2" in fuente
    roles = (RAIZ / "deploy" / "sql" / "roles.sql").read_text(encoding="utf-8")
    assert "0016" in roles and "empresas_autorizadas_sii" in roles


# ================================================================ verificación por SMS antes de la clave

def test_sin_sms_verificado_la_clave_del_sii_se_rechaza_con_403(cuenta):
    c, eid, _ = cuenta
    r = c.put("/api/empresa/sii", json={"rutSii": "11.111.111-1", "claveSii": "ClaveInventada1"})
    assert r.status_code == 403
    with sesion() as s:
        from app.modelos import Empresa
        assert s.get(Empresa, eid).sii_clave_cifrada is None


def test_sms_correcto_habilita_la_clave_en_esa_sesion_y_no_en_otra(cuenta, cliente):
    c, eid, uid = cuenta
    verificar_sms(c)
    assert c.put("/api/empresa/sii", json={"rutSii": "11.111.111-1", "claveSii": "ClaveInventada1"}).status_code == 200
    # otra sesión de la misma persona (otro navegador): tiene que verificar de nuevo
    from fastapi.testclient import TestClient
    from app.main import app
    otro = TestClient(app, headers={"Origin": "http://testserver"})
    otro.cookies.set(cuentas.COOKIE, cuentas.crear_sesion(uid))
    assert otro.put("/api/empresa/sii", json={"rutSii": "11.111.111-1", "claveSii": "Otra"}).status_code == 403


def test_el_paso_vence_a_los_10_minutos(cuenta):
    c, _, _ = cuenta
    verificar_sms(c)
    with sesion() as s:
        s.execute(update(CodigoAcceso).where(CodigoAcceso.registro_hash == verificacion_sms._huella_paso(
            c.cookies.get(cuentas.COOKIE))).values(vence=verificacion_sms.base.ahora() - timedelta(seconds=1)))
    assert c.put("/api/empresa/sii", json={"rutSii": "11.111.111-1", "claveSii": "x"}).status_code == 403


def test_codigo_equivocado_vencido_y_con_intentos_agotados(cuenta):
    c, _, uid = cuenta
    assert c.post("/api/sii/verificacion-sms", json={"telefono": CELULAR_PRUEBA}).status_code == 200
    bueno = verificacion_sms.ultimo_simulado()
    malo = f"{(int(bueno) + 1) % 10**6:06d}"
    for _ in range(5):
        assert c.post("/api/sii/verificacion-sms/confirmar", json={"codigo": malo, "telefono": CELULAR_PRUEBA}).status_code == 401
    # agotados los 5 intentos, ni el correcto sirve
    assert c.post("/api/sii/verificacion-sms/confirmar", json={"codigo": bueno, "telefono": CELULAR_PRUEBA}).status_code == 401
    with sesion() as s:
        eventos = [a.evento for a in s.scalars(select(Auditoria).where(Auditoria.evento.like("sms_clave_sii%")))
                   if a.detalle == {"usuario": uid}]
    assert eventos.count("sms_clave_sii_fallido") == 6 and "sms_clave_sii_verificado" not in eventos


def test_codigo_vencido_no_sirve(cuenta):
    c, _, uid = cuenta
    assert c.post("/api/sii/verificacion-sms", json={"telefono": CELULAR_PRUEBA}).status_code == 200
    codigo = verificacion_sms.ultimo_simulado()
    th = verificacion_sms._huella_numero(uid, "56987654321")
    with sesion() as s:
        s.execute(update(CodigoAcceso).where(CodigoAcceso.telefono_hash == th)
                  .values(vence=verificacion_sms.base.ahora() - timedelta(seconds=1)))
    assert c.post("/api/sii/verificacion-sms/confirmar", json={"codigo": codigo, "telefono": CELULAR_PRUEBA}).status_code == 401


def test_el_codigo_va_al_celular_de_la_cuenta_aunque_se_escriba_otro(cliente, monkeypatch):
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    r = cliente.post("/api/auth/register", json={
        "nombre": "Luis Soto", "email": f"l-{uuid.uuid4().hex[:6]}@example.com", "password": "clave-segura-1",
        "telefono": "+56 9 1111 3333", "consentimiento": {"terminos": True},
        "empresa": {"nombre": "Taller Luis SpA", "rut": "76.086.428-5"}})
    assert r.status_code == 201
    assert cliente.post("/api/sii/verificacion-sms", json={"telefono": "+56 9 4444 5555"}).status_code == 200
    assert verificacion_sms._simulado.enviados[-1][0] == "56911113333"  # el de la cuenta, no el escrito


@pytest.mark.parametrize("canal", ["ninguno", "identity_platform"])
def test_sin_proveedor_de_sms_no_se_puede_verificar_ni_guardar_la_clave(cuenta, monkeypatch, canal):
    c, _, _ = cuenta
    monkeypatch.setattr(verificacion_sms, "config", replace(verificacion_sms.config, sms_canal=canal))
    r = c.post("/api/sii/verificacion-sms", json={"telefono": CELULAR_PRUEBA})
    assert r.status_code == 503 and "todavía no está disponible" in r.json()["error"]
    assert c.put("/api/empresa/sii", json={"rutSii": "11.111.111-1", "claveSii": "x"}).status_code == 403


def test_en_produccion_el_sms_simulado_no_envia_y_el_valor_por_omision_es_ninguno(monkeypatch):
    import subprocess
    import sys
    monkeypatch.setattr(verificacion_sms, "config", replace(verificacion_sms.config, entorno="produccion"))
    with pytest.raises(RuntimeError, match="simulado en producción"):
        verificacion_sms.EnviadorSimulado().enviar("56900000000", "000000")
    r = subprocess.run([sys.executable, "-c", "from app.config import Config; print(Config().sms_canal)"],
                       capture_output=True, text=True, cwd=RAIZ, env={"ENTORNO": "produccion", "PYTHON_DOTENV_DISABLED": "1",
                                                                      "SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", "")})
    assert r.stdout.strip() == "ninguno", r.stderr[-300:]


def test_ni_el_numero_ni_el_codigo_quedan_en_la_base_registros_respuestas_ni_auditoria(cuenta, caplog):
    c, _, uid = cuenta
    respuestas = []
    with caplog.at_level(logging.DEBUG):
        r = c.post("/api/sii/verificacion-sms", json={"telefono": CELULAR_PRUEBA})
        respuestas.append(r.text)
        codigo = verificacion_sms.ultimo_simulado()
        r = c.post("/api/sii/verificacion-sms/confirmar", json={"codigo": codigo, "telefono": CELULAR_PRUEBA})
        respuestas.append(r.text)
    assert r.status_code == 200
    formas = ("56987654321", "987654321", "8765 4321", "87654321", "4321", codigo)
    registrado = "\n".join(x.getMessage() for x in caplog.records)
    for f in formas:
        assert f not in registrado and all(f not in t for t in respuestas), f
    with motor().connect() as con:
        for tabla in ("codigos_acceso", "auditoria", "usuarios"):
            crudo = repr(con.execute(text(f"SELECT * FROM {tabla}")).all())
            for f in ("56987654321", "987654321", codigo):
                # el código de 6 números podría aparecer por azar dentro de una huella hexadecimal o un sobre:
                # se buscan como palabra suelta
                assert not re.search(rf"(?<![0-9A-Za-z_-]){f}(?![0-9A-Za-z_-])", crudo), (tabla, f)
    with sesion() as s:  # quedó solo como contacto, dentro del sobre: no es una forma de entrar (lote 2D)
        u = s.get(Usuario, uid)
        assert u.abrir()["telefono"] == "+56987654321"
        assert u.telefono_verificado is False and u.telefono_hash is None


def test_respaldo_por_whatsapp_usa_la_plantilla_de_autenticacion(cuenta, monkeypatch):
    c, _, _ = cuenta
    from kiko import whatsapp
    enviados = []
    monkeypatch.setattr(whatsapp, "_post", lambda cuerpo: enviados.append(cuerpo))
    monkeypatch.setattr(verificacion_sms, "config", replace(verificacion_sms.config, sms_canal="whatsapp"))
    assert c.post("/api/sii/verificacion-sms", json={"telefono": CELULAR_PRUEBA}).status_code == 200
    assert enviados and enviados[0]["type"] == "template" and enviados[0]["to"] == "56987654321"
    codigo = enviados[0]["template"]["components"][0]["parameters"][0]["text"]
    assert re.fullmatch(r"\d{6}", codigo)
    assert c.post("/api/sii/verificacion-sms/confirmar", json={"codigo": codigo, "telefono": CELULAR_PRUEBA}).status_code == 200
