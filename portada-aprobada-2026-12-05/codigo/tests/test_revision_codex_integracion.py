"""Revisión de Codex de todo lo integrado en la Etapa 1 (28-11-2026, HEAD 6e71a1f). Cada prueba lleva el número del
hallazgo de Codex que comprueba y falla con el código de antes del arreglo. Los hallazgos que no resultaron defectos
no tienen prueba aquí (el porqué está en el informe de la revisión). Datos inventados, RUT de ejemplo, sin red."""

import json

import httpx
import pytest

from app.db import sesion
from app.miva import conector_sii, rcv
from app.miva import sincronizar_sii as sync
from app.miva.conector_sii import ClaveInvalida, ConectorSimulado, SiiNoDisponible, SinPermiso
from tests.test_e1_1a import _FallaUnMes, _con_mandato, _cortes, _meses, mandatario, reloj  # noqa: F401
from tests.test_e1_idp import idp, llaves  # noqa: F401
from tests.test_miva import COMPRAS, VENTAS
from tests.test_sincronizacion_sii import (P, RUT_EMPRESA, _api_completa, _documentos, _estado,  # noqa: F401
                                           _fila_resumen, _guardar_clave, cuenta, sin_limites)


def _doc(tipo, folio, rut_num, dv, neto=0, iva=0, exe=0, total=None, **extra):
    """Un documento del detalle del SII: `detTipoDoc` viene en null, como en el caso real del 08-11-2026."""
    return {"detTipoDoc": None, "detRutDoc": rut_num, "detDvDoc": dv, "detRznSoc": "Contraparte de Prueba",
            "detNroDoc": folio, "detFchDoc": "10/10/2026", "detMntExe": exe, "detMntNeto": neto, "detMntIVA": iva,
            "detMntTotal": total if total is not None else exe + neto + iva, **extra}


# ---------------------------------------------------------------- hallazgo 2: resumen con documentos y estado ≠ 0

def test_h2_un_resumen_parcial_con_estado_del_sii_que_no_es_0_no_borra_la_nota_de_credito(cuenta):
    """Compras de octubre: una factura y su nota de crédito. Al día siguiente el SII responde con codRespuesta 2 y un
    resumen que trae solo la factura; su detalle cuadra con esa cantidad. Antes el libro se reemplazaba y la nota de
    crédito se borraba (el crédito subía); ahora la corrida queda «SII no disponible» y el libro no se toca."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    factura = _doc(33, 900, 11111111, "1", neto=100_000, iva=19_000)
    nota = _doc(61, 901, 11111111, "1", neto=40_000, iva=7_600)
    parcial = [False]

    def manejador(req):
        p = req.url.path.split("/")  # ['', 'rcv', libro, recurso, rut, periodo, (tipo), estado]
        if p[3] == "resumen":
            if p[2] == "compras" and p[-1] == "REGISTRO":
                filas = [_fila_resumen(33, True, 1, neto=100_000, iva=19_000, total=119_000)]
                if parcial[0]:
                    return httpx.Response(200, json={"data": {"respEstado": {"codRespuesta": 2}, "data": filas}})
                filas.append(_fila_resumen(61, True, 1, neto=40_000, iva=7_600, total=47_600))
                return httpx.Response(200, json={"data": filas})
            return httpx.Response(200, json={"data": []})
        if p[3] == "observados":
            return httpx.Response(200, json={"data": []})
        return httpx.Response(200, json={"data": [factura if p[-2] == "33" else nota]})

    assert sync.sincronizar_empresa(empresa_id, _api_completa(manejador), periodos=[P]) == "ok"
    antes = sorted((d.tipo_dte, d.iva) for d in _documentos(empresa_id, "compras"))
    assert antes == [(33, 19_000), (61, -7_600)]
    parcial[0] = True
    assert sync.sincronizar_empresa(empresa_id, _api_completa(manejador), periodos=[P]) == "error"
    assert _estado(empresa_id).mensaje_codigo == "sii_caido"
    assert sorted((d.tipo_dte, d.iva) for d in _documentos(empresa_id, "compras")) == antes


# ---------------------------------------------------------------- hallazgos 1, 3 y 12: qué meses pide la corrida

def test_h12_una_reparacion_con_periodos_fijos_no_borra_la_racha(cuenta, reloj):
    """La última pasada automática buena fue el 15 de enero (enero quedó cargado a medias). De febrero a abril todas
    fallan. El 10 de mayo soporte sincroniza solo marzo (`empresa ID 2026-03`). Antes eso movía `ultima_ok` a mayo y la
    pasada automática siguiente ya no volvía a pedir enero; ahora la racha se cuenta desde la última pasada automática
    buena (1A.1) y enero se vuelve a pedir."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    sii = ConectorSimulado(respuestas={(RUT_EMPRESA, "2026-01", "compras"): COMPRAS.encode(),
                                       (RUT_EMPRESA, "2026-01", "ventas"): VENTAS.encode("latin-1")})
    reloj(2026, 1, 15)
    assert sync.sincronizar_empresa(empresa_id, sii) == "ok"  # enero y diciembre
    sii.errores["11111111-1"] = SinPermiso()
    for mes in (2, 3, 4):
        reloj(2026, mes, 15)
        assert sync.sincronizar_empresa(empresa_id, sii) == "sin_permiso"
    del sii.errores["11111111-1"]
    reloj(2026, 5, 10)
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=["2026-03"]) == "ok"  # soporte repara marzo
    assert _estado(empresa_id).ultima_ok is not None  # la pantalla sí muestra la actualización de soporte
    sii.llamadas.clear()
    reloj(2026, 5, 11)
    assert sync.sincronizar_empresa(empresa_id, sii) == "ok"
    assert "2026-01" in _meses(sii.llamadas)


