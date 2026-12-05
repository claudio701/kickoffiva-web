"""Una descarga parcial nunca reemplaza un libro: API simulada y base efímera."""

from contextlib import contextmanager
from copy import deepcopy
from ipaddress import ip_address
import os
import socket
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import delete, select
from sqlalchemy.engine import make_url

from app.cifrado import cifrador
from app.db import motor, sesion
from app.miva import carga, conector_sii, rcv
from app.miva import sincronizar_sii as sync
from app.modelos import Asiento, Documento, Empresa, Usuario


P = "2026-10"
RUT = "76086428-5"  # datos ficticios
CRED = conector_sii.Credencial("clave", "11111111-1", "ClaveInventadaCompletitud")
BASE = "https://proveedor.example/rcv"
DOC = {
    "detTipoDoc": None, "detRutDoc": 11111111, "detDvDoc": "1", "detRznSoc": "Proveedor ficticio",
    "detNroDoc": 900, "detFchDoc": "05/10/2026", "detMntExe": 0, "detMntNeto": 1000,
    "detMntIVA": 190, "detMntTotal": 1190,
}


def _destino_postgres_de_prueba():
    if os.environ.get("KICKOFFIVA_QA_POSTGRES_ACTIVO") != "1":
        return None
    engine = motor()
    if engine.dialect.name != "postgresql" or engine.url.port is None:
        return None
    try:
        host = ip_address(engine.url.host)
    except ValueError:
        return None  # No resolver nombres DNS ni aceptar un servidor externo.
    return (host, engine.url.port) if host.is_loopback else None


def _bloquear_red(monkeypatch, destino):
    crear, conectar, conectar_ex = socket.create_connection, socket.socket.connect, socket.socket.connect_ex

    def verificar(direccion):
        if destino is not None and isinstance(direccion, tuple) and len(direccion) >= 2:
            try:
                if ip_address(direccion[0]) == destino[0] and direccion[1] == destino[1]:
                    return
            except ValueError:
                pass
        raise AssertionError("Red bloqueada: solo se admite el destino PostgreSQL efímero autorizado")

    def crear_local(direccion, *args, **kwargs):
        verificar(direccion)
        return crear(direccion, *args, **kwargs)

    def conectar_local(sock, direccion):
        verificar(direccion)
        return conectar(sock, direccion)

    def conectar_ex_local(sock, direccion):
        verificar(direccion)
        return conectar_ex(sock, direccion)

    monkeypatch.setattr(socket, "create_connection", crear_local)
    monkeypatch.setattr(socket.socket, "connect", conectar_local)
    monkeypatch.setattr(socket.socket, "connect_ex", conectar_ex_local)


@pytest.fixture(autouse=True)
def sin_red(monkeypatch):
    _bloquear_red(monkeypatch, _destino_postgres_de_prueba())


@pytest.mark.parametrize("activo,url,esperado", [
    ("0", "postgresql://127.0.0.1:65432/qa", None),
    ("1", "sqlite://", None),
    ("1", "postgresql://192.0.2.1:65432/qa", None),
    ("1", "postgresql://proveedor.example:65432/qa", None),
    ("1", "postgresql://127.0.0.1/qa", None),
    ("1", "postgresql://127.0.0.1:65432/qa", (ip_address("127.0.0.1"), 65432)),
    ("1", "postgresql://[::1]:65432/qa", (ip_address("::1"), 65432)),
])
def test_excepcion_de_red_solo_para_motor_postgres_efimero(monkeypatch, activo, url, esperado):
    url = make_url(url)
    monkeypatch.setenv("KICKOFFIVA_QA_POSTGRES_ACTIVO", activo)
    monkeypatch.setitem(globals(), "motor", lambda: SimpleNamespace(
        url=url, dialect=SimpleNamespace(name=url.get_backend_name())))
    assert _destino_postgres_de_prueba() == esperado


