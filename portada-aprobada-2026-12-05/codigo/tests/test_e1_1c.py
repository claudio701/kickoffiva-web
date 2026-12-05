"""Etapa 1, lote 1C (PLAN-BASE-SII-2026-11-26.md): todas las notas de crédito restan, no solo la 61.

Vienen de las pruebas de auditoría del 26-11-2026 (_archivo/pruebas-auditoria-sii-2026-11-26/auditoria_sii), con la
aserción invertida: allá pasaban mientras el defecto existía; aquí exigen el resultado correcto. Tipos del SII:
60 nota de crédito (papel), 61 nota de crédito electrónica, 106 nota de crédito de exportación (papel) y 112 nota de
crédito de exportación electrónica. Datos inventados, RUT de ejemplo, sin red."""

import hashlib

import httpx
from sqlalchemy import select

from app.db import sesion
from app.miva import rcv
from app.miva import sincronizar_sii as sync
from app.miva.modelo_sii import SincronizacionSii
from tests.test_sincronizacion_sii import (P, _api_completa, _fila_resumen, _guardar_clave, cuenta,  # noqa: F401
                                           sin_limites)


def _cierre(c):
    r = c.get(f"/api/cierre/actual?periodo={P}")
    assert r.status_code == 200, r.text
    return r.json()


def _doc(tipo, folio, rut_num, dv, neto=0, iva=0, exe=0, total=None, **extra):
    return {"detTipoDoc": None, "detRutDoc": rut_num, "detDvDoc": dv, "detRznSoc": "Contraparte de Prueba",
            "detNroDoc": folio, "detFchDoc": "10/10/2026", "detMntExe": exe, "detMntNeto": neto, "detMntIVA": iva,
            "detMntTotal": total if total is not None else exe + neto + iva, **extra}


def test_tipos_que_restan_son_las_cuatro_notas_de_credito():
    # Van juntos a propósito: si cambia TIPOS_RESTA (o cualquier regla de lectura de montos), hay que subir
    # VERSION_LECTURA para que los libros ya cargados se vuelvan a leer. Esta prueba falla hasta que se mire.
    assert (rcv.TIPOS_RESTA, rcv.VERSION_LECTURA) == ({60, 61, 106, 112}, "2")


def test_huella_del_libro_lleva_la_version_de_lectura():
    """La huella cambia con VERSION_LECTURA aunque el archivo sea el mismo, y deja de coincidir con la de antes del
    lote 1C (SHA-256 del archivo solo). Sigue siendo SHA-256 en hexadecimal: 64 caracteres."""
    contenido = b"Tipo Doc;Rut cliente;Folio;Monto Neto;Monto IVA;Monto total\n33;76086428-5;1;100;19;119\n"
    h = rcv.huella_libro(contenido)
    assert h == hashlib.sha256(b"rcv2:" + contenido).hexdigest()
    assert len(h) == 64 and h != hashlib.sha256(contenido).hexdigest()  # la de antes ya no coincide
    assert rcv.huella_libro(contenido) == h  # estable: el mismo archivo con la misma versión no se relee


def test_huella_cambia_al_subir_la_version(monkeypatch):
    contenido = b"cualquier archivo"
    antes = rcv.huella_libro(contenido)
    monkeypatch.setattr(rcv, "VERSION_LECTURA", "3")
    assert rcv.huella_libro(contenido) != antes


def test_notas_de_credito_60_106_112_restan_igual_que_la_61():
    """Invierte test_notas_de_credito_60_106_112_suman_en_vez_de_restar."""
    csv_ = ("Nro;Tipo Doc;Rut cliente;Razon Social;Folio;Fecha Docto;Monto Exento;Monto Neto;Monto IVA;Monto total\n"
            "1;110;55555555-5;Cliente Exterior;1;03/10/2026;1000000;0;0;1000000\n"
            "2;112;55555555-5;Cliente Exterior;2;20/10/2026;400000;0;0;400000\n"
            "3;106;55555555-5;Cliente Exterior;3;21/10/2026;50000;0;0;50000\n"
            "4;33;76086428-5;Cliente;4;03/10/2026;0;1000000;190000;1190000\n"
            "5;60;76086428-5;Cliente;5;05/10/2026;0;100000;19000;119000\n"
            "6;61;76086428-5;Cliente;6;05/10/2026;0;100000;19000;119000\n")
    _, lineas = rcv.leer(csv_.encode())
    t = {l.tipo_dte: l for l in lineas}
    assert t[61].iva == -19_000 and t[61].neto == -100_000 and t[61].total == -119_000  # la NC electrónica resta
    assert t[60].iva == -19_000 and t[60].neto == -100_000 and t[60].total == -119_000  # NC en papel: también resta
    assert t[112].exento == -400_000 and t[112].total == -400_000  # NC de exportación electrónica: resta
    assert t[106].exento == -50_000 and t[106].total == -50_000    # NC de exportación en papel: resta
    # las facturas siguen sumando
    assert t[110].exento == 1_000_000 and t[110].total == 1_000_000
    assert t[33].neto == 1_000_000 and t[33].iva == 190_000 and t[33].total == 1_190_000