def test_h3_un_mes_de_la_historia_sin_respuesta_se_vuelve_a_pedir_despues_de_una_semana(cuenta, reloj):
    """Septiembre se pidió como historia y el proveedor no supo decir si había documentos (None: p. ej. un resumen vacío
    con un estado del SII que no es 0). Antes la marca «sin_respuesta» lo daba por cubierto para siempre: aunque el
    proveedor se recuperara al día siguiente, sus compras (y su crédito) faltaban todo el año. Ahora esa marca vence a
    los REINTENTO_SIN_RESPUESTA días y el mes se vuelve a pedir."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    sii = ConectorSimulado()  # sin respuesta en todo
    assert sync.sincronizar_empresa(empresa_id, sii) == "ok"  # 5-11: noviembre y octubre
    assert sync.sincronizar_empresa(empresa_id, sii) == "ok"  # historia: septiembre y agosto
    assert _estado(empresa_id).huellas["2026-09:compras"] == sync.HUELLA_SIN_RESPUESTA
    sii.respuestas[(RUT_EMPRESA, "2026-09", "compras")] = COMPRAS.encode()  # el proveedor se recupera
    reloj(2026, 11, 6)
    sii.llamadas.clear()
    assert sync.sincronizar_empresa(empresa_id, sii) == "ok"
    assert "2026-09" not in _meses(sii.llamadas)  # al día siguiente todavía no: la historia sigue con julio y junio
    reloj(2026, 11, 13)
    sii.llamadas.clear()
    assert sync.sincronizar_empresa(empresa_id, sii) == "ok"
    assert "2026-09" in _meses(sii.llamadas)
    assert len(_documentos(empresa_id, "compras", "2026-09")) == len(rcv.leer(COMPRAS.encode())[1])


def test_h1_un_mes_historico_leido_con_la_regla_anterior_se_vuelve_a_leer(cuenta, reloj, monkeypatch):
    """Junio se cargó antes del lote 1C (solo la 61 restaba): la NC 112 de 400.000 suma y el PPM sale 14.000. Sus dos
    libros tienen huella (la de antes), la última pasada buena fue ayer y junio ya no está en el refresco. Antes nunca
    se volvía a pedir: VERSION_LECTURA solo servía para los meses que igual se pedían. Ahora la versión de lectura con
    que se leyeron los libros queda en el sobre; si cambió, sus huellas pasan a «releer» y esos meses se vuelven a pedir
    como historia, de a dos por pasada (también los que ya salieron de la ventana de 12 meses)."""
    import hashlib
    from datetime import timedelta

    c, empresa_id = cuenta
    _guardar_clave(c)
    assert c.put("/api/empresa", json={"tasaPpm": 1}).status_code == 200
    junio = "2026-06"
    ventas = ("Nro;Tipo Doc;Rut cliente;Razon Social;Folio;Fecha Docto;Monto Exento;Monto Neto;Monto IVA;Monto total\n"
              "1;110;55555555-5;Cliente Exterior;1;03/06/2026;1000000;0;0;1000000\n"
              "2;112;55555555-5;Cliente Exterior;2;20/06/2026;400000;0;0;400000\n").encode()
    sii = ConectorSimulado(respuestas={(RUT_EMPRESA, junio, "ventas"): ventas})
    nuevos = rcv.TIPOS_RESTA
    monkeypatch.setattr(rcv, "TIPOS_RESTA", {61})  # como corría antes del lote 1C
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[junio]) == "ok"
    assert c.get(f"/api/cierre/actual?periodo={junio}").json()["ppm"] == 14_000
    with sesion() as s:  # como quedó la fila con el código de antes: todo cubierto, junio con la huella de antes
        est = sync.estado_de(s, empresa_id, para_escribir=True)
        huellas = {f"{p}:{l}": sync.HUELLA_SOBRE_LIMITE for p in sync.periodos_a_bajar(True) for l in ("compras", "ventas")}
        huellas[f"{junio}:ventas"] = hashlib.sha256(ventas).hexdigest()
        est.huellas, est.lectura = huellas, None
        est.ultima_ok = sync.ahora() - timedelta(days=1)
        est.revisada = est.ultima_ok.isoformat()
    monkeypatch.setattr(rcv, "TIPOS_RESTA", nuevos)
    sii.llamadas.clear()
    assert sync.sincronizar_empresa(empresa_id, sii) == "ok"
    assert junio in _meses(sii.llamadas)
    assert c.get(f"/api/cierre/actual?periodo={junio}").json()["ppm"] == 6_000
    est = _estado(empresa_id)
    assert est.huellas[f"{junio}:ventas"] == rcv.huella_libro(ventas) and est.lectura == rcv.VERSION_LECTURA
    sii.llamadas.clear()
    assert sync.sincronizar_empresa(empresa_id, sii) == "ok"
    assert junio not in _meses(sii.llamadas)  # se relee una sola vez


def test_h1_los_meses_que_salieron_de_la_ventana_tambien_se_releen():
    hoy = sync.datetime(2026, 11, 5, 12, tzinfo=sync.CHILE)
    lleno = {f"{p}:{l}": "h" * 64 for p in sync.periodos_a_bajar(True, hoy) for l in ("compras", "ventas")}
    lleno["2025-03:ventas"] = sync.HUELLA_RELEER
    lleno["2026-02:compras"] = sync.HUELLA_RELEER
    ayer = sync.datetime(2026, 11, 4, 12, tzinfo=sync.timezone.utc)
    assert sync.plan_de_periodos(ayer, lleno, hoy) == (["2026-11", "2026-10"], ["2026-02", "2025-03"])


# ---------------------------------------------------------------- hallazgo 4: vistas fuera del Registro

def _pendientes_guardadas(empresa_id):
    from app.miva import registros_sii

    with sesion() as s:
        return sorted((d["estado"], d["tipo_dte"], d["folio"]) for d in registros_sii.leer(s, empresa_id)["fuera_del_registro"])


def test_h4_compras_pendientes_con_tipo_en_null_se_guardan_y_un_detalle_incompleto_no_las_borra(cuenta):
    """El resumen de PENDIENTE anuncia dos compras de tipo 33 y el detalle las trae con `detTipoDoc` en null, como lo
    entrega el SII. Antes guardar_fuera_del_registro saltaba las dos filas (sin tipo) y la vista quedaba vacía: con
    datos reales no se guardaba nunca nada. Al día siguiente el detalle responde 200 con `data: []` (o con una sola de
    las dos): antes se borraban las guardadas. Ahora el tipo es el que se consultó, y un detalle que no cuadra con la
    cantidad del resumen no toca lo guardado."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    pendientes = [_doc(33, 701, 11111111, "1", neto=100, iva=19), _doc(33, 702, 22222222, "2", neto=200, iva=38)]
    detalle = [pendientes]

    def manejador(req):
        p = req.url.path.split("/")  # ['', 'rcv', libro, recurso, rut, periodo, (tipo), estado]
        if p[3] == "resumen":
            if p[2] == "compras" and p[-1] == "PENDIENTE":
                return httpx.Response(200, json={"data": [_fila_resumen(33, True, 2, neto=300, iva=57, total=357)]})
            return httpx.Response(200, json={"data": []})
        if p[3] == "observados":
            return httpx.Response(200, json={"data": []})
        return httpx.Response(200, json={"data": detalle[0] if p[-1] == "PENDIENTE" else []})

    assert sync.sincronizar_empresa(empresa_id, _api_completa(manejador), periodos=[P]) == "ok"
    guardadas = _pendientes_guardadas(empresa_id)
    assert guardadas == [("pendiente", 33, "701"), ("pendiente", 33, "702")]
    for incompleto in ([], pendientes[:1]):
        detalle[0] = incompleto
        assert sync.sincronizar_empresa(empresa_id, _api_completa(manejador), periodos=[P]) == "ok"
        assert _pendientes_guardadas(empresa_id) == guardadas


