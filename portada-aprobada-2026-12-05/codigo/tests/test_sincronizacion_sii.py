"""Conexión automática con el SII: todo con respuestas simuladas. Ninguna prueba sale a internet ni usa claves
reales; los RUT son de ejemplo y las claves son textos inventados.

Los documentos y el estado de la conexión van en sobres cifrados: las consultas de estas pruebas filtran por la
empresa (o por la huella de la partición) en SQL y miran el libro, el tipo y los demás campos en Python."""

import logging
import re
import threading
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.orm.exc import StaleDataError

from app import admin, sobre
from app.db import motor, sesion
from app.miva import carga, conector_sii, cuentas
from app.miva import sincronizar_sii as sync
from app.miva.conector_sii import ClaveInvalida, ConectorSimulado, SiiNoDisponible, SinPermiso
from app.miva.modelo_sii import SincronizacionSii
from app.modelos import Auditoria, Documento

from .test_miva import COMPRAS, VENTAS
from tests.ayuda_sms import con_sms  # noqa: E402

RUT_EMPRESA = "76086428-5"
RUT_DUENA = "11111111-1"  # quien entra con su propia clave
RUT_MANDATARIO = "22222222-2"  # el profesional de Kickoff (de ejemplo; el real aún no está en el sistema)
P = "2026-10"


@pytest.fixture(autouse=True)
def sin_limites():
    from app.rutas import miva as rutas_miva
    rutas_miva._limite_registro._marcas.clear()


@pytest.fixture()
def cuenta(cliente, monkeypatch):
    """Persona con su empresa registrada; devuelve (cliente, empresa_id)."""
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    r = cliente.post("/api/auth/register", json={
        "nombre": "Rosa Díaz", "email": f"r-{uuid.uuid4().hex[:6]}@example.com", "password": "clave-segura-1",
        "consentimiento": {"terminos": True},
        "empresa": {"nombre": "Almacén Rosa SpA", "rut": "76.086.428-5", "regimen": "propyme_general"}})
    assert r.status_code == 201, r.text
    return cliente, r.json()["empresa"]["id"]


def _sii(**extra) -> ConectorSimulado:
    respuestas = {(RUT_EMPRESA, P, "ventas"): VENTAS.encode("latin-1"), (RUT_EMPRESA, P, "compras"): COMPRAS.encode()}
    return ConectorSimulado(respuestas={**respuestas, **extra.pop("respuestas", {})}, **extra)


def _estado(empresa_id):
    with sesion() as s:
        return s.scalar(select(SincronizacionSii).where(SincronizacionSii.empresa_id == empresa_id))


def _guardar_clave(c, clave="ClaveInventada1"):
    assert con_sms(c).put("/api/empresa/sii", json={"rutSii": "11.111.111-1", "claveSii": clave}).status_code == 200


def _documentos(empresa_id, libro=None, periodo=P):
    """Documentos de la empresa. Con `libro`, se buscan por la huella de la partición (empresa, período, libro) y se
    confirma el libro de adentro del sobre: ningún campo del sobre se usa en SQL."""
    with sesion() as s:
        q = select(Documento).where(Documento.empresa_id == empresa_id).order_by(Documento.id)
        if libro is not None:
            q = q.where(Documento.particion_hash == carga.huella_particion(empresa_id, periodo, libro))
        return [d for d in s.scalars(q) if libro is None or d.libro == libro]


def _fila_cruda(tabla, columna, valor):
    """Las filas tal como están en la base (los valores de las columnas, como texto), sin pasar por los modelos.

    Las columnas con azar quedan fuera: el sobre (datos_cifrados), el sello, las huellas *_hash y en_curso_por. A veces
    contienen una marca por pura coincidencia («CMD» en base64url, «380000» en hexadecimal) y la búsqueda de marcas
    fallaba de vez en cuando (lote 1A, PLAN-INTEGRACION B.2). Antes de sacarlas se comprueba su forma exacta, igual que
    test_sobre.py: ahí no cabe un dato legible."""
    with motor().connect() as con:
        filas = [dict(f) for f in con.execute(text(f"SELECT * FROM {tabla} WHERE {columna} = :v"), {"v": valor}).mappings()]
    limpias = []
    for f in filas:
        huellas = {k for k in f if k.endswith("_hash")}
        for k in huellas:
            assert f[k] is None or re.fullmatch(r"[0-9a-f]{64}", f[k]), (tabla, k)
        if "datos_cifrados" in f:
            assert sobre.FORMATO_SOBRE.fullmatch(f["datos_cifrados"]), (tabla, "datos_cifrados")
        if "sello" in f:
            assert re.fullmatch(r"[A-Za-z0-9_-]{22}", f["sello"]), (tabla, "sello")
        if "en_curso_por" in f:
            assert f["en_curso_por"] is None or re.fullmatch(r"[A-Za-z0-9_-]{22}", f["en_curso_por"]), (tabla, "en_curso_por")
        azar = {"datos_cifrados", "sello", "en_curso_por", *huellas}
        limpias.append(tuple(v for k, v in f.items() if k not in azar))  # solo valores: los nombres no son datos
    return repr(limpias)


def _auditoria(empresa_id, prefijo="sii_"):
    with sesion() as s:
        return [a for a in s.scalars(select(Auditoria).where(Auditoria.evento.like(prefijo + "%")).order_by(Auditoria.id))
                if a.detalle.get("empresa") == empresa_id]


def test_sin_conexion_muestra_boton(cuenta):
    c, _ = cuenta
    e = c.get("/api/sii/estado").json()
    assert e["conectado"] is False and e["estado"] == "sin_conectar"
    assert c.post("/api/sii/sincronizar").status_code == 409
    html = c.get("/mi-iva").text
    # decisión del dueño 03-12-2026: sin Mandatario Digital en la primera versión (antes la pantalla traía su tarjeta)
    assert "Conectar mi empresa" in html and "Mandatario Digital" not in html
    assert "Tus datos se actualizan solos todos los días." in html
    assert "rcv-archivo" not in html  # la persona no sube nada: la subida manual queda solo en la API (soporte)


def _limitar_cola_de_prueba(monkeypatch, ids):
    """Conserva la selección real de pendientes y procesa solo las empresas preparadas por el caso."""
    seleccionar = sync.empresas_a_sincronizar
    monkeypatch.setattr(sync, "empresas_a_sincronizar",
                        lambda solo_pendientes: [i for i in seleccionar(solo_pendientes) if i in ids])


def test_clave_guardada_baja_carga_y_calcula(cuenta, monkeypatch):
    c, empresa_id = cuenta
    # la pasada automática pide el mes actual y el anterior (lote 1A.6): la hora del trabajo queda en noviembre de 2026
    # y octubre (P) es el mes anterior. No en octubre: las fechas en claro de la fila (ultima_ok…) llevarían «2026-10»,
    # una de las marcas que test_sobre.py busca en toda la base compartida
    from datetime import datetime, timezone
    monkeypatch.setattr(sync, "ahora", lambda: datetime(2026, 11, 5, 15, tzinfo=timezone.utc))
    _guardar_clave(c)
    assert c.get("/api/sii/estado").json()["estado"] == "pendiente"
    sii = _sii()
    assert empresa_id in sync.empresas_a_sincronizar(solo_pendientes=True)
    _limitar_cola_de_prueba(monkeypatch, {empresa_id})
    assert sync.correr(solo_pendientes=True, conector=sii) == {"ok": 1}
    assert empresa_id not in sync.empresas_a_sincronizar(solo_pendientes=True)  # salió de la cola
    # entró con la clave de la persona, al RUT de su empresa
    assert {v for v, r, _, _ in sii.llamadas if r == RUT_EMPRESA} == {"clave"}
    cierre = c.get(f"/api/cierre/actual?periodo={P}").json()
    assert cierre["documentos"] == 4 and cierre["debitoFiscal"] == 266_000 and cierre["creditoFiscal"] == 380_000
    docs = _documentos(empresa_id)
    assert len(docs) == 4 and {d.origen for d in docs} == {"sii"}
    # la contraparte se lee por los campos del sobre…
    assert {d.razon_social for d in docs if d.libro == "ventas"} == {"Cliente Uno SpA", "=CMD Malicioso"}
    assert {(d.rut, d.razon_social) for d in docs if d.libro == "compras"} == {("11111111-1", "Proveedor Ltda")}
    # …y en la base no queda nada legible: ni nombres, ni RUT, ni montos, ni el mes, ni el libro
    crudo = _fila_cruda("documentos", "empresa_id", empresa_id)
    for marca in ("Cliente", "Proveedor", "CMD", "76086428", "11111111", "1190000", "2380000", "380000", P, "ventas",
                  "compras"):
        assert marca not in crudo
    # la contabilidad quedó hecha
    assert c.get(f"/api/contabilidad/balance?desde={P}&hasta={P}").json()["cuentas"]
    e = c.get("/api/sii/estado").json()
    assert e["estado"] == "ok" and e["via"] == "clave" and e["ultimaActualizacion"] and e["documentos"] == 4
    est = _estado(empresa_id)
    assert est.solicitada is None and est.intentos_fallidos == 0
    # el mensaje es una clave del catálogo (aquí, ninguno) y el estado va dentro del sobre: en la fila no se lee
    # cuántos documentos llegaron ni qué meses tienen datos. Noviembre no tiene archivo: queda con su marca
    assert est.mensaje_codigo is None and est.documentos == 4
    from app.miva import rcv
    assert est.huellas == {f"{P}:compras": rcv.huella_libro(COMPRAS.encode()),
                           f"{P}:ventas": rcv.huella_libro(VENTAS.encode("latin-1")),
                           "2026-11:compras": sync.HUELLA_SIN_RESPUESTA, "2026-11:ventas": sync.HUELLA_SIN_RESPUESTA}
    crudo = _fila_cruda("sincronizaciones_sii", "empresa_id", empresa_id)
    assert f"{P}:ventas" not in crudo and f"{P}:compras" not in crudo and "huellas" not in crudo
    # ninguna clave quedó en el estado ni en la auditoría, y la auditoría lleva solo la empresa, el estado y la vía
    # (lote 2A.3: un código cerrado; aquí entra el RUT personal del representante, no el de la empresa)
    eventos = _auditoria(empresa_id, "sii_sincronizacion")
    assert eventos and all(a.detalle == {"empresa": empresa_id, "estado": "ok", "via": "clave_tercero"} for a in eventos)
    assert "ClaveInventada1" not in str(est.abrir()) and "ClaveInventada1" not in crudo
    assert all("ClaveInventada1" not in str(a.detalle) for a in _auditoria(empresa_id, ""))


def test_primera_vez_baja_un_anio_y_despues_dos_meses(cuenta):
    _, empresa_id = cuenta
    assert len(sync.periodos_a_bajar(primera_vez=True)) == sync.MESES_PRIMERA_VEZ
    from datetime import datetime
    assert sync.periodos_a_bajar(primera_vez=False, hoy=datetime(2026, 1, 15)) == ["2026-01", "2025-12"]


def test_archivo_igual_no_rehace_nada(cuenta):
    c, empresa_id = cuenta
    _guardar_clave(c)
    sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P])
    with sesion() as s:
        ids = sorted(s.scalars(select(Documento.id).where(Documento.empresa_id == empresa_id)))
    assert sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P]) == "ok"
    with sesion() as s:
        assert sorted(s.scalars(select(Documento.id).where(Documento.empresa_id == empresa_id))) == ids
    assert _estado(empresa_id).documentos == 0  # nada nuevo


