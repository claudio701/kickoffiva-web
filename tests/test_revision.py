"""Revisión tributaria gratis (contacto en su sobre, consentimiento con origen de lista cerrada y huella de IP
propia de la tabla) y la API de la petición «No más abusos», que desde el 24-11-2026 es voluntaria: qué queda en
claro al firmar, el RUT repetido, el enlace de confirmación, el correo caído y el límite por conexión.
(Lo que cambió con la revisión del 24-11-2026 —consentimientos al confirmar, contacto de la casilla de revisión,
tope por destinatario, IPv6, listado sin RUT— tiene además sus pruebas en tests/test_peticion_voluntaria.py.)"""
import hashlib
import logging
import re
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, func, select, text, update

from app import consentimientos
from app import correo as modcorreo
from app import rut as rutmod
from app.cifrado import cifrador
from app.db import sesion
from app.modelos import Consentimiento, Contacto, Firma
from app.rutas import firmas as rf
from app.rutas import revision as rv

BUENA = {"nombre": "Rosa Díaz", "rut": "11.111.111-1", "email": "rosa@example.com", "telefono": "+56 9 1234 5678",
         "que_pasa": "Me llegó una multa", "mandato": False, "acepta": True}


def setup_function():
    rv._limite._marcas.clear()


def _consentimientos_de(correo: str) -> list[Consentimiento]:
    with sesion() as s:
        return list(s.scalars(select(Consentimiento).where(
            Consentimiento.titular_hash == cifrador().indice(correo, "email")).order_by(Consentimiento.id)))


def test_pagina_y_enlaces(cliente):
    html = cliente.get("/revision-gratis").text
    assert "Mandatario Digital" in html and "78.433.573-9" in html
    assert "No tienes que firmar la petición" not in html   # la campaña de firmas se retiró (21-11-2026)
    # 22-11-2026: el menú nuevo (por institución) no la trae; queda enlazada en el pie de todas las páginas
    assert 'href="/revision-gratis"' in cliente.get("/").text.split("<footer>")[1]          # pie


def test_pedir_revision_guarda_el_contacto_en_su_sobre(cliente):
    r = cliente.post("/api/revision", json=BUENA)
    assert r.status_code == 201, r.text
    id_ = r.json()["id"]
    with sesion() as s:
        c = s.get(Contacto, id_)
        datos = c.abrir()
        assert datos["interes"] == "revision_tributaria" and datos["nombre"] == "Rosa Díaz"
        assert datos["origen"] == "web" and datos["rut"] == "11111111-1"
        assert (c.tipo, c.canal, c.estado) == ("lead", "web", "nuevo")
        # en la base, por SQL directo: solo el código, el tipo, el canal, el estado y lo técnico; nada del contenido
        fila = s.execute(text("SELECT * FROM contactos WHERE id = :id"), {"id": id_}).mappings().one()
    assert set(fila) == {"id", "tipo", "canal", "sello", "version", "datos_cifrados", "estado", "creado"}
    todo = " ".join(str(v) for v in fila.values())
    for dato in ("Rosa", "revision_tributaria", "11111111", "rosa@example.com", "multa", "912345678"):
        assert dato not in todo, dato
    assert fila["datos_cifrados"].startswith("v2.")
    assert "revision_gratis" in [x.tipo for x in _consentimientos_de("rosa@example.com")]


def test_exige_autorizacion_y_datos_buenos(cliente):
    for cambio in ({"acepta": False}, {"rut": "11.111.111-2"}, {"nombre": "c1"}, {"email": "asdf"}, {"telefono": "555"}):
        assert cliente.post("/api/revision", json={**BUENA, **cambio}).status_code == 422, cambio


@pytest.mark.parametrize("enviado, guardado", [
    (None, "web"), ("web", "web"), ("firma", "web"), ("<b>hola</b>", "web"), ("Juan Pérez", "web"), ("FIRMA", "web"),
    ("", "web"), ("12345678-5", "web"),
])
def test_el_origen_del_consentimiento_es_de_lista_cerrada_nunca_texto_del_navegador(cliente, enviado, guardado):
    correo = f"origen-{hashlib.sha256(repr(enviado).encode()).hexdigest()[:10]}@example.com"
    cuerpo = {**BUENA, "email": correo} | ({} if enviado is None else {"origen": enviado})
    r = cliente.post("/api/revision", json=cuerpo)
    assert r.status_code == 201, r.text
    (c,) = _consentimientos_de(correo)
    assert (c.tipo, c.otorgado, c.origen) == ("revision_gratis", True, guardado)
    assert c.origen in consentimientos.ORIGENES
    with sesion() as s:
        assert s.get(Contacto, r.json()["id"]).abrir()["origen"] == guardado