# ---------------------------------------------------------------- hallazgo 10: una vista de más de MAX_LISTA

def test_h10_una_vista_con_mas_documentos_que_el_tope_no_borra_los_que_quedan_fuera(cuenta):
    """Había 500 compras pendientes guardadas y el SII entrega 501 (una nueva al principio). Antes `_lista` cortaba en
    500 antes de comparar y la que quedó en el puesto 501, que sigue pendiente en el SII, se borraba. Ahora una lista
    más larga que el tope no reemplaza la vista guardada."""
    from app.miva import registros_sii

    _, empresa_id = cuenta
    tope = registros_sii.MAX_LISTA
    viejas = [_doc(33, 10_000 + i, 11111111, "1", neto=100, iva=19, detTipoDoc=33) for i in range(tope)]
    with sesion() as s:
        assert registros_sii.guardar_fuera_del_registro(s, empresa_id, P, "compras", "pendiente", viejas) == tope
    guardadas = _pendientes_guardadas(empresa_id)
    assert len(guardadas) == tope
    nueva = _doc(33, 9_999, 11111111, "1", neto=100, iva=19, detTipoDoc=33)
    with sesion() as s:
        registros_sii.guardar_fuera_del_registro(s, empresa_id, P, "compras", "pendiente", [nueva, *viejas])
    assert ("pendiente", 33, str(10_000 + tope - 1)) in _pendientes_guardadas(empresa_id)
    assert _pendientes_guardadas(empresa_id) == guardadas