def test_resincronizar_conserva_la_cuenta_elegida(cuenta):
    c, empresa_id = cuenta
    _guardar_clave(c)
    sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P])
    compra = _documentos(empresa_id, "compras")[0]
    from app import contabilidad
    cuenta_elegida = sorted(contabilidad.CUENTAS_GASTO_COMPRA)[0]
    assert c.put(f"/api/contabilidad/documentos/{compra.id}/cuenta", json={"cuenta": cuenta_elegida}).status_code == 200
    # llega una factura nueva de compra: se reemplaza el libro, pero la cuenta elegida se mantiene
    nueva = COMPRAS + "2;33;Del Giro;22222222-2;Otro Proveedor;901;06/10/2026;06/10/2026;;0;100000;19000;0;;119000\n"
    sync.sincronizar_empresa(empresa_id, _sii(respuestas={(RUT_EMPRESA, P, "compras"): nueva.encode()}), periodos=[P])
    cuentas_ = {d.folio: d.cuenta_codigo for d in _documentos(empresa_id, "compras")}
    assert cuentas_["900"] == cuenta_elegida and "901" in cuentas_


def test_clave_invalida_no_se_reintenta_hasta_cambiarla(cuenta):
    c, empresa_id = cuenta
    _guardar_clave(c, "ClaveVieja")
    sii = _sii(errores={RUT_DUENA: ClaveInvalida()})
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "clave_invalida"
    e = c.get("/api/sii/estado").json()
    assert e["accion"] == "reingresar_clave" and "clave" in e["mensaje"]
    # la pasada diaria no la vuelve a probar (el SII podría bloquear la clave por intentos)
    assert empresa_id not in sync.empresas_a_sincronizar(solo_pendientes=False)
    assert c.post("/api/sii/sincronizar").status_code == 409
    # con la clave nueva vuelve a la cola y funciona
    _guardar_clave(c, "ClaveNueva")
    assert empresa_id in sync.empresas_a_sincronizar(solo_pendientes=True)
    assert sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P]) == "ok"
    assert c.get("/api/sii/estado").json()["estado"] == "ok"


def test_sii_caido_guarda_error_y_no_borra_nada(cuenta):
    c, empresa_id = cuenta
    _guardar_clave(c)
    sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P])
    assert sync.sincronizar_empresa(empresa_id, _sii(errores={RUT_DUENA: SiiNoDisponible()}), periodos=[P]) == "error"
    est = _estado(empresa_id)
    assert est.intentos_fallidos == 1 and est.mensaje_codigo == "sii_caido" and est.ultima_ok is not None
    assert "SII no respondió" in sync.MENSAJES[est.mensaje_codigo]
    assert "SII no respondió" in c.get("/api/sii/estado").json()["mensaje"]  # el texto se arma al mostrar
    assert c.get(f"/api/cierre/actual?periodo={P}").json()["documentos"] == 4  # lo cargado sigue ahí


@pytest.mark.parametrize("con_pedido", [True, False], ids=["con_pedido_pendiente", "pasada_diaria"])
@pytest.mark.parametrize("error,motivo", [
    (SiiNoDisponible("ReadTimeout"), "ReadTimeout"),
    (SiiNoDisponible("HTTP 409"), "HTTP 409"),
    # un texto que no es frase fija del conector (podría traer datos): solo el nombre de la clase
    (SiiNoDisponible("Rosa Díaz 76086428-5 ClaveInventada1"), "SiiNoDisponible"),
    (SiiNoDisponible(), "SiiNoDisponible"),
    (conector_sii.ProveedorSinCupo("HTTP 402: créditos insuficientes"), "HTTP 402: créditos insuficientes"),
])
def test_sii_caido_deja_el_motivo_tecnico_y_el_destino_real_en_el_registro_sin_datos(cuenta, caplog, error, motivo,
                                                                                     con_pedido):
    c, empresa_id = cuenta
    _guardar_clave(c)  # queda pedida: en la cola de 15 minutos
    if not con_pedido:
        # pasada diaria: la empresa ya quedó al día y no tiene ningún pedido pendiente (`solicitada` vacía)
        assert sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P]) == "ok"
    with caplog.at_level(logging.WARNING, logger="kickoffiva.sii"):
        assert sync.sincronizar_empresa(empresa_id, _sii(errores={RUT_DUENA: error}), periodos=[P]) == "error"
    espera = isinstance(error, conector_sii.ProveedorSinCupo)
    en_cola = con_pedido and not espera
    if espera:
        registro = f"Empresa={empresa_id} queda en espera hasta la pasada diaria, sin reintentos cada 15 minutos: {motivo}"
    elif en_cola:
        registro = f"Empresa={empresa_id}: SII no disponible ({motivo}); sigue en la cola de 15 minutos"
    else:
        registro = (f"Empresa={empresa_id}: SII no disponible ({motivo}); no está en la cola de 15 minutos: se reintenta "
                    "en la pasada diaria")
    assert registro in caplog.text
    assert ("sigue en la cola" in caplog.text) is en_cola  # nunca promete un reintento a los 15 minutos que no llega
    for dato in ("76086428", "11111111", "Rosa", "ClaveInventada1"):
        assert dato not in caplog.text
    est = _estado(empresa_id)
    assert (est.estado, est.mensaje_codigo) == ("error", "sii_caido")  # lo que ve la persona no cambia
    # lo que dice el registro es lo que quedó en la base
    assert (est.solicitada is not None) is en_cola
    assert (empresa_id in sync.empresas_a_sincronizar(solo_pendientes=True)) is en_cola
    assert empresa_id in sync.empresas_a_sincronizar(solo_pendientes=False)  # la pasada diaria siempre la retoma
    # la espera por un 402/429 es lo único que la fila no distingue: queda marcada en la auditoría, con el mismo detalle
    ultimo = _auditoria(empresa_id, "sii_sincronizacion")[-1]
    assert ultimo.evento == (sync.EVENTO_ESPERA if espera else sync.EVENTO)
    assert ultimo.detalle == {"empresa": empresa_id, "estado": "error", "via": "clave_tercero"}


def test_un_402_con_un_pedido_nuevo_durante_la_corrida_no_saca_a_la_empresa_de_la_cola(cuenta, caplog):
    """Si la persona pidió algo mientras el trabajo consultaba, su pedido manda (regla de versión de `_guardar`): la
    empresa sigue en la cola de 15 minutos y el registro lo dice, en vez de «queda en espera»."""
    from datetime import timedelta

    c, empresa_id = cuenta
    _guardar_clave(c)

    class PideDuranteLaCorrida(ConectorSimulado):
        def descargar(self, *a):
            # lo que deja «Actualizar ahora»: una solicitud con fecha nueva
            with sesion() as s:
                sync.estado_de(s, empresa_id, para_escribir=True).solicitada = sync.ahora() + timedelta(seconds=1)
            raise conector_sii.ProveedorSinCupo("HTTP 402: créditos insuficientes")

    with caplog.at_level(logging.WARNING, logger="kickoffiva.sii"):
        sync.sincronizar_empresa(empresa_id, PideDuranteLaCorrida(), periodos=[P])
    assert (f"Empresa={empresa_id}: proveedor sin cupo (HTTP 402: créditos insuficientes); hay un pedido nuevo de la "
            "persona: sigue en la cola de 15 minutos") in caplog.text
    assert "queda en espera" not in caplog.text
    assert _estado(empresa_id).solicitada is not None
    assert empresa_id in sync.empresas_a_sincronizar(solo_pendientes=True)
    assert _auditoria(empresa_id, "sii_sincronizacion")[-1].evento == sync.EVENTO_REEMPLAZADA


def test_periodo_sin_documentos_no_vacia_el_mes(cuenta):
    c, empresa_id = cuenta
    _guardar_clave(c)
    sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P])
    vacio = ConectorSimulado(respuestas={(RUT_EMPRESA, P, "ventas"): None, (RUT_EMPRESA, P, "compras"): None})
    assert sync.sincronizar_empresa(empresa_id, vacio, periodos=[P]) == "ok"
    assert c.get(f"/api/cierre/actual?periodo={P}").json()["documentos"] == 4


def test_archivo_ilegible_del_sii(cuenta):
    c, empresa_id = cuenta
    _guardar_clave(c)
    raro = _sii(respuestas={(RUT_EMPRESA, P, "ventas"): b"<html>Mantencion</html>"})
    assert sync.sincronizar_empresa(empresa_id, raro, periodos=[P]) == "error"
    est = _estado(empresa_id)
    assert est.mensaje_codigo == "archivo_raro" and "no pudimos leer" in sync.MENSAJES[est.mensaje_codigo]


def test_libro_cambiado_se_rechaza(cuenta):
    c, empresa_id = cuenta
    _guardar_clave(c)
    cruzado = _sii(respuestas={(RUT_EMPRESA, P, "ventas"): COMPRAS.encode()})
    assert sync.sincronizar_empresa(empresa_id, cruzado, periodos=[P]) == "error"
    # las compras (que llegaron bien, primero) quedaron cargadas; del libro cruzado no entró nada como ventas
    docs = _documentos(empresa_id)
    assert [d.libro for d in docs] == ["compras"] and _documentos(empresa_id, "ventas") == []
    assert set(_estado(empresa_id).huellas) == {f"{P}:compras"}  # lo ya cargado no se vuelve a cargar


def test_mandatario_digital_es_la_via_preferida(cuenta, monkeypatch):
    c, empresa_id = cuenta
    monkeypatch.setenv("SII_MANDATARIO_RUT", "22.222.222-2")
    monkeypatch.setenv("SII_MANDATARIO_CLAVE", "ClaveDePruebaMandatario")
    _guardar_clave(c)
    e = c.post("/api/sii/mandatario").json()
    assert e["via"] == "mandatario" and e["estado"] == "pendiente"
    admin.verificar_mandato(empresa_id)
    sii = _sii()
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "ok"
    assert {v for v, *_ in sii.llamadas} == {"mandatario"}  # no hizo falta descifrar la clave de la persona
    assert c.get("/api/sii/estado").json()["via"] == "mandatario"


def test_mandato_no_aceptado_cae_a_la_clave(cuenta, monkeypatch):
    c, empresa_id = cuenta
    monkeypatch.setenv("SII_MANDATARIO_RUT", "22.222.222-2")
    monkeypatch.setenv("SII_MANDATARIO_CLAVE", "ClaveDePruebaMandatario")
    _guardar_clave(c)
    c.post("/api/sii/mandatario")
    admin.verificar_mandato(empresa_id)
    sii = _sii(errores={(RUT_MANDATARIO, RUT_EMPRESA): SinPermiso()})
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "ok"
    assert _estado(empresa_id).via == "clave"


def test_mandato_sin_verificar_no_usa_el_mandatario(cuenta, monkeypatch):
    """Sin confirmar que la cuenta es de la empresa, el mandato de Kickoff no se usa: si no, cualquiera podría
    registrar el RUT de un cliente que ya nos autorizó y recibir sus libros."""
    c, empresa_id = cuenta
    monkeypatch.setenv("SII_MANDATARIO_RUT", "22.222.222-2")
    monkeypatch.setenv("SII_MANDATARIO_CLAVE", "ClaveDePruebaMandatario")
    c.post("/api/sii/mandatario")
    sii = _sii()
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "pendiente"
    assert sii.llamadas == []
    assert _estado(empresa_id).solicitada is None  # no se reintenta cada 15 minutos
    admin.verificar_mandato(empresa_id)
    assert _estado(empresa_id).solicitada is not None  # al verificarlo vuelve a la cola
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "ok"
    assert {v for v, *_ in sii.llamadas} == {"mandatario"}