def test_registrar_rechaza_un_origen_fuera_de_la_lista():
    with sesion() as s:
        antes = s.scalar(select(func.count()).select_from(Consentimiento))
        for malo in ("texto libre", "web ", "Web", "", "otro", "x" * 20):
            with pytest.raises(ValueError):
                consentimientos.registrar(s, "0" * 64, "revision_gratis", True, malo)
        with pytest.raises(KeyError):  # el tipo también es de lista cerrada (las claves de TEXTOS)
            consentimientos.registrar(s, "0" * 64, "inventado", True, "web")
        s.flush()
        assert s.scalar(select(func.count()).select_from(Consentimiento)) == antes
    # todo origen que usa hoy el programa está en la lista y cabe en la columna
    assert {"firma", "web", "kiko", "revision-gratis", "registro", "registro_celular", "registro_correo", "migracion"} == set(consentimientos.ORIGENES)
    assert all(len(o) <= Consentimiento.__table__.c.origen.type.length for o in consentimientos.ORIGENES)


def test_la_huella_de_ip_del_consentimiento_es_propia_de_la_tabla(cliente, monkeypatch):
    ip, correo = "203.0.113.7", "huella-ip@example.com"
    monkeypatch.setattr(rv, "ip_cliente", lambda request: ip)
    r = cliente.post("/api/revision", json={**BUENA, "email": correo})
    assert r.status_code == 201, r.text
    (c,) = _consentimientos_de(correo)
    k = cifrador()
    assert c.ip_hash == consentimientos.huella_ip(ip) == k.indice(ip, "ip.consentimientos")
    # no calza con la huella de la misma IP en otras tablas ni con el contexto antiguo, y no es la IP
    assert c.ip_hash not in {k.indice(ip, "ip"), k.indice(ip, "ip.firmas"), k.indice(ip, "ip.codigos")}
    assert ip not in c.ip_hash and len(c.ip_hash) == 64


# ---------- petición «No más abusos»: firmar es voluntario (detalle de la API) ----------
# La página, los enlaces y el recorrido completo están en tests/test_sitio.py. Aquí: qué queda en claro, el RUT
# repetido, el enlace de confirmación (solo POST, una vez, 72 horas), el correo caído y el límite por conexión.

FIRMA = {"nombre": "Ana Pérez Soto", "rut": "12.345.678-5", "region": "Ñuble", "email": "ana@example.com",
         "adhesion": True, "privacidad": True, "revisar_caso": True, "noticias": False}
PENDIENTE = {"ok": True, "pendiente": True,
             "mensaje": "Te enviamos un correo para confirmar tu firma. Revisa tu bandeja (y spam)."}
CONFIRMADA, INVALIDA = "/firma?estado=confirmada#firma-form", "/firma?estado=invalida#firma-form"
IP_FIRMA = "198.51.100.9"  # dirección reservada para ejemplos (RFC 5737)
IP_CONFIRMA = "198.51.100.44"  # otra conexión: desde donde se aprieta el botón del correo
TOKEN = "ab" * 24


def _rut(n: int) -> str:
    """RUT válido del rango 45.001.xxx, que no está asignado a nadie (como los del canario): uno por prueba."""
    cuerpo = f"45.001.{n:03d}"
    return next(f"{cuerpo}-{dv}" for dv in "0123456789K" if rutmod.valido(f"{cuerpo}-{dv}"))


def _sha(dato: str) -> str:
    return hashlib.sha256(dato.encode()).hexdigest()


def _token(texto: str) -> str:
    (token,) = re.findall(r"http://testserver/firma/confirmar\?t=([0-9a-f]{48})(?![0-9a-f])", texto)
    return token


def _cuentas() -> tuple[int, int, int]:
    """Firmas guardadas, firmas confirmadas y consentimientos registrados."""
    with sesion() as s:
        return (s.scalar(select(func.count()).select_from(Firma)),
                s.scalar(select(func.count()).select_from(Firma).where(Firma.confirmada.is_not(None))),
                s.scalar(select(func.count()).select_from(Consentimiento)))


def _fila(rut_escrito: str):
    """La fila de la firma de ese RUT por SQL directo (sin pasar por el modelo), o None."""
    with sesion() as s:
        return s.execute(text("SELECT * FROM firmas WHERE rut_hash = :h"),
                         {"h": cifrador().indice(rutmod.normalizar(rut_escrito), "rut")}).mappings().one_or_none()


def _sobre(rut_escrito: str) -> dict:
    with sesion() as s:
        return s.scalar(select(Firma).where(Firma.rut_hash == cifrador().indice(rutmod.normalizar(rut_escrito), "rut"))).abrir()


def _envejecer(rut_escrito: str, tiempo: timedelta) -> None:
    """Deja la firma como si se hubiera hecho hace `tiempo` (la fecha `creada` es técnica y va en claro)."""
    with sesion() as s:
        s.execute(update(Firma).where(Firma.rut_hash == cifrador().indice(rutmod.normalizar(rut_escrito), "rut"))
                  .values(creada=datetime.now(timezone.utc) - tiempo))


