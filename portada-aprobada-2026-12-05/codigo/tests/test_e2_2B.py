"""Lote 2B de la Etapa 2 (PLAN-BASE-SII-2026-11-26.md, REVISION-ETAPA-2-CODEX-2026-11-29.md y la decisión B4 de
Claudio del 30-11). Datos de ejemplo.

2B.1 Borrar una empresa: tablas derivadas de Base.metadata con guardia (B3); la otra empresa queda intacta.
2B.2 Desconectar: invalida la pasada en vuelo (B2), retira la verificación (menor 4) y pide la empresa (menor 3).
2B.3 Eventos de ingreso en crear_sesion (menor 7).
2B.4 Eliminar la cuenta exige la contraseña y registra la supresión antes de borrar.
2B.5 Descargar mis datos del SII por páginas (menor 12).
B4   Borrar mis datos del SII con alcance todo | solo_sii.
2B.6 Cada alcance tiene su aplicador: copiar, borrar, restaurar y rehacer."""

import json
import uuid

import pytest
from sqlalchemy import select

from app import supresiones
from app.cifrado import cifrador
from app.db import sesion
from app.miva import borrado, carga, cuentas, rcv, registros_sii
from app.miva import modelo_registros_sii as m2
from app.miva import sincronizar_sii as sync
from app.miva.conector_sii import ConectorSimulado
from app.modelos import Asiento, Auditoria, Base, Documento, Empresa, SesionUsuario, Usuario
from app.seguridad import detalle_auditoria
from tests.test_e1_1a import mandatario  # noqa: F401
from tests.test_e2_2C import _copiar, _cuenta, _entradas, _restaurar, al_dia, ANTES  # noqa: F401
from tests.test_miva import COMPRAS
from tests.test_sincronizacion_sii import (P, _documentos, _estado, _guardar_clave, _sii, cuenta,  # noqa: F401
                                           sin_limites)
from tests.test_cifrado_total_migracion import base  # noqa: F401

Q = "2026-09"


def _filas(tabla, empresa_id):
    with sesion() as s:
        t = Base.metadata.tables[tabla]
        return s.execute(select(t).where(t.c.empresa_id == empresa_id)).all()


def _conteos(empresa_id) -> dict[str, int]:
    return {t.name: len(_filas(t.name, empresa_id)) for t in borrado.tablas_de_empresa()}


def _eventos(evento, **filtro):
    with sesion() as s:
        return [a.detalle for a in s.scalars(select(Auditoria).where(Auditoria.evento == evento).order_by(Auditoria.id))
                if all(a.detalle.get(k) == v for k, v in filtro.items())]


def _datos_propios(s, empresa_id, periodo=Q):
    """Un libro subido por la persona (origen rcv_csv) con campos 2.0 en su sobre, y un giro del SII."""
    libro, lineas = rcv.leer(COMPRAS.encode())
    carga.cargar(s, empresa_id, periodo, libro, lineas, origen="rcv_csv")
    for d in s.scalars(select(Documento).where(Documento.empresa_id == empresa_id, Documento.origen == "rcv_csv")):
        d.sellar(d.abrir() | {"estado_rcv": "registro", "iva_uso_comun": 7, "evento_receptor": "ACD"})
    registros_sii.guardar_giros(s, empresa_id, [{"folio": "77", "estado": "Pendiente", "saldo": 10}])


# ---------------------------------------------------------------- B3: inventario derivado y guardia

