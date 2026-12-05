"""Etapa 3, lote 3B: las lecturas de los registros del SII (app/miva/registros_sii.py).

1. leer_periodos: lectura por varios períodos con un solo IN de huellas, paginada.
2. El tope de listas es rcv.MAX_FILAS (antes 500) y una lista cortada no aplica la «foto» (no borra lo que quedó fuera).
   Invierte test_m4_tope_500_completa_y_guarda_solo_500 de la auditoría del 26-11.
3. La «foto» de lo que está fuera del Registro no se aplica con [] si el resumen dice que hay documentos.
4. completar_registro no agrega las claves 2.0 que vienen vacías (el sobre no se infla con nulls).
5. fecha_hora convierte los offsets («Z», «-03:00») a la hora de Chile continental (America/Santiago).

Datos inventados, RUT de ejemplo, sin red."""

import logging
import uuid

import pytest
from sqlalchemy import event, func, select

from app.db import motor, sesion
from app.miva import carga, rcv, registros_sii
from app.miva.modelo_registros_sii import (AnotacionSii, DeclaracionF29, DocumentoRcvEstado, ResumenRcv)
from app.modelos import Documento
from tests.test_sincronizacion_sii import P, cuenta, sin_limites  # noqa: F401 (fixtures)

Q = "2026-09"  # el mes anterior de P


def _lineas(n, tipo=33, desde=1000):
    return [rcv.Linea(tipo_dte=tipo, folio=str(desde + i), fecha=None, rut="11111111-1", razon_social="X",
                      exento=0, neto=1000, iva=190, total=1190) for i in range(n)]


def _det(n, tipo=33, desde=1000):
    return [{"detTipoDoc": tipo, "detNroDoc": desde + i, "detRutDoc": 11111111, "detDvDoc": "1", "detMntExe": 0,
             "detMntNeto": 1000, "detMntIVA": 190, "detMntTotal": 1190, "detFecRecepcion": "10/10/2026 10:00:00"}
            for i in range(n)]


def _contar(Modelo, empresa_id) -> int:
    with sesion() as s:
        return s.scalar(select(func.count()).select_from(Modelo).where(Modelo.empresa_id == empresa_id))


def _otra_empresa(cliente) -> int:
    r = cliente.post("/api/auth/register", json={
        "nombre": "Persona Dos", "email": f"o-{uuid.uuid4().hex[:8]}@example.com", "password": "clave-segura-1",
        "consentimiento": {"terminos": True},
        "empresa": {"nombre": "Otra Empresa SpA", "rut": "76.086.428-5", "regimen": "propyme_general"}})
    assert r.status_code == 201, r.text
    return r.json()["empresa"]["id"]


# ================================================================== 1. leer_periodos

MESES = ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10"]


def _resumen_de(periodo_):
    return {"compras": {"REGISTRO": [{"rsmnTipoDocInteger": 33, "rsmnTotDoc": 2, "rsmnMntNeto": 2000,
                                      "rsmnMntIVA": 380, "rsmnMntTotal": 2380, "rsmnLink": True}]}, "ventas": {}}


def _sembrar_resumenes(empresa_id, periodos=MESES):
    with sesion() as s:
        for p in periodos:
            registros_sii.guardar_resumen(s, empresa_id, p, _resumen_de(p), [])


def test_leer_periodos_trae_solo_los_periodos_pedidos(cuenta):
    _, empresa_id = cuenta
    _sembrar_resumenes(empresa_id)
    with sesion() as s:
        r = registros_sii.leer_periodos(s, empresa_id, ResumenRcv, ["2026-08", "2026-10"])
    assert r["total"] == 2 and len(r["filas"]) == 2
    assert sorted(f["periodo"] for f in r["filas"]) == ["2026-08", "2026-10"]


def test_leer_periodos_no_mezcla_empresas(cuenta):
    c, empresa_id = cuenta
    otra = _otra_empresa(c)
    _sembrar_resumenes(empresa_id, ["2026-10"])
    _sembrar_resumenes(otra, ["2026-10", "2026-09"])
    with sesion() as s:
        mia = registros_sii.leer_periodos(s, empresa_id, ResumenRcv, ["2026-10", "2026-09"])
        ajena = registros_sii.leer_periodos(s, otra, ResumenRcv, ["2026-10", "2026-09"])
    assert mia["total"] == 1 and ajena["total"] == 2