def _confirmar(cliente, token: str) -> str:
    r = cliente.post("/api/firmas/confirmar", data={"t": token}, follow_redirects=False)
    assert r.status_code == 303 and r.text == ""
    return r.headers["location"]


@pytest.fixture()
def correos(monkeypatch):
    """Los correos que la petición intenta enviar quedan en esta lista (nada sale). La prueba firma desde una
    dirección de ejemplo y parte con los límites (por conexión y por destinatario) en cero y sin pausa del correo;
    al terminar se borran las firmas que dejó y los contactos que nacieron de ellas (los consentimientos no: esa
    tabla solo admite agregar). Las respuestas no esperan el piso de 1,5 segundos (se prueba en
    tests/test_peticion_voluntaria.py)."""
    enviados = []
    monkeypatch.setattr(modcorreo, "enviar", lambda para, asunto, texto, remitente=None: enviados.append((para, asunto, texto)))
    monkeypatch.setattr(rf, "ip_cliente", lambda request: IP_FIRMA)
    monkeypatch.setattr(rf, "PISO_RESPUESTA_SEG", 0)
    rf._limite._marcas.clear()
    rf._limite_destinatario._marcas.clear()
    rf._pausa_correo.hasta = 0.0
    with sesion() as s:
        previas = set(s.scalars(select(Firma.id)))
        contactos = set(s.scalars(select(Contacto.id)))
    yield enviados
    rf._limite._marcas.clear()
    rf._limite_destinatario._marcas.clear()
    rf._pausa_correo.hasta = 0.0
    with sesion() as s:
        s.execute(delete(Firma).where(Firma.id.not_in(previas)))
        s.execute(delete(Contacto).where(Contacto.id.not_in(contactos)))


@pytest.fixture()
def firma_de_antes_del_cierre(correos):
    """Una firma sin confirmar guardada antes del cierre del 21-11-2026, como la dejó el traspaso: su enlace se envió
    cuando la huella del token era un SHA-256 a secas y la de la IP usaba el contexto común."""
    k, rut_n = cifrador(), rutmod.normalizar(_rut(6))
    with sesion() as s:
        f = Firma(rut_hash=k.indice(rut_n, "rut"), version_peticion="2026-11", ip_hash=k.indice("198.51.100.77", "ip"),
                  token_hash=_sha(TOKEN), creada=datetime.now(timezone.utc) - timedelta(hours=1))
        f.sellar({"nombre": "Luis Soto Rojas", "rut": rut_n, "email": "luis@example.com", "region": "Maule",
                  "ref": None, "revisar_caso": False, "noticias": True})
        s.add(f)
        s.flush()
        return f.id