def test_mandato_no_aceptado_sin_clave(cuenta, monkeypatch):
    c, empresa_id = cuenta
    monkeypatch.setenv("SII_MANDATARIO_RUT", "22.222.222-2")
    monkeypatch.setenv("SII_MANDATARIO_CLAVE", "ClaveDePruebaMandatario")
    c.post("/api/sii/mandatario")
    admin.verificar_mandato(empresa_id)
    sii = _sii(errores={(RUT_MANDATARIO, RUT_EMPRESA): SinPermiso()})
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "sin_permiso"
    e = c.get("/api/sii/estado").json()
    assert e["accion"] == "revisar_mandato" and "Mandatario Digital" in e["mensaje"]
    # la persona revisa en sii.cl y vuelve a pedir: queda en cola otra vez
    assert c.post("/api/sii/sincronizar").status_code == 202
    assert _estado(empresa_id).solicitada is not None


def test_clave_del_mandatario_rechazada_no_culpa_a_la_persona(cuenta, monkeypatch):
    c, empresa_id = cuenta
    monkeypatch.setenv("SII_MANDATARIO_RUT", "22.222.222-2")
    # una clave propia de esta prueba: el rechazo deja la marca del corte (lote 1A.3) en la base compartida, y va por la
    # huella de la credencial; con la clave de las demás pruebas les cortaría la vía
    monkeypatch.setenv("SII_MANDATARIO_CLAVE", f"ClaveMalaMandatario-{uuid.uuid4().hex[:8]}")
    c.post("/api/sii/mandatario")
    admin.verificar_mandato(empresa_id)
    sii = _sii(errores={RUT_MANDATARIO: ClaveInvalida()})
    try:
        assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "error"
    finally:
        sync._CORTE.olvidar()
    assert c.get("/api/sii/estado").json()["accion"] is None


def test_sin_conector_queda_pendiente_y_sirve_la_subida_manual(cuenta, monkeypatch):
    c, empresa_id = cuenta
    monkeypatch.delenv("SII_CONECTOR", raising=False)
    _guardar_clave(c)
    assert isinstance(conector_sii.obtener(), conector_sii.ConectorNinguno)
    assert sync.sincronizar_empresa(empresa_id, periodos=[P]) == "pendiente"
    est = _estado(empresa_id)
    assert est.intentos_fallidos == 0 and est.mensaje_codigo == "sin_conector"
    assert "no tienes que hacer nada" in sync.MENSAJES[est.mensaje_codigo]
    r = c.post(f"/api/rcv?periodo={P}", files={"archivo": ("ventas.csv", VENTAS.encode("latin-1"), "text/csv")})
    assert r.status_code == 200 and r.json()["documentos"] == 3


def test_conector_simulado_desde_carpeta(tmp_path, monkeypatch):
    (tmp_path / f"{RUT_EMPRESA}_{P}_ventas.csv").write_bytes(VENTAS.encode("latin-1"))
    monkeypatch.setenv("SII_CONECTOR", "simulado")
    monkeypatch.setenv("SII_SIMULADO_DIR", str(tmp_path))
    con = conector_sii.obtener()
    cred = conector_sii.Credencial("clave", RUT_DUENA, "x")
    assert con.descargar(cred, RUT_EMPRESA, P, "ventas").startswith(b"Nro;")
    assert con.descargar(cred, RUT_EMPRESA, P, "compras") is None
    assert "x" not in repr(cred).replace("Credencial", "")  # la clave no se imprime
    for texto in (repr(cred), str(cred), f"{cred}", f"{cred!r}"):  # tampoco el RUT de quien entra
        assert RUT_DUENA not in texto and "11111111" not in texto
    monkeypatch.setenv("SII_CONECTOR", "inventado")
    with pytest.raises(RuntimeError):
        conector_sii.obtener()


def test_otro_proceso_en_curso(cuenta):
    c, empresa_id = cuenta
    _guardar_clave(c)
    with sesion() as s:
        sync.estado_de(s, empresa_id).en_curso_desde = sync.ahora()
    assert sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P]) == "en_curso"


def test_borrar_clave_y_quitar_mandato_desconectan(cuenta, monkeypatch):
    c, empresa_id = cuenta
    _guardar_clave(c)
    c.post("/api/sii/mandatario")
    assert c.delete("/api/empresa/sii", params={"empresa": empresa_id}).json()["siiConectado"] is False
    assert c.get("/api/sii/estado").json()["via"] == "mandatario"
    assert c.delete("/api/sii/mandatario", params={"empresa": empresa_id}).json()["conectado"] is False
    assert empresa_id not in sync.empresas_a_sincronizar(solo_pendientes=False)


def test_subida_manual_despues_permite_volver_a_traer_del_sii(cuenta):
    c, empresa_id = cuenta
    _guardar_clave(c)
    sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P])
    c.post(f"/api/rcv?periodo={P}", files={"archivo": ("v.csv", VENTAS.encode("latin-1"), "text/csv")})
    assert f"{P}:ventas" not in _estado(empresa_id).huellas
    assert {d.origen for d in _documentos(empresa_id, "ventas")} == {"rcv_csv"}  # lo que subió la persona
    sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P])
    assert {d.origen for d in _documentos(empresa_id, "ventas")} == {"sii"}


def test_eliminar_cuenta_borra_el_estado(cuenta):
    c, empresa_id = cuenta
    _guardar_clave(c)
    sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P])
    assert c.post("/api/cuenta/eliminar", json={"password": "clave-segura-1"}).status_code == 200
    assert _estado(empresa_id) is None


def test_cli(cuenta, monkeypatch, capsys):
    c, empresa_id = cuenta
    monkeypatch.setenv("SII_CONECTOR", "simulado")
    _guardar_clave(c)
    assert sync.main(["empresa", str(empresa_id), P]) == 0
    assert "ok" in capsys.readouterr().out


# ---------------------------------------------------------------- conector por API (proveedor simulado)

def _api(manejador):
    import httpx
    return conector_sii.ConectorApi("https://proveedor.example/rcv/{libro}/detalle/{rut}/{periodo}/{tipo}/REGISTRO",
                                    "token-de-prueba", cliente=httpx.Client(transport=httpx.MockTransport(manejador)))


DOC_API = {"detTipoDoc": 33, "detRutDoc": 11111111, "detDvDoc": "1", "detRznSoc": "Proveedor Ltda", "detNroDoc": 900,
           "detFchDoc": "05/10/2026", "detMntExe": 0, "detMntNeto": 2000000, "detMntIVA": 380000, "detMntTotal": 2380000}


def test_conector_api_manda_la_clave_en_el_cuerpo_cifrado_y_arma_el_csv():
    import json
    vistas = []

    def manejador(req):
        vistas.append(req)
        tipo = req.url.path.split("/")[-2]
        return __import__("httpx").Response(200, json={"data": [DOC_API] if tipo == "33" else []})

    cred = conector_sii.Credencial("clave", RUT_DUENA, "ClaveInventada1")
    contenido = _api(manejador).descargar(cred, RUT_EMPRESA, P, "compras")
    assert all(r.url.scheme == "https" for r in vistas)
    assert all("ClaveInventada1" not in str(r.url) for r in vistas)  # nunca en la URL
    assert json.loads(vistas[0].content)["auth"]["pass"] == {"rut": RUT_DUENA, "clave": "ClaveInventada1"}
    assert vistas[0].headers["authorization"] == "Token token-de-prueba"
    assert "/compras/detalle/76086428-5/202610/33/" in str(vistas[0].url)
    from app.miva import rcv
    libro, lineas = rcv.leer(contenido)  # el mismo parser de la subida manual
    assert libro == "compras" and lineas[0].iva == 380000 and lineas[0].rut == "11111111-1"


@pytest.mark.parametrize("respuesta,error", [
    ((401, "Clave incorrecta"), ClaveInvalida), ((403, "No autorizado para este contribuyente"), SinPermiso),
    ((503, ""), SiiNoDisponible), ((429, ""), SiiNoDisponible)])
def test_conector_api_traduce_errores(respuesta, error):
    import httpx
    api = _api(lambda req: httpx.Response(respuesta[0], text=respuesta[1]))
    with pytest.raises(error):
        api.descargar(conector_sii.Credencial("clave", RUT_DUENA, "x"), RUT_EMPRESA, P, "ventas")


def test_conector_api_sin_documentos_y_red_caida():
    import httpx
    cred = conector_sii.Credencial("clave", RUT_DUENA, "x")
    api = _api(lambda req: httpx.Response(200, json={"data": []}))
    assert api.descargar(cred, RUT_EMPRESA, P, "ventas") is conector_sii.VACIO_CONFIRMADO

    def caida(req):
        raise httpx.ConnectError("sin red")
    with pytest.raises(SiiNoDisponible):
        _api(caida).descargar(cred, RUT_EMPRESA, P, "ventas")


def test_conector_api_exige_https_y_token(monkeypatch):
    with pytest.raises(RuntimeError):
        conector_sii.ConectorApi("http://proveedor.example/{libro}", "t")
    with pytest.raises(RuntimeError):
        conector_sii.ConectorApi("https://proveedor.example/{libro}", "")
    monkeypatch.setenv("SII_CONECTOR", "api")
    monkeypatch.setenv("SII_API_URL", "https://proveedor.example/{libro}/{rut}/{periodo}/{tipo}")
    monkeypatch.setenv("SII_API_URL_RESUMEN", "https://proveedor.example/{libro}/resumen/{rut}/{periodo}")
    monkeypatch.setenv("SII_API_TOKEN", "t")
    assert isinstance(conector_sii.obtener(), conector_sii.ConectorApi)


def test_sincronizacion_completa_por_api(cuenta):
    import httpx
    c, empresa_id = cuenta
    _guardar_clave(c)
    ventas = dict(DOC_API, detRutDoc=76086428, detDvDoc="5", detRznSoc="Cliente Uno SpA", detNroDoc=101)

    def manejador(req):
        partes = req.url.path.split("/")
        libro, tipo = partes[2], partes[-2]
        if tipo != "33":
            return httpx.Response(200, json={"data": []})
        return httpx.Response(200, json={"data": [DOC_API if libro == "compras" else ventas]})

    assert sync.sincronizar_empresa(empresa_id, _api(manejador), periodos=[P]) == "ok"
    cierre = c.get(f"/api/cierre/actual?periodo={P}").json()
    assert cierre["documentos"] == 2 and cierre["debitoFiscal"] == 380000 and cierre["creditoFiscal"] == 380000


def test_trabajo_en_paralelo_reparte_empresas():
    ids = list(range(1, 11))
    partes = [sync.mi_parte(ids, tarea=t, total=3) for t in range(3)]
    assert sorted(sum(partes, [])) == ids and not set(partes[0]) & set(partes[1])
    assert sync.mi_parte(ids, tarea=0, total=1) == ids