def test_leer_periodos_del_f29(cuenta):
    _, empresa_id = cuenta
    with sesion() as s:
        registros_sii.guardar_f29(s, empresa_id, [{"periodo": "202609", "estado": 1}, {"periodo": "202610", "estado": 2},
                                                  {"periodo": "202608", "estado": 5}])
    with sesion() as s:
        r = registros_sii.leer_periodos(s, empresa_id, DeclaracionF29, ["2026-09", "2026-10"])
    assert {f["periodo"]: f["estado"] for f in r["filas"]} == {"2026-09": "sin_observaciones",
                                                                "2026-10": "con_observaciones"}


def _sembrar_pendientes(empresa_id):
    """3 documentos pendientes en cada uno de los 5 meses (15 filas) y 2 «no incluir» en el último."""
    with sesion() as s:
        for i, p in enumerate(MESES):
            registros_sii.guardar_fuera_del_registro(s, empresa_id, p, "compras", "pendiente", _det(3, desde=100 * (i + 1)))
        registros_sii.guardar_fuera_del_registro(s, empresa_id, "2026-10", "compras", "no_incluir", _det(2, desde=900))


def _folios(r):
    return [f["folio"] for f in r["filas"]]


def test_leer_periodos_pagina_sin_repetir_ni_perder_filas(cuenta):
    _, empresa_id = cuenta
    _sembrar_pendientes(empresa_id)
    pedidos = MESES[:3]  # 9 pendientes
    paginas = []
    with sesion() as s:
        for n in (1, 2, 3, 4):
            paginas.append(registros_sii.leer_periodos(s, empresa_id, DocumentoRcvEstado, pedidos, n, 4,
                                                       estado="pendiente"))
    assert [p["total"] for p in paginas] == [9, 9, 9, 9]
    assert [len(p["filas"]) for p in paginas] == [4, 4, 1, 0]
    assert all(p["tamano"] == 4 and p["paginas"] == 3 for p in paginas)
    todos = [fo for p in paginas for fo in _folios(p)]
    assert len(todos) == len(set(todos)) == 9
    assert sorted(todos) == sorted(str(100 * (i + 1) + k) for i in range(3) for k in range(3))
    # el orden es estable: pedir otra vez la página 2 da lo mismo
    with sesion() as s:
        otra_vez = registros_sii.leer_periodos(s, empresa_id, DocumentoRcvEstado, pedidos, 2, 4, estado="pendiente")
    assert _folios(otra_vez) == _folios(paginas[1])


def test_leer_periodos_de_fuera_del_registro_sin_estado_trae_los_tres_estados(cuenta):
    _, empresa_id = cuenta
    _sembrar_pendientes(empresa_id)
    with sesion() as s:
        todos = registros_sii.leer_periodos(s, empresa_id, DocumentoRcvEstado, ["2026-10"], 1, 50)
        solo = registros_sii.leer_periodos(s, empresa_id, DocumentoRcvEstado, ["2026-10"], 1, 50, estado="no_incluir")
    assert todos["total"] == 5 and {f["estado"] for f in todos["filas"]} == {"pendiente", "no_incluir"}
    assert solo["total"] == 2 and {f["estado"] for f in solo["filas"]} == {"no_incluir"}


def test_leer_periodos_usa_un_solo_in_de_huellas_sin_importar_cuantos_periodos(cuenta):
    _, empresa_id = cuenta
    _sembrar_resumenes(empresa_id)
    sentencias = []

    def anotar(conn, cursor, statement, *a):
        sentencias.append(statement)

    event.listen(motor(), "before_cursor_execute", anotar)
    try:
        with sesion() as s:
            registros_sii.leer_periodos(s, empresa_id, ResumenRcv, MESES, 1, 2)
    finally:
        event.remove(motor(), "before_cursor_execute", anotar)
    de_la_tabla = [q for q in sentencias if "rcv_resumenes" in q]
    # una consulta para contar y una para la página: no una por período
    assert len(de_la_tabla) == 2, de_la_tabla
    assert all(" IN (" in q.upper() for q in de_la_tabla)


def test_leer_periodos_descarta_periodos_raros_y_repetidos(cuenta):
    _, empresa_id = cuenta
    _sembrar_resumenes(empresa_id)
    with sesion() as s:
        r = registros_sii.leer_periodos(s, empresa_id, ResumenRcv, ["2026-10", "202610", "2026-13", "ayer", None, 5])
        vacio = registros_sii.leer_periodos(s, empresa_id, ResumenRcv, [])
        nada = registros_sii.leer_periodos(s, empresa_id, ResumenRcv, ["2026-13", "x"])
    assert r["total"] == 1 and [f["periodo"] for f in r["filas"]] == ["2026-10"]  # «202610» y «2026-10» son el mismo
    assert vacio == {"filas": [], "total": 0, "pagina": 1, "tamano": registros_sii.TAMANO_PAGINA, "paginas": 0}
    assert nada["total"] == 0 and nada["filas"] == []


