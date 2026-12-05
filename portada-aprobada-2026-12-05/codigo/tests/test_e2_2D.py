"""Lote 2D (Etapa 2): confirmar el SMS de la clave del SII NO convierte el celular en una forma de entrar.

El paso de la clave deja el número solo como dato de contacto dentro del sobre: no pone `telefono_hash` (huella de
ingreso) ni `telefono_verificado`. Un celular agregado legítimamente para entrar (registro con celular, o vinculado por
su propio flujo) sigue funcionando. Números de ejemplo."""

import uuid

import pytest

from app.db import sesion
from app.miva import acceso_celular, cuentas, verificacion_sms
from app.modelos import Usuario
from tests.ayuda_sms import verificar_sms

from .test_acceso_celular import _atrasar, _crear_por_celular


def _cel() -> str:
    return "+56 9 " + str(uuid.uuid4().int)[:8]


@pytest.fixture(autouse=True)
def sin_limites():
    from app.rutas import miva as r
    for limite in (r._limite_registro, r._limite_login, r._limite_codigo, r._limite_verificar, r._limite_sms,
                   r._limite_sms_verificar):
        limite._marcas.clear()


def _cuenta_con_correo(cliente, monkeypatch, telefono=None):
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    cuerpo = {"nombre": "Juan Soto", "email": f"j-{uuid.uuid4().hex[:6]}@example.com",
              "password": "clave-segura-1", "consentimiento": {"terminos": True}}
    if telefono:
        cuerpo["telefono"] = telefono
    r = cliente.post("/api/auth/register", json=cuerpo)
    assert r.status_code == 201, r.text
    return r.json()["user"]["id"], cuerpo["email"]


def _pedir_entrar_con(cliente, cel):
    cliente.cookies.clear()
    _atrasar(cel)
    assert cliente.post("/api/auth/codigo", json={"telefono": cel}).status_code == 200
    return cliente.post("/api/auth/codigo/verificar",
                        json={"telefono": cel, "codigo": acceso_celular.ultimo_simulado(cel)})


def test_confirmar_sms_de_la_clave_no_convierte_el_celular_en_forma_de_entrar(cliente, monkeypatch):
    """Invierte `..._convierte_el_celular_en_forma_de_entrar`: cuenta con correo, sin celular; confirma el SMS con un
    número nuevo. Queda como contacto; no hay huella de ingreso ni marca de verificado, y entrar con ese celular no
    abre la cuenta (da un pase para crear otra)."""
    uid, correo = _cuenta_con_correo(cliente, monkeypatch)
    cel = _cel()
    verificar_sms(cliente, cel)
    with sesion() as s:
        u = s.get(Usuario, uid)
        assert u.abrir()["telefono"] == "+" + acceso_celular.normalizar(cel)  # queda como contacto
        assert u.telefono_hash is None and u.telefono_verificado is False
        assert not acceso_celular.celular_verificado(u)
    r = _pedir_entrar_con(cliente, cel)
    assert r.status_code == 200 and r.json().get("nuevo") is True and "user" not in r.json()
    assert cliente.get("/api/auth/yo").status_code == 401
    # la cuenta sigue entrando por su correo, y el paso de la clave sigue sirviendo con ese contacto
    assert cliente.post("/api/auth/login", json={"email": correo, "password": "clave-segura-1"}).status_code == 200
    with sesion() as s:
        assert s.get(Usuario, uid).telefono_hash is None


def test_un_contacto_antiguo_sin_verificar_no_se_activa_al_confirmar_el_sms(cliente, monkeypatch):
    """Cuenta con correo que anotó un teléfono al registrarse y, por datos viejos, tiene su huella sin verificar. Confirmar
    el SMS con ese mismo número no debe dejar de ser «solo contacto»: no se pone la marca que la haría abrir la cuenta."""
    cel = _cel()
    uid, _ = _cuenta_con_correo(cliente, monkeypatch, telefono=cel)
    with sesion() as s:
        s.get(Usuario, uid).telefono_hash = acceso_celular.huella_telefono(acceso_celular.normalizar(cel))
    verificar_sms(cliente, cel)
    with sesion() as s:
        u = s.get(Usuario, uid)
        assert u.telefono_verificado is False and not acceso_celular.celular_verificado(u)
    r = _pedir_entrar_con(cliente, cel)
    assert r.status_code == 200 and r.json().get("nuevo") is True and "user" not in r.json()
    assert cliente.get("/api/auth/yo").status_code == 401


def test_el_celular_agregado_para_entrar_sigue_funcionando_tras_el_paso_de_la_clave(cliente):
    """Cuenta creada con celular (su propio flujo): ya tiene huella de ingreso y marca. El paso de la clave del SII no
    las toca y el celular sigue abriendo la cuenta."""
    cel = _cel()
    assert _crear_por_celular(cliente, cel).status_code == 201
    uid = cliente.get("/api/auth/yo").json()["user"]["id"]
    with sesion() as s:
        antes = s.get(Usuario, uid)
        huella, marca = antes.telefono_hash, antes.telefono_verificado
        assert huella and marca is True
    verificar_sms(cliente, cel)
    with sesion() as s:
        u = s.get(Usuario, uid)
        assert (u.telefono_hash, u.telefono_verificado) == (huella, True)
    r = _pedir_entrar_con(cliente, cel)
    assert r.status_code == 200 and r.json().get("user", {}).get("id") == uid
    assert cliente.get("/api/auth/yo").status_code == 200


def test_cuenta_con_correo_y_celular_vinculado_legitimo_conserva_su_ingreso(cliente, monkeypatch):
    """Una cuenta con correo a la que se le agregó el celular para entrar por su propio flujo (huella verificada con un
    código, y marca de verificado) conserva ambos tras confirmar el SMS de la clave, aunque use otro número de contacto."""
    uid, _ = _cuenta_con_correo(cliente, monkeypatch)
    cel = _cel()
    # `verificar_para_vincular`: demuestra el número con un código y devuelve su huella de ingreso
    cliente.post("/api/auth/codigo", json={"telefono": cel})
    huella = acceso_celular.verificar_para_vincular(cel, acceso_celular.ultimo_simulado(cel))
    assert huella == acceso_celular.huella_telefono(acceso_celular.normalizar(cel))
    with sesion() as s:
        u = s.get(Usuario, uid)
        u.telefono_hash = huella
        u.sellar(u.abrir() | {"telefono": "+" + acceso_celular.normalizar(cel), "telefono_verificado": True})
    verificar_sms(cliente)  # el SMS va al celular ya anotado de la cuenta
    with sesion() as s:
        u = s.get(Usuario, uid)
        assert u.telefono_hash == huella and u.telefono_verificado is True
    r = _pedir_entrar_con(cliente, cel)
    assert r.status_code == 200 and r.json().get("user", {}).get("id") == uid


def test_el_paso_de_la_clave_sigue_vigente_aunque_el_celular_no_sea_para_entrar(cliente, monkeypatch):
    """La confirmación sigue dejando el paso de la sesión (lo que exige PUT /api/empresa/sii)."""
    _cuenta_con_correo(cliente, monkeypatch)
    verificar_sms(cliente, _cel())
    token = cliente.cookies.get(cuentas.COOKIE)
    with sesion() as s:
        assert verificacion_sms.paso_vigente(s, token)