def test_varias_empresas_a_la_vez(cliente, monkeypatch):
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    ids = []
    for _ in range(3):
        c = __import__("fastapi.testclient", fromlist=["TestClient"]).TestClient(
            __import__("app.main", fromlist=["app"]).app, headers={"Origin": "http://testserver"})
        r = c.post("/api/auth/register", json={
            "nombre": "Luis Mora", "email": f"l-{uuid.uuid4().hex[:6]}@example.com", "password": "clave-segura-1",
            "consentimiento": {"terminos": True}, "empresa": {"nombre": "Ferretería SpA", "rut": "76.086.428-5"}})
        ids.append(r.json()["empresa"]["id"])
        _guardar_clave(c)
    _limitar_cola_de_prueba(monkeypatch, set(ids))
    assert sync.correr(solo_pendientes=True, conector=_sii(), paralelo=3) == {"ok": 3}
    assert all(_estado(i).estado == "ok" for i in ids)


# ---------------------------------------------------------------- clave cifrada en el navegador (Kickoff nunca la ve)

def _sobre_como_navegador(c, rut_sii, clave, empresa=None):
    """Hace lo mismo que static/js/mi-iva.js: pide la llave pública y cifra con RSA-OAEP SHA-256."""
    import base64
    import json
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    llave = c.get("/api/sii/llave-publica").json()
    publica = serialization.load_der_public_key(base64.b64decode(llave["spki"]))
    claro = json.dumps({"v": 1, "empresa": empresa or llave["empresa"], "rut": rut_sii, "clave": clave}).encode()
    cifrado = publica.encrypt(claro, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))
    return {"version": llave["version"], "empresa": llave["empresa"], "cifrado": base64.b64encode(cifrado).decode()}


def test_clave_cifrada_en_el_navegador_la_web_nunca_la_ve(cuenta):
    c, empresa_id = cuenta
    llave = c.get("/api/sii/llave-publica").json()
    assert llave["algoritmo"] == "RSA-OAEP-256" and llave["empresa"] == empresa_id
    sobre = _sobre_como_navegador(c, "11.111.111-1", "ClaveSoloDelCliente")
    assert "ClaveSoloDelCliente" not in str(sobre)
    assert con_sms(c).put("/api/empresa/sii", json=sobre).json()["siiConectado"] is True
    from app.modelos import Empresa
    with sesion() as s:
        e = s.get(Empresa, empresa_id)
        assert e.sii_clave_cifrada.startswith("rsa1.") and e.sii_rut_cifrado is None  # ni el RUT queda a la vista
    # solo el Job abre el sobre, y baja los datos con esa clave
    sii = _sii()
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "ok"
    assert {v for v, r, *_ in sii.llamadas if r == RUT_EMPRESA} == {"clave"}
    from app import claves_sii
    with sesion() as s:
        assert claves_sii.abrir_sobre(s.get(Empresa, empresa_id).sii_clave_cifrada, empresa_id) == (RUT_DUENA, "ClaveSoloDelCliente")


def test_sobre_de_otra_empresa_no_sirve(cuenta):
    c, empresa_id = cuenta
    sobre = _sobre_como_navegador(c, "11.111.111-1", "x1", empresa=empresa_id + 999)
    assert con_sms(c).put("/api/empresa/sii", json=sobre).status_code == 200  # la web no puede saberlo (no lo abre)
    assert sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P]) == "clave_invalida"
    assert c.get("/api/sii/estado").json()["accion"] == "reingresar_clave"


@pytest.mark.parametrize("cuerpo", [
    {"version": "otra", "cifrado": "AAAA"}, {"version": "local", "cifrado": "no-es-base64!"},
    {"version": "local", "cifrado": "QUJD"}, {}])
def test_sobre_mal_formado_se_rechaza(cuenta, cuerpo):
    c, _ = cuenta
    assert con_sms(c).put("/api/empresa/sii", json=cuerpo).status_code == 422


def test_en_produccion_no_se_acepta_la_clave_en_claro(cuenta, monkeypatch):
    import dataclasses
    from app.rutas import miva as rutas_miva
    c, _ = cuenta
    monkeypatch.setattr(rutas_miva, "config", dataclasses.replace(rutas_miva.config, sii_clave_en_claro=False))
    r = con_sms(c).put("/api/empresa/sii", json={"rutSii": "11.111.111-1", "claveSii": "EnClaro"})
    assert r.status_code == 422
    assert con_sms(c).put("/api/empresa/sii", json=_sobre_como_navegador(c, "11.111.111-1", "x")).status_code == 200


def test_produccion_exige_que_la_llave_privada_no_este_en_la_web(monkeypatch):
    import dataclasses
    from app.config import config
    prod = dataclasses.replace(config, entorno="produccion", llaves_modo="kms", kms_llave="k", llave_datos="d",
                               llave_hmac="h", kms_llave_sii="s", resend_api_key="r", llave_sii="",
                               database_url="postgresql://x", sitio="https://x", origenes=["https://x"],
                               llave_sii_rsa="UFJJVkFEQQ==")
    with pytest.raises(RuntimeError, match="LLAVE_SII_RSA"):
        prod.validar()


def test_bloqueo_viejo_se_libera_y_el_nuevo_no(cuenta):
    from datetime import timedelta
    c, empresa_id = cuenta
    _guardar_clave(c)
    with sesion() as s:
        sync.estado_de(s, empresa_id).en_curso_desde = sync.ahora() - sync.BLOQUEO - timedelta(minutes=1)
    assert sync._tomar(empresa_id) is True       # un proceso que murió hace rato no bloquea para siempre
    assert sync._tomar(empresa_id) is False      # pero dos a la vez, no
    with sesion() as s:
        sync.estado_de(s, empresa_id).en_curso_desde = None


def test_mandato_avisado_sin_clave_de_kickoff_queda_pendiente(cuenta, monkeypatch):
    c, empresa_id = cuenta
    monkeypatch.delenv("SII_MANDATARIO_RUT", raising=False)
    monkeypatch.delenv("SII_MANDATARIO_CLAVE", raising=False)
    c.post("/api/sii/mandatario")
    assert sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P]) == "pendiente"
    e = c.get("/api/sii/estado").json()
    assert e["conectado"] and e["estado"] == "pendiente" and e["accion"] is None
    assert _estado(empresa_id).intentos_fallidos == 0


def test_sin_llave_kms_la_web_ofrece_el_mandatario(cuenta, monkeypatch):
    import dataclasses
    from app import claves_sii
    c, _ = cuenta
    monkeypatch.setattr(claves_sii, "config", dataclasses.replace(claves_sii.config, llaves_modo="kms", kms_llave_sii_rsa=""))
    r = c.get("/api/sii/llave-publica")
    assert r.status_code == 503 and "Mandatario Digital" in r.json()["error"]


def test_conector_api_con_tipo_en_null_como_el_sii_real():
    """El detalle real del SII trae detTipoDoc en null (verificado 08-11-2026): el tipo sale de la consulta."""
    import httpx
    exenta = {"detTipoDoc": None, "detRutDoc": 96945440, "detDvDoc": "8", "detRznSoc": "Autopista de Prueba S.A.",
              "detNroDoc": 20908339, "detFchDoc": "06/10/2026", "detMntExe": 252, "detMntNeto": 0, "detMntIVA": 0,
              "detMntTotal": 252, "detIVAUsoComun": 0, "detMntIVAActFijo": 0}

    def manejador(req):
        return httpx.Response(200, json={"data": [exenta] if req.url.path.split("/")[-2] == "34" else []})

    from app.miva import rcv
    contenido = _api(manejador).descargar(conector_sii.Credencial("clave", RUT_DUENA, "x"), RUT_EMPRESA, P, "compras")
    libro, lineas = rcv.leer(contenido)
    assert libro == "compras" and len(lineas) == 1
    assert lineas[0].tipo_dte == 34 and lineas[0].exento == 252 and lineas[0].iva == 0


# ---------------------------------------------------------------- resumen: boletas, IVA de uso común y avisos

def _api_completa(manejador, **otros):
    """Conector por API contra un proveedor simulado. `otros` va tal cual a ConectorApi (p. ej. reloj y dormir)."""
    import httpx
    base = "https://proveedor.example"
    return conector_sii.ConectorApi(base + "/rcv/{libro}/detalle/{rut}/{periodo}/{tipo}/{estado}", "token-de-prueba",
                                    url_resumen=base + "/rcv/{libro}/resumen/{rut}/{periodo}/{estado}",
                                    url_observados=base + "/rcv/compras/observados/{rut}/{periodo}",
                                    cliente=httpx.Client(transport=httpx.MockTransport(manejador)), **otros)


def _fila_resumen(tipo, link, docs, exe=0, neto=0, iva=0, uso=0, total=0):
    """Misma forma que getResumen del SII (verificada el 08-11-2026)."""
    return {"rsmnTipoDocInteger": tipo, "rsmnLink": link, "rsmnTotDoc": docs, "rsmnMntExe": exe, "rsmnMntNeto": neto,
            "rsmnMntIVA": iva, "rsmnIVAUsoComun": uso, "rsmnMntIVANoRec": 0, "rsmnMntTotal": total,
            "dcvTipoIngresoDoc": "DET_ELE" if link else "TOT"}


def _sii_con_boletas_y_uso_comun(registro_pedidos=None):
    import httpx
    compra = {"detTipoDoc": None, "detRutDoc": 11111111, "detDvDoc": "1", "detRznSoc": "Proveedor Ltda",
              "detNroDoc": 900, "detFchDoc": "05/10/2026", "detMntExe": 0, "detMntNeto": 1000000, "detMntIVA": 100000,
              "detIVAUsoComun": 90000, "detMntTotal": 1190000}
    venta = {"detTipoDoc": None, "detRutDoc": 76086428, "detDvDoc": "5", "detRznSoc": "Cliente Uno SpA",
             "detNroDoc": 101, "detFchDoc": "03/10/2026", "detMntExe": 0, "detMntNeto": 1000000, "detMntIVA": 190000,
             "detMntTotal": 1190000}

    def manejador(req):
        p = req.url.path.split("/")
        if registro_pedidos is not None:
            registro_pedidos.append(req.url.path)
        if p[3] == "resumen":
            libro, estado = p[2], p[-1]
            if estado == "PENDIENTE":
                return httpx.Response(200, json={"data": [_fila_resumen(33, True, 2, neto=500000, iva=95000, total=595000)]})
            if libro == "compras":
                return httpx.Response(200, json={"data": [_fila_resumen(33, True, 1, neto=1000000, iva=100000, uso=90000, total=1190000)],
                                                 "dataCabecera": {"dcvFctProp": " 0,6000"}})
            return httpx.Response(200, json={"data": [_fila_resumen(33, True, 1, neto=1000000, iva=190000, total=1190000),
                                                      _fila_resumen(39, False, 250, neto=2000000, iva=380000, total=2380000)],
                                             "dataCabecera": {"dcvFctProp": None}})
        if p[3] == "observados":
            return httpx.Response(200, json={"data": [dict(compra, detTipoDoc=33, detMntIVA=19000)]})
        tipo = p[-2]
        assert tipo == "33", "solo se pide el detalle de los tipos que el resumen dice que lo tienen"
        return httpx.Response(200, json={"data": [compra if p[2] == "compras" else venta]})
    return _api_completa(manejador)