def test_leer_periodos_ajusta_la_pagina_y_el_tamano_y_rechaza_lo_que_no_sirve(cuenta):
    _, empresa_id = cuenta
    _sembrar_resumenes(empresa_id)
    with sesion() as s:
        r = registros_sii.leer_periodos(s, empresa_id, ResumenRcv, MESES, 0, 10_000)
        assert r["pagina"] == 1 and r["tamano"] == registros_sii.MAX_TAMANO_PAGINA and r["total"] == 5
        r = registros_sii.leer_periodos(s, empresa_id, ResumenRcv, MESES, -3, 0)
        assert r["pagina"] == 1 and r["tamano"] == 1 and len(r["filas"]) == 1
        # un modelo sin período (o sin huella de período) no se puede leer así
        with pytest.raises(ValueError):
            registros_sii.leer_periodos(s, empresa_id, AnotacionSii, ["2026-10"])
        with pytest.raises(ValueError):
            registros_sii.leer_periodos(s, empresa_id, DocumentoRcvEstado, ["2026-10"], estado="registro")
        with pytest.raises(ValueError):
            registros_sii.leer_periodos(s, empresa_id, DocumentoRcvEstado, ["2026-10"], libro="otro")
        # demasiados períodos: no se corta en silencio, se rechaza
        mucho = [f"{2000 + i // 12}-{i % 12 + 1:02d}" for i in range(registros_sii.MAX_PERIODOS + 1)]
        with pytest.raises(ValueError):
            registros_sii.leer_periodos(s, empresa_id, ResumenRcv, mucho)


@pytest.mark.parametrize("pagina", [6, 10 ** 17, 10 ** 30])
def test_leer_periodos_con_una_pagina_mas_alla_del_final_devuelve_vacia_sin_fallar(cuenta, pagina):
    """Hallazgo 2 de la revisión de Opus: la página viene de la URL; un número enorme era un OverflowError en SQLite (y un
    bigint fuera de rango en PostgreSQL), o sea un error 500. Ahora es una página vacía, con el total correcto."""
    _, empresa_id = cuenta
    _sembrar_resumenes(empresa_id)
    sentencias = []

    def contar(conn, cursor, statement, *a):
        sentencias.append(statement)

    event.listen(motor(), "before_cursor_execute", contar)
    try:
        with sesion() as s:
            r = registros_sii.leer_periodos(s, empresa_id, ResumenRcv, MESES, pagina, 1)
    finally:
        event.remove(motor(), "before_cursor_execute", contar)
    assert r["filas"] == [] and r["total"] == 5 and r["pagina"] == pagina and r["paginas"] == 5
    assert len(sentencias) == 1  # solo el conteo: no hay nada que traer


# ================================================================== 2. tope = rcv.MAX_FILAS y lista cortada = sin «foto»

def test_m4_invertida_el_tope_es_el_de_la_carga_y_se_guardan_los_600(cuenta):
    """Invierte test_m4_tope_500_completa_y_guarda_solo_500 (auditoría del 26-11): antes quedaban 500 de 600."""
    _, empresa_id = cuenta
    assert registros_sii.MAX_LISTA == rcv.MAX_FILAS
    with sesion() as s:
        assert carga.cargar(s, empresa_id, P, "compras", _lineas(600), origen="sii") == 600
    with sesion() as s:
        assert registros_sii.completar_registro(s, empresa_id, P, "compras", _det(600)) == 600
    with sesion() as s:
        assert registros_sii.guardar_fuera_del_registro(s, empresa_id, P, "compras", "pendiente", _det(600)) == 600
    assert _contar(DocumentoRcvEstado, empresa_id) == 600
    with sesion() as s:  # los 600 documentos del Registro recibieron los campos 2.0
        docs = list(s.scalars(select(Documento).where(Documento.empresa_id == empresa_id)))
        assert len(docs) == 600 and all(d.estado_rcv == "registro" for d in docs)


def _pendientes_guardados(empresa_id, estado=None) -> list[str]:
    """Folios guardados fuera del Registro (de todas las vistas, o solo de `estado`)."""
    with sesion() as s:
        return sorted(f.folio for f in s.scalars(select(DocumentoRcvEstado).where(
            DocumentoRcvEstado.empresa_id == empresa_id)) if estado is None or f.estado == estado)


