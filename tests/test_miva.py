"""Mi IVA: cuentas, empresas, carga del RCV, cierre, libros, clave del SII y supresión."""

import os
import uuid

import pytest
from sqlalchemy import select, text

from app import claves_sii, sobre
from app.db import sesion
from app.miva import cuentas, rcv
from app.modelos import Consentimiento, Documento, Empresa, Usuario
from tests.ayuda_sms import con_sms  # noqa: E402

VENTAS = ("Nro;Tipo Doc;Tipo Venta;Rut cliente;Razon Social;Folio;Fecha Docto;Fecha Recepcion;Fecha Acuse Recibo;"
          "Fecha Reclamo;Monto Exento;Monto Neto;Monto IVA;Monto total\n"
          "1;33;Del Giro;76086428-5;Cliente Uno SpA;101;03/10/2026;03/10/2026;;;0;1000000;190000;1190000\n"
          "2;33;Del Giro;76086428-5;=CMD Malicioso;102;10/10/2026;10/10/2026;;;0;500000;95000;595000\n"
          "3;61;Del Giro;76086428-5;Cliente Uno SpA;5;15/10/2026;15/10/2026;;;0;100000;19000;119000\n")
COMPRAS = ("Nro;Tipo Doc;Tipo Compra;RUT Proveedor;Razon Social;Folio;Fecha Docto;Fecha Recepcion;Fecha Acuse;"
           "Monto Exento;Monto Neto;Monto IVA Recuperable;Monto Iva No Recuperable;Codigo IVA No Rec.;Monto Total\n"
           "1;33;Del Giro;11111111-1;Proveedor Ltda;900;05/10/2026;05/10/2026;;0;2000000;380000;0;;2380000\n")


@pytest.fixture(autouse=True)
def sin_limites():
    """El límite de registros por IP funciona (todas las pruebas vienen de la misma IP): se reinicia entre pruebas."""
    from app.rutas import miva as rutas_miva
    rutas_miva._limite_registro._marcas.clear()
    rutas_miva._limite_login._marcas.clear()


@pytest.fixture()
def miva(cliente, monkeypatch):
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)  # pruebas rápidas
    email = f"ana-{uuid.uuid4().hex[:6]}@example.com"
    r = cliente.post("/api/auth/register", json={"nombre": "Ana Pérez", "email": email, "password": "clave-segura-1",
                                                 "telefono": "+56 9 1111 2222",
                                                 "consentimiento": {"terminos": True, "whatsapp": False}})
    assert r.status_code == 201, r.text
    cliente.email = email
    return cliente


def test_registro_cifrado_y_consentimientos(miva):
    with sesion() as s:
        u = s.scalars(select(Usuario).order_by(Usuario.id.desc())).first()
        # un sobre v2 (solo letras, números, «-», «_» y «.»: no cabe un correo ni un nombre con espacios)
        assert sobre.FORMATO_SOBRE.fullmatch(u.datos_cifrados) and "@" not in u.datos_cifrados
        assert u.abrir()["nombre"] == "Ana Pérez" and u.abrir()["email"] == miva.email
        assert cuentas.verificar_password("clave-segura-1", u.password_hash)  # la contraseña va dentro del sobre
        columnas = set(s.execute(text("SELECT * FROM usuarios WHERE id = :u"), {"u": u.id}).mappings().one())
        assert "password_hash" not in columnas and "rol" not in columnas
        tipos = {c.tipo: c.otorgado for c in s.scalars(select(Consentimiento).where(Consentimiento.titular_hash == u.email_hash))}
    assert tipos == {"terminos_miva": True, "whatsapp_miva": False}
    assert miva.get("/api/auth/yo").json()["user"]["nombre"] == "Ana Pérez"


def test_registro_exige_terminos(cliente):
    r = cliente.post("/api/auth/register", json={"nombre": "X", "email": "x@example.com", "password": "12345678"})
    assert r.status_code == 422


