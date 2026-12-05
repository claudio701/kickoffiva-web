"""Comprobación de los hallazgos de Codex sobre la Etapa 2 (VERSION-3/HALLAZGOS-CODEX-E2-2026-11-30.md).

Cada prueba reproduce primero el fallo que describe Codex y queda en verde con el arreglo. Datos de ejemplo. Las que
dependen de PostgreSQL (bloqueos entre conexiones) prueban aquí la lógica y quedan anotadas en el informe de triage
(VERSION-3/TRIAGE-CODEX-E2-2026-11-30.md) para correrlas en PostgreSQL."""

import uuid

from sqlalchemy import select

from app import admin
from app.db import sesion
from app.modelos import Auditoria


# ---------------------------------------------------------------- preexistente: verificar_base

def test_la_prueba_de_proteccion_nunca_confirma_lo_que_hizo():
    """Si falta la protección, `DELETE FROM auditoria` funciona dentro del punto de guardado. Antes ese punto se
    liberaba y la transacción exterior confirmaba el borrado de toda la auditoría."""
    actor = f"fix-{uuid.uuid4().hex[:8]}"
    with sesion() as s:
        s.add(Auditoria(evento="verificar_base", actor=actor, detalle={}))
    with sesion() as s:
        # En SQLite no hay trigger: la sentencia funciona, como en una base sin la protección. En PostgreSQL el
        # trigger solo_agregar la detiene (protección presente). En ambos casos la fila tiene que seguir ahí.
        protegida = s.get_bind().dialect.name == "postgresql"
        assert admin.sentencia_falla(s, f"DELETE FROM auditoria WHERE actor = '{actor}'") is protegida
        assert admin.sentencia_falla(s, "UPDATE tabla_que_no_existe SET x = 1") is True
    with sesion() as s:
        assert s.scalar(select(Auditoria.id).where(Auditoria.actor == actor)) is not None


# ---------------------------------------------------------------- #1 #2 #3: una sola cuenta verificada por RUT

from datetime import timedelta  # noqa: E402

from app.miva import sincronizar_sii as sync  # noqa: E402
from app.miva.conector_sii import ConectorSimulado  # noqa: E402
from tests.test_e1_1a import mandatario  # noqa: E402,F401
from tests.test_e2_2A import _otra_cuenta_mismo_rut, _reloj  # noqa: E402
from tests.test_sincronizacion_sii import (P, _auditoria, _documentos, _estado, _guardar_clave,  # noqa: E402,F401
                                           _sii, cuenta, sin_limites)


def test_1_el_guardado_serializa_por_rut_antes_de_bloquear_filas(cuenta, monkeypatch):
    """En PostgreSQL dos cuentas del mismo RUT que acreditan a la vez no se ven (cada una bloquea su fila y no
    encuentra otra verificada) o se bloquean en ciclo. La lógica: el guardado toma primero el candado por RUT y recién
    después la fila. En SQLite el candado no hace nada (BEGIN IMMEDIATE ya serializa); la carrera real va en PG."""
    c, eid = cuenta
    _guardar_clave(c)
    orden = []
    original_rut, original_fila = sync._serializar_por_rut, sync._exigir_bloqueo
    monkeypatch.setattr(sync, "_serializar_por_rut", lambda s, e: (orden.append("rut"), original_rut(s, e))[1])
    monkeypatch.setattr(sync, "_exigir_bloqueo", lambda s, ej: (orden.append("fila"), original_fila(s, ej))[1])
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    assert "rut" in orden
    for i, paso in enumerate(orden):
        if paso == "rut":
            assert orden[i + 1] == "fila"  # nunca una fila bloqueada antes del candado por RUT
    assert orden[-2:] == ["rut", "fila"]  # el guardado del resultado (el que retira a las otras cuentas)
    # soporte también lo toma antes de la fila
    orden.clear()
    monkeypatch.setattr(sync, "estado_de", lambda s, e, para_escribir=False, _o=sync.estado_de:
                        (orden.append("fila"), _o(s, e, para_escribir))[1])
    assert admin.verificar_mandato(eid)
    assert orden[:2] == ["rut", "fila"]
    # mismo RUT, misma llave del candado; otro RUT, otra
    assert sync._llave_rut("abc") == sync._llave_rut("abc") != sync._llave_rut("abd")
    assert -2**63 <= sync._llave_rut("abc") < 2**63


