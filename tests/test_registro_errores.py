"""Errores y carreras de registro: HTTP local, base de pruebas y pases ficticios sin envíos."""

from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from uuid import uuid4

import pytest
from cryptography.exceptions import InvalidTag
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.cifrado import cifrador
from app.db import sesion
from app.miva import acceso_celular, acceso_correo, cuentas
from app.modelos import CodigoAcceso, Consentimiento, Empresa, SesionUsuario, Usuario
from app.rutas import miva


RUTAS = {
    "clasico": "/api/auth/register",
    "correo": "/api/auth/registro-correo",
    "celular": "/api/auth/registro-celular",
}
MODELOS = (Usuario, Empresa, SesionUsuario, Consentimiento)


@pytest.fixture(autouse=True)
def preparar(monkeypatch):
    for limite in (miva._limite_registro, miva._limite_login, miva._limite_codigo, miva._limite_verificar):
        monkeypatch.setattr(limite, "_marcas", defaultdict(deque))
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    monkeypatch.setattr(miva, "config", replace(miva.config, acceso_correo=True, acceso_celular=True))


def _datos(canal, email=None):
    datos = {
        "email": email or f"registro-{uuid4().hex}@example.invalid",
        "nombre": "Persona Ficticia",
        "consentimiento": {"terminos": True},
        "empresa": {"nombre": "Empresa Ficticia SpA", "rut": "99.999.999-9"},
    }
    if canal == "clasico":
        return {**datos, "password": "clave-ficticia-1"}
    if canal == "correo":
        huella = acceso_correo.huella(datos["email"].strip().lower())
        contexto = acceso_correo.CTX_PASE
    else:
        datos["telefono"] = "+569" + f"{uuid4().int % 10**8:08d}"
        huella = acceso_celular.huella_telefono(datos["telefono"][1:])
        contexto = "registro_celular"
    # El código ya fue verificado: no se llama a ningún proveedor ni se manda un mensaje.
    with sesion() as s:
        codigo = CodigoAcceso(telefono_hash=huella, codigo_hash="0" * 64, usado=True,
                              vence=acceso_celular.ahora() + acceso_celular.VIGENCIA_REGISTRO)
        datos["pase"] = acceso_celular.dar_pase(codigo, contexto)
        s.add(codigo)
    return datos


def _conteos():
    with sesion() as s:
        return tuple(s.scalar(select(func.count()).select_from(modelo)) for modelo in MODELOS)


def _pase_vigente(canal, datos):
    contexto = acceso_correo.CTX_PASE if canal == "correo" else "registro_celular"
    with sesion() as s:
        return s.scalar(select(CodigoAcceso.id).where(
            CodigoAcceso.registro_hash == cifrador().indice(datos["pase"], contexto))) is not None


@pytest.mark.parametrize("canal", ["clasico", "correo"])
@pytest.mark.parametrize("telefono", ["abc", "---", "() .", "abc912345678", "9!12345678", "+", "123"])
def test_telefono_ingresado_invalido_no_crea_cuenta_ni_quema_pase(cliente, canal, telefono):
    datos = _datos(canal)
    antes = _conteos()
    respuesta = cliente.post(RUTAS[canal], json={**datos, "telefono": telefono})
    assert respuesta.status_code == 422, respuesta.text
    assert "WhatsApp" in respuesta.json()["error"]
    assert "set-cookie" not in respuesta.headers
    assert cliente.get("/api/auth/yo").status_code == 401
    assert _conteos() == antes
    if canal == "correo":
        assert _pase_vigente(canal, datos)
    assert cliente.post(RUTAS[canal], json=datos).status_code == 201


@pytest.mark.parametrize("canal", ["clasico", "correo"])
@pytest.mark.parametrize(("telefono", "guardado"), [
    (None, None), ("", None), (" \t ", None),
    ("912345678", "912345678"), ("56912345678", "56912345678"),
    ("+56 9 1234 5678", "+56912345678"),
    ("(9) 1234-5678", "912345678"), ("9.1234.5678", "912345678"),
])
def test_telefono_opcional_conserva_blanco_y_formatos_validos(cliente, canal, telefono, guardado):
    datos = _datos(canal)
    if telefono is not None:
        datos["telefono"] = telefono
    antes = _conteos()
    respuesta = cliente.post(RUTAS[canal], json=datos)
    assert respuesta.status_code == 201, respuesta.text
    assert respuesta.json()["user"]["telefono"] == guardado
    assert cliente.get("/api/auth/yo").json()["user"]["telefono"] == guardado
    assert tuple(b - a for a, b in zip(antes, _conteos())) == (1, 1, 1, 2 if guardado else 1)
    with sesion() as s:
        usuario = s.get(Usuario, respuesta.json()["user"]["id"])
        assert usuario.abrir()["telefono"] == (guardado or "")  # dentro del sobre de la cuenta
        assert (guardado or "ficticia") not in usuario.datos_cifrados and usuario.datos_cifrados.startswith("v2.")
        if canal == "correo":
            assert usuario.telefono_hash is None  # contacto opcional, no identidad verificada