def test_login_y_bloqueo(cliente, monkeypatch):
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    email = f"b-{uuid.uuid4().hex[:6]}@example.com"
    cliente.post("/api/auth/register", json={"nombre": "Beto", "email": email, "password": "clave-segura-1",
                                             "consentimiento": {"terminos": True}})
    cliente.cookies.clear()
    assert cliente.get("/api/auth/yo").status_code == 401
    for _ in range(cuentas.MAX_INTENTOS):
        assert cliente.post("/api/auth/login", json={"email": email, "password": "mala"}).status_code == 401
    # bloqueada aunque ahora la clave sea correcta
    assert cliente.post("/api/auth/login", json={"email": email, "password": "clave-segura-1"}).status_code == 429


def test_flujo_completo(miva):
    assert miva.get("/api/empresa").status_code == 404
    assert miva.post("/api/empresas", json={"nombre": "Mi Pyme", "rut": "76.086.428-4"}).status_code == 422
    r = miva.post("/api/empresas", json={"nombre": "Mi Pyme SpA", "rut": "76.086.428-5"})
    assert r.status_code == 201 and r.json()["rut"] == "76.086.428-5"
    assert miva.put("/api/empresa", json={"tasaPpm": 1.5}).json()["tasaPpm"] == 1.5

    r = miva.post("/api/rcv?periodo=2026-10", files={"archivo": ("ventas.csv", VENTAS.encode("latin-1"), "text/csv")})
    assert r.status_code == 200, r.text
    assert r.json()["libro"] == "ventas" and r.json()["documentos"] == 3
    r = miva.post("/api/rcv?periodo=2026-10", files={"archivo": ("compras.csv", COMPRAS.encode(), "text/csv")})
    assert r.json()["libro"] == "compras"

    c = miva.get("/api/cierre/actual?periodo=2026-10").json()
    # débito: 190.000 + 95.000 − 19.000 (nota de crédito) = 266.000; crédito 380.000 -> remanente 114.000
    assert c["debitoFiscal"] == 266_000 and c["creditoFiscal"] == 380_000
    assert c["ivaAPagar"] == 0 and c["creditoArrastrable"] == 114_000
    assert c["ppm"] == round((1_000_000 + 500_000 - 100_000) * 0.015)  # 21.000
    assert c["totalAPagar"] == c["ppm"]

    # el remanente pasa al mes siguiente, reajustado (art. 27 DL 825; antes 114.000 sin reajuste):
    # 114.000 / UTM 2026-11 (72.440) = 1,57 UTM; 1,57 × UTM 2026-12 (72.802) = 114.299,14 → 114.299
    nov = miva.get("/api/cierre/actual?periodo=2026-11").json()
    assert nov["remanenteAnterior"] == 114_299 and nov["creditoArrastrable"] == 114_299

    # volver a subir el mismo período reemplaza, no duplica
    miva.post("/api/rcv?periodo=2026-10", files={"archivo": ("ventas.csv", VENTAS.encode(), "text/csv")})
    assert miva.get("/api/cierre/actual?periodo=2026-10").json()["documentos"] == 4

    libro = miva.get("/api/libros/ventas?periodo=2026-10")
    assert libro.status_code == 200 and "attachment" in libro.headers["content-disposition"]
    assert "'=CMD Malicioso" in libro.text and "Cliente Uno SpA" in libro.text
    empresa_id = miva.get("/api/empresa").json()["id"]
    with sesion() as s:
        documentos = list(s.scalars(select(Documento).where(Documento.empresa_id == empresa_id)))
        assert len(documentos) == 4
        # la contraparte va dentro del sobre del documento, junto con todo lo demás: se lee por sus campos
        assert {d.razon_social for d in documentos} == {"Cliente Uno SpA", "=CMD Malicioso", "Proveedor Ltda"}
        assert {d.rut for d in documentos} == {"76086428-5", "11111111-1"}
        filas = s.execute(text("SELECT * FROM documentos WHERE empresa_id = :e"), {"e": empresa_id}).mappings().all()
    # en la base no queda nada legible: ni contraparte, ni folio, ni montos, ni período, ni libro
    assert set(filas[0]) == {"id", "empresa_id", "origen", "sello", "version", "particion_hash", "datos_cifrados"}
    crudo = repr([dict(f) for f in filas])
    for marca in ("Cliente", "Proveedor", "Malicioso", "76086428", "11111111", "1190000", "380000", "2026-10",
                  "ventas", "compras"):
        assert marca not in crudo
    assert all(f["datos_cifrados"].startswith("v2.") and f["origen"] == "rcv_csv" for f in filas)