def test_firmar_deja_en_claro_solo_huellas_con_llave_cada_una_con_su_contexto(cliente, correos):
    """En la fila quedan tres huellas (RUT, token, IP) hechas con la llave de huellas: ninguna es el SHA-256 a secas
    de un dato adivinable y la de la IP no calza con la de la misma IP en otra tabla. Lo demás va en el sobre. Al
    firmar no se anota ningún consentimiento: los cuatro quedan al confirmar, con la huella de IP de quien confirma."""
    antes = _cuentas()
    r = cliente.post("/api/firmas", json=dict(FIRMA, ref="r" * 60))
    assert r.status_code == 201 and r.json() == PENDIENTE
    assert r.headers["x-content-type-options"] == "nosniff"
    assert _cuentas() == (antes[0] + 1, antes[1], antes[2])  # la firma pendiente; ningún consentimiento todavía
    ((para, _, cuerpo),) = correos
    token = _token(cuerpo)
    k, fila = cifrador(), _fila("12.345.678-5")
    assert para == "ana@example.com"
    assert fila["rut_hash"] == k.indice("12345678-5", "rut")
    assert fila["token_hash"] == rf.huella_token(token) == k.indice(token, "firmas.token")
    assert fila["ip_hash"] == k.indice(IP_FIRMA, "ip.firmas")
    for huella, dato in ((fila["rut_hash"], "12345678-5"), (fila["token_hash"], token), (fila["ip_hash"], IP_FIRMA)):
        assert re.fullmatch(r"[0-9a-f]{64}", huella) and huella != _sha(dato) and dato not in huella
    assert fila["ip_hash"] not in {k.indice(IP_FIRMA, "ip"), k.indice(IP_FIRMA, "ip.consentimientos"), k.indice(IP_FIRMA, "ip.codigos")}
    assert fila["token_hash"] not in {k.indice(token, "rut"), k.indice(token, "ip.firmas")}
    # el sobre: formato v2 y, al abrirlo, todo lo que la persona escribió (el origen, recortado a 40 caracteres)
    assert re.fullmatch(r"v2\.[0-9a-f]{8}\.[A-Za-z0-9_-]{38,}", fila["datos_cifrados"])
    assert re.fullmatch(r"[A-Za-z0-9_-]{22}", fila["sello"])
    assert _sobre("12.345.678-5") == {"nombre": "Ana Pérez Soto", "rut": "12345678-5", "email": "ana@example.com",
                                      "region": "Ñuble", "ref": "r" * 40, "revisar_caso": True, "noticias": False,
                                      "textos": rf._textos_vigentes()}  # qué versión de cada texto se le mostró
    todo = " ".join(str(v) for v in fila.values())
    for dato in ("Ana Pérez", "Pérez", "12.345.678-5", "12345678-5", "123456785", "12345678", "ana@example.com",
                 "example.com", "Ñuble", "r" * 40, token, IP_FIRMA):
        assert dato not in todo, dato
    # al confirmar (desde otra conexión): los cuatro consentimientos, a nombre de la huella del RUT de la fila, con
    # lo que quedó marcado en el sobre y con la huella de IP (propia de su tabla) de quien confirma
    with pytest.MonkeyPatch.context() as otra_conexion:
        otra_conexion.setattr(rf, "ip_cliente", lambda request: IP_CONFIRMA)
        assert _confirmar(cliente, token) == CONFIRMADA
    assert _cuentas() == (antes[0] + 1, antes[1] + 1, antes[2] + 4)
    with sesion() as s:
        registrados = list(s.scalars(select(Consentimiento).where(Consentimiento.titular_hash == fila["rut_hash"])
                                     .order_by(Consentimiento.id)))[-4:]
    assert [(c.tipo, c.otorgado, c.origen) for c in registrados] == [
        ("adhesion_peticion", True, "firma"), ("privacidad", True, "firma"), ("revisar_caso", True, "firma"),
        ("noticias", False, "firma")]
    assert {c.ip_hash for c in registrados} == {consentimientos.huella_ip(IP_CONFIRMA)}
    assert consentimientos.huella_ip(IP_CONFIRMA) not in {fila["ip_hash"], consentimientos.huella_ip(IP_FIRMA),
                                                          cifrador().indice(IP_CONFIRMA, "ip.firmas")}
    assert all(c.version_texto == consentimientos.TEXTOS[c.tipo][0] for c in registrados)