def test_boletas_entran_como_total_del_mes(cuenta):
    c, empresa_id = cuenta
    _guardar_clave(c)
    pedidos = []
    assert sync.sincronizar_empresa(empresa_id, _sii_con_boletas_y_uso_comun(pedidos), periodos=[P]) == "ok"
    assert not any("/39/" in x for x in pedidos)  # las boletas no tienen detalle: no se piden
    cierre = c.get(f"/api/cierre/actual?periodo={P}").json()
    assert cierre["debitoFiscal"] == 190_000 + 380_000  # factura + boletas del mes
    boletas = [d for d in _documentos(empresa_id, "ventas") if d.tipo_dte == 39]
    assert len(boletas) == 1 and boletas[0].folio == conector_sii.FOLIO_TOTAL and boletas[0].neto == 2_000_000
    assert "Boletas electrónicas del mes" in c.get(f"/api/libros/ventas?periodo={P}").text


def test_iva_uso_comun_por_factor_de_proporcionalidad(cuenta):
    c, empresa_id = cuenta
    _guardar_clave(c)
    sync.sincronizar_empresa(empresa_id, _sii_con_boletas_y_uso_comun(), periodos=[P])
    # crédito = IVA recuperable 100.000 + uso común 90.000 × 0,6 = 154.000
    assert c.get(f"/api/cierre/actual?periodo={P}").json()["creditoFiscal"] == 154_000


def test_factor_desconocido_no_suma_uso_comun():
    assert conector_sii.factor_proporcionalidad(" 1,0000") == 1.0
    assert conector_sii.factor_proporcionalidad(" 0,6000") == Decimal("0.6")
    assert conector_sii.factor_proporcionalidad(None) is None
    assert conector_sii.factor_proporcionalidad("abc") is None
    assert conector_sii.factor_proporcionalidad("1,5") is None  # fuera de rango
    doc = {"detTipoDoc": 33, "detMntIVA": 100, "detIVAUsoComun": 50, "detMntNeto": 0, "detMntTotal": 0}
    from app.miva import rcv
    assert rcv.leer(conector_sii.a_csv([doc], "compras", factor=None))[1][0].iva == 100


def test_avisos_de_pendientes_y_observados(cuenta):
    c, empresa_id = cuenta
    _guardar_clave(c)
    sync.sincronizar_empresa(empresa_id, _sii_con_boletas_y_uso_comun(), periodos=[P])
    a = c.get("/api/sii/estado").json()["alertas"]
    assert a["periodo"] == P
    assert a["pendientes"] == {"documentos": 2, "iva": 95000}
    assert a["observados"] == {"documentos": 1, "iva": 19000}
    with sesion() as s:  # en los avisos no queda ni el RUT ni el nombre del proveedor
        assert "Proveedor" not in str(_estado(empresa_id).alertas) and "11111111" not in str(_estado(empresa_id).alertas)


def test_avisos_que_fallan_no_botan_la_sincronizacion(cuenta):
    c, empresa_id = cuenta
    _guardar_clave(c)
    sii = _sii()
    def falla(*a):
        raise SiiNoDisponible()
    sii.alertas = falla
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "ok"
    assert c.get("/api/sii/estado").json()["alertas"] == {}


def test_avisos_desde_el_conector_simulado(cuenta):
    c, empresa_id = cuenta
    _guardar_clave(c)
    sii = _sii()
    sii.avisos[(RUT_EMPRESA, P)] = {"pendientes": {"documentos": 1, "iva": 0}}
    sync.sincronizar_empresa(empresa_id, sii, periodos=[P])
    assert c.get("/api/sii/estado").json()["alertas"]["pendientes"]["documentos"] == 1


def test_boletas_con_cantidad_cero_pero_con_montos_igual_cuentan():
    filas = [_fila_resumen(39, False, 0, neto=1000, iva=190, total=1190), _fila_resumen(41, False, 0)]
    import httpx
    def manejador(req):
        if "/resumen/" in req.url.path:
            return httpx.Response(200, json={"data": filas})
        raise AssertionError("no hay detalle que pedir")
    from app.miva import rcv
    contenido = _api_completa(manejador).descargar(conector_sii.Credencial("clave", RUT_DUENA, "x"), RUT_EMPRESA, P, "ventas")
    _, lineas = rcv.leer(contenido)
    assert [(l.tipo_dte, l.iva) for l in lineas] == [(39, 190)]  # la 41 sin montos no agrega nada


# ---------------------------------------------------------------- conexión inmediata y revisión técnica

def test_conectar_dispara_la_sincronizacion_al_tiro(cuenta, monkeypatch):
    from app.miva import disparar
    pedidas = []
    monkeypatch.setattr(disparar, "sincronizar_ya", lambda empresa_id: pedidas.append(empresa_id) or True)
    c, empresa_id = cuenta
    _guardar_clave(c)
    c.post("/api/sii/mandatario")
    c.post("/api/sii/sincronizar")
    assert pedidas == [empresa_id] * 3


def test_disparar_sin_configurar_no_falla(monkeypatch):
    from app.miva import disparar
    monkeypatch.delenv("SII_JOB_INMEDIATO", raising=False)
    monkeypatch.delenv("SII_SINCRONIZAR_LOCAL", raising=False)
    assert disparar.sincronizar_ya(1) is False
    monkeypatch.setenv("SII_JOB_INMEDIATO", "projects/x/locations/y/jobs/z")
    def falla(*a):
        raise RuntimeError("sin credenciales")
    monkeypatch.setattr(disparar, "_lanzar_job", falla)
    assert disparar.sincronizar_ya(1) is False  # nunca le cae el error a la persona


def test_sobre_de_otra_pestana_con_otra_empresa_se_rechaza(cuenta):
    c, empresa_id = cuenta
    sobre = _sobre_como_navegador(c, "11.111.111-1", "x")
    c.post("/api/empresas", json={"nombre": "Otra Empresa SpA", "rut": "22.222.222-2"})  # queda activa la otra
    r = con_sms(c).put("/api/empresa/sii", json={**sobre, "empresa": empresa_id})
    assert r.status_code == 409 and "otra pestaña" in r.json()["error"]


def test_estado_dice_la_via_que_de_verdad_funciono(cuenta, monkeypatch):
    c, empresa_id = cuenta
    monkeypatch.setenv("SII_MANDATARIO_RUT", "22.222.222-2")
    monkeypatch.setenv("SII_MANDATARIO_CLAVE", "ClaveDePruebaMandatario")
    _guardar_clave(c)
    c.post("/api/sii/mandatario")
    sync.sincronizar_empresa(empresa_id, _sii(errores={(RUT_MANDATARIO, RUT_EMPRESA): SinPermiso()}), periodos=[P])
    assert c.get("/api/sii/estado").json()["via"] == "clave"

# ---------------------------------------------------------------- situación tributaria (F29 y DJ)

SITUACION = {"f29": [{"periodo": "2026-10", "estado": "pendiente"}, {"periodo": "2026-09", "estado": "declarado"},
                     {"periodo": "2026-08", "estado": "vencido"}, {"periodo": "2026-07", "estado": "objetado"},
                     {"periodo": "2026-06", "estado": "no_requerido"}],
             "dj": [{"nombre": "DJ 1887", "anio": "2025", "estado": "no_declarada"},
                    {"nombre": "DJ 1879", "anio": "2025", "estado": "declarada"}]}


def test_situacion_tributaria_se_guarda_y_se_resume(cuenta):
    c, empresa_id = cuenta
    _guardar_clave(c)
    sii = _sii(); sii.situaciones = {RUT_EMPRESA: SITUACION}
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "ok"
    s = c.get("/api/sii/estado").json()["situacion"]
    assert s["disponible"] and s["meses"] == 5 and s["alDia"] == 2 and s["problemas"] == 3
    assert s["vencidos"] == ["2026-08"] and s["objetados"] == ["2026-07"]
    assert s["dj"] == [{"nombre": "DJ 1887", "anio": "2025", "estado": "no_declarada"}]
    assert s["actualizada"]
    # sin situación, la sección no aparece; y una pasada sin situación conserva la última conocida
    assert sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P]) == "ok"
    assert c.get("/api/sii/estado").json()["situacion"]["problemas"] == 3


def test_situacion_no_disponible(cuenta):
    c, empresa_id = cuenta
    _guardar_clave(c)
    sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P])
    assert c.get("/api/sii/estado").json()["situacion"] == {"disponible": False}


def test_situacion_que_falla_no_bota_la_sincronizacion(cuenta):
    c, empresa_id = cuenta
    _guardar_clave(c)
    sii = _sii()
    def falla(*a):
        raise SiiNoDisponible()
    sii.situacion = falla
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "ok"


def test_normalizar_situacion_descarta_lo_raro():
    n = conector_sii.normalizar_situacion
    assert n(None) is None and n({"f29": [], "dj": []}) is None and n("texto") is None
    r = n({"f29": [{"periodo": "202610", "estado": "Vencido"}, {"periodo": "2026-13", "estado": "vencido"},
                   {"periodo": "2026-09", "estado": "inventado"}, "basura", {"periodo": "2026-08", "estado": "Pagado"}],
           "dj": [{"nombre": "DJ <script>1887", "anio": "2025", "estado": "No Declarada"}, {"nombre": "x", "anio": "25", "estado": "observada"}]})
    assert r["f29"] == [{"periodo": "2026-10", "estado": "vencido"}, {"periodo": "2026-08", "estado": "declarado"}]
    assert r["dj"] == [{"nombre": "DJ script1887", "anio": "2025", "estado": "no_declarada"}]


def test_conector_api_situacion():
    import httpx
    def manejador(req):
        assert "/situacion/" in req.url.path
        return httpx.Response(200, json={"data": SITUACION})
    api = conector_sii.ConectorApi("https://p.example/{libro}/{rut}/{periodo}/{tipo}/{estado}", "t",
                                   url_situacion="https://p.example/situacion/{rut}",
                                   cliente=httpx.Client(transport=httpx.MockTransport(manejador)))
    s = api.situacion(conector_sii.Credencial("clave", RUT_DUENA, "x"), RUT_EMPRESA)
    assert len(s["f29"]) == 5 and s["f29"][0]["periodo"] == "2026-10"
    sin = conector_sii.ConectorApi("https://p.example/{libro}/{rut}/{periodo}/{tipo}/{estado}", "t",
                                   cliente=httpx.Client(transport=httpx.MockTransport(manejador)))
    assert sin.situacion(conector_sii.Credencial("clave", RUT_DUENA, "x"), RUT_EMPRESA) is None


def test_pagina_tiene_situacion_mes_con_botones_y_mas_herramientas(cliente):
    html = cliente.get("/mi-iva").text
    assert 'id="sii-situacion"' in html and "Tu situación con el SII" in html
    assert 'id="mes-ant"' in html and 'id="mes-sig"' in html and 'type="month" id="periodo"' not in html
    assert "Más herramientas" in html