# ---------------------------------------------------------------- hallazgo 6: clave rechazada en una lectura extra

class _ClaveRechazadaEnPendientes(ConectorSimulado):
    """Los libros responden bien; la primera lectura de PENDIENTE responde «clave inválida»."""

    def detalle_rcv(self, credencial, rut_empresa, periodo, libro, estado="REGISTRO"):
        if estado == "PENDIENTE":
            self.__dict__.setdefault("llamadas_2_0", []).append(("detalle_rcv", credencial.via, periodo, estado))
            raise ClaveInvalida()
        return super().detalle_rcv(credencial, rut_empresa, periodo, libro, estado)


def test_h6_clave_del_mandatario_rechazada_en_una_lectura_extra_corta_la_via(cliente, monkeypatch, mandatario):
    """Antes el `except ErrorSII` de las lecturas extra absorbía ClaveInvalida: las demás lecturas seguían probando la
    clave rechazada, la corrida terminaba «ok» y no quedaba la marca durable del corte (1A.3). Ahora el rechazo sube
    hasta sincronizar_empresa, que corta la vía al primer rechazo, y no sale ninguna consulta más con esa clave."""
    eid = _con_mandato(cliente, monkeypatch)
    sii = _ClaveRechazadaEnPendientes(respuestas={(RUT_EMPRESA, P, "ventas"): VENTAS.encode("latin-1")})
    assert sync.sincronizar_empresa(eid, sii, periodos=[P]) == "error"
    assert len(_cortes(mandatario)) == 1
    assert sii.llamadas_2_0[-1] == ("detalle_rcv", "mandatario", P, "PENDIENTE")  # la última consulta fue la rechazada
    est = _estado(eid)
    assert (est.estado, est.mensaje_codigo, est.solicitada) == ("error", "interno", None)
    assert len(_documentos(eid, "ventas")) == len(rcv.leer(VENTAS.encode("latin-1"))[1])  # lo ya cargado queda


# ---------------------------------------------------------------- hallazgo 8: PPM negativo

def test_h8_un_mes_con_solo_notas_de_credito_no_da_ppm_ni_total_negativos(cuenta):
    """Octubre trae solo una nota de crédito de exportación por 400.000 (sin facturas ni IVA a pagar) y la tasa es 1 %.
    Antes el cierre mostraba ppm = −4.000 y totalAPagar = −4.000. El PPM del mes no puede ser negativo."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    assert c.put("/api/empresa", json={"tasaPpm": 1}).status_code == 200
    ventas = ("Tipo Doc;Rut cliente;Razon Social;Folio;Fecha Docto;Monto Exento;Monto Neto;Monto IVA;Monto total\n"
              "112;55555555-5;Cliente Exterior;2;20/10/2026;400000;0;0;400000\n")
    sii = ConectorSimulado(respuestas={(RUT_EMPRESA, P, "ventas"): ventas.encode()})
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "ok"
    cierre = c.get(f"/api/cierre/actual?periodo={P}").json()
    assert cierre["documentos"] == 1 and cierre["ivaAPagar"] == 0
    assert (cierre["ppm"], cierre["totalAPagar"]) == (0, 0)


# ---------------------------------------------------------------- hallazgo 9: asiento de una compra con uso común

def test_h9_el_asiento_de_una_compra_con_iva_de_uso_comun_abona_el_total_de_la_factura(cuenta):
    """Factura de compra por 100.000 netos y 19.000 de IVA, todo de uso común, con factor 0,5: el crédito es 9.500
    (eso ya estaba bien). Pero el asiento abonaba a proveedores 109.500, no los 119.000 que se deben. Ahora proveedores
    lleva el total de la factura y los 9.500 de IVA que no se recuperan van al gasto."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    compra = _doc(33, 900, 11111111, "1", neto=100_000, iva=0, detIVAUsoComun=19_000, total=119_000)

    def manejador(req):
        p = req.url.path.split("/")
        if p[3] == "resumen":
            if p[2] == "compras" and p[-1] == "REGISTRO":
                return httpx.Response(200, json={
                    "data": [_fila_resumen(33, True, 1, neto=100_000, uso=19_000, total=119_000)],
                    "dataCabecera": {"dcvFctProp": " 0,5000"}})
            return httpx.Response(200, json={"data": []})
        if p[3] == "observados":
            return httpx.Response(200, json={"data": []})
        return httpx.Response(200, json={"data": [compra]})

    assert sync.sincronizar_empresa(empresa_id, _api_completa(manejador), periodos=[P]) == "ok"
    assert c.get(f"/api/cierre/actual?periodo={P}").json()["creditoFiscal"] == 9_500
    balance = c.get(f"/api/contabilidad/balance?desde={P}&hasta={P}").json()
    cuentas = {x["codigo"]: (x["debe"], x["haber"]) for x in balance["cuentas"]}
    assert cuentas["2.1.01"] == (0, 119_000)  # proveedores: el total de la factura
    assert cuentas["1.1.04"] == (9_500, 0)  # IVA crédito: solo lo que se recupera
    gasto = {k: v for k, v in cuentas.items() if k not in ("2.1.01", "1.1.04")}
    assert list(gasto.values()) == [(109_500, 0)] and balance["cuadra"]