@pytest.mark.parametrize("destino", [None, (ip_address("127.0.0.1"), 65432), (ip_address("::1"), 65432)])
def test_bloqueo_verifica_host_y_puerto_en_todas_las_entradas(monkeypatch, destino):
    llamadas = []

    def simular(*args, **kwargs):
        llamadas.append((args, kwargs))
        return "conexion_simulada"

    # Los originales también son falsos: esta prueba no abre ni siquiera el puerto local.
    monkeypatch.setattr(socket, "create_connection", simular)
    monkeypatch.setattr(socket.socket, "connect", simular)
    monkeypatch.setattr(socket.socket, "connect_ex", simular)
    _bloquear_red(monkeypatch, destino)
    for conectar in (socket.create_connection, lambda d: socket.socket.connect(None, d),
                     lambda d: socket.socket.connect_ex(None, d)):
        if destino is not None:
            assert conectar((str(destino[0]), destino[1])) == "conexion_simulada"
        for direccion in (("192.0.2.1", 65432), ("proveedor.example", 65432), ("localhost", 65432),
                          ("127.0.0.1", 65433), ("::1", 65433)):
            with pytest.raises(AssertionError, match="Red bloqueada"):
                conectar(direccion)
        if destino is None:
            with pytest.raises(AssertionError, match="Red bloqueada"):
                conectar(("127.0.0.1", 65432))
        else:
            otro_host = "::1" if destino[0].version == 4 else "127.0.0.1"
            with pytest.raises(AssertionError, match="Red bloqueada"):
                conectar((otro_host, 65432))
    assert len(llamadas) == (3 if destino is not None else 0)


@contextmanager
def api(manejador, resumen=False):
    with httpx.Client(transport=httpx.MockTransport(manejador)) as cliente:
        yield conector_sii.ConectorApi(
            BASE + "/{libro}/detalle/{rut}/{periodo}/{tipo}/{estado}", "token-ficticio", cliente=cliente,
            url_resumen=BASE + "/{libro}/resumen/{rut}/{periodo}/{estado}" if resumen else "",
        )


def fila(tipo=33, cantidad=1, detalle=True):
    return {"rsmnTipoDocInteger": tipo, "rsmnLink": detalle, "rsmnTotDoc": cantidad,
            "rsmnMntExe": 0, "rsmnMntNeto": 1000, "rsmnMntIVA": 190, "rsmnMntTotal": 1190}


def respuesta_fallida(fallo):
    if fallo is None:
        return httpx.Response(200, content=b"null")
    if isinstance(fallo, int):
        return httpx.Response(fallo, text="proveedor no disponible")
    if fallo == "json_invalido":
        return httpx.Response(200, content=b'{"data": [')
    if fallo == "timeout":
        raise httpx.ReadTimeout("detalle no disponible")
    if fallo == "conexion":
        raise httpx.ConnectError("sin conexion")
    return httpx.Response(200, json=fallo)


FALLOS = [
    pytest.param(404, id="404"), pytest.param(503, id="503"), pytest.param(429, id="429"),
    pytest.param(204, id="204_no_es_ausencia_confirmada"), pytest.param(302, id="redireccion"),
    pytest.param("timeout", id="timeout"), pytest.param("conexion", id="conexion"),
    pytest.param("json_invalido", id="json_invalido"), pytest.param({}, id="sin_data"),
    pytest.param({"data": None}, id="data_null"), pytest.param({"data": {}}, id="data_objeto"),
    pytest.param({"data": ""}, id="data_texto"), pytest.param([], id="raiz_lista"),
    pytest.param(None, id="raiz_null"), pytest.param({"error": "consulta fallida"}, id="error_en_200"),
    pytest.param({"data": [dict(DOC), None]}, id="fila_null"),
    pytest.param({"data": [dict(DOC), "error"]}, id="fila_texto"),
    pytest.param({"data": [dict(DOC), {}]}, id="fila_incompleta"),
    pytest.param({"data": [dict(DOC, detTipoDoc="desconocido")]}, id="tipo_ilegible"),
    pytest.param({"data": [dict(DOC, detTipoDoc=61)]}, id="tipo_distinto_del_pedido"),
]


@pytest.mark.parametrize("libro", conector_sii.LIBROS)
@pytest.mark.parametrize("fallo", FALLOS)
def test_un_tipo_valido_y_otro_fallido_no_producen_csv_parcial(libro, fallo):
    pedidos = []

    def responder(req):
        tipo = int(req.url.path.split("/")[-2])
        pedidos.append(tipo)
        return httpx.Response(200, json={"data": [DOC]}) if tipo == 33 else respuesta_fallida(fallo)

    with api(responder) as conector, pytest.raises(conector_sii.SiiNoDisponible):
        conector.descargar(CRED, RUT, P, libro)
    assert pedidos == [33, 34]