def test_clave_sii_cifrada_aparte(miva):
    miva.post("/api/empresas", json={"nombre": "Pyme Clave", "rut": "11.111.111-1"})
    assert con_sms(miva).put("/api/empresa/sii", json={"rutSii": "11.111.111-1", "claveSii": "MiClave123"}).json()["siiConectado"]
    with sesion() as s:
        e = s.scalars(select(Empresa).order_by(Empresa.id.desc())).first()
        assert "MiClave123" not in e.sii_clave_cifrada
        assert claves_sii.descifrar(e.sii_clave_cifrada, e.id, "clave") == "MiClave123"
        with pytest.raises(Exception):
            claves_sii.descifrar(e.sii_clave_cifrada, e.id + 1, "clave")  # atada a su empresa
    assert miva.get("/api/empresa").json()["siiConectado"] is True
    # «Actualizar ahora» deja la empresa en cola para el Job (la web no puede descifrar la clave)
    r = miva.post("/api/sii/sincronizar")
    assert r.status_code == 202 and r.json()["estado"] == "pendiente"


def test_otro_usuario_no_ve_mis_datos(miva, monkeypatch):
    miva.post("/api/empresas", json={"nombre": "Privada", "rut": "22.222.222-2"})
    empresa_id = miva.get("/api/empresa").json()["id"]
    from fastapi.testclient import TestClient

    from app.main import app
    otro = TestClient(app, headers={"Origin": "http://testserver"})
    otro.post("/api/auth/register", json={"nombre": "Otro", "email": f"o-{uuid.uuid4().hex[:6]}@example.com",
                                          "password": "clave-segura-2", "consentimiento": {"terminos": True}})
    assert otro.post(f"/api/empresas/{empresa_id}/activar").status_code == 404
    assert otro.get("/api/libros/ventas?periodo=2026-10").status_code == 404


def test_rcv_invalido(miva):
    miva.post("/api/empresas", json={"nombre": "X", "rut": "33.333.333-3"})
    r = miva.post("/api/rcv?periodo=2026-10", files={"archivo": ("x.csv", b"hola;mundo\n1;2\n", "text/csv")})
    assert r.status_code == 422
    with pytest.raises(rcv.RCVInvalido):
        rcv.leer(b"")


def test_eliminar_cuenta(miva):
    miva.post("/api/empresas", json={"nombre": "Borrar", "rut": "44.444.444-4"})
    assert miva.post("/api/cuenta/eliminar", json={"password": "mala"}).status_code == 401
    assert miva.post("/api/cuenta/eliminar", json={"password": "clave-segura-1"}).status_code == 200
    assert miva.get("/api/auth/yo").status_code == 401


def test_pagina_mi_iva(cliente):
    html = cliente.get("/mi-iva").text
    assert "Datos de tu empresa" in html and 'id="ae-rut"' in html and 'id="e-rut"' in html
    assert "Pro Pyme General" in html


def _registro_con_empresa(email: str, rut_empresa: str) -> dict:
    return {"nombre": "Juan Soto", "email": email, "password": "clave-segura-1",
            "consentimiento": {"terminos": True},
            "empresa": {"nombre": "Panadería Los Aromos SpA", "rut": rut_empresa, "giro": "venta de pan",
                        "regimen": "propyme_general", "comuna": "Providencia"}}


