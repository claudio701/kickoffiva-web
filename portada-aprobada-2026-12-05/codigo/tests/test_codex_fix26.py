"""Regresiones de la revisión Fix26, con datos locales."""
from datetime import datetime
from pathlib import Path

import pytest

from app import admin
from app.db import sesion
from app.miva import conector_sii as api
from app.miva import sincronizar_sii as sync
from tests.test_sincronizacion_sii import P, RUT_EMPRESA, _estado, _guardar_clave, _sii, cuenta, sin_limites


def test_fix1_rut_personal_del_representante_acredita_titularidad(cuenta):
    """Decisión del dueño (H1): quien entra con su RUT personal de representante y trae los libros de la empresa queda
    verificado solo, como en main. El vencimiento a los 30 días vuelve a probar esa clave (tests/test_fix26_int.py)."""
    cliente, eid = cuenta
    _guardar_clave(cliente)
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    assert sync.mandato_verificado(_estado(eid))


def test_fix2_llave_debe_corresponder_a_la_empresa_visible(cuenta):
    cliente, eid = cuenta
    assert cliente.get("/api/sii/llave-publica", params={"empresa": eid + 1}).status_code == 409


def test_fix3_revocacion_cambia_la_version_incluso_sin_fecha(cuenta):
    from app.modelos import Empresa
    _, eid = cuenta

    def version():
        with sesion() as db:
            return sync._version(db.get(Empresa, eid), sync.estado_de(db, eid))

    inicial = version()
    assert admin.verificar_mandato(eid, quitar=True)
    assert version() != inicial


def test_fix4_historia_ilegible_no_acredita_datos(monkeypatch):
    from types import SimpleNamespace
    conector = api.ConectorSimulado(respuestas={(RUT_EMPRESA, P, "compras"): b"ilegible"})
    monkeypatch.setattr(sync, "_renovar", lambda ej: None)
    bajada = sync._bajar(conector, api.Credencial("mandatario", "demo", "demo"),
                         SimpleNamespace(empresa_id=1), RUT_EMPRESA, [], {}, historia=[P])
    assert not bajada.con_datos


def test_fix5_vacio_respeta_subida_manual_intercalada(cuenta):
    from tests.test_miva import COMPRAS, VENTAS
    from tests.test_sincronizacion_sii import _documentos
    cliente, eid = cuenta
    _guardar_clave(cliente)

    class Registro:
        def descargar(self, cred, rut, periodo, libro):
            if libro == "compras":
                return api.VACIO_CONFIRMADO
            respuesta = cliente.post(f"/api/rcv?periodo={P}", files={"archivo": ("c.csv", COMPRAS.encode())})
            assert respuesta.status_code == 200
            return VENTAS.encode("latin-1")

    sync.sincronizar_empresa(eid, Registro(), periodos=[P])
    assert len(_documentos(eid, "compras")) == 1


def test_fix6_factura_con_iva_discrepante_rechaza_libro():
    from tests.test_conector_api_documentado import CRED, FILA_VENTA, RESUMEN, VENTA, _api, _Respuesta
    resumen = dict(FILA_VENTA, rsmnMntIVA=19000)
    con, _ = _api(lambda url: _Respuesta({"respEstado": {"codRespuesta": 0},
                                          "data": [resumen if "/resumen/" in url else VENTA]}), url_resumen=RESUMEN)
    with pytest.raises(api.SiiNoDisponible):
        con.descargar(CRED, RUT_EMPRESA, P, "ventas")


def test_fix7_uso_comun_no_excede_impuesto_de_factura():
    from tests.test_conector_api_documentado import CRED, RESUMEN, FILA_RESUMEN, _api, _csv, _Respuesta
    resumen = dict(FILA_RESUMEN, rsmnMntNeto=10000, rsmnMntIVA=1900, rsmnIVAUsoComun=1000, rsmnMntTotal=11900)
    fila = _csv("33", "123", "10000", "1900", "11900", iva_uso_comun="1000")
    con, _ = _api(lambda url: _Respuesta({"data": [resumen if "/resumen/" in url else fila],
                                          "dataCabecera": {"dcvFctProp": "0,5"}}), url_resumen=RESUMEN)
    with pytest.raises(api.SiiNoDisponible):
        con.descargar(CRED, RUT_EMPRESA, P, "compras")


def test_fix8_recuperacion_incluye_anterior_al_ultimo_exito():
    hoy = datetime(2026, 11, 1, 12, tzinfo=sync.CHILE)
    ultima = datetime(2026, 9, 1, 12, tzinfo=sync.CHILE)
    cargados = {f"{p}:{l}": "h" for p in ("2026-08", "2026-09") for l in api.LIBROS}
    assert "2026-08" in sync.plan_de_periodos(ultima, cargados, hoy)[0]


def test_fix9_corte_durante_la_espera_impide_el_envio(monkeypatch):
    from tests.test_conector_api_documentado import MANDATARIO, _api, _Respuesta

    con, cliente = _api(lambda url: _Respuesta({"data": []}))
    corte = sync._CorteMandatario()
    monkeypatch.setattr(sync, "_CORTE", corte)
    huella = api.huella_credencial(MANDATARIO)
    turno = con._esperar_turno

    def esperar(*args, **kwargs):
        turno(*args, **kwargs)
        corte.cortar(huella)

    monkeypatch.setattr(con, "_esperar_turno", esperar)
    with pytest.raises(api.ClaveInvalida):
        sync._ConectorMandatario(con, huella).descargar(MANDATARIO, RUT_EMPRESA, P, "ventas")
    assert cliente.pedidos == []
    assert con._en_vuelo == 0