def test_lista_cortada_no_borra_lo_que_quedo_fuera_del_corte(cuenta, monkeypatch, caplog):
    _, empresa_id = cuenta
    with sesion() as s:
        assert registros_sii.guardar_fuera_del_registro(s, empresa_id, P, "compras", "pendiente", _det(8)) == 8
    monkeypatch.setattr(registros_sii, "MAX_LISTA", 5)
    with caplog.at_level(logging.WARNING, logger=registros_sii.log.name):
        with sesion() as s:  # llegan 8, el tope es 5: la vista queda como estaba (nada se guarda ni se borra)
            assert registros_sii.guardar_fuera_del_registro(s, empresa_id, P, "compras", "pendiente", _det(8)) == 0
    assert _pendientes_guardados(empresa_id) == [str(1000 + i) for i in range(8)]
    avisos = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING and r.name == registros_sii.log.name]
    assert len(avisos) == 1
    # el aviso no trae contenido: ni RUT, ni folios, ni montos
    assert not any(t in avisos[0] for t in ("11111111", "1000", "1007", "1190"))


def test_lista_cortada_no_cambia_nada_de_la_vista(cuenta, monkeypatch):
    """Hallazgo 10 de la revisión de Codex: ni siquiera se actualizan los que sí llegaron; la vista queda como estaba."""
    _, empresa_id = cuenta
    with sesion() as s:
        registros_sii.guardar_fuera_del_registro(s, empresa_id, P, "compras", "pendiente", _det(8))
    monkeypatch.setattr(registros_sii, "MAX_LISTA", 5)
    nuevo = _det(8)
    nuevo[0]["detMntTotal"] = 5555
    with sesion() as s:
        assert registros_sii.guardar_fuera_del_registro(s, empresa_id, P, "compras", "pendiente", nuevo) == 0
    with sesion() as s:
        f = {x.folio: x for x in s.scalars(select(DocumentoRcvEstado).where(DocumentoRcvEstado.empresa_id == empresa_id))}
        assert f["1000"].total == 1190 and f["1007"].total == 1190 and len(f) == 8


def test_lista_bajo_el_tope_actualiza_y_no_borra_los_ausentes(cuenta, monkeypatch):
    """Regla de oro estricta (repaso FIX26, decisión de Claudio): una lectura parcial no borra. Los que llegan se
    actualizan; los que no vienen se conservan. La limpieza de los que pasaron al Registro, con prueba positiva, queda
    para el lote 3C (antes de mostrar esta lista en pantalla)."""
    _, empresa_id = cuenta
    with sesion() as s:
        registros_sii.guardar_fuera_del_registro(s, empresa_id, P, "compras", "pendiente", _det(8))
    monkeypatch.setattr(registros_sii, "MAX_LISTA", 5)
    with sesion() as s:  # llegan 3 (bajo el tope)
        assert registros_sii.guardar_fuera_del_registro(s, empresa_id, P, "compras", "pendiente", _det(3)) == 3
    with sesion() as s:  # justo en el tope tampoco está cortada
        assert registros_sii.guardar_fuera_del_registro(s, empresa_id, P, "compras", "pendiente", _det(5)) == 5
        assert registros_sii.guardar_fuera_del_registro(s, empresa_id, P, "compras", "pendiente", _det(2)) == 2
    assert len(_pendientes_guardados(empresa_id)) == 8


def _anotaciones(n):
    return [{"anotacion": f"Anotación {i}", "cantidad": 1, "fecha_activacion": "01/01/2026"} for i in range(n)]


def test_las_demas_fotos_tampoco_borran_con_la_lista_cortada(cuenta, monkeypatch):
    _, empresa_id = cuenta
    with sesion() as s:
        assert registros_sii.guardar_anotaciones(s, empresa_id, _anotaciones(8)) == 8
        assert registros_sii.guardar_cumplimiento(
            s, empresa_id, [{"requisito": f"Requisito {i}", "estado": "ok"} for i in range(8)]) == 8
    monkeypatch.setattr(registros_sii, "MAX_LISTA", 5)
    with sesion() as s:  # cortadas: no borran nada (las autorizadas cortadas no se guardan, repaso FIX26)
        registros_sii.guardar_anotaciones(s, empresa_id, _anotaciones(8))
        registros_sii.guardar_cumplimiento(
            s, empresa_id, [{"requisito": f"Requisito {i}", "estado": "ok"} for i in range(8)])
        assert registros_sii.guardar_autorizadas(
            s, empresa_id, [{"usrEmpRut": 70000000 + i, "usrEmpDv": "1"} for i in range(8)], True) == 0
    assert _contar(AnotacionSii, empresa_id) == 8
    from app.miva.modelo_registros_sii import CumplimientoSii, EmpresaAutorizadaSii
    assert _contar(CumplimientoSii, empresa_id) == 8
    assert _contar(EmpresaAutorizadaSii, empresa_id) == 0
    with sesion() as s:  # una lista más corta tampoco borra (sin prueba de completitud, regla de oro estricta)
        assert registros_sii.guardar_anotaciones(s, empresa_id, _anotaciones(4)) == 4
    assert _contar(AnotacionSii, empresa_id) == 8