def test_registro_con_empresa_en_un_paso(cliente, monkeypatch):
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    r = cliente.post("/api/auth/register", json=_registro_con_empresa(f"j-{uuid.uuid4().hex[:6]}@example.com", "76.086.428-5"))
    assert r.status_code == 201, r.text
    emp = r.json()["empresa"]
    assert emp["nombre"] == "Panadería Los Aromos SpA" and emp["rut"] == "76.086.428-5" and emp["activa"]
    assert emp["regimen"] == "propyme_general" and emp["giro"] == "venta de pan" and emp["comuna"] == "Providencia"
    # queda activa y lista para el panel, sin pasar por «Registra tu empresa»
    assert cliente.get("/api/empresa").json()["id"] == emp["id"]
    with sesion() as s:
        e = s.get(Empresa, emp["id"])
        assert "Aromos" not in e.datos_cifrados and "Providencia" not in e.datos_cifrados  # cifrado


def test_registro_con_rut_malo_no_crea_nada(cliente, monkeypatch):
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    email = f"m-{uuid.uuid4().hex[:6]}@example.com"
    r = cliente.post("/api/auth/register", json=_registro_con_empresa(email, "76.086.428-1"))
    assert r.status_code == 422 and "RUT" in r.json()["error"]
    # no quedó una cuenta a medias: con el RUT corregido se puede registrar el mismo correo
    r = cliente.post("/api/auth/register", json=_registro_con_empresa(email, "76.086.428-5"))
    assert r.status_code == 201, r.text


@pytest.mark.parametrize("cambio", [
    {"nombre": "c1"}, {"telefono": "123"},
    {"empresa": {"nombre": "123", "rut": "76.086.428-5"}},
    {"empresa": {"nombre": "X SpA", "rut": "78988848uu"}},
    {"empresa": {"nombre": "X SpA", "rut": "76.086.428-5", "comuna": "12345"}},
])
def test_registro_rechaza_datos_malos(cliente, monkeypatch, cambio):
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    datos = {**_registro_con_empresa(f"x-{uuid.uuid4().hex[:6]}@example.com", "76.086.428-5"), **cambio}
    assert cliente.post("/api/auth/register", json=datos).status_code == 422


def test_regimen_fuera_de_lista(miva):
    r = miva.post("/api/empresas", json={"nombre": "X SpA", "rut": "76.086.428-5", "regimen": "inventado"})
    assert r.status_code == 422


# ---------------------------------------------------------------- cifrado total: sesiones, huellas, auditoría, SII

def test_sesion_con_huella_con_llave_y_el_sha256_de_un_token_no_abre(miva):
    """Corrección H09: de la sesión se guarda HMAC(llave de huellas, «sesion|token»). La forma antigua (SHA-256 sin
    llave) no se acepta ni por un día: una fila fabricada o heredada con ese valor no abre sesión."""
    import hashlib
    from datetime import datetime, timedelta, timezone

    from fastapi.testclient import TestClient

    from app.cifrado import cifrador
    from app.main import app
    from app.modelos import SesionUsuario
    token = miva.cookies.get(cuentas.COOKIE)
    uid = miva.get("/api/auth/yo").json()["user"]["id"]
    with sesion() as s:
        fila, = s.scalars(select(SesionUsuario).where(SesionUsuario.usuario_id == uid))
        assert fila.token_hash == cifrador().indice(token, "sesion") == cuentas.huella_sesion(token)
        assert fila.token_hash != hashlib.sha256(token.encode()).hexdigest()
        # sesión «antigua» o fabricada por quien puede escribir en la base pero no tiene la llave de huellas
        conocido = "token-conocido-por-el-atacante"
        ahora = datetime.now(timezone.utc)
        s.add(SesionUsuario(token_hash=hashlib.sha256(conocido.encode()).hexdigest(), usuario_id=uid,
                            creada=ahora, vence=ahora + timedelta(days=30)))
    for cabeceras in ({"Authorization": f"Bearer {conocido}"}, {"Cookie": f"{cuentas.COOKIE}={conocido}"}):
        otro = TestClient(app, headers={"Origin": "http://testserver", **cabeceras})
        assert otro.get("/api/auth/yo").status_code == 401
        assert otro.get("/api/empresas").status_code == 401
    # la sesión verdadera sirve por cookie y como portador, y salir la borra (por su huella nueva)
    portador = TestClient(app, headers={"Origin": "http://testserver", "Authorization": f"Bearer {token}"})
    assert portador.get("/api/auth/yo").json()["user"]["id"] == uid
    assert miva.post("/api/auth/salir").status_code == 200
    assert portador.get("/api/auth/yo").status_code == 401
    with sesion() as s:
        assert [f.token_hash for f in s.scalars(select(SesionUsuario).where(SesionUsuario.usuario_id == uid))] == [
            hashlib.sha256(conocido.encode()).hexdigest()]  # queda solo la fila inútil
        s.execute(text("DELETE FROM sesiones WHERE usuario_id = :u"), {"u": uid})