# ---------------------------------------------------------------- hallazgo 11: un mes de la historia que falla siempre

@pytest.mark.parametrize("error", [rcv.RCVInvalido("archivo ilegible"), SiiNoDisponible("HTTP 503")],
                         ids=["ilegible", "http_503"])
def test_h11_un_mes_de_la_historia_que_falla_siempre_no_frena_a_los_anteriores(cuenta, reloj, error):
    """Septiembre es el mes más nuevo de la historia y su libro falla todos los días. Antes el `break` cortaba la
    historia ahí y agosto no se pedía nunca (al día siguiente volvía a tocarle a septiembre primero). Ahora septiembre
    queda para la pasada siguiente y la historia sigue con agosto. Un 402/429 sí para la historia (otra prueba)."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    sii = _FallaUnMes(respuestas={(RUT_EMPRESA, "2026-08", "compras"): COMPRAS.encode()})
    sii.mes, sii.error = "2026-09", error
    assert sync.sincronizar_empresa(empresa_id, sii) == "ok"  # noviembre y octubre
    sii.llamadas.clear()
    assert sync.sincronizar_empresa(empresa_id, sii) == "ok"  # historia: septiembre (falla) y agosto
    assert {"2026-09", "2026-08"} <= _meses(sii.llamadas)
    assert len(_documentos(empresa_id, "compras", "2026-08")) == len(rcv.leer(COMPRAS.encode())[1])
    assert "2026-09:compras" not in _estado(empresa_id).huellas  # septiembre se vuelve a pedir


# ---------------------------------------------------------------- hallazgo 16: la clave nueva parte con sus intentos

def test_h16_una_clave_nueva_despues_de_errores_pasajeros_tiene_sus_tres_intentos(cuenta):
    """Dos errores pasajeros con la clave anterior (intentos_fallidos = 2) y la persona guarda otra clave. Antes el
    contador seguía en 2 y el primer error pasajero con la clave nueva la sacaba de la cola de 15 minutos. Una clave
    nueva es una conexión nueva: el tope cuenta desde cero (como tras una clave rechazada, 1A hallazgo 5)."""
    c, empresa_id = cuenta
    _guardar_clave(c, "ClaveAnterior1")
    caido = ConectorSimulado(errores={"11111111-1": SiiNoDisponible("ReadTimeout")})
    for _ in range(2):
        assert sync.sincronizar_empresa(empresa_id, caido, periodos=[P]) == "error"
    assert _estado(empresa_id).intentos_fallidos == 2
    _guardar_clave(c, "ClaveNueva2")
    assert _estado(empresa_id).intentos_fallidos == 0
    assert sync.sincronizar_empresa(empresa_id, caido, periodos=[P]) == "error"
    est = _estado(empresa_id)
    assert est.intentos_fallidos == 1 and est.solicitada is not None  # sigue en la cola de 15 minutos


# ---------------------------------------------------------------- hallazgo 18: orden de los bloqueos

def _sentencias(accion) -> list[str]:
    """Las sentencias SQL que manda la base mientras corre `accion`, en orden y en minúsculas."""
    from sqlalchemy import event

    from app.db import motor

    vistas = []

    def anotar(_con, _cursor, sentencia, *_):
        vistas.append(" ".join(sentencia.lower().split()))

    event.listen(motor(), "before_cursor_execute", anotar)
    try:
        accion()
    finally:
        event.remove(motor(), "before_cursor_execute", anotar)
    return vistas


@pytest.mark.parametrize("ruta", ["guardar", "borrar"])
def test_h18_guardar_o_borrar_la_clave_bloquea_la_fila_de_estado_antes_de_cambiar_la_empresa(cuenta, ruta):
    """«Eliminar mi cuenta» bloquea primero la fila de estado del SII y después borra la empresa. Guardar o borrar la
    clave hacían al revés: el UPDATE de `empresas` salía (autoflush) antes del SELECT ... FOR UPDATE de la fila de
    estado, y en PostgreSQL las dos peticiones a la vez podían trabarse (deadlock: una de las dos falla). Ahora las dos
    rutas toman la fila de estado primero, en el mismo orden que el borrado de la cuenta y que el Job."""
    c, eid = cuenta
    if ruta == "guardar":
        sentencias = _sentencias(lambda: _guardar_clave(c))
    else:
        _guardar_clave(c)
        sentencias = _sentencias(lambda: c.delete("/api/empresa/sii", params={"empresa": eid}))
    cambio = next(i for i, x in enumerate(sentencias) if x.startswith("update empresas "))
    estado = next(i for i, x in enumerate(sentencias) if x.startswith("select") and "from sincronizaciones_sii" in x)
    assert estado < cambio, sentencias[min(estado, cambio):max(estado, cambio) + 1]


# ---------------------------------------------------------------- hallazgo 13: pedidos ya atendidos por otro Job

def test_h13_el_job_de_pendientes_no_vuelve_a_atender_un_pedido_que_otro_job_ya_resolvio(cuenta, monkeypatch):
    """El Job de pendientes toma la lista de empresas al partir. Si otro Job atiende una de ellas antes (limpia
    `solicitada` y la suelta), antes la tomaba igual y volvía a consultar al proveedor (también después de un 429).
    Ahora, en modo pendientes, la toma exige que el pedido siga vigente en el mismo UPDATE."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    assert empresa_id in sync.empresas_a_sincronizar(solo_pendientes=True)
    lista_al_partir = [empresa_id]  # la base es compartida: solo esta empresa
    otro_job = ConectorSimulado(errores={"11111111-1": conector_sii.ProveedorSinCupo("HTTP 429")})
    assert sync.sincronizar_empresa(empresa_id, otro_job) == "error"  # 429: espera la pasada diaria
    assert _estado(empresa_id).solicitada is None
    monkeypatch.setattr(sync, "empresas_a_sincronizar", lambda solo_pendientes: lista_al_partir)
    este_job = ConectorSimulado()
    cuenta_ = sync.correr(solo_pendientes=True, conector=este_job, paralelo=1)
    assert este_job.llamadas == [] and "ok" not in cuenta_ and "error" not in cuenta_
    # la pasada diaria sí la toma, aunque no tenga un pedido
    assert sync.sincronizar_empresa(empresa_id, este_job) == "ok" and este_job.llamadas