@pytest.mark.parametrize("tercer_canal", ["clasico", "correo", "celular"])
def test_concurrencia_http_mismo_correo_una_sola_alta(cliente, tercer_canal):
    email = f"carrera-{uuid4().hex}@example.invalid"
    canales = ["clasico", "clasico", tercer_canal]
    datos = [_datos(canal, variante) for canal, variante in zip(
        canales, [email, email.upper(), f"  {email.upper()}  "])]
    barrera = Barrier(3, timeout=10)
    eh = acceso_correo.huella(email)
    inserciones = []

    def antes_de_insertar(mapper, conexion, usuario):
        if usuario.email_hash == eh:
            inserciones.append(usuario.email_hash)
            barrera.wait()  # todos pasaron el SELECT; todavía no se ejecutó su INSERT

    def registrar(canal, cuerpo):
        with TestClient(cliente.app, headers={"Origin": "http://testserver"}) as navegador:
            respuesta = navegador.post(RUTAS[canal], json=cuerpo)
            yo = navegador.get("/api/auth/yo")
            return respuesta, yo

    antes = _conteos()
    event.listen(Usuario, "before_insert", antes_de_insertar)
    try:
        with ThreadPoolExecutor(max_workers=3) as ejecutor:
            futuros = [ejecutor.submit(registrar, canal, cuerpo) for canal, cuerpo in zip(canales, datos)]
            resultados = [f.result(timeout=20) for f in futuros]
    finally:
        event.remove(Usuario, "before_insert", antes_de_insertar)

    assert len(inserciones) == 3
    assert sorted(r.status_code for r, _ in resultados) == [201, 409, 409]
    indice_ganador = next(i for i, (r, _) in enumerate(resultados) if r.status_code == 201)
    ganador = resultados[indice_ganador][0]
    # SQLite serializa el UPDATE del canje; PostgreSQL puede dejar ganar otro registro.
    canal_ganador = canales[indice_ganador]
    consentimientos = 2 if canal_ganador == "celular" else 1
    assert tuple(b - a for a, b in zip(antes, _conteos())) == (1, 1, 1, consentimientos)
    uid, eid = ganador.json()["user"]["id"], ganador.json()["empresa"]["id"]
    for respuesta, yo in resultados:
        if respuesta.status_code == 201:
            assert yo.status_code == 200 and yo.json()["user"]["id"] == uid
        else:
            assert "correo" in respuesta.json()["error"]
            assert "set-cookie" not in respuesta.headers and yo.status_code == 401
    with sesion() as s:
        usuario, = s.scalars(select(Usuario).where(Usuario.email_hash == eh))
        assert usuario.id == uid and usuario.empresa_activa_id == eid
        assert s.get(Empresa, eid).usuario_id == uid
        sesion_guardada, = s.scalars(select(SesionUsuario).where(SesionUsuario.usuario_id == uid))
        assert sesion_guardada.token_hash
        titular = usuario.telefono_hash if canal_ganador == "celular" else eh
        aceptaciones = list(s.scalars(select(Consentimiento).where(Consentimiento.titular_hash == titular)))
        assert len(aceptaciones) == consentimientos
        assert sum(c.tipo == "terminos_miva" and c.otorgado for c in aceptaciones) == 1
    if tercer_canal != "clasico":
        assert _pase_vigente(tercer_canal, datos[-1]) is (resultados[-1][0].status_code == 409)


@pytest.mark.parametrize("canal", ["correo", "celular"])
def test_duplicado_despues_del_control_no_quema_pase_otp(cliente, monkeypatch, canal):
    datos = _datos(canal)
    assert cliente.post(RUTAS["clasico"], json=_datos("clasico", datos["email"])).status_code == 201
    cliente.cookies.clear()
    antes = _conteos()
    scalar = Session.scalar
    controles = []

    def control_desactualizado(s, consulta, *args, **kwargs):
        # Modela el SELECT que en PostgreSQL leyó antes de confirmar el otro registro.
        if str(consulta).startswith("SELECT usuarios.id") and "usuarios.email_hash =" in str(consulta):
            controles.append(True)
            return None
        return scalar(s, consulta, *args, **kwargs)

    with monkeypatch.context() as parche:
        parche.setattr(Session, "scalar", control_desactualizado)
        respuesta = cliente.post(RUTAS[canal], json={**datos, "email": f" {datos['email'].upper()} "})
    assert controles == [True]
    assert respuesta.status_code == 409 and "correo" in respuesta.json()["error"]
    assert "set-cookie" not in respuesta.headers and cliente.get("/api/auth/yo").status_code == 401
    assert _conteos() == antes and _pase_vigente(canal, datos)
    # La restricción fue real. Tras retirar la cuenta ficticia que ganó, el mismo pase aún sirve.
    with sesion() as s:
        s.delete(s.scalar(select(Usuario).where(Usuario.email_hash == acceso_correo.huella(datos["email"]))))
    assert cliente.post(RUTAS[canal], json=datos).status_code == 201
    assert not _pase_vigente(canal, datos)