def test_huellas_de_ip_con_contexto_por_tabla(miva, monkeypatch):
    """Corrección H22: la misma IP da huellas distintas en `consentimientos` y en `codigos_acceso`, y ninguna es la
    antigua (contexto «ip»), que compartían todas las tablas."""
    import dataclasses

    from app.cifrado import cifrador
    from app.modelos import CodigoAcceso
    from app.rutas import miva as rutas_miva
    c = cifrador()
    ip = "testclient"  # la IP que ve la aplicación en las pruebas
    with sesion() as s:
        u = s.scalars(select(Usuario).order_by(Usuario.id.desc())).first()
        huellas = {x.ip_hash for x in s.scalars(select(Consentimiento).where(Consentimiento.titular_hash == u.email_hash))}
    assert huellas == {c.indice(ip, "ip.consentimientos")}
    monkeypatch.setattr(rutas_miva, "config", dataclasses.replace(rutas_miva.config, acceso_correo=True, acceso_celular=True))
    rutas_miva._limite_codigo._marcas.clear()
    correo, celular = f"ip-{uuid.uuid4().hex[:8]}@example.com", f"+569{uuid.uuid4().int % 10**8:08d}"
    assert miva.post("/api/auth/codigo-correo", json={"email": correo}).status_code == 200
    assert miva.post("/api/auth/codigo", json={"telefono": celular}).status_code == 200
    with sesion() as s:
        for huella in (c.indice(correo, "email"), c.indice(celular[1:], "telefono")):
            fila, = s.scalars(select(CodigoAcceso).where(CodigoAcceso.telefono_hash == huella))
            assert fila.ip_hash == c.indice(ip, "ip.codigos")
    assert len({c.indice(ip, "ip"), c.indice(ip, "ip.codigos"), c.indice(ip, "ip.consentimientos")}) == 3


def test_auditoria_de_mi_iva_solo_con_claves_del_catalogo(miva):
    """Cada evento de auditoría de estas rutas pasa por seguridad.detalle_auditoria: solo números internos."""
    from app import seguridad
    from app.modelos import Auditoria
    with sesion() as s:
        desde = s.scalar(select(Auditoria.id).order_by(Auditoria.id.desc()).limit(1)) or 0
    miva.post("/api/empresas", json={"nombre": "Auditada SpA", "rut": "76.086.428-5"})
    eid = miva.get("/api/empresa").json()["id"]
    assert con_sms(miva).put("/api/empresa/sii", json={"rutSii": "11.111.111-1", "claveSii": "MiClave123"}).status_code == 200
    assert miva.post("/api/sii/mandatario").status_code == 200
    assert miva.delete("/api/sii/mandatario", params={"empresa": eid}).status_code == 200
    assert miva.delete("/api/empresa/sii", params={"empresa": eid}).status_code == 200
    assert miva.post("/api/cuenta/eliminar", json={"password": "clave-segura-1"}).status_code == 200
    with sesion() as s:
        eventos = [(a.evento, a.detalle) for a in s.scalars(select(Auditoria).where(Auditoria.id > desde).order_by(Auditoria.id))
                   if a.actor == "titular"]
    uid = eventos[0][1].get("usuario")
    assert isinstance(uid, int)
    # base de datos 2.0: antes de la clave, la verificación por SMS (solo el número interno de la cuenta)
    assert eventos == [("sms_clave_sii_enviado", {"usuario": uid}), ("sms_clave_sii_verificado", {"usuario": uid}),
                       ("clave_sii_guardada", {"empresa": eid}), ("sii_mandatario_avisado", {"empresa": eid}),
                       # lote 2B.2: desconectar deja un solo evento con qué se quitó y si se retiró la verificación
                       ("sii_desconectado", {"empresa": eid, "quitado": "mandato", "verificacion_retirada": False}),
                       ("sii_desconectado", {"empresa": eid, "quitado": "clave", "verificacion_retirada": False}),
                       # lote 2B.6: la supresión de la cuenta queda auditada con su huella (sin datos)
                       ("supresion_registrada", {"tipo": "cuenta", "huella": eventos[-2][1].get("huella")}),
                       ("eliminar_cuenta", {"empresas": 1})]
    for evento, detalle in eventos:
        assert seguridad.detalle_auditoria(evento, **detalle) == detalle
    with pytest.raises(ValueError):
        seguridad.detalle_auditoria("eliminar_cuenta", periodo="2026-10")