# ---------------------------------------------------------------- hallazgo 14: lanzamiento sin respuesta

@pytest.fixture
def sin_lanzamientos():
    """Parte y termina sin reservas de lanzamiento (tests/ayuda_disparar.py): esta prueba deja una a propósito."""
    from tests.ayuda_disparar import sin_reservas

    sin_reservas()
    yield
    sin_reservas()


@pytest.mark.parametrize("falla,incierto", [(httpx.ReadTimeout, True), (httpx.ConnectError, False)],
                         ids=["sin_respuesta", "sin_conexion"])
def test_h14_un_lanzamiento_sin_respuesta_conserva_la_reserva(cuenta, monkeypatch, sin_lanzamientos, falla, incierto):
    """Cloud Run puede aceptar el POST y perderse la respuesta (timeout de lectura): el Job quizás partió. Antes la
    reserva se borraba igual y el clic siguiente lanzaba un segundo Job antes de que el primero tomara una empresa
    (cada proceso con su propio freno 402/429). Ahora, con el resultado incierto, la reserva se conserva hasta que
    venza ESPERA_JOB; si la conexión ni siquiera se abrió, se borra como antes."""
    import google.auth
    from sqlalchemy import select

    from app.miva import disparar
    from app.modelos import Auditoria

    _, empresa_id = cuenta
    monkeypatch.setenv("SII_JOB_INMEDIATO", "projects/qa-ficticio/locations/qa/jobs/sii-ficticio")

    class Credenciales:
        token = "token-de-prueba"

        def refresh(self, _pedido):
            pass

    envios = []

    def post(url, **_):
        envios.append(url)
        raise falla("falla de prueba")

    monkeypatch.setattr(google.auth, "default", lambda scopes=None, **_: (Credenciales(), "proyecto-ficticio"))
    monkeypatch.setattr(httpx, "post", post)
    with sesion() as s:
        sync.estado_de(s, empresa_id)
    assert disparar.sincronizar_ya(empresa_id) is False and len(envios) == 1
    with sesion() as s:
        no_lanzados = [a for a in s.scalars(select(Auditoria).where(Auditoria.evento == disparar.EVENTO_NO_LANZADO))
                       if a.detalle.get("empresa") == empresa_id]
    assert (_estado(empresa_id).job_lanzado is not None) is incierto
    assert (no_lanzados == []) is incierto
    disparar.sincronizar_ya(empresa_id)  # otro clic enseguida
    assert len(envios) == (1 if incierto else 2)