@pytest.mark.parametrize("historica", [False, True])
def test_fix10_rechazo_sobrevive_a_cambios_de_estado(cuenta, historica):
    from app.modelos import Empresa

    cliente, eid = cuenta
    _guardar_clave(cliente)

    class Rechazado:
        def descargar(self, *args):
            raise api.ClaveInvalida()

    assert sync.sincronizar_empresa(eid, Rechazado(), [P]) == "clave_invalida"
    if historica:
        with sesion() as db:
            sync.estado_de(db, eid).clave_rechazada = None
    with sesion() as db:
        est = sync.estado_de(db, eid, para_escribir=True)
        est.estado = "error"
    with sesion() as db:
        assert sync._credenciales(db.get(Empresa, eid), sync.estado_de(db, eid)) == []
    _guardar_clave(cliente, "nueva-simulada")
    assert sync.sincronizar_empresa(eid, _sii(), [P]) == "ok"


def test_fix11_reparacion_independiente_con_otro_sobre():
    from tests.test_conector_api_documentado import CRED, SESION_1, _api, _error

    con, cli = _api(lambda url: _error(401, SESION_1))
    for clave in ("primera", "segunda"):
        cred = api.Credencial("clave", CRED.rut_usuario, clave)
        with pytest.raises(api.SiiNoDisponible):
            con.descargar(cred, RUT_EMPRESA, P, "compras")
    assert sum("auth_cache=0" in url for url in cli.pedidos) == 2


@pytest.mark.parametrize("opcion", ["url_resumen", "url_observados", "url_situacion", "urls_2_0"])
def test_fix13_solo_se_configuran_lecturas_del_origen_autorizado(opcion):
    from tests.test_conector_api_documentado import _api

    url = "https://secundario.invalid/lectura"
    with pytest.raises(RuntimeError, match="origen"):
        _api(None, **{opcion: {"f29": url} if opcion == "urls_2_0" else url})


def test_fix14_cero_textual_confirma_libro_vacio():
    from tests.test_conector_api_documentado import CRED, FILA_RESUMEN, RESUMEN, _api, _Respuesta

    fila = dict.fromkeys(FILA_RESUMEN, 0)
    fila.update(rsmnTipoDocInteger=33, rsmnLink=True, rsmnMntIVANoRec="0")
    con, _ = _api(lambda url: _Respuesta({"data": [fila], "respEstado": {"codRespuesta": 0}}),
                  url_resumen=RESUMEN)
    assert con.descargar(CRED, RUT_EMPRESA, P, "compras") is api.VACIO_CONFIRMADO


def test_fix15_cambio_de_credito_conserva_el_evento(cuenta):
    from dataclasses import replace
    from sqlalchemy import select
    from app.modelos import Documento
    from app.miva import carga, rcv
    from tests.test_miva import COMPRAS

    _, eid = cuenta
    _, lineas = rcv.leer(COMPRAS.encode())
    with sesion() as db:
        carga.cargar(db, eid, P, "compras", lineas)
        q = select(Documento).where(Documento.empresa_id == eid)
        db.scalar(q).fecha_acuse = "2026-10-08 12:00:00"
        actualizada = replace(lineas[0], iva=lineas[0].iva - 1)
        carga.cargar(db, eid, P, "compras", [actualizada])
        doc = db.scalar(q)
        assert doc.iva == actualizada.iva
        assert doc.fecha_acuse == "2026-10-08 12:00:00"


@pytest.mark.parametrize('caso', ['rut_nuevo', 'rut_malformado', 'fecha_nueva', 'duplicado_nuevo',
                                  'rut_guardado', 'fecha_guardada', 'tipo_ilegible', 'fila_omitida',
                                  'monto_ausente', 'monto_decimal', 'folio_largo', 'fecha_larga', 'rut_largo',
                                  'rut_formato_diferente'])
def test_repaso_15b_sii_identidad_incierta_conserva_libro_asientos_y_huella(cuenta, caso):
    from sqlalchemy import select
    from app.modelos import Asiento, Documento
    from tests.test_miva import COMPRAS
    cliente, eid = cuenta
    _guardar_clave(cliente)
    if caso == 'monto_ausente':
        incompleta = COMPRAS.replace(';380000;', ';;')
    elif caso == 'monto_decimal':
        incompleta = COMPRAS.replace(';380000;', ';380000,5;')
    elif caso == 'folio_largo':
        incompleta = COMPRAS.replace(';900;', ';900' + '9' * 30 + ';')
    elif caso == 'fecha_larga':
        incompleta = COMPRAS.replace('05/10/2026', '05/10/2026xxx', 1)
    elif caso == 'rut_largo':
        incompleta = COMPRAS.replace('11111111-1', '11111111-1basura')
    elif caso == 'rut_formato_diferente':
        incompleta = COMPRAS.replace('11111111-1', '011111111-1')
    elif caso == 'rut_malformado':
        incompleta = COMPRAS.replace('11111111-1', '5')
    elif caso == 'tipo_ilegible':
        incompleta = COMPRAS + COMPRAS.splitlines()[-1].replace(';33;', ';X;', 1) + '\n'
    elif caso == 'fila_omitida':
        incompleta = COMPRAS + COMPRAS.splitlines()[-1].replace(';900;', ';901;', 1) + '\n'
    elif 'rut' in caso:
        incompleta = COMPRAS.replace('11111111-1', '')
    elif 'fecha' in caso:
        incompleta = COMPRAS.replace('05/10/2026', '', 1)
    else:
        incompleta = COMPRAS + COMPRAS.splitlines()[-1] + '\n'
    guardada_incompleta = caso.endswith('guardado') or caso.endswith('guardada') or caso == 'fila_omitida'
    primera = incompleta if guardada_incompleta else COMPRAS
    segunda = COMPRAS if guardada_incompleta else incompleta
    respuestas = lambda texto: {(RUT_EMPRESA, P, 'compras'): texto.encode()}
    assert sync.sincronizar_empresa(eid, _sii(respuestas=respuestas(primera)), [P]) == 'ok'
    with sesion() as db:
        fotos = lambda modelo: [(x.id, x.datos_cifrados) for x in db.scalars(
            select(modelo).where(modelo.empresa_id == eid).order_by(modelo.id))]
        documentos, asientos = fotos(Documento), fotos(Asiento)
        huella = sync.estado_de(db, eid).huellas[f'{P}:compras']
    assert documentos and asientos and huella
    assert sync.sincronizar_empresa(eid, _sii(respuestas=respuestas(segunda)), [P]) == 'error'
    with sesion() as db:
        assert fotos(Documento) == documentos
        assert fotos(Asiento) == asientos
        assert sync.estado_de(db, eid).huellas[f'{P}:compras'] == huella