def test_2_la_cuenta_desplazada_pierde_su_pasada_en_vuelo(cuenta, monkeypatch, mandatario):  # noqa: F811
    """A usa el mandatario; B acredita el mismo RUT con su clave en medio de la pasada de A. Antes A conservaba su
    bloqueo y seguía guardando libros para una cuenta que ya perdió la autorización."""
    c, primera = cuenta
    _guardar_clave(c)
    assert c.post("/api/sii/mandatario").status_code == 200
    assert sync.sincronizar_empresa(primera, _sii(), periodos=[P]) == "ok"  # A verificada por su clave
    segunda = _otra_cuenta_mismo_rut(c, monkeypatch)
    _guardar_clave(c)
    antes = len(_auditoria(primera, "sii_sincronizacion"))
    vias = []

    class BAcreditaEnMedio(ConectorSimulado):
        def descargar(self, cred, *a):
            vias.append(cred.via)
            if len(self.llamadas) == 0:
                assert sync.sincronizar_empresa(segunda, _sii(), periodos=[P]) == "ok"
            return super().descargar(cred, *a)

    otro = {k: v.replace(b"Cliente Uno", b"Cliente Dos") if isinstance(v, bytes) else v
            for k, v in _sii().respuestas.items()}
    assert sync.sincronizar_empresa(primera, BAcreditaEnMedio(respuestas=otro), periodos=[P]) == "en_curso"
    assert vias[0] == "mandatario"
    assert len(_auditoria(primera, "sii_sincronizacion")) == antes  # A no guardó resultado
    assert all("Cliente Dos" not in str(d.abrir()) for d in _documentos(primera))
    assert not sync.mandato_verificado(_estado(primera)) and sync.mandato_verificado(_estado(segunda))


def test_3_la_cuenta_que_vuelve_a_acreditar_queda_verificada(cuenta, monkeypatch):
    """A verificada por soporte; B la desplaza con su clave; A demuestra acceso con su propia clave. Antes la
    procedencia «soporte» que quedaba en A impedía ponerle la fecha y las dos cuentas quedaban sin verificación."""
    c, primera = cuenta
    assert c.post("/api/sii/mandatario").status_code == 200
    assert admin.verificar_mandato(primera)
    _guardar_clave(c)  # A guarda su clave, todavía sin usarla
    from fastapi.testclient import TestClient  # noqa: F401
    cookies_a = dict(c.cookies)
    segunda = _otra_cuenta_mismo_rut(c, monkeypatch)
    _guardar_clave(c)
    assert sync.sincronizar_empresa(segunda, _sii(), periodos=[P]) == "ok"
    assert not sync.mandato_verificado(_estado(primera)) and sync.mandato_verificado(_estado(segunda))
    c.cookies.clear()
    c.cookies.update(cookies_a)
    assert sync.sincronizar_empresa(primera, _sii(), periodos=[P]) == "ok"
    a, b = _estado(primera), _estado(segunda)
    assert sync.mandato_verificado(a) and a.mandato_fuente == "clave"
    assert not sync.mandato_verificado(b)


# ---------------------------------------------------------------- #4 inicio del mandato

def test_4_soporte_sella_el_inicio_al_otorgar_y_una_fecha_futura_no_vale(cuenta, monkeypatch):
    c, eid = cuenta
    assert c.post("/api/sii/mandatario").status_code == 200
    assert admin.verificar_mandato(eid)
    est = _estado(eid)
    assert sync._inicio_sellado(est) is not None  # antes: quedaba sin sellar hasta la corrida siguiente
    # fila sin sellar con la columna en el futuro: antes se tomaba como inicio y la verificación duraba años
    from datetime import datetime, timezone
    with sesion() as s:
        e = sync.estado_de(s, eid, para_escribir=True)
        e.mandato_desde = None
        e.mandatario_verificado = datetime.now(timezone.utc) + timedelta(days=5 * 365)
    sync.sincronizar_empresa(eid, _sii(), periodos=[P])
    assert not sync.mandato_verificado(_estado(eid))