# ---------------------------------------------------------------- hallazgo 15: la marca durable del corte

def test_h15_si_no_se_pudo_guardar_la_marca_del_corte_se_reintenta_con_la_empresa_siguiente(cliente, monkeypatch,
                                                                                            mandatario):
    """El SII rechaza la clave del mandatario y la escritura del evento del corte falla (la base no respondió un
    momento). El corte vale en este proceso, pero antes las llamadas siguientes no reintentaban guardarlo: el proceso
    siguiente no lo sabía y volvía a probar la clave rechazada. Ahora la empresa siguiente que llega a la vía cortada
    vuelve a intentar guardar la marca, sin consultar al SII."""
    from app.miva.conector_sii import EVENTO_MANDATARIO_BLOQUEADO

    primera, segunda = _con_mandato(cliente, monkeypatch), _con_mandato(cliente, monkeypatch)
    original, fallas = sync.detalle_auditoria, [RuntimeError("base sin respuesta")]

    def detalle(evento, **datos):
        if evento == EVENTO_MANDATARIO_BLOQUEADO and fallas:
            raise fallas.pop()
        return original(evento, **datos)

    monkeypatch.setattr(sync, "detalle_auditoria", detalle)
    sii = ConectorSimulado(respuestas={(RUT_EMPRESA, P, "ventas"): VENTAS.encode("latin-1")},
                           errores={"22222222-2": ClaveInvalida()})
    assert sync.sincronizar_empresa(primera, sii, periodos=[P]) == "error"
    assert _cortes(mandatario) == []  # no se alcanzó a guardar
    assert sync.sincronizar_empresa(segunda, sii, periodos=[P]) == "error"
    assert len(_cortes(mandatario)) == 1
    assert [v for v, *_ in sii.llamadas].count("mandatario") == 1  # la segunda empresa no consultó con esa clave
    sync._CORTE.olvidar()  # un proceso nuevo ya ve la marca y no prueba la clave
    assert sync.sincronizar_empresa(primera, sii, periodos=[P]) == "error"
    assert [v for v, *_ in sii.llamadas].count("mandatario") == 1 and len(_cortes(mandatario)) == 1


# ---------------------------------------------------------------- hallazgo 17: el detalle del Registro por credencial

def test_h17_dos_cuentas_con_el_mismo_rut_de_empresa_no_se_cruzan_el_detalle_del_registro():
    """Dos cuentas registraron el mismo RUT de empresa y sus corridas comparten el conector (dos hilos del Job). El
    detalle del Registro que deja `descargar` para la base 2.0 iba por (RUT de empresa, período, libro): la descarga
    de la otra cuenta lo reemplazaba o, con la forma «rcv_csv», lo borraba antes de que esta lo leyera. Ahora va por
    la misma llave que el resumen, que lleva a quien entra."""
    from app.miva.conector_sii import Credencial

    cuenta_a, cuenta_b = Credencial("clave", "11111111-1", "clave-a"), Credencial("clave", "33333333-3", "clave-b")
    det = _doc(33, 900, 11111111, "1", neto=100, iva=19)
    csv_ = {"dte": "33", "folio": "900", "rut": "11111111-1", "razon_social": "Contraparte de Prueba",
            "fecha": "2026-10-10", "exento": "0", "neto": "100", "iva": "19", "total": "119"}

    def manejador(req):
        quien = json.loads(req.content)["auth"]["pass"]["rut"]
        if "/resumen/" in req.url.path:
            return httpx.Response(200, json={"data": [_fila_resumen(33, True, 1, neto=100, iva=19, total=119)]})
        return httpx.Response(200, json={"data": [det if quien == cuenta_a.rut_usuario else csv_]})

    api = _api_completa(manejador)
    assert api.descargar(cuenta_a, RUT_EMPRESA, P, "compras")
    assert api.descargar(cuenta_b, RUT_EMPRESA, P, "compras")  # forma «rcv_csv»: no deja detalle para la 2.0
    entregado = api.detalle_rcv(cuenta_a, RUT_EMPRESA, P, "compras", "REGISTRO")
    assert [d["detNroDoc"] for d in entregado or []] == [900]
    assert api.detalle_rcv(cuenta_b, RUT_EMPRESA, P, "compras", "REGISTRO") is None