def test_repaso_15b_total_mes_sii_puede_actualizarse_y_no_desaparece_ante_duda(cuenta):
    from sqlalchemy import select
    from app.modelos import Asiento, Documento
    from tests.test_miva import VENTAS
    cliente, eid = cuenta
    _guardar_clave(cliente)
    cabecera = VENTAS.splitlines()[0]
    total = '1;39;Del Giro;;Boletas del mes;TOTAL MES;;;;;0;100;19;119\n'
    segundo = '1;39;Del Giro;;Boletas del mes;TOTAL MES;;;;;0;200;38;238\n'
    con_total = lambda fila: (cabecera + '\n' + fila).encode()
    def sii(contenido):
        return _sii(respuestas={(RUT_EMPRESA, P, 'ventas'): contenido})
    assert sync.sincronizar_empresa(eid, sii(con_total(total)), [P]) == 'ok'
    assert sync.sincronizar_empresa(eid, sii(con_total(segundo)), [P]) == 'ok'
    with sesion() as db:
        fotos = lambda modelo: [(x.id, x.datos_cifrados) for x in db.scalars(
            select(modelo).where(modelo.empresa_id == eid).order_by(modelo.id))]
        documentos, asientos = fotos(Documento), fotos(Asiento)
        huella = sync.estado_de(db, eid).huellas[f'{P}:ventas']
    assert sync.sincronizar_empresa(eid, sii(VENTAS.encode()), [P]) == 'error'
    with sesion() as db:
        assert fotos(Documento) == documentos and fotos(Asiento) == asientos
        assert sync.estado_de(db, eid).huellas[f'{P}:ventas'] == huella


def test_repaso_15b_montos_grandes_y_agrupados_no_pierden_precision():
    from app.miva import rcv
    from tests.test_miva import COMPRAS
    texto = COMPRAS.replace('2000000', '9.007.199.254.740.993')
    _, lineas = rcv.leer(texto.encode(), estricto=True)
    assert lineas[0].neto == 9007199254740993


def test_estricto_acepta_sin_monto_exento_y_sigue_rechazando_los_obligatorios():
    """Revisión de Claude (29-11): «Monto Exento» no es columna obligatoria. Sin ella (o con la celda vacía) la lectura
    estricta rechazaba el libro entero; ahora vale 0, como en la lectura normal. Un monto obligatorio vacío sigue
    rechazando el libro."""
    from app.miva import rcv
    from tests.test_miva import VENTAS
    filas = [linea.split(";") for linea in VENTAS.strip().split("\n")]
    sin_columna = "\n".join(";".join(f[:10] + f[11:]) for f in filas) + "\n"
    libro, lineas = rcv.leer(sin_columna.encode(), estricto=True)
    assert libro == "ventas" and [l.exento for l in lineas] == [0, 0, 0] and lineas[0].neto == 1000000
    assert rcv.leer(VENTAS.replace(";;;0;1000000", ";;;;1000000").encode(), estricto=True)[1][0].exento == 0
    with pytest.raises(rcv.RCVInvalido):
        rcv.leer(VENTAS.replace(";1000000;190000;", ";;190000;").encode(), estricto=True)


def test_fix16_observados_se_leen_una_vez_y_el_error_conserva_la_lista(cuenta):
    from app.miva import registros_sii
    from tests.test_conector_api_documentado import BASE, _api, _Respuesta

    cliente, eid = cuenta
    _guardar_clave(cliente)
    observados = BASE + "/observados"
    codigo = 0

    def responder(url):
        if url == observados:
            filas = [{"detTipoDoc": 33, "detNroDoc": 123, "detMntIVA": 19}] if codigo == 0 else []
            return _Respuesta({"data": {"respEstado": {"codRespuesta": codigo}, "data": filas}})
        return _Respuesta({"data": []})

    con, llamadas = _api(responder, url_observados=observados)
    for codigo in (0, 2):
        assert sync.sincronizar_empresa(eid, con, [P]) == "ok"
        assert _estado(eid).alertas["observados"]["documentos"] == 1
        with sesion() as db:
            obs = registros_sii.leer(db, eid)["resumenes"][0]["observados"]
            assert [d["folio"] for d in obs] == ["123"]
    assert llamadas.pedidos.count(observados) == 2