def test_guardia_toda_tabla_con_empresa_o_cuenta_esta_clasificada():
    """Si aparece una tabla con `empresa_id` o `usuario_id` que el borrado no sabe tratar, esta prueba falla: hay que
    clasificarla en app/miva/borrado.py (datos del SII, de la persona o con trato propio)."""
    assert borrado.sin_clasificar() == set()
    con_empresa = {t.name for t in Base.metadata.sorted_tables if "empresa_id" in t.c}
    assert {t.name for t in borrado.tablas_de_empresa()} == con_empresa and len(con_empresa) >= 16
    sii = {t.name for t in borrado.tablas_sii()}
    assert set(m2.TABLAS_2_0) | {"notificaciones_sii"} <= sii  # no solo las 8 de MODELOS_2_0
    assert not sii & (borrado.TABLAS_NO_SII | borrado.TABLAS_SII_TRATO_PROPIO)
    # las hijas antes que las madres
    orden = [t.name for t in borrado.tablas_de_empresa()]
    assert orden.index("asientos") < orden.index("documentos")
    assert orden.index("remuneraciones_mes") < orden.index("trabajadores")


def test_cada_alcance_tiene_su_aplicador():
    assert set(supresiones.cargar_aplicadores()) == supresiones.ALCANCES


# ---------------------------------------------------------------- 2B.1 borrar una empresa

def test_borrar_una_de_dos_empresas_deja_la_otra_intacta(cuenta, capsys):
    c, eid = cuenta
    _guardar_clave(c)
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    r = c.post("/api/empresas", json={"nombre": "Segunda SpA", "rut": "11.111.111-1"})
    assert r.status_code == 201, r.text
    otra = r.json()["id"]
    with sesion() as s:
        _datos_propios(s, otra)
    antes_otra = _conteos(otra)
    antes = _conteos(eid)
    assert antes["documentos"] and antes["asientos"] and antes["sincronizaciones_sii"] and antes["f29_declaraciones"]
    c.post(f"/api/empresas/{eid}/activar")
    capsys.readouterr()

    r = c.delete(f"/api/empresas/{eid}")
    assert r.status_code == 200, r.text
    assert r.json()["empresaActiva"] == otra  # la activa pasa a la que queda
    assert all(n == 0 for n in _conteos(eid).values()), _conteos(eid)
    assert _conteos(otra) == antes_otra
    with sesion() as s:
        assert s.get(Empresa, eid) is None and s.get(Empresa, otra) is not None
    [entrada] = _entradas(capsys.readouterr().out)
    assert entrada["alcance"] == "empresa" and entrada["empresa_id"] == eid and entrada["actor"] == "titular"
    [ev] = _eventos("empresa_borrada", empresa=eid)
    assert ev["filas"] > 1 and detalle_auditoria("empresa_borrada", **ev) == ev
    assert _eventos("supresion_registrada", tipo="empresa")
    assert c.delete(f"/api/empresas/{eid}").status_code == 404
    assert c.get("/api/empresa").json()["id"] == otra


def test_borrar_la_ultima_empresa_y_crear_otra_no_hereda_nada(cuenta):
    """Menor 13: SQLite reutiliza el número de la última fila borrada. La empresa nueva puede tomar ese número: no
    debe encontrar nada de la anterior."""
    c, eid = cuenta
    _guardar_clave(c)
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    assert c.delete(f"/api/empresas/{eid}").status_code == 200
    assert c.get("/api/empresa").status_code == 404  # sin empresa activa
    r = c.post("/api/empresas", json={"nombre": "Nueva SpA", "rut": "76.086.428-5"})
    nueva = r.json()["id"]
    conteos = _conteos(nueva)
    assert {k: v for k, v in conteos.items() if v} == {}, conteos
    assert c.get("/api/sii/estado").json()["documentos"] == 0


def test_no_se_borra_la_empresa_de_otra_cuenta(cuenta, cliente):
    c, eid = cuenta
    otro = type(c)(c.app, headers={"Origin": "http://testserver"})
    r = otro.post("/api/auth/register", json={
        "nombre": "Otra Persona", "email": f"o-{uuid.uuid4().hex[:6]}@example.com", "password": "clave-segura-3",
        "consentimiento": {"terminos": True}})
    assert r.status_code == 201
    assert otro.delete(f"/api/empresas/{eid}").status_code == 404
    with sesion() as s:
        assert s.get(Empresa, eid) is not None