def test_un_rut_repetido_recibe_la_misma_respuesta_y_no_revela_si_ya_firmo(cliente, correos):
    """Quien escribe un RUT que ya tiene firma recibe exactamente lo mismo que una firma nueva, esté esa firma
    pendiente o confirmada: la respuesta no dice si el RUT existe. Dentro de 10 minutos no se toca nada ni se envía
    otro correo. Después, con OTRO correo tampoco pasa nada (nadie le anula el enlace ni le pisa los datos a quien
    firmó, y a nadie se le avisa que ese RUT ya firmó); con el MISMO correo, una firma pendiente recibe un enlace
    nuevo (el anterior deja de servir) y una confirmada recibe el aviso de que ya estaba registrada."""
    rut_ = _rut(1)
    primera = dict(FIRMA, rut=rut_, email="primera@example.com", ref="volante")
    otra = dict(FIRMA, rut=rut_, nombre="Otra Persona Distinta", email="otra@example.com", region="Maule",
                revisar_caso=False, noticias=True, ref="otro-origen")
    # la misma persona vuelve a firmar con su correo (escrito con mayúsculas y espacios) y corrige lo que marcó
    corregida = dict(primera, email="  Primera@Example.COM ", nombre="Ana Pérez Soto de Prueba", region="Biobío",
                     revisar_caso=False, noticias=True, ref="otro-origen")

    def firmar(datos):
        r = cliente.post("/api/firmas", json=datos)
        return r.status_code, r.json(), r.headers["content-type"]

    nueva = firmar(primera)
    assert nueva == (201, PENDIENTE, "application/json")
    token_1 = _token(correos[0][2])
    fila_1, cuentas_1 = dict(_fila(rut_)), _cuentas()
    sobre_1 = _sobre(rut_)

    # 1) repetido dentro de 10 minutos, con otros datos o con los mismos: misma respuesta, sin correo y sin tocar la fila
    assert firmar(otra) == nueva and firmar(primera) == nueva and firmar(corregida) == nueva
    assert len(correos) == 1 and dict(_fila(rut_)) == fila_1 and _cuentas() == cuentas_1

    # 2) pasados 10 minutos y hasta que venza el enlace (72 horas), con OTRO correo: misma respuesta y nada cambia
    for hace in (timedelta(minutes=11), timedelta(hours=71, minutes=59)):
        _envejecer(rut_, hace)
        fila_2 = dict(_fila(rut_))
        assert firmar(otra) == nueva, hace
        assert len(correos) == 1 and dict(_fila(rut_)) == fila_2 and _sobre(rut_) == sobre_1 and _cuentas() == cuentas_1, hace
    assert fila_2["token_hash"] == rf.huella_token(token_1)  # el enlace de quien firmó sigue siendo el suyo

    # 3) con el MISMO correo: misma respuesta y un enlace nuevo a esa dirección; la fila es la misma
    _envejecer(rut_, timedelta(minutes=11))
    assert firmar(corregida) == nueva
    assert len(correos) == 2 and correos[1][0] == "primera@example.com" and correos[1][1] == correos[0][1]
    token_2 = _token(correos[1][2])
    fila_3 = _fila(rut_)
    assert token_2 != token_1 and fila_3["token_hash"] == rf.huella_token(token_2)
    assert fila_3["id"] == fila_1["id"] and fila_3["sello"] == fila_1["sello"] and fila_3["version"] == fila_1["version"] + 1
    assert _cuentas() == cuentas_1  # sigue pendiente y sin consentimientos: se anotan al confirmar
    # el sobre trae lo que escribió ahora y conserva de dónde llegó la primera vez
    assert _sobre(rut_) == {"nombre": "Ana Pérez Soto de Prueba", "rut": rutmod.normalizar(rut_),
                            "email": "primera@example.com", "region": "Biobío", "ref": "volante",
                            "revisar_caso": False, "noticias": True, "textos": rf._textos_vigentes()}
    assert _confirmar(cliente, token_1) == INVALIDA and _fila(rut_)["confirmada"] is None  # el enlace anterior ya no sirve
    assert _confirmar(cliente, token_2) == CONFIRMADA
    assert _cuentas() == (cuentas_1[0], cuentas_1[1] + 1, cuentas_1[2] + 4)

    # 4) ya confirmada: dentro de 10 minutos, lo mismo que en 1). (Esta prueba hace más de 10 solicitudes desde la
    # misma conexión; entre un paso y otro «pasan» más de 10 minutos, así que el freno en memoria parte de nuevo.)
    rf._limite._marcas.clear()
    fila_4, cuentas_4 = dict(_fila(rut_)), _cuentas()
    assert firmar(primera) == nueva and firmar(otra) == nueva
    assert len(correos) == 2 and dict(_fila(rut_)) == fila_4 and _cuentas() == cuentas_4

    # 5) ya confirmada, pasados 10 minutos, con OTRO correo: misma respuesta, ningún correo a nadie y nada cambia
    _envejecer(rut_, timedelta(minutes=11))
    fila_5 = dict(_fila(rut_))
    assert firmar(otra) == nueva
    assert len(correos) == 2 and dict(_fila(rut_)) == fila_5 and _cuentas() == cuentas_4

    # 6) ya confirmada, con el MISMO correo: misma respuesta y el aviso, a la dirección de quien firmó. La firma sigue
    # confirmada, con los datos con que se confirmó (lo recién escrito no se guarda), sin token nuevo ni consentimientos
    assert firmar(primera) == nueva
    fila_6 = _fila(rut_)
    assert fila_6["confirmada"] is not None and fila_6["token_hash"] is None and _cuentas() == cuentas_4
    assert fila_6["datos_cifrados"] == fila_4["datos_cifrados"] and fila_6["version"] == fila_4["version"]
    assert len(correos) == 3 and correos[2][:2] == ("primera@example.com", "Tu firma ya estaba registrada")
    # el aviso no trae ningún enlace para confirmar ni dato alguno de quien firmó ni de quien escribió ahora
    for dato in ("/firma/confirmar", "Ana", "Pérez", "Prueba", "primera@example.com", rut_, rutmod.normalizar(rut_), "Biobío"):
        assert dato not in correos[2][1] + correos[2][2], dato
    # y los avisos se espacian: repetir al tiro no manda otro
    assert firmar(primera) == nueva and len(correos) == 3


def test_el_correo_tampoco_le_dice_a_otra_direccion_que_ese_rut_ya_firmo(cliente, correos):
    """La respuesta de la API no revela si un RUT ya firmó; el texto de ningún correo tampoco. A una dirección distinta
    de la de quien firmó no le llega nada: nunca un aviso de que ese RUT ya firmó. Y a quien firmó tampoco se le
    escribe por lo que otro puso en el formulario. (Era un hallazgo con marca de falla esperada; corregido el
    24-11-2026.) Lo que esta prueba deja a la vista, al final: con un RUT sin firma, esa misma dirección sí recibe el
    correo de confirmación. Que no llegue nada sí se nota; es el riesgo aceptado que describe el encabezado de
    app/rutas/firmas.py (cerrarlo pide verificar la identidad de quien firma)."""
    rut_ = _rut(2)
    assert cliente.post("/api/firmas", json=dict(FIRMA, rut=rut_, email="titular@example.com")).status_code == 201
    assert _confirmar(cliente, _token(correos[0][2])) == CONFIRMADA
    _envejecer(rut_, timedelta(minutes=11))
    del correos[:]
    fila, cuentas = dict(_fila(rut_)), _cuentas()
    curioso = dict(FIRMA, rut=rut_, nombre="Otra Persona Distinta", email="curioso@example.com")
    r = cliente.post("/api/firmas", json=curioso)
    assert r.status_code == 201 and r.json() == PENDIENTE
    al_curioso = [(asunto, cuerpo) for para, asunto, cuerpo in correos if para == "curioso@example.com"]
    assert [asunto for asunto, _ in al_curioso if asunto != "Confirma tu firma: No más abusos"] == []
    assert not [cuerpo for _, cuerpo in al_curioso if "ya estaba" in cuerpo]
    assert correos == [] and dict(_fila(rut_)) == fila and _cuentas() == cuentas  # nada a nadie y nada cambia
    # con un RUT que nadie ha firmado, esa misma dirección recibe el correo de siempre: lo único que cambia es eso
    r = cliente.post("/api/firmas", json=dict(curioso, rut=_rut(7)))
    assert r.status_code == 201 and r.json() == PENDIENTE
    assert [(para, asunto) for para, asunto, _ in correos] == [("curioso@example.com", "Confirma tu firma: No más abusos")]