def test_repaso_16_vacio_y_error_conservan_observados_y_aviso(cuenta):
    from app.miva import registros_sii
    from tests.test_conector_api_documentado import BASE, _api, _Respuesta
    cliente, eid = cuenta
    _guardar_clave(cliente)
    url_obs = BASE + '/observados'
    respuestas = iter([
        {'respEstado': {'codRespuesta': 0}, 'data': [{'detTipoDoc': 33, 'detNroDoc': 123, 'detMntIVA': 19}]},
        {'respEstado': {'codRespuesta': 0}, 'data': []},
        {'respEstado': {'codRespuesta': 0}, 'data': {'respEstado': {'codRespuesta': 2}, 'data': []}},
    ])
    def responder(url):
        return _Respuesta(next(respuestas) if url == url_obs else {'data': []})
    con, llamadas = _api(responder, url_observados=url_obs)
    for _ in range(3):
        assert sync.sincronizar_empresa(eid, con, [P]) == 'ok'
        assert _estado(eid).alertas['observados']['documentos'] == 1
        with sesion() as db:
            assert [d['folio'] for d in registros_sii.leer(db, eid)['resumenes'][0]['observados']] == ['123']
    assert llamadas.pedidos.count(url_obs) == 3


def test_repaso_16_aviso_sin_observados_se_conserva_si_falla_la_lectura(cuenta):
    from tests.test_conector_api_documentado import BASE, _api, _Respuesta
    cliente, eid = cuenta
    _guardar_clave(cliente)
    with sesion() as db:
        sync.estado_de(db, eid, para_escribir=True).alertas = {
            'periodo': P, 'pendientes': {'documentos': 3, 'iva': 57}}
    obs = BASE + '/observados'
    con, _ = _api(lambda url: _Respuesta({'respEstado': {'codRespuesta': 2}, 'data': []}
                                         if url == obs else {'data': []}), url_observados=obs)
    assert sync.sincronizar_empresa(eid, con, [P]) == 'ok'
    assert _estado(eid).alertas == {'periodo': P, 'pendientes': {'documentos': 3, 'iva': 57}}


def test_repaso_16_null_y_lista_parcial_conservan_lista_y_aviso(cuenta):
    from app.miva import registros_sii
    from tests.test_conector_api_documentado import BASE, _api, _Respuesta
    cliente, eid = cuenta
    _guardar_clave(cliente)
    url_obs = BASE + '/observados'
    docs = [{'detTipoDoc': 33, 'detNroDoc': 101, 'detMntIVA': 19},
            {'detTipoDoc': 33, 'detNroDoc': 102, 'detMntIVA': 19}]
    respuestas = iter([{'data': docs}, {'respEstado': None, 'data': []}, {'data': docs[:1]}])
    con, cli = _api(lambda url: _Respuesta(next(respuestas) if url == url_obs else {'data': []}),
                    url_observados=url_obs)
    for _ in range(3):
        assert sync.sincronizar_empresa(eid, con, [P]) == 'ok'
        assert _estado(eid).alertas['observados']['documentos'] == 2
        with sesion() as db:
            assert {d['folio'] for d in registros_sii.leer(db, eid)['resumenes'][0]['observados']} == {'101', '102'}
    assert cli.pedidos.count(url_obs) == 3


@pytest.mark.parametrize('cuerpo', [
    {'respEstado': None, 'data': [{'detTipoDoc': 33, 'detNroDoc': 1}]},
    {'data': {'respEstado': None, 'data': [{'detTipoDoc': 33, 'detNroDoc': 1}]}},
])
def test_repaso_16_estado_null_es_desconocido(cuerpo):
    from tests.test_conector_api_documentado import BASE, CRED, _api, _Respuesta
    con, _ = _api(lambda url: _Respuesta(cuerpo), url_observados=BASE + '/observados')
    assert con.observados_rcv(CRED, RUT_EMPRESA, P) is None


def test_repaso_16_resumen_vistas_vacias_ilegibles_o_parciales_no_borran(cuenta):
    from app.miva import registros_sii as reg
    _, eid = cuenta
    def fila(tipo):
        return {'rsmnTipoDocInteger': tipo, 'rsmnTotDoc': 1, 'rsmnMntExe': 0,
                'rsmnMntNeto': 100, 'rsmnMntIVA': 19, 'rsmnMntTotal': 119, 'rsmnLink': True}
    inicial = {'compras': {'REGISTRO': [fila(33), fila(61)], 'PENDIENTE': [fila(33)]},
               'ventas': {'REGISTRO': [fila(33)]}, 'dcvFctProp': '0,5'}
    pruebas = [
        {'compras': {'REGISTRO': []}, 'ventas': {}},
        {'compras': {'REGISTRO': [fila(33)]}, 'ventas': {'REGISTRO': [{}]}},
        {'compras': {'REGISTRO': [dict(fila(33), rsmnMntIVA='ilegible'), fila(61)]}},
        {'compras': {'REGISTRO': [fila(33)] * (reg.MAX_LISTA + 1)}},
    ]
    with sesion() as db:
        reg.guardar_resumen(db, eid, P, inicial, None)
        antes = reg.leer(db, eid)['resumenes'][0]
        for respuesta in pruebas:
            reg.guardar_resumen(db, eid, P, respuesta, None)
            actual = reg.leer(db, eid)['resumenes'][0]
            assert actual['compras'] == antes['compras']
            assert actual['ventas'] == antes['ventas']
            assert actual['factor_proporcionalidad'] == antes['factor_proporcionalidad']