# ---------------------------------------------------------------- 2B.2 desconectar

def test_borrar_la_clave_retira_la_verificacion_y_el_trabajo_no_usa_el_mandatario(cuenta, mandatario):  # noqa: F811
    """La prueba del plan (2B.2), invertida respecto de la conducta anterior: la verificación que dio la clave ya no
    sobrevive a borrar la clave."""
    c, eid = cuenta
    _guardar_clave(c)
    assert c.post("/api/sii/mandatario").status_code == 200
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    est = _estado(eid)
    assert sync.mandato_verificado(est) and est.mandato_fuente == "clave"
    r = c.delete("/api/empresa/sii", params={"empresa": eid})
    assert r.status_code == 200 and r.json()["verificacionRetirada"] is True
    est = _estado(eid)
    assert not sync.mandato_verificado(est) and est.mandatario_verificado is None
    assert est.mensaje_codigo == "por_verificar" and est.mandatario_avisado is not None
    sii = _sii()
    sync.sincronizar_empresa(eid, sii, periodos=[P])
    assert "mandatario" not in {v for v, *_ in sii.llamadas}
    [ev] = _eventos("sii_desconectado", empresa=eid)
    assert ev == {"empresa": eid, "quitado": "clave", "verificacion_retirada": True}


def test_la_verificacion_de_soporte_sobrevive_a_la_clave_pero_no_al_mandato(cuenta):
    c, eid = cuenta
    _guardar_clave(c)
    c.post("/api/sii/mandatario")
    with sesion() as s:  # como admin verificar-mandato
        est = sync.estado_de(s, eid, para_escribir=True)
        est.mandatario_verificado, est.verificado, est.titularidad = sync.ahora(), True, True
        est.mandato_fuente, est.mandato_bloqueado = "soporte", False
    assert c.delete("/api/empresa/sii", params={"empresa": eid}).json()["verificacionRetirada"] is False
    assert sync.mandato_verificado(_estado(eid))
    assert c.delete("/api/sii/mandatario", params={"empresa": eid}).status_code == 200
    est = _estado(eid)
    assert not sync.mandato_verificado(est) and est.mandatario_verificado is None and est.mandato_fuente is None
    assert est.estado == "sin_conectar" and est.solicitada is None
    assert _eventos("sii_desconectado", empresa=eid)[-1] == {"empresa": eid, "quitado": "mandato",
                                                             "verificacion_retirada": True}


def test_quitar_el_mandato_no_deshace_el_bloqueo_de_soporte(cuenta):
    c, eid = cuenta
    c.post("/api/sii/mandatario")
    with sesion() as s:
        sync.estado_de(s, eid, para_escribir=True).mandato_bloqueado = True
    assert c.delete("/api/sii/mandatario", params={"empresa": eid}).status_code == 200
    assert _estado(eid).mandato_bloqueado is True


def test_desconectar_durante_una_pasada_la_deja_sin_efecto(cuenta):
    """B2 desde la ruta: borrar la clave mientras la pasada baja libros sube la revisión y la pasada no escribe."""
    c, eid = cuenta
    _guardar_clave(c)

    class BorraLaClaveDuranteLaBajada(ConectorSimulado):
        def descargar(self, *a):
            if not self.llamadas:
                assert c.delete("/api/empresa/sii", params={"empresa": eid}).status_code == 200
            return super().descargar(*a)

    assert sync.sincronizar_empresa(eid, BorraLaClaveDuranteLaBajada(respuestas=_sii().respuestas),
                                    periodos=[P]) == "en_curso"
    assert _documentos(eid) == []
    est = _estado(eid)
    assert est.revision_mandato == 1 and est.en_curso_desde is None and est.estado == "sin_conectar"