def test_confirmar_exige_el_token_del_correo_por_post_una_sola_vez_y_dentro_de_72_horas(cliente, correos):
    rut_ = _rut(3)
    assert cliente.post("/api/firmas", json=dict(FIRMA, rut=rut_, email="plazo@example.com")).status_code == 201
    token = _token(correos[0][2])
    fila, cuentas = dict(_fila(rut_)), _cuentas()
    assert rf.VIGENCIA_TOKEN == timedelta(hours=72) and "72 horas" in correos[0][2]

    # nada de esto confirma: token vacío, cortado, alargado, en mayúsculas, con otros caracteres, uno al azar, la
    # huella guardada en la base (quien lee la base no puede confirmar por otro) ni un SHA-256 del token
    otros = ["", "x", token[:-1], token + "0", token.upper(), " " + token, "g" * 48, "0" * 48, fila["token_hash"][:48],
             fila["token_hash"], _sha(token)[:48]]
    for t in otros:
        assert _confirmar(cliente, t) == INVALIDA, t
    # ni el token por otra vía que no sea el campo del formulario enviado por POST
    r = cliente.post("/api/firmas/confirmar", json={"t": token}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == INVALIDA
    r = cliente.post(f"/api/firmas/confirmar?t={token}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == INVALIDA
    assert cliente.get(f"/api/firmas/confirmar?t={token}", follow_redirects=False).status_code == 405
    assert cliente.get(f"/firma/confirmar?t={token}").status_code == 200  # abrir el enlace: solo muestra el botón
    assert dict(_fila(rut_)) == fila and _cuentas() == cuentas

    # vencido: 72 horas y un minuto después ya no confirma, y la firma sigue pendiente
    _envejecer(rut_, timedelta(hours=72, minutes=1))
    assert _confirmar(cliente, token) == INVALIDA
    assert _fila(rut_)["confirmada"] is None and _fila(rut_)["token_hash"] == fila["token_hash"] and _cuentas() == cuentas
    # dentro del plazo: confirma, y el token se borra de la fila (no sirve dos veces)
    _envejecer(rut_, timedelta(hours=71, minutes=59))
    assert _confirmar(cliente, token) == CONFIRMADA
    confirmada = _fila(rut_)
    assert confirmada["confirmada"] is not None and str(confirmada["confirmada_dia"]) == rf.hoy_chile().isoformat()
    assert confirmada["token_hash"] is None and confirmada["datos_cifrados"] == fila["datos_cifrados"]
    # los cuatro consentimientos quedan recién ahora, una sola vez: repetir el botón no confirma ni anota de nuevo
    assert _cuentas() == (cuentas[0], cuentas[1] + 1, cuentas[2] + 4)
    assert _confirmar(cliente, token) == INVALIDA and _cuentas() == (cuentas[0], cuentas[1] + 1, cuentas[2] + 4)


def test_una_firma_pendiente_de_antes_del_cierre_no_se_confirma_con_su_enlace_viejo_pero_puede_volver_a_firmar(
        cliente, correos, firma_de_antes_del_cierre):
    """Las firmas sin confirmar que quedaron del cierre guardan la huella antigua de su token (SHA-256 a secas). Ese
    enlace ya no confirma: hoy la huella lleva llave, así que quien escriba en la base una fila con el SHA-256 de un
    token que conoce tampoco puede confirmarla. La firma queda como estaba y la persona puede firmar de nuevo."""
    antes = _cuentas()
    for cuerpo in ({"t": TOKEN}, {"t": _sha(TOKEN)[:48]}):
        assert _confirmar(cliente, cuerpo["t"]) == INVALIDA
    assert _cuentas() == antes
    with sesion() as s:
        f = s.get(Firma, firma_de_antes_del_cierre)
        assert f.confirmada is None and f.confirmada_dia is None and f.token_hash == _sha(TOKEN)
        # la firma guardada no se tocó: sigue abriendo con todo su contenido
        assert f.abrir() == {"nombre": "Luis Soto Rojas", "rut": rutmod.normalizar(_rut(6)), "email": "luis@example.com",
                             "region": "Maule", "ref": None, "revisar_caso": False, "noticias": True}
        assert f.version == 1
    # vuelve a firmar con su mismo correo (su firma pendiente tiene más de 10 minutos): le llega un enlace nuevo, que
    # sí confirma, y recién al confirmar quedan sus cuatro consentimientos
    r = cliente.post("/api/firmas", json=dict(FIRMA, nombre="Luis Soto Rojas", rut=_rut(6), email="luis@example.com",
                                              region="Maule"))
    assert r.status_code == 201 and r.json() == PENDIENTE and [m[0] for m in correos] == ["luis@example.com"]
    nuevo = _token(correos[0][2])
    fila = _fila(_rut(6))
    assert fila["id"] == firma_de_antes_del_cierre and fila["token_hash"] == rf.huella_token(nuevo)
    assert fila["ip_hash"] == cifrador().indice(IP_FIRMA, "ip.firmas")  # la huella de IP pasa al contexto propio
    assert _confirmar(cliente, TOKEN) == INVALIDA and _confirmar(cliente, nuevo) == CONFIRMADA
    assert _cuentas() == (antes[0], antes[1] + 1, antes[2] + 4)


def test_si_el_correo_no_sale_responde_503_y_no_queda_una_firma_huerfana(cliente, correos, monkeypatch, caplog):
    """Sin correo no hay cómo confirmar: una firma nueva cuyo correo no salió se borra (nadie tiene su enlace), no
    deja ningún consentimiento anotado y la persona puede reintentar de inmediato (pasada la pausa del proveedor). En
    el registro queda una línea fija, sin datos de la persona ni el motivo que dio el proveedor (que repite lo
    enviado). (Un rechazo de esa sola dirección, 400/422, responde lo de siempre: tests/test_peticion_voluntaria.py.)"""
    rut_ = _rut(4)
    datos = dict(FIRMA, rut=rut_, nombre="Ana Pérez Soto", email="caido@example.com")

    def falla(para, asunto, texto, remitente=None):
        raise modcorreo.CorreoNoEnviado(f"Resend 500: no se pudo entregar a {para} ({texto[:40]})")

    antes = _cuentas()
    with monkeypatch.context() as m, caplog.at_level(logging.INFO):
        m.setattr(modcorreo, "enviar", falla)
        r = cliente.post("/api/firmas", json=datos)
    assert (r.status_code, r.json()) == (503, {"error": "No pudimos enviarte el correo. Intenta de nuevo en unos minutos."})
    assert _fila(rut_) is None and _cuentas() == antes  # ni la firma ni un solo consentimiento
    lineas = [(x.name, x.levelname, x.getMessage(), x.exc_info) for x in caplog.records if x.name.startswith("kickoffiva")]
    assert lineas == [("kickoffiva.firmas", "ERROR", "No se pudo enviar el correo de la firma", None)]
    for dato in ("caido@example.com", "Hola", "Gracias por firmar", "Ana", "Pérez", rut_, rutmod.normalizar(rut_), "Resend 500"):
        assert dato not in caplog.text, dato
    # pasada la pausa del proveedor, reintenta al tiro (no tiene que esperar los 10 minutos de un RUT repetido) y
    # ahora sí sale
    rf._pausa_correo.hasta = 0.0
    r = cliente.post("/api/firmas", json=datos)
    assert r.status_code == 201 and r.json() == PENDIENTE and [m_[0] for m_ in correos] == ["caido@example.com"]
    assert _confirmar(cliente, _token(correos[0][2])) == CONFIRMADA
    assert _cuentas() == (antes[0] + 1, antes[1] + 1, antes[2] + 4)


def test_si_falla_el_reenvio_la_persona_no_queda_sin_enlace(cliente, correos, monkeypatch):
    """Una firma pendiente cuyo reenvío falló (503) no deja a la persona sin salida: la fila queda exactamente como
    estaba, su enlace anterior sigue sirviendo y el reintento, sin esperar los 10 minutos, vuelve a enviarle uno.
    (Era un hallazgo con marca de falla esperada; corregido el 24-11-2026: la fila se escribe solo después de que el
    correo salió.) Como la falla es del proveedor, durante el minuto que sigue todo responde 503 sin intentar nada;
    el reintento que envía es el de después de esa pausa."""
    rut_ = _rut(5)
    datos = dict(FIRMA, rut=rut_, email="reenvio@example.com")
    assert cliente.post("/api/firmas", json=datos).status_code == 201
    anterior = _token(correos[0][2])
    _envejecer(rut_, timedelta(minutes=11))
    fila, cuentas = dict(_fila(rut_)), _cuentas()

    def falla(para, asunto, texto, remitente=None):
        raise modcorreo.CorreoNoEnviado("caído")

    with monkeypatch.context() as m:
        m.setattr(modcorreo, "enviar", falla)
        # el reenvío se intenta con otros datos: nada de eso queda guardado si el correo no sale
        r = cliente.post("/api/firmas", json=dict(datos, nombre="Otro Nombre Escrito", region="Maule", noticias=True))
        assert (r.status_code, r.json()) == (503, {"error": "No pudimos enviarte el correo. Intenta de nuevo en unos minutos."})
        assert dict(_fila(rut_)) == fila and _cuentas() == cuentas and len(correos) == 1
        # y un segundo intento, con el correo todavía caído, responde lo mismo (no «Te enviamos un correo»)
        assert cliente.post("/api/firmas", json=datos).status_code == 503 and dict(_fila(rut_)) == fila
    assert _fila(rut_)["token_hash"] == rf.huella_token(anterior)  # el enlace anterior sigue siendo el de la fila
    # el proveedor ya volvió, pero dentro del minuto de pausa se responde 503 sin intentar nada
    assert rf._pausa_correo.activa()
    assert cliente.post("/api/firmas", json=datos).status_code == 503 and len(correos) == 1
    rf._pausa_correo.hasta = 0.0  # pasó el minuto
    assert cliente.post("/api/firmas", json=datos).status_code == 201  # «Te enviamos un correo…», y esta vez sale
    assert len(correos) == 2 and correos[1][0] == "reenvio@example.com"
    nuevo = _token(correos[1][2])
    assert _confirmar(cliente, anterior) == INVALIDA and _confirmar(cliente, nuevo) == CONFIRMADA


def test_el_limite_por_conexion_frena_una_avalancha_de_firmas(cliente, correos, monkeypatch):
    """Dos frenos por dirección IP (sin guardar la IP: se cuenta por su huella): 10 firmas en 10 minutos en la
    memoria del proceso y 30 por hora contando en la base. La que se pasa recibe 429 y no guarda ni envía nada."""
    assert (rf._limite.maximo, rf._limite.ventana, rf.MAX_POR_IP_HORA) == (10, 600, 30)

    def firmar(n):
        return cliente.post("/api/firmas", json=dict(FIRMA, rut=_rut(100 + n), email=f"persona{n}@example.com"))

    for n in range(10):
        assert firmar(n).status_code == 201, n
    r = firmar(10)
    assert (r.status_code, r.json()) == (429, {"error": "Demasiadas solicitudes seguidas. Espera unos minutos."})
    assert len(correos) == 10 and _fila(_rut(110)) is None
    # aunque el freno en memoria se reinicie (otra instancia del servicio), la cuenta de la base corta en 30 por hora
    for n in range(10, 30):
        if n % 10 == 0:
            rf._limite._marcas.clear()
        assert firmar(n).status_code == 201, n
    rf._limite._marcas.clear()
    r = firmar(30)
    assert (r.status_code, r.json()) == (429, {"error": "Demasiadas firmas desde esta conexión. Intenta en una hora."})
    assert len(correos) == 30 and _fila(_rut(130)) is None
    # desde otra conexión se sigue pudiendo firmar
    monkeypatch.setattr(rf, "ip_cliente", lambda request: "198.51.100.10")
    assert firmar(31).status_code == 201


def test_el_modulo_de_firmas_solo_recibe_firmas_y_confirmaciones_desde_el_propio_sitio():
    """Dos rutas, las dos por POST y las dos con el control de origen; nada para contar, listar ni exportar por la
    web (el listado para presentar la petición sale de `python -m app.admin exportar-firmas`)."""
    from app.seguridad import exigir_origen

    rutas = sorted(rf.router.routes, key=lambda r: r.path)
    assert [(r.path, sorted(r.methods)) for r in rutas] == [("/api/firmas", ["POST"]), ("/api/firmas/confirmar", ["POST"])]
    for r in rutas:
        assert [d.dependency for d in r.dependencies] == [exigir_origen], r.path
    assert [n for n in dir(rf) if re.search(r"total|contador|contar|listar|exportar|descargar", n, re.I)] == []
    assert len(rf.REGIONES) == 16 and len(set(rf.REGIONES)) == 16
    assert (rf.VERSION_PETICION, rf.VIGENCIA_TOKEN, rf.REENVIO_MIN) == ("2026-11", timedelta(hours=72), timedelta(minutes=10))
    assert (rf.CTX_TOKEN, rf.CTX_IP) == ("firmas.token", "ip.firmas")
    # el token: 48 hexadecimales al azar (192 bits), nunca derivado de los datos de la persona
    assert rf.confirmar_token("") is False and rf.confirmar_token(None) is False and rf.confirmar_token("z" * 48) is False