def test_repaso_16_observado_sin_campos_previos_no_borra_datos_ni_aviso(cuenta):
    from app.miva import registros_sii
    from tests.test_conector_api_documentado import BASE, _api, _Respuesta
    cliente, eid = cuenta
    _guardar_clave(cliente)
    url_obs = BASE + '/observados'
    original = {'detTipoDoc': 33, 'detNroDoc': 123, 'detRutDoc': 11111111, 'detDvDoc': '1',
                'detMntIVA': 19000, 'detFchDoc': '2026-10-01'}
    incompleto = {'detTipoDoc': 33, 'detNroDoc': 123, 'detRutDoc': 11111111, 'detDvDoc': '1'}
    respuestas = iter([original, incompleto])
    con, _ = _api(lambda url: _Respuesta({'data': [next(respuestas)]} if url == url_obs else {'data': []}),
                  url_observados=url_obs)
    for _ in range(2):
        assert sync.sincronizar_empresa(eid, con, [P]) == 'ok'
        assert _estado(eid).alertas['observados']['iva'] == 19000
        with sesion() as db:
            obs = registros_sii.leer(db, eid)['resumenes'][0]['observados'][0]
            assert obs['iva'] == 19000 and obs['fecha'] == '2026-10-01'


def test_repaso_16_resumen_con_menos_documentos_no_reemplaza_vista(cuenta):
    from app.miva import registros_sii as reg
    _, eid = cuenta
    base = {'rsmnTipoDocInteger': 33, 'rsmnTotDoc': 2, 'rsmnMntExe': 0,
            'rsmnMntNeto': 200, 'rsmnMntIVA': 38, 'rsmnMntTotal': 238, 'rsmnLink': True}
    with sesion() as db:
        reg.guardar_resumen(db, eid, P, {'compras': {'REGISTRO': [base]}}, None)
        antes = reg.leer(db, eid)['resumenes'][0]['compras']
        parcial = dict(base, rsmnTotDoc=1, rsmnMntNeto=100, rsmnMntIVA=19, rsmnMntTotal=119)
        reg.guardar_resumen(db, eid, P, {'compras': {'REGISTRO': [parcial]}}, None)
        assert reg.leer(db, eid)['resumenes'][0]['compras'] == antes


def test_fix17_soporte_solo_lee_autorizaciones_de_procedencia_verificada(cuenta):
    from app.miva import registros_sii as reg
    from app.miva.modelo_registros_sii import EmpresaAutorizadaSii
    from sqlalchemy import select

    _, eid = cuenta
    with sesion() as db:
        db.add(EmpresaAutorizadaSii(empresa_id=eid, rut_hash="a" * 64, rut=RUT_EMPRESA))
    with sesion() as db:
        assert reg.leer(db, eid)["empresas_autorizadas"] == []
        assert reg.sanear_autorizadas(db) >= 1
        assert db.scalar(select(EmpresaAutorizadaSii).where(EmpresaAutorizadaSii.empresa_id == eid)) is None
        reg.guardar_autorizadas(db, eid, [{"usrEmpRut": 76086428, "usrEmpDv": "5"}], propia=True)
        assert [a["rut"] for a in reg.leer(db, eid)["empresas_autorizadas"]] == [RUT_EMPRESA]
        assert reg.sanear_autorizadas(db) == 0


def test_repaso_17_vacio_y_no_propia_conservan_filas_revalidadas(cuenta):
    from app.miva import registros_sii as reg
    from app.miva.modelo_registros_sii import EmpresaAutorizadaSii
    from sqlalchemy import select
    _, eid = cuenta
    with sesion() as db:
        db.add(EmpresaAutorizadaSii(empresa_id=eid, rut_hash='a' * 64, rut=RUT_EMPRESA))
        reg.guardar_autorizadas(db, eid, [{'usrEmpRut': 76086428, 'usrEmpDv': '5'}], propia=True)
        reg.guardar_autorizadas(db, eid, [], propia=False)
        assert len(list(db.scalars(select(EmpresaAutorizadaSii).where(EmpresaAutorizadaSii.empresa_id == eid)))) == 1
        assert len(reg.leer(db, eid)['empresas_autorizadas']) == 1
        reg.guardar_autorizadas(db, eid, [], propia=True)
        assert len(reg.leer(db, eid)['empresas_autorizadas']) == 1
        reg.guardar_autorizadas(db, eid, None, propia=True)
        assert len(reg.leer(db, eid)['empresas_autorizadas']) == 1


def test_repaso_17_lista_truncada_o_ilegible_no_reemplaza(cuenta):
    from app.miva import registros_sii as reg
    _, eid = cuenta
    with sesion() as db:
        reg.guardar_autorizadas(db, eid, [{'usrEmpRut': 76086428, 'usrEmpDv': '5'}], propia=True)
        for lista in ([{'usrEmpRut': 76086428, 'usrEmpDv': '5'}] * (reg.MAX_LISTA + 1), [{}]):
            reg.guardar_autorizadas(db, eid, lista, propia=True)
            assert len(reg.leer(db, eid)['empresas_autorizadas']) == 1


def test_repaso_17_lista_propia_no_vacia_pero_parcial_conserva_anteriores(cuenta):
    from app.miva import registros_sii as reg
    _, eid = cuenta
    a = {'usrEmpRut': 76086428, 'usrEmpDv': '5'}
    b = {'usrEmpRut': 11111111, 'usrEmpDv': '1'}
    with sesion() as db:
        reg.guardar_autorizadas(db, eid, [a, b], propia=True)
        assert len(reg.leer(db, eid)['empresas_autorizadas']) == 2
        reg.guardar_autorizadas(db, eid, [a], propia=True)
        assert len(reg.leer(db, eid)['empresas_autorizadas']) == 2