@pytest.mark.parametrize("resumen", [False, True])
@pytest.mark.parametrize("fallo", FALLOS[:15])
def test_fallo_no_se_confunde_con_periodo_vacio(resumen, fallo):
    with api(lambda req: respuesta_fallida(fallo), resumen=resumen) as conector:
        with pytest.raises(conector_sii.SiiNoDisponible):
            conector.descargar(CRED, RUT, P, "ventas")


@pytest.mark.parametrize("libro", conector_sii.LIBROS)
@pytest.mark.parametrize("resumen", [False, True])
def test_ausencia_valida_requiere_data_lista_vacia(libro, resumen):
    pedidos = []

    def responder(req):
        pedidos.append(req.url.path)
        return httpx.Response(200, json={"data": []})

    with api(responder, resumen=resumen) as conector:
        assert conector.descargar(CRED, RUT, P, libro) is conector_sii.VACIO_CONFIRMADO
    assert len(pedidos) == (1 if resumen else len(conector_sii.ConectorApi.TIPOS[libro]))


@pytest.mark.parametrize("libro", conector_sii.LIBROS)
def test_tipo_sin_documentos_valido_convive_con_otro_con_documentos(libro):
    def responder(req):
        return httpx.Response(200, json={"data": [DOC] if req.url.path.split("/")[-2] == "33" else []})

    with api(responder) as conector:
        leido, lineas = rcv.leer(conector.descargar(CRED, RUT, P, libro))
    assert leido == libro
    assert [(d.tipo_dte, d.folio, d.neto, d.iva, d.total) for d in lineas] == [(33, "900", 1000, 190, 1190)]


RESUMENES_INVALIDOS = [
    pytest.param({"data": [fila(), None]}, id="fila_null"),
    pytest.param({"data": [fila(), {}]}, id="fila_vacia"),
    *[pytest.param({"data": [fila(), {k: v for k, v in fila(34).items() if k != campo}]}, id="falta_" + campo)
      for campo in ("rsmnTipoDocInteger", "rsmnLink", "rsmnTotDoc", "rsmnMntTotal")],
    pytest.param({"data": [fila(cantidad=-1)]}, id="cantidad_negativa"),
    pytest.param({"data": [fila(cantidad=1.5)]}, id="cantidad_fraccionaria"),
    pytest.param({"data": [fila(cantidad=True)]}, id="cantidad_booleana"),
    pytest.param({"data": [fila(cantidad=None)]}, id="cantidad_null"),
    pytest.param({"data": [fila(detalle="false")]}, id="link_texto"),
    pytest.param({"data": [fila(), fila()]}, id="tipo_duplicado"),
    pytest.param({"data": [fila(tipo=0)]}, id="tipo_cero"),
    pytest.param({"data": [fila(tipo="desconocido")]}, id="tipo_ilegible"),
    pytest.param({"data": [fila(cantidad=0)]}, id="detalle_cero_con_montos"),
    pytest.param({"data": [fila()], "dataCabecera": []}, id="cabecera_lista"),
    pytest.param({"data": [fila()], "dataCabecera": "incorrecta"}, id="cabecera_texto"),
]


@pytest.mark.parametrize("cuerpo", RESUMENES_INVALIDOS)
def test_resumen_incompleto_no_se_usa_como_indice_de_descarga(cuerpo):
    def responder(req):
        assert "/resumen/" in req.url.path, "no se debe pedir detalle de un resumen inválido"
        return httpx.Response(200, json=cuerpo)

    with api(responder, resumen=True) as conector, pytest.raises(conector_sii.SiiNoDisponible):
        conector.descargar(CRED, RUT, P, "ventas")


@pytest.mark.parametrize("cantidad_recibida", [0, 1, 3])
def test_detalle_debe_coincidir_con_cantidad_del_resumen(cantidad_recibida):
    def responder(req):
        datos = [fila(cantidad=2)] if "/resumen/" in req.url.path else [
            dict(DOC, detNroDoc=900 + i) for i in range(cantidad_recibida)]
        return httpx.Response(200, json={"data": datos})

    with api(responder, resumen=True) as conector, pytest.raises(conector_sii.SiiNoDisponible):
        conector.descargar(CRED, RUT, P, "compras")