def test_avisos_del_sii_multas_anotaciones_notificaciones(cuenta):
    c, empresa_id = cuenta
    _guardar_clave(c)
    sii = _sii()
    sii.situaciones = {RUT_EMPRESA: {"f29": [], "dj": [], "avisos": [
        {"tipo": "Multa", "fecha": "2026-10-05", "detalle": "Giro por declaración fuera de plazo", "monto": 45000},
        {"tipo": "anotacion", "detalle": "<b>Inconcurrente</b> a citación", "monto": "no"},
        {"tipo": "notificacion", "texto": "Carta de aviso por diferencias en F29"},
        {"tipo": "desconocido", "detalle": "x"}, {"tipo": "multa"}]}}
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "ok"
    s = c.get("/api/sii/estado").json()["situacion"]
    assert s["disponible"] and s["problemas"] == 3
    assert s["avisos"][0] == {"tipo": "multa", "texto": "Giro por declaración fuera de plazo", "fecha": "2026-10-05", "monto": 45000}
    assert s["avisos"][1] == {"tipo": "anotacion", "texto": "Inconcurrente a citación"}  # sin HTML ni monto raro
    assert s["avisos"][2]["tipo"] == "notificacion"


# ---------------------------------------------------------------- cifrado total: lo que manda es el sobre

MARCA_MONTO = "9182736ZZ41"  # un «monto» que no se puede leer y que no se confunde con nada más


def _mandatario(monkeypatch):
    monkeypatch.setenv("SII_MANDATARIO_RUT", "22.222.222-2")
    monkeypatch.setenv("SII_MANDATARIO_CLAVE", "ClaveDePruebaMandatario")


def _otra_cuenta():
    """Segunda persona con su propia empresa (otro cliente HTTP, otra sesión)."""
    from fastapi.testclient import TestClient

    from app.main import app
    c = TestClient(app, headers={"Origin": "http://testserver"})
    r = c.post("/api/auth/register", json={
        "nombre": "Luis Mora", "email": f"l-{uuid.uuid4().hex[:6]}@example.com", "password": "clave-segura-1",
        "consentimiento": {"terminos": True}, "empresa": {"nombre": "Ferretería SpA", "rut": "76.086.428-5"}})
    assert r.status_code == 201, r.text
    return c, r.json()["empresa"]["id"]


def _sql_directo(empresa_id, **valores):
    """Escritura directa en la base, sin la aplicación ni sus llaves (lo que podría hacer alguien con acceso a ella)."""
    with motor().begin() as con:
        con.execute(update(SincronizacionSii.__table__).where(SincronizacionSii.__table__.c.empresa_id == empresa_id)
                    .values(**valores))


def _ejecucion(empresa_id) -> sync.Ejecucion:
    """Una ejecución que ya tomó la empresa y anotó la versión de lo pedido, como hace `sincronizar_empresa` al partir."""
    from app.modelos import Empresa

    ej = sync._tomar_ejecucion(empresa_id)
    with sesion() as s:
        ej.version = sync._version(s.get(Empresa, empresa_id), sync.estado_de(s, empresa_id))
    return ej


def _registro(caplog) -> str:
    """Todo lo que quedó en el registro durante la prueba: mensajes ya armados y trazas, si las hubiera."""
    return caplog.text + "\n".join(f"{r.getMessage()}\n{r.exc_text or ''}" for r in caplog.records)


def test_mandato_verificado_solo_en_la_columna_en_claro_no_usa_la_clave_del_mandatario(cuenta, monkeypatch, caplog):
    """Quien puede escribir en la base no puede darse permiso: la fecha de la columna en claro, sin la marca de
    adentro del sobre (que solo se sella con las llaves), no habilita la clave del Mandatario Digital."""
    c, empresa_id = cuenta
    _mandatario(monkeypatch)
    c.post("/api/sii/mandatario")
    _sql_directo(empresa_id, mandatario_verificado=sync.ahora())
    est = _estado(empresa_id)
    assert est.mandatario_verificado is not None and est.verificado is False  # la columna dice sí; el sobre, no
    assert sync.mandato_verificado(est) is False
    sii = _sii()
    with caplog.at_level(logging.WARNING, logger="kickoffiva.sii"):
        assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "pendiente"
    assert sii.llamadas == []  # no se usó ninguna credencial: ni una llamada al SII
    est = _estado(empresa_id)
    assert (est.estado, est.mensaje_codigo) == ("pendiente", "por_verificar")
    assert est.solicitada is None and est.intentos_fallidos == 0 and est.en_curso_desde is None
    assert _documentos(empresa_id) == []
    assert c.get("/api/sii/estado").json()["mensaje"] == sync.MENSAJES["por_verificar"]
    criticos = [r.getMessage() for r in caplog.records if r.levelno == logging.CRITICAL]
    assert len(criticos) == 1 and "solo en la columna en claro" in criticos[0] and f"mpresa={empresa_id}" in criticos[0]
    # la pasada diaria la vuelve a mirar (la columna en claro la deja en la lista) y tampoco la usa
    assert empresa_id in sync.empresas_a_sincronizar(solo_pendientes=False)
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "pendiente" and sii.llamadas == []


def test_con_la_columna_marcada_y_su_propia_clave_entra_solo_con_la_propia(cuenta, monkeypatch):
    c, empresa_id = cuenta
    _mandatario(monkeypatch)
    _guardar_clave(c)
    c.post("/api/sii/mandatario")
    _sql_directo(empresa_id, mandatario_verificado=sync.ahora())
    sii = _sii()
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "ok"
    assert {v for v, *_ in sii.llamadas} == {"clave"}  # la del mandatario no se tocó
    # entró con su clave y el SII le entregó documentos de la empresa: recién ahí queda la marca dentro del sobre
    assert _estado(empresa_id).verificado is True


def test_la_verificacion_de_kickoff_queda_dentro_del_sobre_y_se_puede_quitar(cuenta, monkeypatch):
    c, empresa_id = cuenta
    _mandatario(monkeypatch)
    c.post("/api/sii/mandatario")
    assert admin.verificar_mandato(empresa_id) is True
    est = _estado(empresa_id)
    assert est.verificado is True and est.mandatario_verificado is not None and sync.mandato_verificado(est)
    assert "verificado" not in _fila_cruda("sincronizaciones_sii", "empresa_id", empresa_id)  # la marca va cifrada
    sii = _sii()
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "ok"
    assert {v for v, *_ in sii.llamadas} == {"mandatario"}
    # Kickoff retira la verificación: se va también la marca del sobre y el mandato deja de usarse
    assert admin.verificar_mandato(empresa_id, quitar=True) is True
    est = _estado(empresa_id)
    assert est.verificado is False and est.mandatario_verificado is None
    c.post("/api/sii/sincronizar")
    sii = _sii()
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "pendiente" and sii.llamadas == []
    # reponer solo la fecha por SQL no devuelve el permiso
    _sql_directo(empresa_id, mandatario_verificado=sync.ahora())
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "pendiente" and sii.llamadas == []


def test_un_sobre_de_estado_copiado_de_otra_empresa_no_da_permiso(cuenta, monkeypatch, caplog):
    """El sobre va atado a su empresa y a su fila: pegar en una fila el sobre «verificado» de otra empresa no abre."""
    from sqlalchemy.exc import IntegrityError

    c, empresa_id = cuenta
    _mandatario(monkeypatch)
    c.post("/api/sii/mandatario")
    c2, verificada_id = _otra_cuenta()
    c2.post("/api/sii/mandatario")
    admin.verificar_mandato(verificada_id)
    bueno = _estado(verificada_id)
    assert bueno.verificado is True
    _sql_directo(empresa_id, **{"mandatario_verificado": sync.ahora(), SincronizacionSii.__sobre__: bueno.datos_cifrados})
    sii = _sii()
    with caplog.at_level(logging.DEBUG):
        assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "error"
    assert sii.llamadas == []  # ante la duda no se usa ninguna credencial
    with sesion() as s:  # el resultado quedó en las columnas en claro, sin abrir ni volver a sellar el sobre ajeno
        est = sync.estado_de(s, empresa_id)
        assert (est.estado, est.mensaje_codigo, est.en_curso_desde) == ("error", "interno", None)
        assert est.datos_cifrados == bueno.datos_cifrados
    assert "InvalidTag" in _registro(caplog)
    # copiar además el sello lo rechaza la base (es único)
    with pytest.raises(IntegrityError):
        _sql_directo(empresa_id, sello=bueno.sello)


def test_libro_con_un_monto_ilegible_no_deja_el_valor_en_el_registro(cuenta, caplog):
    from app.miva import rcv

    c, empresa_id = cuenta
    _guardar_clave(c)
    assert ";1000000;190000;1190000" in VENTAS
    malo = VENTAS.replace(";1000000;190000;1190000", f";{MARCA_MONTO};190000;1190000").encode("latin-1")
    with caplog.at_level(logging.DEBUG):
        assert sync.sincronizar_empresa(empresa_id, _sii(respuestas={(RUT_EMPRESA, P, "ventas"): malo}), periodos=[P]) == "error"
    est = _estado(empresa_id)
    assert (est.estado, est.mensaje_codigo) == ("error", "archivo_raro")
    registro = _registro(caplog)
    assert "RCV ilegible" in registro and "RCVInvalido" in registro  # el hecho queda; el contenido no
    for dato in (MARCA_MONTO, "9182736", "Cliente Uno", "CMD Malicioso", "76086428", "1190000", "595000"):
        assert dato not in registro
    assert MARCA_MONTO not in _fila_cruda("sincronizaciones_sii", "empresa_id", empresa_id)
    # lote 2A.3 (menor 2): la vía es un código cerrado (seguridad.VIAS_SII); ni el RUT ni el contenido
    assert all(a.detalle == {"empresa": empresa_id, "estado": "error", "via": "clave_tercero"}
               for a in _auditoria(empresa_id, "sii_sincronizacion"))
    # el error del lector tampoco lleva el valor, ni él ni los que lo causaron: se puede registrar o mostrar tal cual
    with pytest.raises(rcv.RCVInvalido) as x:
        rcv.leer(malo)
    cadena, e = [], x.value
    while e is not None and e not in cadena:
        cadena.append(e)
        e = e.__cause__ or e.__context__
    assert all(MARCA_MONTO not in f"{e} {e!r} {e.args}" for e in cadena)
    assert "fila 2" in str(x.value)  # dice dónde, para que la persona lo encuentre en su archivo
    for raro in ("nan", "inf", "1e999", "12x", "--5"):
        with pytest.raises(rcv.RCVInvalido):
            rcv.leer(VENTAS.replace(";1000000;190000;1190000", f";{raro};190000;1190000").encode("latin-1"))


def test_un_error_inesperado_se_registra_sin_su_mensaje(cuenta, caplog):
    c, empresa_id = cuenta
    _guardar_clave(c)
    mensaje = f"contribuyente {RUT_EMPRESA} folio 101 monto {MARCA_MONTO} clave ClaveInventada1"

    class Falla(ConectorSimulado):
        def descargar(self, *a):
            raise ValueError(mensaje)

    with caplog.at_level(logging.DEBUG):
        assert sync.sincronizar_empresa(empresa_id, Falla(), periodos=[P]) == "error"
    est = _estado(empresa_id)
    assert (est.estado, est.mensaje_codigo, est.en_curso_desde) == ("error", "interno", None)
    registro = _registro(caplog)
    assert f"Error sincronizando empresa={empresa_id}: ValueError" in registro  # la clase y el camino de llamadas
    assert "sincronizar_sii.py" in registro
    for dato in (RUT_EMPRESA, "76086428", MARCA_MONTO, "ClaveInventada1", "contribuyente"):
        assert dato not in registro