def test_completar_registro_con_la_lista_cortada_avisa_sin_contenido(cuenta, monkeypatch, caplog):
    _, empresa_id = cuenta
    with sesion() as s:
        carga.cargar(s, empresa_id, P, "compras", _lineas(8), origen="sii")
    monkeypatch.setattr(registros_sii, "MAX_LISTA", 5)
    with caplog.at_level(logging.WARNING, logger=registros_sii.log.name):
        with sesion() as s:
            assert registros_sii.completar_registro(s, empresa_id, P, "compras", _det(8)) == 5
    avisos = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING and r.name == registros_sii.log.name]
    assert len(avisos) == 1 and not any(t in avisos[0] for t in ("11111111", "1000", "1190"))


def test_observados_cortados_conservan_los_que_ya_estaban(cuenta, monkeypatch):
    _, empresa_id = cuenta

    def obs(n):
        return [{"detTipoDoc": 33, "detNroDoc": 2000 + i, "detRutDoc": 11111111, "detDvDoc": "1", "detMntNeto": 100}
                for i in range(n)]

    with sesion() as s:
        registros_sii.guardar_resumen(s, empresa_id, P, _resumen_de(P), obs(8))
    monkeypatch.setattr(registros_sii, "MAX_LISTA", 5)
    with sesion() as s:  # llegan 8 y solo caben 5: la lista no está completa, se deja la que había
        registros_sii.guardar_resumen(s, empresa_id, P, _resumen_de(P), obs(8))
    with sesion() as s:
        assert len(registros_sii.leer_periodos(s, empresa_id, ResumenRcv, [P])["filas"][0]["observados"]) == 8
    with sesion() as s:  # una lista que no trae a los anteriores no reemplaza (repaso FIX26, H16: regla de oro)
        registros_sii.guardar_resumen(s, empresa_id, P, _resumen_de(P), obs(3))
        assert len(registros_sii.leer_periodos(s, empresa_id, ResumenRcv, [P])["filas"][0]["observados"]) == 8


def test_observados_cortados_sin_ninguno_guardado_guardan_los_que_caben(cuenta, monkeypatch):
    """Hallazgo 4 de la revisión de Opus: si no había observados guardados, una lista cortada guarda los que caben (no
    hay nada anterior que conservar; sin esto no quedaba ni la clave)."""
    _, empresa_id = cuenta
    obs = [{"detTipoDoc": 33, "detNroDoc": 2000 + i, "detRutDoc": 11111111, "detDvDoc": "1", "detMntNeto": 100}
           for i in range(8)]
    monkeypatch.setattr(registros_sii, "MAX_LISTA", 5)
    with sesion() as s:
        registros_sii.guardar_resumen(s, empresa_id, P, _resumen_de(P), obs)
    with sesion() as s:
        assert len(registros_sii.leer_periodos(s, empresa_id, ResumenRcv, [P])["filas"][0]["observados"]) == 5


# ================================================================== 3. una lista vacía o parcial nunca borra la vista

# Regla de oro estricta (repaso FIX26, decisión de Claudio del 29-11-2026): una lectura vacía, ilegible, parcial o
# cortada no borra lo guardado, diga lo que diga el resumen. Antes (lote 3B) la lista vacía vaciaba la vista si el
# resumen no decía que había documentos. La limpieza de los pendientes que pasaron al Registro, con prueba positiva,
# queda para el lote 3C, antes de mostrar esta lista en pantalla.

def _resumen_con(pendientes=None, no_incluir=None):
    """Resumen del SII con `n` documentos en esas vistas de compras (None = la vista no viene)."""
    compras = {}
    for vista, n in (("PENDIENTE", pendientes), ("NO_INCLUIR", no_incluir)):
        if n is not None:
            compras[vista] = [{"rsmnTipoDocInteger": 33, "rsmnTotDoc": n, "rsmnMntExe": 0, "rsmnMntNeto": 1000 * n,
                               "rsmnMntIVA": 190 * n, "rsmnMntTotal": 1190 * n, "rsmnLink": bool(n)}]
    return {"compras": compras, "ventas": {}}