def _sentencias():
    """Registra las sentencias SQL que se ejecutan mientras dura el bloque."""
    from contextlib import contextmanager

    from sqlalchemy import event

    from app.db import motor

    @contextmanager
    def ver():
        vistas = []

        def antes(conexion, cursor, sentencia, parametros, contexto, muchos):
            vistas.append(" ".join(sentencia.split()))

        event.listen(motor(), "before_cursor_execute", antes)
        try:
            yield vistas
        finally:
            event.remove(motor(), "before_cursor_execute", antes)

    return ver()


def test_estado_del_sii_se_lee_sin_bloqueo_y_la_subida_cambia_solo_su_huella(miva):
    """Corrección H24: GET /api/sii/estado no reserva la escritura ni escribe. La subida manual sí toma la fila para
    escribir y quita del sobre del estado la huella del libro que reemplazó, sin tocar las demás."""
    from app.miva import sincronizar_sii as sync_sii
    miva.post("/api/empresas", json={"nombre": "Con Estado SpA", "rut": "76.086.428-5"})
    eid = miva.get("/api/empresa").json()["id"]
    assert miva.get("/api/sii/estado").json()["estado"] == "sin_conectar"  # la primera lectura crea la fila
    with sesion() as s:
        est = sync_sii.estado_de(s, eid, para_escribir=True)
        est.huellas = {"2026-10:ventas": "a" * 64, "2026-10:compras": "b" * 64, "2026-09:ventas": "c" * 64}
        est.documentos, est.alertas = 7, {"pendientes": 2}
        est.situacion = {"actualizada": "2026-11-01", "f29": [{"periodo": "2026-09", "estado": "vencido"}], "dj": [], "avisos": []}
    with _sentencias() as vistas:
        d = miva.get("/api/sii/estado").json()
    assert d["documentos"] == 7 and d["alertas"] == {"pendientes": 2} and d["situacion"]["vencidos"] == ["2026-09"]
    assert d["mensaje"] is None and d["conectado"] is False
    assert not [v for v in vistas if v.startswith(("UPDATE", "INSERT", "DELETE", "BEGIN IMMEDIATE")) or "FOR UPDATE" in v], vistas
    with sesion() as s:
        fila = s.execute(text("SELECT * FROM sincronizaciones_sii WHERE empresa_id = :e"), {"e": eid}).mappings().one()
    # nada del contenido queda legible en la fila: ni huellas, ni conteo, ni alertas, ni situación, ni texto
    assert not {"mensaje", "documentos", "huellas", "alertas", "situacion"} & set(fila)
    assert sobre.FORMATO_SOBRE.fullmatch(fila["datos_cifrados"]) and fila["version"] == 2 and fila["mensaje_codigo"] is None

    with _sentencias() as vistas:
        assert miva.post("/api/rcv?periodo=2026-10", files={"archivo": ("v.csv", VENTAS.encode(), "text/csv")}).status_code == 200
    # la fila de estado se toma para escribir: FOR UPDATE en PostgreSQL; en SQLite, la reserva que hace sus veces
    from app.db import motor
    marca = "BEGIN IMMEDIATE" if motor().dialect.name == "sqlite" else "FOR UPDATE"
    assert any(marca in v and ("sincronizaciones_sii" in v or marca == "BEGIN IMMEDIATE") for v in vistas), vistas
    with sesion() as s:
        est = sync_sii.estado_de(s, eid)
        assert est.huellas == {"2026-10:compras": "b" * 64, "2026-09:ventas": "c" * 64}
        assert est.documentos == 7 and est.version == 3
    # otro libro que no estaba en las huellas: también se guarda la revisión de su carga manual
    assert miva.post("/api/rcv?periodo=2026-08", files={"archivo": ("v.csv", VENTAS.encode(), "text/csv")}).status_code == 200
    with sesion() as s:
        assert sync_sii.estado_de(s, eid).version == 4
    # «Actualizar ahora» sin conexión: 409; con mandato avisado: queda en cola con el mensaje del catálogo
    assert miva.post("/api/sii/sincronizar").status_code == 409
    r = miva.post("/api/sii/mandatario").json()
    assert r["estado"] == "pendiente" and r["mensaje"] == sync_sii.MENSAJES["por_verificar"]
    with sesion() as s:
        est = sync_sii.estado_de(s, eid)
        assert est.mensaje_codigo == "por_verificar" and est.version == 4  # solo columnas en claro: la versión no sube
        assert est.huellas == {"2026-10:compras": "b" * 64, "2026-09:ventas": "c" * 64}
    # la marca en claro de «mandato verificado» sola no basta (alguien podría escribirla directo en la base): el
    # mensaje sigue siendo «por verificar» hasta que la marca de adentro del sobre también lo diga
    from datetime import datetime, timezone
    with sesion() as s:
        sync_sii.estado_de(s, eid, para_escribir=True).mandatario_verificado = datetime.now(timezone.utc)
    assert miva.post("/api/sii/mandatario").json()["mensaje"] == sync_sii.MENSAJES["por_verificar"]
    with sesion() as s:
        est = sync_sii.estado_de(s, eid, para_escribir=True)
        est.verificado, est.titularidad = True, True
    r = miva.post("/api/sii/mandatario").json()
    assert r["mensaje"] == sync_sii.MENSAJES["pendiente"] and r["estado"] == "pendiente" and r["via"] == "mandatario"