def test_la_auditoria_del_trabajo_lleva_solo_empresa_estado_y_via(cuenta):
    """Lote 2A.3 (menor 2 de la revisión): además de la empresa y el estado, la vía como código cerrado
    (seguridad.VIAS_SII). Nunca la cantidad de documentos ni el RUT."""
    c, empresa_id = cuenta
    _guardar_clave(c, "ClaveVieja")
    sync.sincronizar_empresa(empresa_id, _sii(errores={RUT_DUENA: ClaveInvalida()}), periodos=[P])
    _guardar_clave(c, "ClaveNueva")
    sync.sincronizar_empresa(empresa_id, _sii(errores={RUT_DUENA: SiiNoDisponible()}), periodos=[P])
    sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P])
    eventos = _auditoria(empresa_id, "sii_sincronizacion")
    assert [a.detalle for a in eventos] == [{"empresa": empresa_id, "estado": e, "via": "clave_tercero"}
                                            for e in ("clave_invalida", "error", "ok")]
    assert all(set(a.detalle) <= {"empresa", "estado", "via"} for a in _auditoria(empresa_id))  # ni documentos
    with pytest.raises(ValueError):  # y `_guardar` no acepta un texto donde va una clave del catálogo
        sync._guardar(sync.Ejecucion(empresa_id, sync.ahora(), "x" * 22), "error", sync.MENSAJES["interno"], exito=False)


# ---------------------------------------------------------------- la web y el trabajo escriben el mismo sobre

NUEVA_COMPRA = "2;33;Del Giro;22222222-2;Otro Proveedor;901;06/10/2026;06/10/2026;;0;100000;19000;0;;119000\n"


def _subir_ventas(c):
    """Subida manual del libro de ventas: la web borra del sobre del estado la huella de ese libro."""
    r = c.post(f"/api/rcv?periodo={P}", files={"archivo": ("v.csv", VENTAS.encode("latin-1"), "text/csv")})
    assert r.status_code == 200, r.text


def test_la_web_cambia_el_sobre_justo_antes_de_guardar_y_no_se_pierde_ningun_cambio(cuenta):
    """El trabajo leyó el estado al partir. Cuando ya terminó de bajar y va a guardar su resultado, la web cambia un
    campo del sobre (la subida manual borra la huella de ventas). El guardado no repone la huella que tenía en su
    copia vieja, y lo que el trabajo sí hizo (compras nuevas, avisos, conteo) queda."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    assert sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P]) == "ok"
    assert set(_estado(empresa_id).huellas) == {f"{P}:compras", f"{P}:ventas"}
    sii = _sii(respuestas={(RUT_EMPRESA, P, "compras"): (COMPRAS + NUEVA_COMPRA).encode()})

    def avisos_y_de_paso_la_web_escribe(cred, rut, periodo):
        _subir_ventas(c)  # ocurre después de la última descarga y antes de `_guardar`
        return {"pendientes": {"documentos": 1, "iva": 19000}}

    sii.alertas = avisos_y_de_paso_la_web_escribe
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "ok"
    est = _estado(empresa_id)
    assert set(est.huellas) == {f"{P}:compras"}  # cambio de la web: la huella de ventas sigue borrada
    assert est.documentos == 2 and est.alertas["pendientes"] == {"documentos": 1, "iva": 19000}  # cambios del trabajo
    assert {d.origen for d in _documentos(empresa_id, "ventas")} == {"rcv_csv"}
    assert {d.folio for d in _documentos(empresa_id, "compras")} == {"900", "901"}
    # y como la huella de ventas no está, la pasada siguiente vuelve a traer ese libro del SII
    assert sync.sincronizar_empresa(empresa_id, _sii(respuestas={(RUT_EMPRESA, P, "compras"): (COMPRAS + NUEVA_COMPRA).encode()}),
                                    periodos=[P]) == "ok"
    assert {d.origen for d in _documentos(empresa_id, "ventas")} == {"sii"}
    assert set(_estado(empresa_id).huellas) == {f"{P}:compras", f"{P}:ventas"}


def test_la_web_escribe_el_sobre_mientras_guardar_corre_y_espera_su_turno(cuenta, monkeypatch):
    """Concurrencia real, dos hilos y dos conexiones: `_guardar` ya tiene la fila tomada cuando la web quiere cambiar
    el sobre. La web espera a que termine, lee lo que el trabajo dejó y escribe encima: quedan los dos cambios."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    assert sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P]) == "ok"
    ej = _ejecucion(empresa_id)
    dentro, seguir = threading.Event(), threading.Event()
    version = sync._version

    def version_con_pausa(e, est):  # `_guardar` la llama con la fila ya bloqueada, dentro de su transacción
        dentro.set()
        assert seguir.wait(timeout=10)
        return version(e, est)

    monkeypatch.setattr(sync, "_version", version_con_pausa)
    resultados = {}
    trabajo = threading.Thread(target=lambda: resultados.update(trabajo=sync._guardar(
        ej, "ok", None, exito=True, via="clave", documentos=7, alertas={"pendientes": {"documentos": 3, "iva": 570}})))
    web = threading.Thread(target=lambda: resultados.update(web=_subir_ventas(c) or "subido"))
    trabajo.start()
    assert dentro.wait(timeout=10)
    web.start()
    web.join(timeout=1.0)
    assert web.is_alive() and "web" not in resultados  # la web espera: no escribe a mitad del guardado
    seguir.set()
    trabajo.join(timeout=10)
    web.join(timeout=10)
    assert resultados == {"trabajo": "ok", "web": "subido"}
    est = _estado(empresa_id)
    assert set(est.huellas) == {f"{P}:compras"}  # lo de la web
    assert est.documentos == 7 and est.alertas == {"pendientes": {"documentos": 3, "iva": 570}}  # lo del trabajo
    sync._liberar(ej)


def test_guardar_espera_a_la_web_que_esta_cambiando_el_sobre_y_no_lo_pisa(cuenta):
    """El orden contrario: la web tiene la fila tomada para escribir cuando `_guardar` llega. `_guardar` espera, lee
    el sobre que dejó la web (no su copia de antes) y agrega lo suyo."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    assert sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P]) == "ok"
    ej = _ejecucion(empresa_id)
    resultados = {}
    trabajo = threading.Thread(target=lambda: resultados.update(trabajo=sync._guardar(
        ej, "ok", None, exito=True, via="clave", documentos=9, situacion={"f29": [], "dj": [], "avisos": []})))
    with sesion() as s:  # la web: lectura para escribir (bloquea la fila) y cambio de un campo del sobre
        est = sync.estado_de(s, empresa_id, para_escribir=True)
        est.huellas = {k: v for k, v in est.huellas.items() if k != f"{P}:ventas"}
        s.flush()
        trabajo.start()
        trabajo.join(timeout=1.0)
        assert trabajo.is_alive() and resultados == {}  # el trabajo espera su turno
    trabajo.join(timeout=10)
    assert resultados == {"trabajo": "ok"}
    est = _estado(empresa_id)
    assert set(est.huellas) == {f"{P}:compras"}  # lo de la web no se perdió
    assert est.documentos == 9 and est.situacion["f29"] == [] and est.situacion["actualizada"]  # lo del trabajo tampoco
    sync._liberar(ej)


def test_una_escritura_de_la_web_con_una_copia_vieja_se_rechaza_y_no_pisa_al_trabajo(cuenta):
    """Si la web leyó el estado sin bloqueo y el trabajo guardó entretanto, la escritura atrasada de la web se
    rechaza (en una ruta eso es un 409) en vez de borrar lo que dejó el trabajo. Al volver a leer, entra."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    assert sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P]) == "ok"
    ej = _ejecucion(empresa_id)
    with pytest.raises(StaleDataError):
        with sesion() as s:
            est = sync.estado_de(s, empresa_id)  # lectura común, sin bloqueo
            antes = dict(est.huellas)
            assert sync._guardar(ej, "ok", None, exito=True, via="clave", documentos=5) == "ok"  # el trabajo, entretanto
            est.huellas = {k: v for k, v in antes.items() if k != f"{P}:ventas"}
    est = _estado(empresa_id)
    assert est.documentos == 5 and set(est.huellas) == {f"{P}:compras", f"{P}:ventas"}  # nada pisado
    with sesion() as s:  # segundo intento de la web, ahora leyendo para escribir
        est = sync.estado_de(s, empresa_id, para_escribir=True)
        est.huellas = {k: v for k, v in est.huellas.items() if k != f"{P}:ventas"}
    est = _estado(empresa_id)
    assert est.documentos == 5 and set(est.huellas) == {f"{P}:compras"}
    sync._liberar(ej)


def test_estado_de_no_bloquea_por_omision_y_para_escribir_trae_la_fila_de_nuevo(cuenta):
    c, empresa_id = cuenta
    _guardar_clave(c)
    sentencias = []
    from sqlalchemy import event

    @event.listens_for(motor(), "before_cursor_execute")
    def anotar(conn, cursor, sentencia, parametros, contexto, executemany):
        sentencias.append(sentencia.upper())

    try:
        with sesion() as s:
            vieja = sync.estado_de(s, empresa_id)
            assert not any("FOR UPDATE" in x or "BEGIN IMMEDIATE" in x for x in sentencias)  # lectura común
            estado_leido = vieja.estado
            _sql_directo(empresa_id, estado="error")  # otro proceso cambia la fila
            assert vieja.estado == estado_leido  # la sesión sigue con su copia
            fresca = sync.estado_de(s, empresa_id, para_escribir=True)
            assert fresca is vieja and fresca.estado == "error"  # la misma instancia, vuelta a traer de la base
        esperado = "FOR UPDATE" if motor().dialect.name == "postgresql" else "BEGIN IMMEDIATE"
        assert any(esperado in x for x in sentencias)
    finally:
        event.remove(motor(), "before_cursor_execute", anotar)


# ---------------------------------------------------------------- una fila que cambió: recargar y reintentar una vez

def test_guardado_rechazado_al_cargar_un_libro_se_reintenta_una_vez(cuenta, monkeypatch):
    c, empresa_id = cuenta
    _guardar_clave(c)
    cargar, llamadas = carga.cargar, []

    def cargar_con_choque(s, empresa, periodo, libro, lineas, **k):
        n = cargar(s, empresa, periodo, libro, lineas, **k)  # alcanza a escribir documentos y asientos…
        llamadas.append(libro)
        if len(llamadas) == 1:
            raise StaleDataError("otra sesión cambió una fila")  # …y el guardado se rechaza: se deshace completo
        return n

    monkeypatch.setattr(carga, "cargar", cargar_con_choque)
    assert sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P]) == "ok"
    assert llamadas == ["compras", "compras", "ventas"]  # se repitió una vez, con la fila vuelta a leer
    assert len(_documentos(empresa_id)) == 4  # sin duplicados: el primer intento no dejó nada
    est = _estado(empresa_id)
    assert est.documentos == 4 and set(est.huellas) == {f"{P}:compras", f"{P}:ventas"}
    assert c.get(f"/api/cierre/actual?periodo={P}").json()["creditoFiscal"] == 380_000