@pytest.mark.parametrize("resumen", [None, _resumen_con(pendientes=3), _resumen_con(pendientes=0),
                                     _resumen_con(no_incluir=4), _resumen_con()])
def test_lista_vacia_nunca_vacia_la_vista(cuenta, resumen):
    _, empresa_id = cuenta
    with sesion() as s:
        registros_sii.guardar_fuera_del_registro(s, empresa_id, P, "compras", "pendiente", _det(3))
        if resumen is not None:
            registros_sii.guardar_resumen(s, empresa_id, P, resumen, None)
    with sesion() as s:
        assert registros_sii.guardar_fuera_del_registro(s, empresa_id, P, "compras", "pendiente", []) == 0
    assert _pendientes_guardados(empresa_id) == ["1000", "1001", "1002"]


def test_lista_con_menos_documentos_no_borra_los_que_faltan(cuenta):
    _, empresa_id = cuenta
    with sesion() as s:
        registros_sii.guardar_fuera_del_registro(s, empresa_id, P, "compras", "pendiente", _det(3))
        registros_sii.guardar_resumen(s, empresa_id, P, _resumen_con(pendientes=1), None)
    with sesion() as s:
        assert registros_sii.guardar_fuera_del_registro(s, empresa_id, P, "compras", "pendiente", _det(1)) == 1
    assert _pendientes_guardados(empresa_id) == ["1000", "1001", "1002"]


def test_lista_vacia_solo_con_filas_invalidas_tampoco_borra(cuenta):
    _, empresa_id = cuenta
    with sesion() as s:
        registros_sii.guardar_fuera_del_registro(s, empresa_id, P, "compras", "pendiente", _det(2))
    with sesion() as s:
        assert registros_sii.guardar_fuera_del_registro(s, empresa_id, P, "compras", "pendiente",
                                                        [{"detTipoDoc": None}, {"detNroDoc": ""}, "x"]) == 0
    assert len(_pendientes_guardados(empresa_id)) == 2


def test_en_la_sincronizacion_un_detalle_vacio_no_borra_los_pendientes(cuenta):
    """De punta a punta, con el conector simulado: ni con el resumen en 3 ni con el resumen en 0 se borran."""
    from app.miva import sincronizar_sii as sync
    from app.miva.conector_sii import ConectorSimulado
    from tests.test_miva import COMPRAS, VENTAS
    from tests.test_sincronizacion_sii import RUT_EMPRESA, _guardar_clave

    c, empresa_id = cuenta
    _guardar_clave(c)
    sii = ConectorSimulado(respuestas={(RUT_EMPRESA, P, "ventas"): VENTAS.encode("latin-1"),
                                       (RUT_EMPRESA, P, "compras"): COMPRAS.encode()})
    pendiente = ("detalle_rcv", RUT_EMPRESA, P, "compras", "PENDIENTE")
    resumen = ("resumen_rcv", RUT_EMPRESA, P)
    sii.registros_2_0 = {pendiente: _det(3), resumen: _resumen_con(pendientes=3)}
    assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "ok"
    assert len(_pendientes_guardados(empresa_id, "pendiente")) == 3
    for n in (3, 0):
        sii.registros_2_0 = {pendiente: [], resumen: _resumen_con(pendientes=n)}
        for _ in range(2):
            assert sync.sincronizar_empresa(empresa_id, sii, periodos=[P]) == "ok"
        assert len(_pendientes_guardados(empresa_id, "pendiente")) == 3


# ================================================================== 4. completar_registro no agrega las claves 2.0 vacías

CLAVES_CON_VALOR = {"estado_rcv", "tipo_transaccion", "fecha_recepcion", "iva_no_recuperable", "iva_uso_comun"}
SOBRE_MINIMO = 732  # app/sobre.py: «ningún sobre de app/cifrado.py mide menos de 732 caracteres»


def _detalle_tipico(n, desde=1000):
    """Un detalle típico del SII: casi todo vacío salvo la recepción y dos montos en cero (como medir_modelo.py)."""
    return [{"detTipoDoc": 33, "detNroDoc": str(desde + i), "detRutDoc": 11111111, "detDvDoc": "1",
             "detFecRecepcion": "05/10/2026 10:11:12", "detFecAcuse": None, "detTipoTransaccion": 1,
             "detMntIVANoRec": 0, "detIVAUsoComun": 0, "detEventoReceptor": "", "detAnulado": None} for i in range(n)]