@pytest.mark.parametrize("resumen", [False, True])
def test_descarga_completa_incluye_todos_los_tipos_y_totales(resumen):
    pedidos = []

    def responder(req):
        if "/resumen/" in req.url.path:
            return httpx.Response(200, json={"data": [fila(), fila(34), fila(39, cantidad=0, detalle=False)]})
        tipo = int(req.url.path.split("/")[-2])
        pedidos.append(tipo)
        return httpx.Response(200, json={"data": [dict(DOC, detNroDoc=tipo)] if tipo in (33, 34) else []})

    with api(responder, resumen=resumen) as conector:
        libro, lineas = rcv.leer(conector.descargar(CRED, RUT, P, "ventas"))
    assert libro == "ventas"
    assert [d.tipo_dte for d in lineas] == ([33, 34, 39] if resumen else [33, 34])
    assert [d.iva for d in lineas] == ([190, 190, 190] if resumen else [190, 190])
    assert pedidos == ([33, 34] if resumen else [33, 34, 56, 61])


def test_resumen_con_enteros_en_texto_y_tipos_sin_movimiento():
    sin_movimiento = {k: (False if k == "rsmnLink" else "41" if k == "rsmnTipoDocInteger" else "0")
                      for k in fila()}
    resumen = {k: v if k == "rsmnLink" else str(v) for k, v in fila().items()}
    detalle = {**DOC, "detTipoDoc": "33", "detNroDoc": "900", "detMntIVA": "190"}

    def responder(req):
        if "/resumen/" in req.url.path:
            return httpx.Response(200, json={"data": [resumen, sin_movimiento], "dataCabecera": None})
        assert req.url.path.split("/")[-2] == "33"
        return httpx.Response(200, json={"data": [detalle]})

    with api(responder, resumen=True) as conector:
        libro, lineas = rcv.leer(conector.descargar(CRED, RUT, P, "ventas"))
    assert libro == "ventas"
    assert [(d.tipo_dte, d.folio, d.iva) for d in lineas] == [(33, "900", 190)]


def foto_libros(empresa_id):
    """Todas las columnas, incluidos IDs, sobres cifrados, huellas, fechas y vínculos; no solo contadores. Las
    líneas de cada asiento van dentro de su sobre: se leen con `asiento.lineas` (código de cuenta, debe, haber)."""
    with sesion() as s:
        documentos = s.execute(select(Documento.__table__).where(
            Documento.empresa_id == empresa_id).order_by(Documento.id)).all()
        asientos = s.execute(select(Asiento.__table__).where(
            Asiento.empresa_id == empresa_id).order_by(Asiento.id)).all()
        lineas = [(a.id, tuple(linea)) for a in s.scalars(select(Asiento).where(
            Asiento.empresa_id == empresa_id).order_by(Asiento.id)) for linea in a.lineas]
        huellas = deepcopy(sync.estado_de(s, empresa_id).huellas)  # lectura común: no bloquea ni escribe
    return documentos, asientos, lineas, huellas


@pytest.fixture
def empresa_con_libros(monkeypatch):
    # Alta directa para aislar la regresión de OTP y del trabajo de los otros agentes.
    # El esquema ya lo preparó conftest (SQLite) o el migrador del runner (PostgreSQL).
    # Esta fixture solo hace DML, también bajo el rol restringido de la app.
    with sesion() as s:
        usuario = Usuario(email_hash=cifrador().indice(uuid4().hex, "email"))
        usuario.sellar({"nombre": "Persona ficticia", "email": "prueba@example.invalid"})
        s.add(usuario)
        s.flush()  # el dueño existe antes de sellar a su empresa
        usuario_id = usuario.id
        empresa = Empresa(usuario_id=usuario.id, rut_hash=cifrador().indice(uuid4().hex, "rut_empresa"))
        empresa.sellar({"rut": RUT})
        s.add(empresa)
        s.flush()
        empresa_id = empresa.id
    monkeypatch.setattr(sync, "_credenciales", lambda empresa, estado: [CRED])
    completos = conector_sii.ConectorSimulado(respuestas={
        (RUT, P, libro): conector_sii.a_csv([
            dict(DOC, detTipoDoc=tipo, detNroDoc=tipo) for tipo in (33, 34)], libro)
        for libro in conector_sii.LIBROS
    })
    assert sync.sincronizar_empresa(empresa_id, completos, periodos=[P]) == "ok"
    with sesion() as s:
        # por la huella de la partición en SQL; el libro y el tipo de adentro del sobre, en Python
        compras = [d for d in s.scalars(select(Documento).where(
            Documento.empresa_id == empresa_id, Documento.particion_hash == carga.huella_particion(empresa_id, P, "compras")))
            if d.libro == "compras" and d.tipo_dte == 33]
        assert len(compras) == 1
        compras[0].cuenta_codigo = "5.2.03"
        from app import contabilidad
        contabilidad.asientos_desde_documentos(s, empresa_id, P, "compras")
    foto = foto_libros(empresa_id)
    assert len(foto[0]) == len(foto[1]) == 4
    assert len(foto[2]) == 12 and len(foto[3]) == 2
    assert {codigo for _, (codigo, _, _) in foto[2]} >= {"5.2.03"}  # la cuenta elegida quedó en las líneas
    try:
        yield empresa_id
    finally:
        with sesion() as s:
            # Primero los asientos de esta empresa (sus líneas van dentro de cada uno); el resto se va en
            # cascada con la cuenta.
            s.execute(delete(Asiento).where(Asiento.empresa_id == empresa_id))
            s.delete(s.get(Usuario, usuario_id))


