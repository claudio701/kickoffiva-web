"""Lote 2C de la Etapa 2: registro de supresiones y su reaplicación después de restaurar una copia (2C.1), respaldar
que espera a Cloud SQL (2C.2), verificar-base con las tablas de la base 2.0 (2C.3) y el actor de las órdenes (2C.4).

Las pruebas con base propia usan la base migrada de tests/test_cifrado_total_migracion.py (SQLite siempre y
PostgreSQL cuando hay servidor). «Restaurar» se hace con la API de copia de SQLite: copiar la base, borrar, volver a
poner la copia y rehacer; en PostgreSQL esas pruebas se saltan (la copia de verdad la cubre la prueba mensual B.10)."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta, timezone

import pytest
import sqlalchemy as sa
from sqlalchemy import delete, select

from app import admin, cifrado_total as ct, supresiones
from app.cifrado import cifrador
from app.db import sesion
from app.modelos import Auditoria, Contacto, Empresa, Firma, Usuario
from app.seguridad import detalle_auditoria
from tests.test_cifrado_total_migracion import base  # noqa: F401

AHORA = datetime.now(timezone.utc)
ANTES = (AHORA - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def al_dia(base):  # noqa: F811
    """Base con todas las migraciones y la fila testigo de las llaves (sin ella, las órdenes con llaves no parten
    sobre una base con sobres v2)."""
    from app import cifrado
    from app.modelos import LlaveTestigo

    base.subir("head")
    with sesion() as s:
        s.add(LlaveTestigo(**cifrado.testigo_nuevo()))
    return base


@pytest.fixture
def aplicadores(monkeypatch):
    """Registro de aplicadores propio de cada prueba (el de 2B se carga al juntar)."""
    propio = {supresiones.ALCANCE_FIRMA: supresiones._borrar_filas}
    monkeypatch.setattr(supresiones, "_APLICADORES", propio)
    monkeypatch.setattr(supresiones, "MODULOS_APLICADORES", ())
    return propio


def _cuenta(s, correo="persona@example.invalid", rut="76.123.456-7") -> tuple[int, int]:
    u = Usuario(email_hash=cifrador().indice(correo, "email"))
    u.sellar({"nombre": "Persona Prueba", "email": correo, "password_hash": "!"})
    s.add(u)
    s.flush()
    e = Empresa(usuario_id=u.id, rut_hash=cifrador().indice(rut, "rut"))
    e.sellar({"nombre": "Pyme Prueba", "rut": rut})
    s.add(e)
    s.flush()
    u.empresa_activa_id = e.id
    return u.id, e.id


def _entradas(salida: str) -> list[dict]:
    return [json.loads(l) for l in salida.splitlines() if l.startswith('{"severity"')]


def _copiar(b, destino) -> None:
    if b.pg:
        pytest.skip("la copia y restauración de la base se prueba en SQLite")
    b.app.dispose()
    with closing(sqlite3.connect(b.app.url.database)) as origen, closing(sqlite3.connect(destino)) as copia:
        origen.backup(copia)


def _restaurar(b, copia) -> None:
    b.app.dispose()
    with closing(sqlite3.connect(copia)) as c, closing(sqlite3.connect(b.app.url.database)) as d:
        c.backup(d)


# ---------------------------------------------------------------- 2C.1 registrar

def test_la_entrada_sale_al_registro_solo_si_se_confirma_y_sin_datos(al_dia, capsys):
    with sesion() as s:
        uid, eid = _cuenta(s)
    capsys.readouterr()
    with sesion() as s:
        sello = s.get(Usuario, uid).sello
        id_entrada = supresiones.registrar_supresion(s, alcance=supresiones.ALCANCE_CUENTA, actor="titular",
                                                     usuario_id=uid)
        assert _entradas(capsys.readouterr().out) == [], "antes de confirmar no sale nada"
        s.execute(delete(Empresa).where(Empresa.usuario_id == uid))
        s.execute(delete(Usuario).where(Usuario.id == uid))
    salida = capsys.readouterr().out
    [e] = _entradas(salida)
    assert e["evento"] == "supresion" and e["id"] == id_entrada and e["alcance"] == "cuenta" and e["actor"] == "titular"
    assert e["severity"] == "NOTICE" and e["usuario_id"] == uid and e["empresa_id"] is None and e["version"] == 2
    assert e["objetivos"] == [{"tabla": "usuarios", "id": uid, "huella": supresiones.huella_fila("usuarios", uid, sello)}]
    for dato in ("persona", "example.invalid", "76.123.456", "76123456", "Pyme", sello,
                 cifrador().indice("persona@example.invalid", "email"), cifrador().indice("76.123.456-7", "rut")):
        assert dato not in salida, dato
    assert supresiones.validar_entrada(e)["registrada"] <= datetime.now(timezone.utc)

    # si la transacción se deshace, no queda entrada
    with sesion() as s:
        _, eid2 = _cuenta(s, "otra@example.invalid", "77.777.777-7")
    capsys.readouterr()
    with pytest.raises(RuntimeError):
        with sesion() as s:
            supresiones.registrar_supresion(s, alcance=supresiones.ALCANCE_EMPRESA, actor="titular", empresa_id=eid2)
            raise RuntimeError("falla después de registrar")
    with sesion() as s:
        pass
    assert _entradas(capsys.readouterr().out) == []


def test_registrar_exige_la_fila_antes_de_borrar_y_valida_lo_que_recibe(al_dia):
    with sesion() as s:
        uid, eid = _cuenta(s)
        _, ajena = _cuenta(s, "ajena@example.invalid", "11.111.111-1")
    casos = [
        dict(alcance="todo", actor="titular", usuario_id=uid),
        dict(alcance="cuenta", actor="Fulana Pérez", usuario_id=uid),  # el actor no es texto libre
        dict(alcance="cuenta", actor="titular"),
        dict(alcance="cuenta", actor="titular", usuario_id=uid, empresa_id=eid),
        dict(alcance="cuenta", actor="titular", usuario_id=999_999),
        dict(alcance="empresa", actor="titular", empresa_id=ajena, usuario_id=uid),  # no es de esa cuenta
        dict(alcance="datos_sii_todo", actor="titular"),
        dict(alcance="datos_sii", actor="titular", empresa_id=eid),  # sin decir cuál de las dos opciones de B4
        dict(alcance="firma", actor="consola"),
        dict(alcance="cuenta", actor="titular", usuario_id=True),
    ]
    with sesion() as s:
        for caso in casos:
            with pytest.raises(ValueError):
                supresiones.registrar_supresion(s, **caso)
        u = s.get(Usuario, uid)
        s.delete(u)
        s.flush()
        with pytest.raises(ValueError, match="ANTES de borrar"):
            supresiones.registrar_supresion(s, alcance="firma", actor="consola", filas=[u])
        s.rollback()
    with sesion() as s:  # empresa de su dueño, con o sin usuario_id
        for opcion in ("todo", "solo_sii"):
            supresiones.registrar_supresion(s, alcance=supresiones.ALCANCES_DATOS_SII[opcion], actor="titular",
                                            empresa_id=eid, usuario_id=uid)
        supresiones.registrar_supresion(s, alcance="empresa", actor="titular", empresa_id=eid)
        s.rollback()


# ---------------------------------------------------------------- 2C.1 rehacer después de restaurar

def test_copiar_borrar_restaurar_y_rehacer_la_cuenta_sigue_borrada(al_dia, aplicadores, tmp_path, capsys):
    """La prueba del plan (2C.1): con el registro de supresiones, restaurar una copia ya no devuelve una cuenta
    borrada después de esa copia."""
    b = al_dia

    @supresiones.aplicador(supresiones.ALCANCE_CUENTA)
    def _borrar_cuenta(s, filas):  # el de verdad lo pone 2B en app/miva/borrado.py
        s.execute(delete(Empresa).where(Empresa.usuario_id == filas[0].id))
        s.delete(filas[0])

    with sesion() as s:
        uid, eid = _cuenta(s)
        queda, _ = _cuenta(s, "queda@example.invalid", "22.222.222-2")
    copia = tmp_path / "copia.db"
    _copiar(b, copia)
    capsys.readouterr()
    with sesion() as s:  # la persona borra su cuenta después de la copia
        supresiones.registrar_supresion(s, alcance="cuenta", actor="titular", usuario_id=uid)
        s.execute(delete(Empresa).where(Empresa.usuario_id == uid))
        s.execute(delete(Usuario).where(Usuario.id == uid))
    [entrada] = _entradas(capsys.readouterr().out)
    # lo que entrega «gcloud logging read --format=json»: cada entrada en jsonPayload, con otros registros mezclados
    exportado = tmp_path / "supresiones.json"
    exportado.write_text(json.dumps([{"jsonPayload": {"message": "otra cosa", "evento": "limpiar"}},
                                     {"jsonPayload": entrada, "timestamp": entrada["registrada"]},
                                     {"jsonPayload": entrada}]), encoding="utf-8")
    _restaurar(b, copia)
    with sesion() as s:
        assert s.get(Usuario, uid) is not None, "la copia trae de vuelta la cuenta borrada"

    admin.main(["rehacer-supresiones", "--archivo", str(exportado), "--desde", ANTES, "--simular"])
    assert "se aplicarían: 1" in capsys.readouterr().out
    with sesion() as s:
        assert s.get(Usuario, uid) is not None, "simular no cambia nada"

    admin.main(["rehacer-supresiones", "--archivo", str(exportado), "--desde", ANTES])
    salida = capsys.readouterr().out
    assert "aplicadas: 1" in salida and "terminó bien" in salida
    with sesion() as s:
        assert s.get(Usuario, uid) is None and s.get(Empresa, eid) is None
        assert s.get(Usuario, queda) is not None, "las demás cuentas no se tocan"
        eventos = [(a.evento, a.detalle) for a in s.scalars(select(Auditoria).where(
            Auditoria.evento.in_([supresiones.EVENTO_REHECHA, supresiones.EVENTO_REHACER])).order_by(Auditoria.id))]
    assert eventos == [("supresion_rehecha", {"estado": "cuenta", "filas": 1, "usuario": uid}),
                       ("rehacer_supresiones", {"filas": 1, "estado": "ok"})]
    for evento, detalle in eventos:
        assert detalle_auditoria(evento, **detalle) == detalle

    admin.main(["rehacer-supresiones", "--archivo", str(exportado), "--desde", ANTES])  # se puede repetir
    assert "ya borradas en esta base: 1" in capsys.readouterr().out
    # lo registrado antes de la hora de la copia ya está en la copia: se salta
    admin.main(["rehacer-supresiones", "--archivo", str(exportado), "--desde",
                (AHORA + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")])
    assert "anteriores a la copia (se saltan): 1" in capsys.readouterr().out


def test_borrar_firma_se_registra_y_se_rehace_tras_restaurar(al_dia, aplicadores, tmp_path, capsys):
    from app.rutas import firmas as rf

    b = al_dia
    rut, rut_n = "11.111.111-1", "11111111-1"
    with sesion() as s:
        f = Firma(rut_hash=cifrador().indice(rut_n, "rut"), version_peticion="1", ip_hash="b" * 64,
                  confirmada=datetime(2026, 11, 20, 15, 0, tzinfo=timezone.utc), confirmada_dia=date(2026, 11, 20))
        f.sellar({"nombre": "Fulana Firmante", "rut": rut_n, "email": "fulana@example.invalid", "region": "Maule",
                  "revisar_caso": True, "noticias": False})
        s.add(f)
        contacto = rf._contacto_de_revision(s, {"nombre": "Fulana Firmante", "rut": rut_n,
                                                "email": "fulana@example.invalid"})
        s.flush()
        fid = f.id
    copia = tmp_path / "copia.db"
    _copiar(b, copia)
    capsys.readouterr()
    admin.main(["borrar-firma", rut])
    salida = capsys.readouterr().out
    [entrada] = _entradas(salida)
    assert entrada["alcance"] == "firma" and entrada["actor"] == "consola"
    assert {(o["tabla"], o["id"]) for o in entrada["objetivos"]} == {("firmas", fid), ("contactos", contacto)}
    for dato in ("Fulana", "example.invalid", "11111111", "11.111.111", "Maule", cifrador().indice(rut_n, "rut")):
        assert dato not in salida, dato
    exportado = tmp_path / "supresiones.jsonl"  # también una entrada por línea
    exportado.write_text(json.dumps(entrada) + "\n", encoding="utf-8")
    _restaurar(b, copia)
    with sesion() as s:
        assert s.get(Firma, fid) is not None and s.get(Contacto, contacto) is not None
    assert admin.rehacer_supresiones(str(exportado), ANTES) is True
    with sesion() as s:
        assert s.get(Firma, fid) is None and s.get(Contacto, contacto) is None


def test_rehacer_no_toca_una_fila_con_otra_huella_ni_un_alcance_sin_aplicador(al_dia, aplicadores, tmp_path, capsys):
    """Una fila con el mismo número pero otro sello (otra persona que tomó ese número) no se borra; un alcance cuyo
    aplicador no está (2B sin juntar) tampoco. En los dos casos la orden termina con error para revisar a mano."""
    with sesion() as s:
        uid, eid = _cuenta(s)
        otro, _ = _cuenta(s, "otro@example.invalid", "33.333.333-3")
    capsys.readouterr()
    with sesion() as s:
        supresiones.registrar_supresion(s, alcance="cuenta", actor="titular", usuario_id=uid)
        supresiones.registrar_supresion(s, alcance="empresa", actor="titular", empresa_id=eid)
    cuenta, empresa = _entradas(capsys.readouterr().out)
    with sesion() as s:  # otra fila tomó el número de la cuenta (otro sello): la huella no calza
        s.execute(sa.update(Usuario).where(Usuario.id == uid).values(sello="OtroSelloDePrueba12345"))
    exportado = tmp_path / "supresiones.json"
    exportado.write_text(json.dumps([cuenta, empresa, {"evento": "supresion", "version": 1, "id": "malo"}]),
                         encoding="utf-8")
    with pytest.raises(SystemExit) as fin:
        admin.main(["rehacer-supresiones", "--archivo", str(exportado), "--desde", ANTES])
    salida = capsys.readouterr().out
    assert fin.value.code == 1 and "REVISAR" in salida
    assert f"NO COINCIDE la huella (no se tocó; revisar a mano): {cuenta['id']}: usuarios:{uid}" in salida
    assert f"SIN APLICADOR para su alcance (no se tocó): {empresa['id']} (empresa)" in salida
    assert "entradas mal formadas en el archivo: 1" in salida
    with sesion() as s:
        assert s.get(Usuario, otro) is not None and s.get(Usuario, uid) is not None and s.get(Empresa, eid) is not None
        ultimo = s.scalars(select(Auditoria).where(Auditoria.evento == "rehacer_supresiones")).one()
        assert ultimo.detalle == {"filas": 0, "estado": "revisar"}
    with pytest.raises(SystemExit):
        admin.main(["rehacer-supresiones", "--archivo", str(exportado), "--desde", "2026-11-30 03:00"])  # sin zona


def test_validar_entrada_rechaza_formas_ajenas():
    def firmada(e):  # la entrada completa va firmada (revisión de Codex de la Etapa 2, hallazgo 8)
        return e | {"firma": supresiones.firmar_entrada(e)}

    buena = firmada({"evento": "supresion", "version": 2, "id": "a" * 32, "registrada": "2026-11-30T03:00:00Z",
                     "alcance": "empresa", "actor": "titular", "usuario_id": 3, "empresa_id": 4,
                     "objetivos": [{"tabla": "empresas", "id": 4, "huella": "f" * 64}]})
    assert supresiones.validar_entrada(buena)["registrada"] == datetime(2026, 11, 30, 3, tzinfo=timezone.utc)
    for opcion in ("datos_sii_todo", "datos_sii_solo_sii"):  # B4: las dos opciones quedan distinguidas
        assert supresiones.validar_entrada(firmada(buena | {"alcance": opcion}))["alcance"] == opcion
    with pytest.raises(supresiones.EntradaInvalida):
        supresiones.validar_entrada(firmada(buena | {"alcance": "datos_sii"}))
    cambios = [{"version": 1}, {"alcance": "datos_sii_todo"}, {"empresa_id": 5}, {"id": "x"}, {"alcance": "todo"}, {"actor": "Fulana Pérez"}, {"empresa_id": -1},
               {"registrada": "2026-11-30T03:00:00"}, {"objetivos": []},
               {"objetivos": [{"tabla": "no_existe", "id": 4, "huella": "f" * 64}]},
               {"objetivos": [{"tabla": "empresas", "id": 4, "huella": "F" * 64}]},
               {"objetivos": [{"tabla": "usuarios", "id": 4, "huella": "f" * 64}]},  # empresa apunta a usuarios
               {"objetivos": [{"tabla": "empresas", "id": "4; DROP", "huella": "f" * 64}]}]
    for cambio in cambios:
        with pytest.raises(supresiones.EntradaInvalida):
            supresiones.validar_entrada(buena | cambio)  # sin volver a firmar
        if "version" not in cambio and "alcance" not in cambio and "empresa_id" not in cambio:
            with pytest.raises(supresiones.EntradaInvalida):
                supresiones.validar_entrada(firmada(buena | cambio))  # ni firmada de nuevo
    entradas, malas = supresiones.leer_entradas(json.dumps(buena) + "\nno es json\n" + json.dumps(buena))
    assert len(entradas) == 1 and malas == 1


def test_cada_alcance_tiene_su_aplicador_con_el_borrado_de_2B():
    """Guardia para cuando se junte con 2B: cuenta, empresa y las dos opciones de datos del SII los registra app/miva/borrado.py."""
    pytest.importorskip("app.miva.borrado", reason="lo crea el lote 2B; al juntar esta prueba deja de saltarse")
    assert set(supresiones.cargar_aplicadores()) == supresiones.ALCANCES


def test_rehacer_supresiones_corre_con_llaves():
    assert "rehacer-supresiones" not in admin.SIN_LLAVES


# ---------------------------------------------------------------- 2C.2 respaldar

class _ClienteFalso:
    def __init__(self, estados: list, exportar: dict | None = None):
        self.estados, self.pedidos = list(estados), []
        self._exportar = exportar if exportar is not None else {"name": "op-123", "status": "PENDING"}

    def exportar(self, proyecto, instancia, cuerpo):
        self.pedidos.append(("exportar", proyecto, instancia, cuerpo))
        return self._exportar

    def operacion(self, proyecto, nombre):
        self.pedidos.append(("operacion", proyecto, nombre))
        estado = self.estados.pop(0)
        if isinstance(estado, Exception):
            raise estado
        return estado


@pytest.fixture
def entorno_respaldo(al_dia, monkeypatch):
    monkeypatch.setenv("RESPALDOS_BUCKET", "kickoffiva-prueba-respaldos")
    monkeypatch.setenv("CLOUD_SQL_INSTANCIA", "proyecto-x:southamerica-west1:kickoffiva-sql")
    return al_dia


def _respaldos() -> list[dict]:
    with sesion() as s:
        return [a.detalle for a in s.scalars(select(Auditoria).where(Auditoria.evento == "respaldar").order_by(Auditoria.id))]


def test_respaldar_espera_a_que_termine_la_operacion(entorno_respaldo, capsys):
    cliente = _ClienteFalso([{"name": "op-123", "status": "RUNNING"}, OSError("corte"), {"name": "op-123", "status": "DONE"}])
    dormidas = []
    uri = admin.respaldar(cliente=cliente, dormir=dormidas.append, reloj=lambda: 0.0)
    assert uri.startswith("gs://kickoffiva-prueba-respaldos/kickoffiva-") and uri.endswith(".sql.gz")
    _, proyecto, instancia, cuerpo = cliente.pedidos[0]
    assert (proyecto, instancia) == ("proyecto-x", "kickoffiva-sql")
    assert cuerpo["exportContext"]["uri"] == uri and cuerpo["exportContext"]["offload"] is True
    assert [p[0] for p in cliente.pedidos] == ["exportar", "operacion", "operacion", "operacion"]
    assert len(dormidas) == 3, "un corte de red al consultar no da por fallida la exportación"
    assert _respaldos() == [{"uri": uri, "estado": "ok"}]
    assert "Respaldo terminado" in capsys.readouterr().out


@pytest.mark.parametrize("estados, estado_auditoria, mensaje", [
    ([{"status": "DONE", "error": {"errors": [{"code": "ERROR_RDBMS", "message": "algo"}]}}], "falla", "ERROR_RDBMS"),
    ([OSError("1"), OSError("2"), OSError("3")], "sin_estado", "3 veces seguidas"),
])
def test_respaldar_sale_con_error_si_la_operacion_falla(entorno_respaldo, capsys, monkeypatch, estados,
                                                         estado_auditoria, mensaje):
    cliente = _ClienteFalso(estados)
    monkeypatch.setattr(admin, "_ClienteSqlAdmin", lambda: cliente)
    monkeypatch.setattr(admin.time, "sleep", lambda s: None)
    with pytest.raises(SystemExit) as fin:
        admin.main(["respaldar"])
    assert "respaldar:" in str(fin.value.code) and mensaje in str(fin.value.code)
    assert "algo" not in str(fin.value.code), "el texto del error de Cloud SQL no se copia"
    assert [d["estado"] for d in _respaldos()] == [estado_auditoria]


def test_respaldar_sin_terminar_dentro_de_la_espera_o_sin_operacion(entorno_respaldo):
    reloj = iter(range(0, 10_000, 100))
    cliente = _ClienteFalso([{"status": "RUNNING"}] * 50)
    with pytest.raises(admin.RespaldoFallido, match="sigue en curso"):
        admin.respaldar(cliente=cliente, dormir=lambda s: None, reloj=lambda: float(next(reloj)), espera_s=500)
    with pytest.raises(admin.RespaldoFallido, match="no devolvió la operación"):
        admin.respaldar(cliente=_ClienteFalso([], exportar={}), dormir=lambda s: None)
    assert [d["estado"] for d in _respaldos()] == ["sin_terminar", "falla"]


# ---------------------------------------------------------------- 2C.3 verificar-base

def test_verificar_base_revisa_las_tablas_de_la_base_2_0(al_dia):
    from app.miva import modelo_registros_sii as m2

    tablas = {m.__tablename__ for m in admin.modelos_base_2_0()}
    assert tablas == set(m2.TABLAS_2_0) | {"notificaciones_sii"}
    assert not tablas & {esp.tabla for esp in ct.ESPECIFICACIONES}

    def revision() -> dict:
        return {n: (ok, d) for n, ok, d in admin.verificar_base()}

    with sesion() as s:
        _, eid = _cuenta(s)
        f29 = m2.DeclaracionF29(empresa_id=eid, periodo_hash=cifrador().indice_partes("f29_declaraciones.periodo", eid,
                                                                                      "2026-10"), periodo="2026-10")
        s.add(f29)
        s.flush()
        fid = f29.id
    assert revision()["base 2.0: valores fuera de formato"][0] is True
    if al_dia.pg:
        assert revision()["base 2.0: restricciones de formato"][0] is True
        pytest.skip("en PostgreSQL la restricción de formato no deja guardar la fila mala")
    with sesion() as s:
        s.execute(sa.text("UPDATE f29_declaraciones SET datos_cifrados = 'v1.basura' WHERE id = :i"), {"i": fid})
    ok, detalle = revision()["base 2.0: valores fuera de formato"]
    assert ok is False and detalle == "f29_declaraciones=1"
    with sesion() as s:
        s.execute(sa.text("UPDATE f29_declaraciones SET periodo_hash = 'XYZ' WHERE id = :i"), {"i": fid})
    assert revision()["base 2.0: valores fuera de formato"] == (False, "f29_declaraciones=1")
    with pytest.raises(SystemExit):
        admin._imprimir_verificacion()


# ---------------------------------------------------------------- 2C.4 actor

def test_el_actor_es_la_identidad_de_la_ejecucion(monkeypatch):
    for var in ("CLOUD_RUN_EXECUTION", "CLOUD_RUN_JOB", "CLOUD_RUN_TASK_COUNT", "CLOUD_RUN_TASK_INDEX", "K_REVISION",
                "K_SERVICE"):
        monkeypatch.delenv(var, raising=False)
    assert admin._actor() == "consola" and supresiones.actor_ejecucion("sync-sii") == "sync-sii"
    monkeypatch.setenv("CLOUD_RUN_JOB", "kickoffiva-cifrar")
    assert admin._actor() == "kickoffiva-cifrar"
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", "kickoffiva-cifrar-x7k2p")
    assert admin._actor() == "kickoffiva-cifrar-x7k2p"
    monkeypatch.setenv("CLOUD_RUN_TASK_COUNT", "3")
    monkeypatch.setenv("CLOUD_RUN_TASK_INDEX", "2")
    assert admin._actor() == "kickoffiva-cifrar-x7k2p/t2"
    for var in ("CLOUD_RUN_EXECUTION", "CLOUD_RUN_JOB"):
        monkeypatch.delenv(var)
    monkeypatch.setenv("K_SERVICE", "kickoffiva-web")
    monkeypatch.setenv("K_REVISION", "kickoffiva-web-00042-abc")
    assert supresiones.actor_ejecucion() == "kickoffiva-web-00042-abc"


def test_cifrado_total_audita_con_el_actor_de_la_ejecucion(al_dia, monkeypatch):
    monkeypatch.setenv("CLOUD_RUN_JOB", "kickoffiva-cifrar")
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", "kickoffiva-cifrar-ab12c")
    monkeypatch.delenv("CLOUD_RUN_TASK_COUNT", raising=False)
    ct._auditar(al_dia.app, al_dia.tablas(), "cifrado_total_verificar", estado="ok")
    with sesion() as s:
        assert s.scalars(select(Auditoria.actor).where(Auditoria.evento == "cifrado_total_verificar")).one() == \
            "kickoffiva-cifrar-ab12c"