def test_libro_csv_neutraliza_formulas_en_folio_rut_y_razon_social(miva):
    """j.4 y defecto 15: toda celda de texto que una planilla leería como fórmula sale con apóstrofo; lo demás,
    igual que siempre (orden por fecha y folio, montos, fecha en formato chileno)."""
    import csv
    import io
    from datetime import date

    from app.miva import carga
    from app.miva.rcv import Linea
    miva.post("/api/empresas", json={"nombre": "Con Fórmulas SpA", "rut": "76.086.428-5"})
    eid = miva.get("/api/empresa").json()["id"]
    lineas = [  # como podrían llegar desde el SII: se cargan sin pasar por el lector, que recorta los espacios
        Linea(33, "=2+3", date(2026, 10, 20), "11111111-1", "Proveedor Normal Ltda", 0, 1000, 190, 1190),
        Linea(33, "77", date(2026, 10, 5), "@SUM(A1)", "  +cmd|' /C calc'!A0", 0, 2000, 380, 2380),
        Linea(33, "-9", date(2026, 10, 5), "22222222-2", "\tTabulado SA", 500, 3000, 570, 4070),
        Linea(61, "8", None, "33333333-3", "Sin Fecha y Cía.", 0, -100, -19, -119),
    ]
    with sesion() as s:
        assert carga.cargar(s, eid, "2026-10", "compras", lineas, origen="sii") == 4
    r = miva.get("/api/libros/compras?periodo=2026-10")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store" and r.text.startswith("\ufeff")
    leido = list(csv.reader(io.StringIO(r.text.lstrip("\ufeff")), delimiter=";"))
    assert leido[0] == ["Tipo Doc", "Folio", "Fecha", "RUT Proveedor", "Razon Social", "Monto Exento", "Monto Neto",
                        "Monto IVA", "Monto Total"]
    assert leido[1:] == [
        ["61", "8", "", "33333333-3", "Sin Fecha y Cía.", "0", "-100", "-19", "-119"],          # sin fecha: primero
        ["33", "'-9", "05/10/2026", "22222222-2", "'\tTabulado SA", "500", "3000", "570", "4070"],
        ["33", "77", "05/10/2026", "'@SUM(A1)", "'  +cmd|' /C calc'!A0", "0", "2000", "380", "2380"],
        ["33", "'=2+3", "20/10/2026", "11111111-1", "Proveedor Normal Ltda", "0", "1000", "190", "1190"],
    ]
    assert not [celda for fila in leido[1:] for celda in (fila[1], fila[3], fila[4])
                if celda[:1] in ("\t", "\r", "\n") or celda.lstrip(" \t\r\n")[:1] in ("=", "+", "-", "@")]
    assert miva.get("/api/libros/ventas?periodo=2026-10").text.count("\n") == 1  # solo la cabecera: no mezcla libros
    assert miva.get("/api/libros/compras?periodo=2026-09").text.count("\n") == 1  # ni períodos
    # y por la subida: el mismo contenido que entrega el lector sale neutralizado igual
    cabecera = ("Tipo Doc;Folio;Fecha Docto;RUT Cliente;Razon Social;Monto Exento;Monto Neto;Monto IVA;Monto Total\n")
    archivo = cabecera + "33;+55;07/10/2026;-1+1;=HYPERLINK(1);0;100;19;119\n"
    assert miva.post("/api/rcv?periodo=2026-10", files={"archivo": ("v.csv", archivo.encode(), "text/csv")}).status_code == 200
    fila = list(csv.reader(io.StringIO(miva.get("/api/libros/ventas?periodo=2026-10").text), delimiter=";"))[1]
    assert fila == ["33", "'+55", "07/10/2026", "'-1+1", "'=HYPERLINK(1)", "0", "100", "19", "119"]