# ---------------------------------------------------------------- #5 vencimiento durante la pasada

def test_5_el_mandato_que_vence_durante_la_pasada_no_sigue_consultando_ni_guarda(cuenta, monkeypatch,
                                                                                mandatario):  # noqa: F811
    from datetime import datetime, timezone
    c, eid = cuenta
    assert c.post("/api/sii/mandatario").status_code == 200
    assert admin.verificar_mandato(eid)  # solo el mandatario, sin clave propia
    vence = sync.vencimiento_mandato(_estado(eid))
    reloj = _reloj(monkeypatch, datetime.now(timezone.utc) + timedelta(minutes=1))

    class VenceEnMedio(ConectorSimulado):
        def descargar(self, *a):
            reloj[0] = vence + timedelta(seconds=1)
            return super().descargar(*a)

    con = VenceEnMedio(respuestas=_sii().respuestas)
    assert sync.sincronizar_empresa(eid, con, periodos=[P]) == "en_curso"
    assert len(con.llamadas) == 1  # ninguna consulta nueva con el mandato vencido
    assert _documentos(eid) == []  # ni se guarda lo traído


# ---------------------------------------------------------------- 2B-1 clave guardada en paralelo

import pytest  # noqa: E402

from app.miva import borrado  # noqa: E402
from app.modelos import Empresa  # noqa: E402


@pytest.mark.parametrize("accion", ["clave", "mandato", "todo", "solo_sii"])
def test_2b1_una_clave_guardada_en_paralelo_no_sobrevive(cuenta, accion):
    """La ruta carga la empresa (sin clave) antes del bloqueo; otra petición guarda una clave y confirma; la purga o
    la desconexión asigna None a un atributo que la sesión todavía ve None: antes no había UPDATE y la clave quedaba."""
    c, eid = cuenta
    if accion == "mandato":
        assert c.post("/api/sii/mandatario").status_code == 200
    with sesion() as s:
        e = s.get(Empresa, eid)
        assert e.sii_clave_cifrada is None  # lo que vio la ruta
        _guardar_clave(c)  # otra petición confirma una clave entretanto
        if accion in ("clave", "mandato"):
            est, _ = borrado.desconectar_sii(s, e, accion)
            if accion == "mandato":  # queda la clave guardada: la empresa sigue conectada y vuelve a la cola
                assert est.estado != "sin_conectar"
        else:
            borrado.purgar_datos_sii(s, eid, accion)
    with sesion() as s:
        clave = s.get(Empresa, eid).sii_clave_cifrada
    assert (clave is not None) if accion == "mandato" else (clave is None)


# ---------------------------------------------------------------- 2B-5 la empresa mostrada va en cada petición

@pytest.mark.parametrize("peticion", [
    lambda c: c.delete("/api/empresa/sii"),
    lambda c: c.delete("/api/sii/mandatario"),
    lambda c: c.get("/api/sii/datos"),
])
def test_2b5_sin_la_empresa_mostrada_no_se_desconecta_ni_se_descarga(cuenta, peticion):
    c, eid = cuenta
    _guardar_clave(c)
    assert peticion(c).status_code == 409
    with sesion() as s:
        assert s.get(Empresa, eid).sii_clave_cifrada is not None


def test_2b5_la_clave_en_claro_tambien_compara_la_empresa(cuenta):
    from tests.ayuda_sms import con_sms
    c, eid = cuenta
    r = con_sms(c).put("/api/empresa/sii", json={"rutSii": "11.111.111-1", "claveSii": "ClaveInventada1",
                                                 "empresa": eid + 1000})
    assert r.status_code == 409


# ---------------------------------------------------------------- 2B-7 descarga entre migraciones

def test_2b7_la_descarga_salta_las_tablas_que_aun_no_existen(cuenta, monkeypatch):
    from app.rutas import datos_sii
    c, eid = cuenta
    faltante = borrado.tablas_sii()[0].name
    original = borrado._existentes
    monkeypatch.setattr(borrado, "_existentes", lambda s: original(s) - {faltante})
    from sqlalchemy import event
    from app.db import motor

    def sin_tabla(con, cursor, sql, *a):
        if f'FROM {faltante}' in sql or f'FROM "{faltante}"' in sql:
            raise RuntimeError("no existe la relación")
    event.listen(motor(), "before_cursor_execute", sin_tabla)
    try:
        r = c.get("/api/sii/datos", params={"empresa": eid})
    finally:
        event.remove(motor(), "before_cursor_execute", sin_tabla)
    assert r.status_code == 200, r.text
    assert faltante not in r.json()["registros_sii"]