def test_repaso_17_autorizada_incompleta_no_borra_campos_previos(cuenta):
    from app.miva import registros_sii as reg
    _, eid = cuenta
    completa = {'usrEmpRut': 76086428, 'usrEmpDv': '5', 'razonSocONombreEmp': 'Empresa', 'usrPrivilegios': ['A']}
    with sesion() as db:
        reg.guardar_autorizadas(db, eid, [completa], propia=True)
        antes = reg.leer(db, eid)['empresas_autorizadas'][0]
        reg.guardar_autorizadas(db, eid, [{'usrEmpRut': 76086428, 'usrEmpDv': '5'}], propia=True)
        despues = reg.leer(db, eid)['empresas_autorizadas'][0]
        assert despues['razon_social'] == antes['razon_social']
        assert despues['privilegios'] == antes['privilegios']


def test_fix18_error_del_sii_no_se_guarda_en_cache():
    from tests.test_conector_api_documentado import CRED, RESUMEN, _api, _Respuesta

    estados = iter([2, 0])
    con, cli = _api(lambda url: _Respuesta({"data": [], "respEstado": {"codRespuesta": next(estados)}}),
                    url_resumen=RESUMEN)
    consultar = lambda: con.resumen(CRED, RUT_EMPRESA, P, "compras")
    assert consultar()["respEstado"]["codRespuesta"] == 2
    assert consultar()["respEstado"]["codRespuesta"] == 0
    assert len(cli.pedidos) == 2


def test_fix18_dos_lectores_comparten_el_resumen_en_curso():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from tests.test_conector_api_documentado import CRED, RESUMEN, _api, _Respuesta

    entraron, segundo, liberar = Event(), Event(), Event()

    def responder(url):
        if entraron.is_set():
            segundo.set()
        entraron.set()
        assert liberar.wait(5)
        return _Respuesta({"data": []})

    con, cli = _api(responder, url_resumen=RESUMEN)
    with ThreadPoolExecutor(2) as hilos:
        uno = hilos.submit(con.resumen, CRED, RUT_EMPRESA, P, "compras")
        assert entraron.wait(3)
        dos = hilos.submit(con.resumen, CRED, RUT_EMPRESA, P, "compras")
        segundo.wait(0.2)
        liberar.set()
        x, y = uno.result(), dos.result()
    assert x == y and x is not y
    assert len(cli.pedidos) == 1


def test_fix19_limite_del_segundo_tipo_evita_todos_los_detalles():
    from tests.test_conector_api_documentado import COMPRA_USO_COMUN, CRED, FILA_RESUMEN, RESUMEN, _api, _Respuesta

    filas = [FILA_RESUMEN, dict(FILA_RESUMEN, rsmnTipoDocInteger=61, rsmnTotDoc=1001)]
    con, cli = _api(lambda url: _Respuesta({"data": filas if "/resumen/" in url else [COMPRA_USO_COMUN]}),
                    url_resumen=RESUMEN)
    with pytest.raises(api.RcvSobreLimite):
        con.descargar(CRED, RUT_EMPRESA, P, "compras")
    assert len(cli.pedidos) == 1


def test_fix20_primero_las_empresas_menos_recientes(cuenta):
    from datetime import timedelta
    from tests.test_e1_1d import _alta, _web

    _, reciente = cuenta
    anterior, nueva = _alta(_web()), _alta(_web())
    hoy = sync.ahora()
    with sesion() as db:
        for eid, intento in ((reciente, hoy), (anterior, hoy - timedelta(days=1)), (nueva, None)):
            est = sync.estado_de(db, eid)
            est.mandatario_avisado = hoy
            est.ultimo_intento = intento
    ids = sync.empresas_a_sincronizar(False)
    assert [i for i in ids if i in (nueva, anterior, reciente)] == [nueva, anterior, reciente]


def test_fix21_fallo_tardio_solo_cierra_su_reserva(cuenta, monkeypatch):
    from datetime import timedelta
    from app.miva import disparar
    from tests.ayuda_disparar import sin_reservas

    _, eid = cuenta
    sin_reservas()
    try:
        with sesion() as db:
            sync.estado_de(db, eid)
        a = disparar._reservar(eid)
        futuro = sync.ahora() + disparar.ESPERA_JOB + timedelta(seconds=1)
        monkeypatch.setattr(sync, "ahora", lambda: futuro)
        assert disparar._reservar(eid) is not None
        with sesion() as db:
            sync.estado_de(db, eid).job_lanzado = None
        disparar._anotar_no_lanzado(eid, a)
        assert disparar._reservar(eid) is None
    finally:
        sin_reservas()


@pytest.mark.parametrize("fallo", ["conexion", "401"])
def test_fix23_identity_recupera_la_confirmacion_vigente(fallo):
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("El arnés de pantalla requiere Node")
    guion = Path(__file__).resolve().parents[1] / "static/js/mi-iva-identity.js"
    arnes = """
const fs = require('node:fs'), vm = require('node:vm');
const assert = require('node:assert/strict');
const llamadas = [], destinos = [];
const contexto = vm.createContext({
  document: { getElementById: () => ({addEventListener() {}, focus() {}}) },
  window: { addEventListener() {}, location: {replace: x => destinos.push(x)} },
  fetch: async (url, opciones) => {
    llamadas.push(url);
    if (opciones.method === 'POST') {
      if (process.argv[2] === 'conexion') throw Error();
      return {ok: false, status: 401};
    }
    return {ok: true, json: async () => ({vigente: true})};
  }
});
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), contexto);
vm.runInContext("idToken = 'simulado'; confirmarCodigo()", contexto).then(() => {
  assert.deepEqual(destinos, ['/mi-iva#sii-panel']);
  assert.deepEqual(llamadas, ['/api/sii/verificacion-sms/confirmar', '/api/sii/verificacion-sms']);
}).catch(e => { console.error(e.message); process.exitCode = 1; });
"""
    subprocess.run([node, "-e", arnes, str(guion), fallo], check=True, timeout=15)