@pytest.mark.parametrize("pedir", [
    lambda c, otra: c.delete("/api/empresa/sii", params={"empresa": otra}),
    lambda c, otra: c.delete("/api/sii/mandatario", params={"empresa": otra}),
    lambda c, otra: c.get("/api/sii/datos", params={"empresa": otra}),
    lambda c, otra: c.post("/api/sii/datos/borrar", json={"empresa": otra, "alcance": "todo"}),
])
def test_con_otra_empresa_activa_responde_409_y_no_toca_nada(cuenta, pedir):
    c, eid = cuenta
    _guardar_clave(c)
    otra = c.post("/api/empresas", json={"nombre": "Segunda SpA", "rut": "11.111.111-1"}).json()["id"]
    c.post(f"/api/empresas/{eid}/activar")
    assert pedir(c, otra).status_code == 409
    with sesion() as s:
        assert s.get(Empresa, eid).sii_clave_cifrada is not None


# ---------------------------------------------------------------- 2B.3 ingresos

def test_registro_y_login_dejan_el_evento_de_ingreso(cliente, monkeypatch):
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    correo = f"i-{uuid.uuid4().hex[:6]}@example.com"
    r = cliente.post("/api/auth/register", json={"nombre": "Ida Pérez", "email": correo, "password": "clave-segura-1",
                                                 "consentimiento": {"terminos": True}})
    uid = r.json()["user"]["id"]
    assert cliente.post("/api/auth/login", json={"email": correo, "password": "clave-segura-1"}).status_code == 200
    assert cliente.post("/api/auth/login", json={"email": correo, "password": "otra-cosa-1"}).status_code == 401
    assert _eventos("ingreso", usuario=uid) == [{"usuario": uid, "via": "registro_clave"},
                                                {"usuario": uid, "via": "clave"}]
    with pytest.raises(ValueError):
        cuentas.crear_sesion(uid, "puerta_trasera")


def test_cada_sitio_de_ingreso_pasa_su_via():
    """Los 6 sitios de app/rutas/miva.py llaman crear_sesion con una vía del catálogo, y ninguno sin vía."""
    import re
    from pathlib import Path

    from app.seguridad import VIAS_INGRESO
    fuente = Path(__file__).resolve().parents[1].joinpath("app", "rutas", "miva.py").read_text(encoding="utf-8")
    vias = re.findall(r"crear_sesion\(uid(?:, \"(\w+)\")?(?:, password_hash=\w+)?\)", fuente)
    assert sorted(vias) == sorted(VIAS_INGRESO)


# ---------------------------------------------------------------- 2B.4 eliminar la cuenta

def test_eliminar_la_cuenta_pide_la_contrasena_y_registra_la_supresion(cuenta, capsys):
    c, eid = cuenta
    _guardar_clave(c)
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    uid = c.get("/api/auth/yo").json()["user"]["id"]
    assert c.post("/api/cuenta/eliminar", json={"password": ""}).status_code == 401
    assert c.post("/api/cuenta/eliminar", json={"confirmar": "ELIMINAR"}).status_code == 401  # tiene contraseña
    assert c.post("/api/cuenta/eliminar", json={"password": "incorrecta-1"}).status_code == 401
    capsys.readouterr()
    assert c.post("/api/cuenta/eliminar", json={"password": "clave-segura-1"}).status_code == 200
    [entrada] = _entradas(capsys.readouterr().out)
    assert entrada["alcance"] == "cuenta" and entrada["usuario_id"] == uid
    with sesion() as s:
        assert s.get(Usuario, uid) is None
        assert s.scalar(select(SesionUsuario).where(SesionUsuario.usuario_id == uid)) is None
    assert all(n == 0 for n in _conteos(eid).values())
    assert _eventos("supresion_registrada", tipo="cuenta")


# ---------------------------------------------------------------- 2B.5 descargar