def _documentos(empresa_id):
    with sesion() as s:
        docs = list(s.scalars(select(Documento).where(Documento.empresa_id == empresa_id).order_by(Documento.id)))
        return [(d.abrir(), len(d.datos_cifrados), d.version) for d in docs]


def test_completar_registro_no_guarda_las_claves_2_0_que_vienen_vacias(cuenta):
    _, empresa_id = cuenta
    with sesion() as s:
        carga.cargar(s, empresa_id, P, "compras", _lineas(3), origen="sii")
    with sesion() as s:
        n = registros_sii.completar_registro(s, empresa_id, P, "compras", _detalle_tipico(3))
    assert n == 3
    for abierto, _, _ in _documentos(empresa_id):
        assert set(abierto) & set(registros_sii.CAMPOS_DOCUMENTO_2_0) == CLAVES_CON_VALOR
        assert abierto["estado_rcv"] == "registro" and abierto["tipo_transaccion"] == 1
        assert abierto["fecha_recepcion"] == "2026-10-05 10:11:12"
        assert abierto["iva_no_recuperable"] == 0 and abierto["iva_uso_comun"] == 0  # un cero es un valor, no «vacío»
        assert all(abierto[k] is not None for k in registros_sii.CAMPOS_DOCUMENTO_2_0 if k in abierto)  # ninguna con null


def test_completar_registro_conserva_el_tamano_minimo_del_sobre(cuenta):
    """Con las 20 claves nulas el relleno saltaba de 512 a 1024 bytes y el sobre pasaba de 732 a 1.415 caracteres."""
    _, empresa_id = cuenta
    with sesion() as s:
        carga.cargar(s, empresa_id, P, "compras", _lineas(3), origen="sii")
    antes = _documentos(empresa_id)
    with sesion() as s:
        registros_sii.completar_registro(s, empresa_id, P, "compras", _detalle_tipico(3))
    despues = _documentos(empresa_id)
    assert [largo for _, largo, _ in antes] == [SOBRE_MINIMO] * 3
    assert [largo for _, largo, _ in despues] == [SOBRE_MINIMO] * 3


def test_completar_registro_con_un_campo_nuevo_lo_agrega_y_los_vacios_siguen_fuera(cuenta):
    _, empresa_id = cuenta
    with sesion() as s:
        carga.cargar(s, empresa_id, P, "compras", _lineas(2), origen="sii")
    detalle = _detalle_tipico(2)
    detalle[0].update({"detFecAcuse": "06/10/2026 09:00:00", "detAnulado": "N", "detTasaImp": "19", "detTpoImp": 1})
    with sesion() as s:
        n = registros_sii.completar_registro(s, empresa_id, P, "compras", detalle)
    assert n == 2
    primero, segundo = (a for a, _, _ in _documentos(empresa_id))
    assert primero["fecha_acuse"] == "2026-10-06 09:00:00" and primero["anulado"] is False  # False también es un valor
    assert primero["otros_impuestos_detalle"] == [{"tipo": 1, "tasa": "19"}]
    assert "fecha_acuse" not in segundo and "anulado" not in segundo and "otros_impuestos_detalle" not in segundo


def test_completar_registro_conserva_lo_guardado_si_el_campo_deja_de_venir(cuenta):
    """Un campo que hoy viene vacío (o con forma rara, que queda en None) no borra el valor que ya se había guardado."""
    _, empresa_id = cuenta
    with sesion() as s:
        carga.cargar(s, empresa_id, P, "compras", _lineas(1), origen="sii")
    con_acuse = _detalle_tipico(1)
    con_acuse[0]["detFecAcuse"] = "06/10/2026 09:00:00"
    with sesion() as s:
        n = registros_sii.completar_registro(s, empresa_id, P, "compras", con_acuse)
    assert n == 1
    with sesion() as s:  # hoy el proveedor no trae el acuse
        n = registros_sii.completar_registro(s, empresa_id, P, "compras", _detalle_tipico(1))
    assert n == 0
    assert _documentos(empresa_id)[0][0]["fecha_acuse"] == "2026-10-06 09:00:00"


def test_completar_registro_vuelve_a_guardar_lo_mismo_sin_tocar_nada(cuenta):
    _, empresa_id = cuenta
    with sesion() as s:
        carga.cargar(s, empresa_id, P, "compras", _lineas(3), origen="sii")
    with sesion() as s:
        registros_sii.completar_registro(s, empresa_id, P, "compras", _detalle_tipico(3))
    antes = _documentos(empresa_id)
    with sesion() as s:
        n = registros_sii.completar_registro(s, empresa_id, P, "compras", _detalle_tipico(3))
    assert n == 0
    assert _documentos(empresa_id) == antes  # mismo sobre y misma versión