def test_clasificar_no_toca_documentos_de_otra_empresa(miva):
    from fastapi.testclient import TestClient

    from app.main import app
    miva.post("/api/empresas", json={"nombre": "Dueña SpA", "rut": "76.086.428-5"})
    miva.post("/api/rcv?periodo=2026-10", files={"archivo": ("c.csv", COMPRAS.encode(), "text/csv")})
    eid = miva.get("/api/empresa").json()["id"]
    with sesion() as s:
        doc, = s.scalars(select(Documento).where(Documento.empresa_id == eid))
        doc_id, cuenta_antes = doc.id, doc.cuenta_codigo
    otro = TestClient(app, headers={"Origin": "http://testserver"})
    otro.post("/api/auth/register", json={"nombre": "Otro", "email": f"o-{uuid.uuid4().hex[:6]}@example.com",
                                          "password": "clave-segura-2", "consentimiento": {"terminos": True},
                                          "empresa": {"nombre": "Ajena SpA", "rut": "11.111.111-1"}})
    assert otro.put(f"/api/contabilidad/documentos/{doc_id}/cuenta", json={"cuenta": "5.2.03"}).status_code == 404
    assert otro.get("/api/contabilidad/diario?periodo=2026-10").json()["asientos"] == []
    assert otro.get("/api/cierre/actual?periodo=2026-10").json()["documentos"] == 0
    with sesion() as s:
        assert s.get(Documento, doc_id).cuenta_codigo == cuenta_antes
    assert miva.put(f"/api/contabilidad/documentos/{doc_id}/cuenta", json={"cuenta": "5.2.03"}).status_code == 200
    with sesion() as s:
        assert s.get(Documento, doc_id).cuenta_codigo == "5.2.03"