def test_descargar_mis_datos_del_sii_trae_todo_por_paginas(cuenta, monkeypatch):
    c, eid = cuenta
    _guardar_clave(c)
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    with sesion() as s:
        _datos_propios(s, eid)
    from app.rutas import datos_sii
    monkeypatch.setattr(datos_sii, "MAX_TAMANO_PAGINA", 2)  # varias páginas con pocos datos
    r = c.get("/api/sii/datos", params={"empresa": eid})
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert "attachment" in r.headers["content-disposition"]
    d = json.loads(r.content)
    assert d["empresa"]["id"] == eid and d["empresa"]["rut"] == "76.086.428-5"
    assert len(d["documentos"]) == _conteos(eid)["documentos"] >= 5
    assert {x["origen"] for x in d["documentos"]} == {"sii", "rcv_csv"}
    for t in borrado.tablas_sii():
        if t.name != "empresas_autorizadas_sii":
            assert len(d["registros_sii"][t.name]) == len(_filas(t.name, eid)), t.name
    assert d["registros_sii"]["giros_sii"] and d["registros_sii"]["f29_declaraciones"]
    assert d["conexion"]["estado"] == "ok"
    assert _eventos("datos_sii_descargados", empresa=eid)


# ---------------------------------------------------------------- B4 borrar mis datos del SII

def _preparar_purga(c, eid):
    _guardar_clave(c)
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    with sesion() as s:
        _datos_propios(s, eid)
    assert _filas("f29_declaraciones", eid) and _filas("giros_sii", eid)
    with sesion() as s:
        propios = list(s.scalars(select(Documento).where(Documento.empresa_id == eid, Documento.origen == "rcv_csv")))
        assert propios and all(d.iva_uso_comun == 7 for d in propios)
        return [d.id for d in propios]


def _asientos_de(eid):
    with sesion() as s:
        return list(s.scalars(select(Asiento).where(Asiento.empresa_id == eid)))


@pytest.mark.parametrize("alcance", ["todo", "solo_sii"])
def test_borrar_mis_datos_del_sii_con_el_alcance_elegido(cuenta, capsys, alcance):
    c, eid = cuenta
    propios = _preparar_purga(c, eid)
    capsys.readouterr()
    r = c.post("/api/sii/datos/borrar", json={"empresa": eid, "alcance": alcance})
    assert r.status_code == 200, r.text
    assert r.json()["alcance"] == alcance and r.json()["siiConectado"] is False
    for t in borrado.tablas_sii():
        assert _filas(t.name, eid) == [], t.name
    with sesion() as s:
        docs = list(s.scalars(select(Documento).where(Documento.empresa_id == eid)))
        assert sorted(d.id for d in docs) == sorted(propios)  # solo queda lo que subió la persona
        con_2_0 = [d for d in docs if any(d.abrir().get(k) is not None for k in registros_sii.CAMPOS_DOCUMENTO_2_0)]
        e = s.get(Empresa, eid)
        assert e is not None and e.sii_clave_cifrada is None
    # opción A vacía los campos 2.0 de lo que queda; opción B no lo toca
    assert (con_2_0 == []) if alcance == "todo" else (len(con_2_0) == len(propios))
    # asientos rehechos: solo los de los documentos que quedan
    asientos = [a for a in _asientos_de(eid) if a.documento_id is not None]
    assert sorted(a.documento_id for a in asientos) == sorted(propios)
    est = _estado(eid)
    assert est.estado == "sin_conectar" and est.huellas == {} and est.situacion is None and est.documentos == 0
    assert est.revision_mandato >= 1 and not sync.mandato_verificado(est)
    [entrada] = _entradas(capsys.readouterr().out)
    assert entrada["alcance"] == supresiones.ALCANCES_DATOS_SII[alcance] and entrada["empresa_id"] == eid
    [ev] = _eventos("datos_sii_purgados", empresa=eid)
    assert ev["estado"] == supresiones.ALCANCES_DATOS_SII[alcance] and ev["filas"] > 0
    assert detalle_auditoria("datos_sii_purgados", **ev) == ev
    assert c.get("/api/cierre/actual", params={"periodo": P}).status_code == 200