# ---------------------------------------------------------------- hallazgo 22: desempate estable del uso común

def test_h22_el_peso_del_desempate_no_cambia_de_documento_si_el_proveedor_cambia_el_orden():
    """Dos facturas con $1 de uso común cada una y factor 0,5: el mes suma $1 (bien) y ese peso va a una de las dos.
    Antes iba a la primera del CSV: si el proveedor invertía el orden entre dos descargas, el peso cambiaba de folio y
    se rehacían documentos y asientos sin ningún cambio tributario. Ahora el empate se decide por tipo, folio y RUT."""
    from app.miva import conector_sii as conector

    def uso(folio):
        return {"detTipoDoc": 33, "detNroDoc": folio, "detRutDoc": 11111111, "detDvDoc": "1", "detMntExe": 0,
                "detMntNeto": 0, "detMntIVA": 0, "detIVAUsoComun": 1, "detMntTotal": 0}

    def credito_por_folio(docs):
        _, lineas = rcv.leer(conector.a_csv(docs, "compras", factor=0.5))
        return {l.folio: l.iva for l in lineas}

    assert credito_por_folio([uso(1), uso(2)]) == credito_por_folio([uso(2), uso(1)])
    assert sum(credito_por_folio([uso(2), uso(1)]).values()) == 1


# ---------------------------------------------------------------- hallazgo 24: el borrado en Google no demora la respuesta

def test_h24_el_borrado_de_la_cuenta_en_google_no_demora_la_confirmacion_mas_del_tope(cliente, idp, monkeypatch):
    """B3 borra la cuenta que Google creó al mandar el SMS. El POST tiene tope, pero google.auth.default y el refresh
    de las credenciales consultan el servidor de metadatos con sus propios topes y reintentos (~30 s si no responde, lo
    mide test_e1_idp.py). La respuesta, con el paso ya guardado, esperaba todo eso. Ahora el borrado corre aparte y la
    respuesta lo espera a lo más TIEMPO_BORRADO (aquí 0,3 s; el borrado lento tarda 1,5 s)."""
    import time

    from app.miva import verificacion_sms
    from tests.test_conexion_sii_lista import RUTA_SMS, _confirmar_identity, _crear_cuenta, _pedir_identity

    monkeypatch.setattr(verificacion_sms, "TIEMPO_BORRADO", 0.3, raising=False)
    monkeypatch.setattr(idp.credenciales, "refresh", lambda pedido: time.sleep(1.5))
    _crear_cuenta(cliente)
    assert _pedir_identity(cliente).status_code == 200
    inicio = time.monotonic()
    r = _confirmar_identity(cliente, token=idp.firmar())
    assert r.status_code == 200, r.text
    assert time.monotonic() - inicio < 1.2
    assert cliente.get(RUTA_SMS).json()["vigente"] is True


# ---------------------------------------------------------------- hallazgo 19: la fila de estado creada a la vez

class _SinVerLaFila:
    """Una sesión que en su primera consulta no ve la fila de estado: como la petición que leyó antes de que otra la
    creara (en PostgreSQL, FOR UPDATE no bloquea una fila que todavía no existe)."""

    def __init__(self, s):
        self._s, self._primera = s, True

    def scalar(self, consulta):
        if self._primera:
            self._primera = False
            return None
        return self._s.scalar(consulta)

    def __getattr__(self, nombre):
        return getattr(self._s, nombre)


@pytest.mark.parametrize("para_escribir", [False, True], ids=["lectura", "para_escribir"])
def test_h19_dos_peticiones_que_crean_la_fila_de_estado_a_la_vez_no_fallan(cuenta, para_escribir):
    """Una empresa recién creada no tiene fila en `sincronizaciones_sii` y dos peticiones la crean a la vez: la segunda
    chocaba con la restricción única (IntegrityError, un 500 en GET /api/sii/estado). Ahora estado_de recupera la fila
    que creó la otra y sigue."""
    _, empresa_id = cuenta
    with sesion() as s:
        creada = sync.estado_de(s, empresa_id).id  # la «otra petición»
    with sesion() as s:
        assert sync.estado_de(_SinVerLaFila(s), empresa_id, para_escribir=para_escribir).id == creada
    with sesion() as s:
        from sqlalchemy import func, select

        from app.miva.modelo_sii import SincronizacionSii
        assert s.scalar(select(func.count()).select_from(SincronizacionSii)
                        .where(SincronizacionSii.empresa_id == empresa_id)) == 1