# ---------------------------------------------------------------- registro de supresiones (#6 #7 #8 #10 #11)

import json  # noqa: E402
import time  # noqa: E402
from datetime import datetime, timezone  # noqa: E402

from app import supresiones  # noqa: E402
from app.modelos import Usuario  # noqa: E402
from tests.test_e2_2C import _entradas  # noqa: E402

MUY_ANTES = datetime(2020, 1, 1, tzinfo=timezone.utc)


def _registrar(capsys, **campos) -> dict:
    capsys.readouterr()
    with sesion() as s:
        supresiones.registrar_supresion(s, actor="titular", **campos)
    [entrada] = _entradas(capsys.readouterr().out)
    return entrada


def test_6_la_hora_de_la_entrada_es_posterior_a_la_confirmacion(cuenta, capsys):
    """La copia puede ver la fila mientras el borrado sigue abierto: la hora que decide «anterior a la copia» tiene
    que ser la de la confirmación, no la de la llamada a registrar_supresion."""
    c, eid = cuenta
    capsys.readouterr()
    with sesion() as s:
        supresiones.registrar_supresion(s, alcance=supresiones.ALCANCE_DATOS_SII_SOLO, actor="titular",
                                        empresa_id=eid)
        time.sleep(0.05)
        antes_de_confirmar = datetime.now(timezone.utc)
    [entrada] = _entradas(capsys.readouterr().out)
    assert supresiones.validar_entrada(entrada)["registrada"] >= antes_de_confirmar


def test_7_rehacer_una_purga_no_borra_lo_cargado_despues(cuenta, capsys):
    """La copia ya trae la purga y una carga posterior; `--desde` incluye la purga: antes se volvía a purgar y se
    borraba la carga nueva. También al repetir la orden después de reanudar."""
    c, eid = cuenta
    _guardar_clave(c)
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    capsys.readouterr()
    assert c.post("/api/sii/datos/borrar", json={"empresa": eid, "alcance": "todo"}).status_code == 200
    [purga] = _entradas(capsys.readouterr().out)
    assert _documentos(eid) == []
    _guardar_clave(c)  # vuelve a conectar y el SII trae todo de nuevo
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    nuevos = len(_documentos(eid))
    assert nuevos
    entradas, malas = supresiones.leer_entradas(json.dumps(purga))
    r = supresiones.rehacer(entradas, MUY_ANTES)
    assert len(_documentos(eid)) == nuevos and r.aplicadas == [] and r.ok


def test_8_la_entrada_entera_esta_autenticada(cuenta, capsys):
    """La huella de la fila no cubría el alcance: una purga de datos cambiada a «empresa» borraba la empresa entera,
    y una entrada «firma» con el objetivo de una cuenta borraba la cuenta."""
    c, eid = cuenta
    datos = _registrar(capsys, alcance=supresiones.ALCANCE_DATOS_SII_TODO, empresa_id=eid)
    with sesion() as s:
        uid = s.get(Empresa, eid).usuario_id
    de_cuenta = _registrar(capsys, alcance=supresiones.ALCANCE_CUENTA, usuario_id=uid)
    cambiadas = [datos | {"alcance": "empresa"},
                 de_cuenta | {"alcance": "firma", "usuario_id": None}]
    entradas, malas = supresiones.leer_entradas(json.dumps(cambiadas))
    assert entradas == [] and malas == 2
    supresiones.rehacer(entradas, MUY_ANTES)  # antes: las dos pasaban y se aplicaban
    with sesion() as s:
        assert s.get(Empresa, eid) is not None and s.get(Usuario, uid) is not None


def test_8_firma_solo_alcanza_firmas_y_contactos():
    with pytest.raises(supresiones.EntradaInvalida):
        supresiones._validar_objetivos(supresiones.ALCANCE_FIRMA, [{"tabla": "usuarios", "id": 4, "huella": "f" * 64}],
                                       None, None)