@pytest.mark.parametrize("literal", ['"0.49999999999999999"', '0.49999999999999999999999999999999999'])
def test_fix24_factor_del_resumen_no_cruza_el_medio_peso(literal):
    import httpx
    from tests.test_conector_api_documentado import CRED, RESUMEN, _api

    cuerpo = '{"data": [], "dataCabecera": {"dcvFctProp": ' + literal + '}}'
    con, _ = _api(lambda url: httpx.Response(200, content=cuerpo.encode()), url_resumen=RESUMEN)
    cabecera = con.resumen(CRED, RUT_EMPRESA, P, "compras")["dataCabecera"]
    factor = api.factor_proporcionalidad(cabecera["dcvFctProp"])
    assert api._uso_comun_por_linea([(1, 1)], factor) == [0]


def test_fix25_observados_sin_tipo_no_informan_un_total_ambiguo():
    from tests.test_conector_api_documentado import BASE, CRED, _api, _Respuesta

    obs = [{"detTipoDoc": 33, "detMntIVA": 19000}, {"detTipoDoc": None, "detMntIVA": -19000}]
    con, _ = _api(lambda url: _Respuesta({"data": obs}), url_observados=BASE + "/observados")
    assert con.alertas(CRED, RUT_EMPRESA, P)["observados"] == {"documentos": 2}


@pytest.mark.parametrize("al_reservar", [False, True])
def test_fix26_un_turno_tardio_no_abre_el_tramite(monkeypatch, al_reservar):
    from tests.test_e1_1b import (_asincrono, _reloj_que_avanza_al_dormir, _rutas, CRED_ASINC,
                                 ProveedorAsincronoSimulado, RUT_ASINC)

    reloj, dormir, pausas, t = _reloj_que_avanza_al_dormir()
    con, pedidos = _asincrono(ProveedorAsincronoSimulado(), dormir=dormir, reloj=reloj,
                              ritmo=60 if al_reservar else 1)
    monkeypatch.setattr(con, "MAX_ASINCRONO_SEGUNDOS", 30)
    turno = con._esperar_turno

    def esperar(*args, **kwargs):
        turno(*args, **kwargs)
        if al_reservar and pedidos:
            t[0] += 30

    monkeypatch.setattr(con, "_esperar_turno", esperar)
    with pytest.raises(api.RcvAsincronoPendiente):
        con.descargar(CRED_ASINC, RUT_ASINC, P, "compras")
    assert _rutas(pedidos) == ["/resumen"]
    assert not pausas and con._en_vuelo == 0

















def test_repaso_12_credencial_y_corte_usan_la_misma_version(monkeypatch):
    from app.miva import secreto_mandatario as sm
    from types import SimpleNamespace
    monkeypatch.setattr(sync, 'config', SimpleNamespace(produccion=True))
    monkeypatch.setenv('SII_MANDATARIO_RUT', '22222222-2')
    monkeypatch.delenv('SII_MANDATARIO_CLAVE', raising=False)
    referencia = 'projects/proyecto/secrets/mandatario/versions/1'
    monkeypatch.setenv('SII_MANDATARIO_SECRET_VERSION', referencia)
    llamadas = []
    def acceso(ref):
        llamadas.append(ref)
        return {'1': 'clave-v1', '2': 'clave-v2'}[ref.rsplit('/', 1)[1]]
    monkeypatch.setattr(sm, 'acceder_version', acceso)
    primera = sync.credencial_mandatario()
    assert primera.clave == 'clave-v1' and llamadas == [referencia]
    h1 = api.huella_credencial(primera)
    monkeypatch.setenv('SII_MANDATARIO_SECRET_VERSION', referencia[:-1] + '2')
    segunda = sync.credencial_mandatario()
    assert segunda.clave == 'clave-v2' and api.huella_credencial(segunda) != h1
    monkeypatch.setenv('SII_MANDATARIO_SECRET_VERSION', referencia)
    assert api.huella_credencial(sync.credencial_mandatario()) == h1
    assert api.huella_credencial(api.Credencial('mandatario', '22222222-2', 'otra', referencia)) == h1
    from app.modelos import Auditoria
    from app.seguridad import detalle_auditoria
    with sesion() as db:
        evento = Auditoria(evento=api.EVENTO_MANDATARIO_BLOQUEADO, actor='test',
                           detalle=detalle_auditoria(api.EVENTO_MANDATARIO_BLOQUEADO,
                                                    credencial=h1, revision='version_fija'))
        db.add(evento); db.flush(); evento_id = evento.id
    monkeypatch.setattr(sync, 'marcas_vigentes', lambda db: {evento_id: h1})
    proceso_nuevo = sync._CorteMandatario()
    assert not proceso_nuevo.entrar(h1, versionado=True)
    assert proceso_nuevo.entrar(api.huella_credencial(segunda), versionado=True)
    proceso_nuevo.soltar(api.huella_credencial(segunda))
    monkeypatch.setenv('SII_MANDATARIO_SECRET_VERSION', referencia[:-1] + 'latest')
    assert sync.credencial_mandatario() is None
    monkeypatch.setenv('SII_MANDATARIO_SECRET_VERSION', referencia)
    monkeypatch.setenv('SII_MANDATARIO_CLAVE', 'montaje-inseguro')
    assert sync.credencial_mandatario() is None