@pytest.mark.parametrize("libro_fallido", conector_sii.LIBROS)
@pytest.mark.parametrize("fallo", [404, {}, "json_invalido", "timeout", "resumen_incompleto", "detalle_corto"])
def test_fallo_parcial_conserva_exactamente_documentos_asientos_y_huellas(empresa_con_libros, monkeypatch,
                                                                      libro_fallido, fallo):
    empresa_id = empresa_con_libros
    antes = foto_libros(empresa_id)
    with sesion() as s:
        ultima_ok = sync.estado_de(s, empresa_id).ultima_ok
    pedidos = []

    def responder(req):
        partes = req.url.path.split("/")
        libro = partes[2]
        if "/resumen/" in req.url.path:
            filas = [fila(), fila(34)]
            if libro == libro_fallido:
                if fallo == "resumen_incompleto":
                    filas[1].pop("rsmnLink")
                elif fallo == "detalle_corto":
                    filas[1]["rsmnTotDoc"] = 2
            return httpx.Response(200, json={"data": filas})
        tipo = int(partes[-2])
        pedidos.append((libro, tipo))
        if libro == libro_fallido and tipo == 34 and fallo not in ("resumen_incompleto", "detalle_corto"):
            return respuesta_fallida(fallo)
        # El primer tipo del libro fallido contiene una modificación que no debe llegar a la base.
        folio = 999 if libro == libro_fallido and tipo == 33 else tipo
        return httpx.Response(200, json={"data": [dict(DOC, detNroDoc=folio)] if tipo in (33, 34) else []})

    cargas = []
    cargar = carga.cargar

    def carga_observada(*args, **kwargs):
        cargas.append((args[2], args[3]))
        return cargar(*args, **kwargs)

    monkeypatch.setattr(carga, "cargar", carga_observada)
    with api(responder, resumen=fallo in ("resumen_incompleto", "detalle_corto")) as conector:
        resultado = sync.sincronizar_empresa(empresa_id, conector, periodos=[P])
    assert foto_libros(empresa_id) == antes
    assert cargas == []
    assert resultado == "error"
    with sesion() as s:
        estado = sync.estado_de(s, empresa_id)
        assert estado.ultima_ok == ultima_ok and estado.documentos == 4
        assert estado.intentos_fallidos == 1 and estado.en_curso_desde is None and estado.en_curso_por is None
        assert estado.mensaje_codigo == "sii_caido" and sync.MENSAJES[estado.mensaje_codigo].startswith("El SII no respondió")
    if fallo != "resumen_incompleto":
        assert pedidos[-2:] == [(libro_fallido, 33), (libro_fallido, 34)]


@pytest.mark.parametrize("resumen", [False, True])
def test_ausencia_valida_tampoco_borra_libros_previos(empresa_con_libros, resumen):
    # CRED entra con 11.111.111-1, que no es el RUT de la empresa: con todo vacío y libros guardados rige «todo vacío no
    # borra» (lote 1A.5 y revisión de 1A, hallazgo 1). Nada se toca y la empresa queda por revisar («error»).
    empresa_id = empresa_con_libros
    antes = foto_libros(empresa_id)
    with api(lambda req: httpx.Response(200, json={"data": []}), resumen=resumen) as conector:
        assert sync.sincronizar_empresa(empresa_id, conector, periodos=[P]) == "error"
    assert foto_libros(empresa_id) == antes