def test_10_los_pendientes_siguen_a_su_transaccion(cuenta, capsys):
    c, eid = cuenta
    capsys.readouterr()
    # un punto de guardado que se libera no publica nada si la transacción exterior se deshace
    with pytest.raises(RuntimeError):
        with sesion() as s:
            with s.begin_nested():
                supresiones.registrar_supresion(s, alcance=supresiones.ALCANCE_EMPRESA, actor="titular",
                                                empresa_id=eid)
            raise RuntimeError("la exterior se deshace")
    assert _entradas(capsys.readouterr().out) == []
    # un punto de guardado que se deshace no descarta lo registrado afuera, que sí se confirma
    with sesion() as s:
        supresiones.registrar_supresion(s, alcance=supresiones.ALCANCE_EMPRESA, actor="titular", empresa_id=eid)
        try:
            with s.begin_nested():
                raise ValueError("falla adentro")
        except ValueError:
            pass
    assert len(_entradas(capsys.readouterr().out)) == 1
    # lo registrado dentro de un punto liberado sale con la exterior
    with sesion() as s:
        with s.begin_nested():
            supresiones.registrar_supresion(s, alcance=supresiones.ALCANCE_EMPRESA, actor="titular", empresa_id=eid)
        assert _entradas(capsys.readouterr().out) == []
    assert len(_entradas(capsys.readouterr().out)) == 1


def test_11_una_entrada_mal_formada_no_tumba_las_demas(cuenta, capsys):
    c, eid = cuenta
    buena = _registrar(capsys, alcance=supresiones.ALCANCE_DATOS_SII_SOLO, empresa_id=eid)
    malas_formas = [buena | {"alcance": ["empresa"]},
                    buena | {"objetivos": [{"tabla": ["empresas"], "id": eid, "huella": "f" * 64}]},
                    buena | {"objetivos": [{"tabla": "empresas", "id": str(eid), "huella": "f" * 64}]},
                    buena | {"id": ["x"]}]
    entradas, malas = supresiones.leer_entradas(json.dumps([*malas_formas, buena]))
    assert [e["id"] for e in entradas] == [buena["id"]] and malas == 4


# ---------------------------------------------------------------- #9 y 2B-2 desconexiones al restaurar

@pytest.mark.parametrize("quitado", ["clave", "mandato"])
def test_9_quitar_la_clave_o_el_mandato_se_rehace_tras_restaurar(cuenta, capsys, quitado):
    """Al restaurar una copia anterior a la desconexión volvía la clave (o el aviso y la verificación del mandato).
    Ahora la retirada deja su entrada y su marca: se rehace una vez, sin tocar documentos, y no pisa una reconexión
    posterior."""
    c, eid = cuenta
    _guardar_clave(c)
    assert c.post("/api/sii/mandatario").status_code == 200
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    docs = len(_documentos(eid))
    with sesion() as s:  # lo que trae la copia anterior
        clave_antes = s.get(Empresa, eid).sii_clave_cifrada
        avisado_antes = sync.estado_de(s, eid).mandatario_avisado
    capsys.readouterr()
    ruta = "/api/empresa/sii" if quitado == "clave" else "/api/sii/mandatario"
    assert c.delete(ruta, params={"empresa": eid}).status_code == 200
    [entrada] = [e for e in _entradas(capsys.readouterr().out)]
    assert entrada["alcance"] == f"sii_{quitado}"

    def restaurar_copia():
        with sesion() as s:
            s.get(Empresa, eid).sii_clave_cifrada = clave_antes
            est = sync.estado_de(s, eid, para_escribir=True)
            est.mandatario_avisado, est.supresiones = avisado_antes, []

    def quitada():
        with sesion() as s:
            if quitado == "clave":
                return s.get(Empresa, eid).sii_clave_cifrada is None
            return sync.estado_de(s, eid).mandatario_avisado is None

    restaurar_copia()
    assert not quitada()
    entradas, malas = supresiones.leer_entradas(json.dumps(entrada))
    r = supresiones.rehacer(entradas, MUY_ANTES)
    assert r.aplicadas == [entrada["id"]] and quitada() and len(_documentos(eid)) == docs
    # la persona vuelve a conectar; repetir la orden no lo deshace
    if quitado == "clave":
        _guardar_clave(c)
    else:
        assert c.post("/api/sii/mandatario").status_code == 200
    r = supresiones.rehacer(entradas, MUY_ANTES)
    assert r.aplicadas == [] and r.ya_borradas == [entrada["id"]] and not quitada()