# ================================================================== 5. fecha_hora convierte los offsets a America/Santiago

@pytest.mark.parametrize("entrada, esperado", [
    # UTC a hora de Chile: verano (UTC-3, desde el primer domingo de septiembre) e invierno (UTC-4, desde el de abril)
    ("2026-10-05T14:03:09Z", "2026-10-05 11:03:09"),
    ("2026-10-05T14:03:09+00:00", "2026-10-05 11:03:09"),
    ("2026-10-05T14:03:09+0000", "2026-10-05 11:03:09"),
    ("2026-07-05T14:03:09Z", "2026-07-05 10:03:09"),
    # ya viene en hora de Chile: no cambia
    ("2026-10-05T14:03:09-03:00", "2026-10-05 14:03:09"),
    ("2026-10-05T14:03:09-0300", "2026-10-05 14:03:09"),
    ("2026-07-05T10:03:09-04:00", "2026-07-05 10:03:09"),
    # otro offset: se pasa a Chile (y puede cambiar el día)
    ("2026-10-05T23:30:00-05:00", "2026-10-06 01:30:00"),
    ("2026-10-06T01:30:00Z", "2026-10-05 22:30:00"),
    ("2026-10-05T14:03:09+02", "2026-10-05 09:03:09"),
    # fracciones de segundo, sin segundos, con espacios
    ("2026-10-05T14:03:09.123Z", "2026-10-05 11:03:09"),
    ("2026-10-05T14:03Z", "2026-10-05 11:03:00"),
    ("2026-10-05 14:03:09 +00:00", "2026-10-05 11:03:09"),
    ("05/10/2026 14:03:09 Z", "2026-10-05 11:03:09"),
    # sin offset: ya es hora de Chile (como entrega el SII), igual que siempre
    ("05/10/2026 14:03:09", "2026-10-05 14:03:09"),
    ("2026-10-05T14:03:09", "2026-10-05 14:03:09"),
    ("2026-10-05 14:03", "2026-10-05 14:03:00"),
    ("2026-10-05", "2026-10-05"),
    ("05-10-2026", "2026-10-05"),
    # lo que no se entiende: la hora no se guarda (queda la fecha) o no se guarda nada; nunca una hora mezclada
    ("2026-10-05T14:03:09+25:00", "2026-10-05"),
    ("2026-10-05T14:03:09+00:75", "2026-10-05"),
    ("2026-10-05T25:03:09Z", "2026-10-05"),
    ("2026-10-05Z", "2026-10-05"),
    # hallazgo 3 de la revisión de Opus: una fecha sin hora con offset (estilo xs:date) no toma el offset como si fuera la hora
    ("2026-10-05-03:00", "2026-10-05"),
    ("2026-10-05+00:00", "2026-10-05"),
    ("2026-10-05+03:00", "2026-10-05"),
    ("ayer", None),
    (None, None),
    ("", None),
])
def test_fecha_hora_convierte_los_offsets_a_la_hora_de_chile(entrada, esperado):
    assert registros_sii.fecha_hora(entrada) == esperado


def test_fecha_hora_usa_la_hora_de_chile_en_los_campos_que_la_guardan():
    c = registros_sii.campos_2_0({"detFecRecepcion": "2026-10-05T14:03:09Z", "detFecAcuse": "2026-10-06T13:00:00-03:00",
                                  "detFecReclamado": "06/10/2026 10:00:00"})
    assert (c["fecha_recepcion"], c["fecha_acuse"], c["fecha_reclamo"]) == (
        "2026-10-05 11:03:09", "2026-10-06 13:00:00", "2026-10-06 10:00:00")
    f29 = registros_sii.normalizar_f29({"periodo": "202610", "estado": 1,
                                        "eventos": [{"fecha": "2026-11-20T12:00:00Z", "descripcion": "Recepción"}]})
    assert f29["eventos"] == [{"fecha": "2026-11-20 09:00:00", "descripcion": "Recepción"}]
    # el plazo de 8 días del acuse se cuenta desde la recepción: una recepción a las 02:00Z es del día anterior en Chile
    assert registros_sii.campos_2_0({"detFecRecepcion": "2026-10-06T02:00:00Z"})["fecha_recepcion"] == "2026-10-05 23:00:00"