def test_repaso_12_traslado_atomico_repetible_y_dos_jobs(cuenta):
    from concurrent.futures import ThreadPoolExecutor
    from app.miva import secreto_mandatario as sm
    from app.modelos import Auditoria
    from app.seguridad import detalle_auditoria
    from sqlalchemy import select
    import uuid
    _, _eid = cuenta
    anterior = uuid.uuid4().hex * 2
    ref = 'projects/proyecto/secrets/mandatario/versions/7'
    with sesion() as db:
        evento = Auditoria(evento=api.EVENTO_MANDATARIO_BLOQUEADO, actor='test',
                           detalle=detalle_auditoria(api.EVENTO_MANDATARIO_BLOQUEADO, credencial=anterior))
        db.add(evento); db.flush(); evento_id = evento.id
    def trasladar(_):
        return sm.trasladar_corte(evento_id, anterior, ref, '22222222-2')
    with ThreadPoolExecutor(max_workers=2) as pool:
        resultados = list(pool.map(trasladar, range(2)))
    assert resultados[0] == resultados[1]
    objetivo = sm.huella_version('22222222-2', ref)
    with sesion() as db:
        vigentes = sync.marcas_vigentes(db)
        assert evento_id not in vigentes
        assert list(vigentes.values()).count(objetivo) == 1
        assert db.get(Auditoria, evento_id).detalle['credencial'] == anterior
        assert db.get(Auditoria, resultados[0]).detalle['id'] == evento_id
    nuevos_jobs = [sync._CorteMandatario(), sync._CorteMandatario()]
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(lambda c: c.entrar(objetivo, versionado=True), nuevos_jobs)) == [False, False]
    assert sm.trasladar_corte(evento_id, '0' * 64, ref, '22222222-2') is None


def test_repaso_12_acceso_exige_respuesta_de_la_version_exacta(monkeypatch):
    import base64
    import google.auth
    import google.auth.transport.requests
    from app.miva import secreto_mandatario as sm
    ref = 'projects/proyecto/secrets/mandatario/versions/12'
    pedidos = []
    nombre = [ref]
    class Respuesta:
        def raise_for_status(self): pass
        def json(self):
            return {'name': nombre[0], 'payload': {'data': base64.b64encode(b'clave-ficticia').decode()}}
    class Sesion:
        def __init__(self, cred): pass
        def get(self, url, timeout):
            pedidos.append((url, timeout))
            return Respuesta()
    monkeypatch.setattr(google.auth, 'default', lambda **kw: (object(), None))
    monkeypatch.setattr(google.auth.transport.requests, 'AuthorizedSession', Sesion)
    assert sm.acceder_version(ref) == 'clave-ficticia'
    assert pedidos == [('https://secretmanager.googleapis.com/v1/' + ref + ':access', 10)]
    nombre[0] = ref[:-2] + '13'
    with pytest.raises(ValueError):
        sm.acceder_version(ref)
    with pytest.raises(ValueError):
        sm.acceder_version(ref[:-2] + 'latest')


def test_repaso_12_un_corte_historico_sin_mapping_impide_activar_version(cuenta):
    from app.miva import secreto_mandatario as sm
    from app.modelos import Auditoria
    from app.seguridad import detalle_auditoria
    import uuid
    vieja = uuid.uuid4().hex * 2
    with sesion() as db:
        db.add(Auditoria(evento=api.EVENTO_MANDATARIO_BLOQUEADO, actor='test',
                         detalle=detalle_auditoria(api.EVENTO_MANDATARIO_BLOQUEADO, credencial=vieja)))
    huella = sm.huella_version('22222222-2', 'projects/proyecto/secrets/mandatario/versions/99')
    assert not sync._CorteMandatario().entrar(huella, versionado=True)


def test_repaso_12_traslado_fallido_revierte_corte_y_levantamiento(cuenta, monkeypatch):
    import uuid
    from app import seguridad
    from app.miva import secreto_mandatario as sm
    from app.modelos import Auditoria
    _, _eid = cuenta
    antigua = uuid.uuid4().hex * 2
    ref = 'projects/proyecto/secrets/mandatario/versions/17'
    with sesion() as db:
        evento = Auditoria(evento=api.EVENTO_MANDATARIO_BLOQUEADO, actor='test',
                           detalle=seguridad.detalle_auditoria(api.EVENTO_MANDATARIO_BLOQUEADO, credencial=antigua))
        db.add(evento); db.flush(); evento_id = evento.id
    original = seguridad.detalle_auditoria
    def falla(evento, **kw):
        if evento == sync.EVENTO_MANDATARIO_LEVANTADO:
            raise ValueError('falla simulada')
        return original(evento, **kw)
    monkeypatch.setattr(seguridad, 'detalle_auditoria', falla)
    with pytest.raises(ValueError):
        sm.trasladar_corte(evento_id, antigua, ref, '22222222-2')
    with sesion() as db:
        vigentes = sync.marcas_vigentes(db)
        assert vigentes[evento_id] == antigua
        assert sm.huella_version('22222222-2', ref) not in vigentes.values()