@pytest.mark.parametrize("cuerpo", [{}, {"alcance": "todo"}, {"alcance": "otro"}, {"alcance": None}, {"alcance": ""}])
def test_borrar_mis_datos_del_sii_sin_alcance_valido_es_422(cuenta, cuerpo):
    c, eid = cuenta
    _guardar_clave(c)
    cuerpo = {**cuerpo} if cuerpo == {"alcance": "todo"} else {"empresa": eid, **cuerpo}
    assert c.post("/api/sii/datos/borrar", json=cuerpo).status_code == 422
    with sesion() as s:
        assert s.get(Empresa, eid).sii_clave_cifrada is not None


def test_purga_durante_una_pasada_no_deja_que_vuelva_lo_borrado(cuenta):
    c, eid = cuenta
    _guardar_clave(c)
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"

    class PurgaDuranteLaBajada(ConectorSimulado):
        def descargar(self, *a):
            if not self.llamadas:
                assert c.post("/api/sii/datos/borrar", json={"empresa": eid, "alcance": "todo"}).status_code == 200
            return super().descargar(*a)

    otro = {k: v.replace(b"Proveedor Ltda", b"Proveedor Dos") if isinstance(v, bytes) else v
            for k, v in _sii().respuestas.items()}
    assert sync.sincronizar_empresa(eid, PurgaDuranteLaBajada(respuestas=otro), periodos=[P]) == "en_curso"
    assert _documentos(eid) == [] and _filas("f29_declaraciones", eid) == []


# ---------------------------------------------------------------- 2B.6 copiar, borrar, restaurar y rehacer

def test_restaurar_y_rehacer_vuelve_a_aplicar_empresa_y_datos_del_sii(al_dia, tmp_path, capsys):  # noqa: F811
    from app import admin
    b = al_dia
    with sesion() as s:
        uid, e1 = _cuenta(s)
        e2 = Empresa(usuario_id=uid, rut_hash=cifrador().indice("11.111.111-1", "rut"))
        e2.sellar({"nombre": "Otra Pyme", "rut": "11111111-1"})
        s.add(e2)
        s.flush()
        e2 = e2.id
        libro, lineas = rcv.leer(COMPRAS.encode())
        carga.cargar(s, e1, P, libro, lineas, origen="sii")
        _datos_propios(s, e1)
        _datos_propios(s, e2)
    copia = tmp_path / "copia.db"
    _copiar(b, copia)
    capsys.readouterr()
    with sesion() as s:
        borrado.purgar_datos_sii(s, e1, "todo")
    with sesion() as s:
        borrado.borrar_empresa(s, e2)
    entradas = _entradas(capsys.readouterr().out)
    assert [x["alcance"] for x in entradas] == ["datos_sii_todo", "empresa"]
    exportado = tmp_path / "supresiones.json"
    exportado.write_text("\n".join(json.dumps(x) for x in entradas), encoding="utf-8")
    _restaurar(b, copia)
    with sesion() as s:
        assert s.get(Empresa, e2) is not None
        assert s.scalar(select(Documento.id).where(Documento.empresa_id == e1, Documento.origen == "sii"))

    admin.main(["rehacer-supresiones", "--archivo", str(exportado), "--desde", ANTES])
    salida = capsys.readouterr().out
    assert "aplicadas: 2" in salida and "terminó bien" in salida
    with sesion() as s:
        assert s.get(Empresa, e2) is None and s.get(Empresa, e1) is not None
        docs = list(s.scalars(select(Documento).where(Documento.empresa_id == e1)))
        assert docs and {d.origen for d in docs} == {"rcv_csv"}
        assert all(d.abrir().get("iva_uso_comun") is None for d in docs)
        assert s.scalar(select(m2.GiroSii.id).where(m2.GiroSii.empresa_id == e1)) is None
    assert [d["estado"] for d in _eventos("supresion_rehecha")][-2:] == ["datos_sii_todo", "empresa"]