# ---------------------------------------------------------------- #14 respaldar: el pedido inicial también se audita

from tests.test_cifrado_total_migracion import base  # noqa: E402,F401
from tests.test_e2_2C import _respaldos, al_dia, entorno_respaldo  # noqa: E402,F401


class _Rechazo(Exception):
    def __init__(self, codigo):
        import httpx
        self.response = httpx.Response(codigo, request=httpx.Request("POST", "https://sqladmin.googleapis.com/x"))


@pytest.mark.parametrize("error, estado", [
    (_Rechazo(403), "falla"),  # Cloud SQL rechazó el pedido: no hay exportación
    (TimeoutError("sin respuesta"), "sin_estado"),  # pudo haberla aceptado: hay que revisar con el destino
    (_Rechazo(503), "sin_estado"),
])
def test_14_un_pedido_inicial_que_falla_queda_en_la_auditoria(entorno_respaldo, error, estado):  # noqa: F811
    class Falla:
        def exportar(self, *a):
            raise error

    with pytest.raises(admin.RespaldoFallido) as x:
        admin.respaldar(cliente=Falla(), dormir=lambda s: None)
    [detalle] = _respaldos()
    assert detalle["estado"] == estado and detalle["uri"].startswith("gs://kickoffiva-prueba-respaldos/")
    assert "sin respuesta" not in str(x.value)


# ---------------------------------------------------------------- riesgos del lote 2B (menor 13 y función privada)

def test_2b_menor13_una_empresa_con_numero_reutilizado_no_hereda_la_decision_de_soporte(cuenta):
    c, eid = cuenta
    nueva = c.post("/api/empresas", json={"nombre": "Otra SpA", "rut": "77.777.777-7"}).json()["id"]
    assert admin.verificar_mandato(nueva, quitar=True)  # soporte bloqueó el mandato de esa empresa
    assert c.delete(f"/api/empresas/{nueva}").status_code == 200
    otra = c.post("/api/empresas", json={"nombre": "Tercera SpA", "rut": "33.333.333-3"}).json()["id"]
    if otra != nueva:
        pytest.skip("este motor no reutilizó el número (PostgreSQL no lo hace)")
    with sesion() as s:
        est = sync.estado_de(s, otra, para_escribir=True)
        assert est.mandato_bloqueado is None
        assert sync._mandato_bloqueado(s, est) is False


def test_2b_borrado_usa_la_funcion_publica_de_la_verificacion():
    import inspect as ins
    assert "_quitar_verificacion_mandato" not in ins.getsource(borrado)
    assert sync.quitar_verificacion_mandato is not None


# ---------------------------------------------------------------- 2B-4 ingreso con contraseña recién revocada

def test_2b4_no_se_abre_sesion_con_una_contrasena_revocada_entretanto(cliente, monkeypatch):
    """El ingreso verifica la contraseña y cierra su transacción; antes de crear la sesión, la primera verificación
    del correo deja la contraseña sin efecto y cierra las sesiones. La sesión nueva quedaba válida."""
    from sqlalchemy import delete as borrar

    from app.miva import cuentas
    from app.modelos import SesionUsuario
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    correo = f"r-{uuid.uuid4().hex[:6]}@example.com"
    r = cliente.post("/api/auth/register", json={"nombre": "Ida Pérez", "email": correo, "password": "clave-segura-1",
                                                 "consentimiento": {"terminos": True}})
    uid = r.json()["user"]["id"]
    cliente.cookies.clear()
    original = cuentas.crear_sesion

    def con_revocacion_entremedio(usuario_id, *a, **kw):
        with sesion() as s:  # lo que hace verificar_codigo_correo la primera vez
            s.get(Usuario, usuario_id).password_hash = cuentas.SIN_PASSWORD
            s.execute(borrar(SesionUsuario).where(SesionUsuario.usuario_id == usuario_id))
        return original(usuario_id, *a, **kw)

    monkeypatch.setattr(cuentas, "crear_sesion", con_revocacion_entremedio)
    r = cliente.post("/api/auth/login", json={"email": correo, "password": "clave-segura-1"})
    assert r.status_code == 401
    with sesion() as s:
        assert s.scalar(select(SesionUsuario.token_hash).where(SesionUsuario.usuario_id == uid)) is None