@pytest.mark.parametrize("canal", ["clasico", "correo", "celular"])
@pytest.mark.parametrize("fallo", ["not_null", "telefono_duplicado", "empresa_duplicada", "clave_foranea"])
@pytest.mark.parametrize("momento", ["flush", "commit"])
def test_integridad_ajena_se_propaga_y_revierte_toda_la_alta(cliente, monkeypatch, canal, fallo, momento):
    datos = _datos(canal)
    crear_empresa = miva._crear_empresa

    def romper_integridad(s, usuario, empresa, rut):
        creada = crear_empresa(s, usuario, empresa, rut)
        if fallo == "not_null":
            usuario.intentos_fallidos = None
        elif fallo == "telefono_duplicado":
            usuario.telefono_hash = "f" * 64
            otra = Usuario(email_hash=None, telefono_hash="f" * 64)
            otra.sellar({"nombre": "Ficticia", "email": "", "telefono": ""})
            s.add(otra)
        elif fallo == "empresa_duplicada":
            # misma cuenta y mismo RUT, con su propio sobre (copiar el sobre de otra fila ya no sirve: ver abajo)
            repetida = Empresa(usuario_id=usuario.id, rut_hash=creada.rut_hash)
            repetida.sellar(creada.abrir())
            s.add(repetida)
        else:
            # empresa de una cuenta que no existe (el dueño de un sobre ya guardado no se puede cambiar)
            huerfana = Empresa(usuario_id=2**31 - 1, rut_hash="e" * 64)
            huerfana.sellar({"nombre": "Huérfana SpA", "rut": "99999999-9"})
            s.add(huerfana)
        if momento == "flush":
            s.flush()
        return creada

    antes = _conteos()
    with monkeypatch.context() as parche:
        parche.setattr(miva, "_crear_empresa", romper_integridad)
        # pg8000 clasifica NOT NULL/FK como ProgrammingError; SQLite/psycopg como IntegrityError.
        # Todos deben propagarse, sin convertirse en un HTTP 409 por correo duplicado.
        with pytest.raises(DBAPIError):
            cliente.post(RUTAS[canal], json=datos)
    assert _conteos() == antes
    assert cuentas.COOKIE not in cliente.cookies and cliente.get("/api/auth/yo").status_code == 401
    if canal != "clasico":
        assert _pase_vigente(canal, datos)
    assert cliente.post(RUTAS[canal], json=datos).status_code == 201


def test_la_columna_del_sobre_no_admite_texto_y_un_sobre_copiado_a_otra_fila_no_abre(cliente):
    """Antes esta prueba escribía texto libre en la columna cifrada y copiaba el valor cifrado de una empresa a
    otra fila, y las dos cosas pasaban. Con el sobre atado a su fila y a su dueño: el texto libre se rechaza al
    asignarlo, y una copia (hecha por fuera del programa) no abre ni entrega los datos de la otra cuenta."""
    a = cliente.post(RUTAS["clasico"], json=_datos("clasico"))
    cliente.cookies.clear()
    b = cliente.post(RUTAS["clasico"], json=_datos("clasico"))
    assert a.status_code == b.status_code == 201
    ua, ea, ub, eb = a.json()["user"]["id"], a.json()["empresa"]["id"], b.json()["user"]["id"], b.json()["empresa"]["id"]
    try:
        with sesion() as s:
            usuario, empresa = s.get(Usuario, ub), s.get(Empresa, eb)
            for fila in (usuario, empresa):
                for valor in ("ficticio", "", '{"nombre": "en claro"}', "v1.00000000.AAAA"):
                    with pytest.raises(ValueError, match="sobre v2"):
                        setattr(fila, "datos_cifrados", valor)
            s.rollback()
        with sesion() as s:  # copia por SQL directo, como la haría alguien con acceso a la base y sin la llave
            s.execute(text("UPDATE usuarios SET datos_cifrados = (SELECT datos_cifrados FROM usuarios WHERE id = :a) "
                           "WHERE id = :b"), {"a": ua, "b": ub})
            s.execute(text("UPDATE empresas SET datos_cifrados = (SELECT datos_cifrados FROM empresas WHERE id = :a) "
                           "WHERE id = :b"), {"a": ea, "b": eb})
        with sesion() as s:
            assert s.get(Usuario, ub).datos_cifrados == s.get(Usuario, ua).datos_cifrados  # la copia quedó escrita
            with pytest.raises(InvalidTag):
                s.get(Usuario, ub).abrir()
            with pytest.raises(InvalidTag):
                s.get(Empresa, eb).abrir()
            assert s.get(Usuario, ua).abrir()["nombre"] == "Persona Ficticia"  # la original sigue intacta
            assert s.get(Empresa, ea).abrir()["nombre"] == "Empresa Ficticia SpA"
        # por la web tampoco: la sesión de B no recibe los datos de A; falla fuerte
        with pytest.raises(InvalidTag):
            cliente.get("/api/auth/yo")
    finally:
        with sesion() as s:  # las filas alteradas no quedan en la base de pruebas
            s.execute(text("DELETE FROM usuarios WHERE id = :b"), {"b": ub})