def test_nota_de_credito_que_ya_viene_negativa_tambien_resta():
    """El signo lo pone el tipo, no la celda: una NC escrita con «-» no pasa a sumar."""
    csv_ = ("Tipo Doc;Rut cliente;Razon Social;Folio;Fecha Docto;Monto Exento;Monto Neto;Monto IVA;Monto total\n"
            "60;76086428-5;Cliente;5;05/10/2026;0;-100000;-19000;-119000\n"
            "112;55555555-5;Cliente Exterior;2;20/10/2026;-400000;0;0;-400000\n")
    _, lineas = rcv.leer(csv_.encode())
    t = {l.tipo_dte: l for l in lineas}
    assert (t[60].neto, t[60].iva, t[60].total) == (-100_000, -19_000, -119_000)
    assert (t[112].exento, t[112].total) == (-400_000, -400_000)


def _api_exportacion():
    """Proveedor de prueba: en ventas, una factura de exportación 110 por 1.000.000 y su NC 112 por 400.000."""
    factura = _doc(110, 1, 55555555, "5", exe=1_000_000)
    nota = _doc(112, 2, 55555555, "5", exe=400_000)

    def manejador(req):
        p = req.url.path.split("/")
        if p[3] == "resumen":
            if p[2] == "ventas" and p[-1] == "REGISTRO":
                return httpx.Response(200, json={"data": [_fila_resumen(110, True, 1, exe=1_000_000, total=1_000_000),
                                                          _fila_resumen(112, True, 1, exe=400_000, total=400_000)]})
            return httpx.Response(200, json={"data": []})
        if p[3] == "observados":
            return httpx.Response(200, json={"data": []})
        return httpx.Response(200, json={"data": [factura if p[-2] == "110" else nota]})

    return _api_completa(manejador)


def test_nc_de_exportacion_resta_de_la_base_del_ppm(cuenta):
    """Invierte test_nc_de_exportacion_infla_el_ppm."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    assert c.put("/api/empresa", json={"tasaPpm": 1}).status_code == 200
    assert sync.sincronizar_empresa(empresa_id, _api_exportacion(), periodos=[P]) == "ok"
    # ventas netas de exportación = 1.000.000 − 400.000 = 600.000 → PPM 1 % = 6.000
    assert _cierre(c)["ppm"] == 6_000


def test_mes_sincronizado_antes_del_lote_1c_se_corrige_con_el_mismo_archivo(cuenta, monkeypatch):
    """Hallazgo del revisor del lote 1C. Un mes bajado con el código de antes (TIPOS_RESTA = {61}; huella = SHA-256 del
    archivo solo) quedó con la NC 112 sumando. Después del despliegue el proveedor devuelve el mismo archivo: como la
    huella nueva lleva VERSION_LECTURA, no coincide con la guardada, el libro se vuelve a leer una vez y el cierre se
    corrige. Pasa solo cuando sincronizar_sii._bajar calcula la huella con rcv.huella_libro (lo integra el
    coordinador: el dueño de ese archivo es el lote 1A)."""
    c, empresa_id = cuenta
    _guardar_clave(c)
    assert c.put("/api/empresa", json={"tasaPpm": 1}).status_code == 200
    tipos_nuevos = rcv.TIPOS_RESTA

    # 1) Como corría antes del lote 1C: solo la 61 restaba.
    monkeypatch.setattr(rcv, "TIPOS_RESTA", {61})
    api, bajados = _api_exportacion(), {}
    descargar = api.descargar

    def descargar_y_anotar(cred, rut, periodo, libro):
        contenido = descargar(cred, rut, periodo, libro)
        bajados[f"{periodo}:{libro}"] = contenido
        return contenido

    api.descargar = descargar_y_anotar
    assert sync.sincronizar_empresa(empresa_id, api, periodos=[P]) == "ok"
    assert _cierre(c)["ppm"] == 14_000  # la NC sumaba: 1 % de 1.400.000
    with sesion() as s:  # y la huella que guardaba el código de antes: SHA-256 del archivo solo, sin versión
        est = s.execute(select(SincronizacionSii).where(SincronizacionSii.empresa_id == empresa_id)).scalar_one()
        assert f"{P}:ventas" in est.huellas
        est.huellas = {k: hashlib.sha256(bajados[k]).hexdigest() for k in est.huellas}

    # 2) El código nuevo, ya desplegado, con la misma respuesta del proveedor.
    monkeypatch.setattr(rcv, "TIPOS_RESTA", tipos_nuevos)
    assert sync.sincronizar_empresa(empresa_id, _api_exportacion(), periodos=[P]) == "ok"
    assert _cierre(c)["ppm"] == 6_000, ("el mes ya cargado no se volvió a leer: sincronizar_sii._bajar debe calcular "
                                        "la huella con rcv.huella_libro(contenido)")
    with sesion() as s:  # queda la huella nueva: la pasada siguiente con el mismo archivo ya no lo relee
        est = s.execute(select(SincronizacionSii).where(SincronizacionSii.empresa_id == empresa_id)).scalar_one()
        assert est.huellas[f"{P}:ventas"] == rcv.huella_libro(bajados[f"{P}:ventas"])