# ---------------------------------------------------------------- 2B-10 contador de la purga

def test_2b10_la_purga_cuenta_tambien_los_asientos(cuenta):
    from sqlalchemy import func

    from app.modelos import Asiento, Documento
    c, eid = cuenta
    _guardar_clave(c)
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    with sesion() as s:
        docs = s.scalar(select(func.count()).select_from(Documento).where(Documento.empresa_id == eid))
        asientos = s.scalar(select(func.count()).select_from(Asiento).where(Asiento.empresa_id == eid))
        registros = sum(s.scalar(select(func.count()).select_from(t).where(t.c.empresa_id == eid))
                        for t in borrado.tablas_sii())
    assert asientos
    r = c.post("/api/sii/datos/borrar", json={"empresa": eid, "alcance": "solo_sii"})
    assert r.json()["filas"] == docs + asientos + registros


# ---------------------------------------------------------------- #13 cada acceso al SII queda en la auditoría

def test_13_cada_intento_de_acceso_queda_auditado_aunque_se_pierda_el_bloqueo(cuenta):
    c, eid = cuenta
    _guardar_clave(c)
    assert sync.sincronizar_empresa(eid, _sii(), periodos=[P]) == "ok"
    assert [a.detalle for a in _auditoria(eid, "sii_acceso")][-1:] == [
        {"empresa": eid, "via": "clave_tercero", "estado": "ok"}]

    class PurgaDuranteLaBajada(ConectorSimulado):
        def descargar(self, *a):
            if not self.llamadas:
                with sesion() as s:
                    sync.invalidar_pasada_en_vuelo(s, eid)
            return super().descargar(*a)

    antes = len(_auditoria(eid, "sii_acceso"))
    assert sync.sincronizar_empresa(eid, PurgaDuranteLaBajada(respuestas=_sii().respuestas), periodos=[P]) == "en_curso"
    nuevos = _auditoria(eid, "sii_acceso")[antes:]
    # antes no quedaba ningún evento, aunque ya se había consultado al SII con la clave
    assert [a.detalle for a in nuevos] == [{"empresa": eid, "via": "clave_tercero", "estado": "interrumpida"}]
    assert nuevos[0].actor == "sync-sii"


# ---------------------------------------------------------------- #12 celulares habilitados por el SMS del SII

def test_12_se_identifican_sin_tocar_las_cuentas_con_celular_del_paso_sii(cuenta, capsys):
    from app.cifrado import cifrador
    from app.miva import acceso_celular
    from app.seguridad import detalle_auditoria
    c, eid = cuenta
    with sesion() as s:
        uid = s.get(Empresa, eid).usuario_id
        u = s.get(Usuario, uid)  # cuenta con contraseña: como la dejaba el paso del SII antes del lote 2D
        u.sellar(u.abrir() | {"telefono": "+56911112222", "telefono_verificado": True})
        u.telefono_hash = cifrador().indice(f"fix12-{uuid.uuid4().hex}", "telefono")
        s.add(Auditoria(evento="sms_clave_sii_verificado", actor="titular",
                        detalle=detalle_auditoria("sms_clave_sii_verificado", usuario=uid)))
    with sesion() as s:
        assert acceso_celular.celular_verificado(s.get(Usuario, uid))  # el problema: ese celular sigue abriendo
    r = admin.celulares_del_paso_sii()
    assert uid in r["retirar"]
    capsys.readouterr()
    admin.main(["celulares-paso-sii", "--simular"])
    assert "simulación" in capsys.readouterr().out
    with sesion() as s:
        u = s.get(Usuario, uid)
        assert u.telefono_hash is not None and u.telefono_verificado  # nada cambió