def test_guardado_rechazado_dos_veces_deja_error_y_nada_a_medias(cuenta, monkeypatch):
    c, empresa_id = cuenta
    _guardar_clave(c)
    cargar, llamadas = carga.cargar, []

    def cargar_siempre_choca(s, empresa, periodo, libro, lineas, **k):
        cargar(s, empresa, periodo, libro, lineas, **k)
        llamadas.append(libro)
        raise StaleDataError("otra sesión cambió una fila")

    monkeypatch.setattr(carga, "cargar", cargar_siempre_choca)
    assert sync.sincronizar_empresa(empresa_id, _sii(), periodos=[P]) == "error"
    assert llamadas == ["compras", "compras"]  # una repetición, no más
    est = _estado(empresa_id)
    assert (est.estado, est.mensaje_codigo, est.en_curso_desde) == ("error", "interno", None)
    assert _documentos(empresa_id) == [] and est.huellas == {} and est.intentos_fallidos == 1


def test_guardado_del_resultado_rechazado_se_reintenta_una_vez_y_no_cuenta_doble(cuenta, monkeypatch):
    c, empresa_id = cuenta
    _guardar_clave(c)
    validar, llamadas = sync.detalle_auditoria, []

    def detalle_con_choque(evento, **claves):  # dentro de la transacción de `_guardar`, con todo ya asignado
        llamadas.append(evento)
        if len(llamadas) == 1:
            raise StaleDataError("otra sesión cambió la fila")
        return validar(evento, **claves)

    monkeypatch.setattr(sync, "detalle_auditoria", detalle_con_choque)
    assert sync.sincronizar_empresa(empresa_id, _sii(errores={RUT_DUENA: SiiNoDisponible()}), periodos=[P]) == "error"
    assert [x for x in llamadas if x != "sii_acceso"] == ["sii_sincronizacion"] * 2
    est = _estado(empresa_id)
    assert (est.estado, est.mensaje_codigo, est.intentos_fallidos) == ("error", "sii_caido", 1)  # una vez, no dos
    assert len(_auditoria(empresa_id, "sii_sincronizacion")) == 1
    intentos = []

    def operacion():
        intentos.append(1)
        raise StaleDataError("sigue cambiando")

    with pytest.raises(StaleDataError):  # la regla es una repetición: la segunda falla sube
        sync._una_vez_mas(operacion)
    assert len(intentos) == 2


# ---------------------------------------------------------------- arranque del trabajo y registros

def test_main_valida_y_prueba_las_llaves_antes_de_hacer_nada(monkeypatch):
    from types import SimpleNamespace

    pasos = []
    monkeypatch.setattr(sync, "config", SimpleNamespace(
        validar_trabajo=lambda con_llaves=None: pasos.append(("validar_trabajo", con_llaves))))
    monkeypatch.setattr(sync.cifrado, "autoprueba", lambda s=None: pasos.append(("autoprueba", type(s).__name__)))
    monkeypatch.setattr(sync, "sincronizar_empresa", lambda i, periodos=None: pasos.append(("empresa", i)) or "ok")
    monkeypatch.setattr(sync, "correr", lambda solo_pendientes: pasos.append(("correr", solo_pendientes)) or {})
    assert sync.main(["empresa", "7"]) == 0
    assert pasos == [("validar_trabajo", True), ("autoprueba", "Session"), ("empresa", 7)]
    del pasos[:]
    assert sync.main(["pendientes"]) == 0 and sync.main(["diario"]) == 0
    assert pasos == [("validar_trabajo", True), ("autoprueba", "Session"), ("correr", True),
                     ("validar_trabajo", True), ("autoprueba", "Session"), ("correr", False)]

    # con la configuración o las llaves malas no se hace nada: ni se miran los argumentos
    def no_valida(con_llaves=None):
        raise RuntimeError("Configuración de producción incompleta: LLAVE_DATOS")

    del pasos[:]
    monkeypatch.setattr(sync, "config", SimpleNamespace(validar_trabajo=no_valida))
    with pytest.raises(RuntimeError, match="incompleta"):
        sync.main(["empresa", "7"])
    assert pasos == []

    def llave_equivocada(s=None):
        raise RuntimeError("Autoprueba de cifrado fallida: la llave de huellas cargada no es la de esta base")

    monkeypatch.setattr(sync, "config", SimpleNamespace(validar_trabajo=lambda con_llaves=None: None))
    monkeypatch.setattr(sync.cifrado, "autoprueba", llave_equivocada)
    with pytest.raises(RuntimeError, match="no es la de esta base"):
        sync.main(["pendientes"])
    assert pasos == []


def _trabajo_en_proceso(tmp_path, orden, **entorno):
    """`python -m app.miva.sincronizar_sii …` en un proceso nuevo, con su propia base SQLite."""
    import os
    import subprocess
    import sys

    from app.config import RAIZ
    env = dict(os.environ, PYTHON_DOTENV_DISABLED="1", PYTHONIOENCODING="utf-8", SII_CONECTOR="simulado",
               DATABASE_URL=f"sqlite:///{tmp_path / 'trabajo.db'}")
    for nombre in ("K_SERVICE", "CLOUD_RUN_JOB", "MANTENIMIENTO"):
        env.pop(nombre, None)
    for nombre, valor in entorno.items():
        if valor is None:
            env.pop(nombre, None)
        else:
            env[nombre] = valor
    return subprocess.run([sys.executable, "-B", "-m", "app.miva.sincronizar_sii", *orden], cwd=RAIZ, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                          stdin=subprocess.DEVNULL)


def test_el_trabajo_no_parte_sin_llaves_o_con_llaves_que_no_son_las_de_la_base(tmp_path):
    """De punta a punta, en un proceso aparte: con las llaves de la base el trabajo corre; sin llave, con una llave
    de huellas o de datos que no es la de la fila testigo, o en Cloud Run sin ENTORNO=produccion, termina con error
    antes de tocar nada."""
    import base64

    from sqlalchemy import create_engine

    from app import cifrado
    from app.modelos import Base, LlaveTestigo
    base = create_engine(f"sqlite:///{tmp_path / 'trabajo.db'}")
    Base.metadata.create_all(base)
    with base.begin() as con:  # la base queda marcada con las llaves de las pruebas
        con.execute(LlaveTestigo.__table__.insert().values(**cifrado.testigo_nuevo()))
    base.dispose()
    r = _trabajo_en_proceso(tmp_path, ["pendientes"])
    assert r.returncode == 0 and r.stdout.strip() == "{}", r.stderr[-800:]
    otra = base64.b64encode(b"x" * 32).decode()
    for entorno, mensaje in [({"LLAVE_HMAC": otra}, "la llave de huellas cargada no es la de esta base"),
                             ({"LLAVE_DATOS": otra}, "la llave de datos cargada no abre el sobre testigo"),
                             ({"LLAVE_DATOS": None}, "Falta una llave de cifrado"),
                             ({"LLAVE_HMAC": ""}, "Falta una llave de cifrado"),
                             ({"CLOUD_RUN_JOB": "kickoffiva-sync-sii"}, "solo arranca con ENTORNO=produccion")]:
        r = _trabajo_en_proceso(tmp_path, ["pendientes"], **entorno)
        assert r.returncode != 0 and r.stdout.strip() == "", (entorno, r.stdout)
        assert mensaje in r.stderr, r.stderr[-800:]
        assert otra not in r.stderr  # el error no muestra llaves


def test_el_trabajo_no_registra_la_direccion_del_proveedor(cuenta, monkeypatch, caplog):
    """La dirección de cada llamada al proveedor lleva el RUT de la empresa, y la biblioteca HTTP la anota en nivel
    informativo. El trabajo deja esos registradores en nivel de aviso antes de partir."""
    import httpx

    c, empresa_id = cuenta
    _guardar_clave(c)

    def manejador(req):
        return httpx.Response(200, json={"data": [DOC_API] if req.url.path.split("/")[-2] == "33" else []})

    niveles = {n: logging.getLogger(n).level for n in sync.REGISTRADORES_HTTP}
    try:
        for n in niveles:
            logging.getLogger(n).setLevel(logging.NOTSET)
        with caplog.at_level(logging.DEBUG):
            # Control: una llamada HTTP sin el conector queda registrada antes de arrancar el Job.
            with httpx.Client(transport=httpx.MockTransport(manejador)) as cliente_http:
                cliente_http.get("https://auxiliar.invalid/control/33/REGISTRO")
            assert "auxiliar.invalid/control" in _registro(caplog)
            caplog.clear()
            monkeypatch.setattr(conector_sii, "obtener", lambda: _api(manejador))
            assert sync.main(["empresa", str(empresa_id), P]) == 0
        assert all(logging.getLogger(n).level == logging.WARNING for n in sync.REGISTRADORES_HTTP)
        registro = _registro(caplog)
        for dato in (RUT_EMPRESA, "76086428", "proveedor.example", "Proveedor Ltda", "2380000"):
            assert dato not in registro
    finally:
        for n, nivel in niveles.items():
            logging.getLogger(n).setLevel(nivel)
    assert _estado(empresa_id).estado == "ok" and len(_documentos(empresa_id)) == 2


def test_el_sobre_de_la_clave_que_no_se_puede_leer_no_deja_su_contenido_en_el_error(cuenta):
    """La clave del SII nunca viaja en una excepción: si lo que venía cifrado no es el JSON esperado, el rechazo no
    arrastra el texto abierto (ni como causa ni como contexto)."""
    import base64

    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding

    from app import claves_sii
    _, empresa_id = cuenta
    publica = claves_sii._rsa_local().public_key()
    oaep = padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None)
    for claro in (b"clave: ClaveSoloDelCliente (no es JSON)", b'"ClaveSoloDelCliente"', b"\xff\xfeClaveSoloDelCliente",
                  b'["ClaveSoloDelCliente"]'):
        token = "rsa1.local." + base64.b64encode(publica.encrypt(claro, oaep)).decode()
        with pytest.raises(claves_sii.SobreInvalido) as x:
            claves_sii.abrir_sobre(token, empresa_id)
        assert x.value.__cause__ is None and x.value.__context__ is None
        assert "ClaveSoloDelCliente" not in f"{x.value} {x.value!r} {x.value.args}"


def test_la_guia_fija_los_secretos_a_una_version_y_entrega_las_llaves_de_datos_al_trabajo():
    import re

    from app.config import RAIZ
    guia = RAIZ / "docs" / "SINCRONIZACION-SII.md"
    if not guia.exists():  # la imagen de producción no trae docs/
        pytest.skip("sin docs/ en esta imagen")
    texto = guia.read_text(encoding="utf-8")
    assert ":latest" not in texto  # ningún secreto queda atado a «la última versión»
    secretos = dict(re.findall(r"\b([A-Z_]+)=([A-Za-z_-]+:\$?[A-Za-z0-9_{}]+)", "".join(
        linea for linea in texto.splitlines() if "--set-secrets" in linea)))
    assert {"LLAVE_DATOS", "LLAVE_HMAC", "SII_API_TOKEN"} <= set(secretos)
    # Revisión de Claude (29-11): con la clave del mandatario montada, en producción la vía se cierra
    # (sincronizar_sii.credencial_mandatario); la guía la entrega por su versión fija
    assert "SII_MANDATARIO_CLAVE" not in secretos
    assert "SII_MANDATARIO_SECRET_VERSION: projects/$PROYECTO/secrets/SII_MANDATARIO_CLAVE/versions/" in texto
    assert all(re.fullmatch(r"[A-Za-z_-]+:(\d+|\$\{?V_[A-Z_]+\}?)", v) for v in secretos.values()), secretos
    assert "recibe `LLAVE_DATOS` y `LLAVE_HMAC`" in texto
    assert "jobsExecutorWithOverrides" not in texto
