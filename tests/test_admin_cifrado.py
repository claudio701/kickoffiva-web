"""Órdenes de administración sobre los sobres: `recifrar` por lotes y fila testigo, órdenes con y sin llaves,
`verificar-base` con las restricciones nuevas, `compactar`, reintento ante escrituras cruzadas y salidas sin datos
personales.

Las dos primeras pruebas vienen de tests/test_produccion.py (mudadas por el paquete P0). Creaban modelos pasando
al constructor el texto cifrado en formato v1, que ya no existe: se reescribieron con la misma intención (que
`recifrar` cubra todas las columnas cifradas y que no se caiga con una causa sin datos).

Casi todas corren sobre una base propia migrada con Alembic (la de tests/test_cifrado_total_migracion.py): en SQLite
siempre y en PostgreSQL, con la cuenta restringida de la aplicación, cuando hay servidor."""

from __future__ import annotations

import base64
import os
import subprocess
import sys
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy import Text, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.orm.exc import StaleDataError

from app import admin, cifrado, cifrado_total as ct, db, sobre
from app.cifrado import cifrador
from app.miva.modelo_sii import SincronizacionSii
from app.modelos import (Auditoria, Base, ConfigRemuneraciones, Contacto, Documento, Empresa, FeedbackChat, Firma,
                         Usuario)
from app.prescripcion.modelo import CausaPrescripcion, DiagnosticoPrescripcion
from app.seguridad import detalle_auditoria
from tests.test_cifrado_total_migracion import (MARCAS, base, en_la_0014, otras_llaves, traspasar,  # noqa: F401
                                                _url_admin)
from tests.test_sobre import uno_de_cada

RAIZ = Path(__file__).resolve().parents[1]
LLAVE_NUEVA = base64.b64encode(b"n" * 32).decode()
LLAVE_DE_PRUEBAS = base64.b64encode(b"d" * 32).decode()


@pytest.fixture
def al_dia(base):  # noqa: F811
    """Base vacía con todas las migraciones aplicadas; las órdenes de admin trabajan sobre ella."""
    base.subir("head")
    return base


def _sembrar_modelos(b, documentos: int = 7) -> dict:
    """Una fila de cada modelo con sobre (ayuda de tests/test_sobre.py) y varios documentos más."""
    with b.sesiones()() as s:
        ids = uno_de_cada(s)
        s.flush()
        empresa = s.scalars(select(Empresa)).first()
        for i in range(documentos):
            s.add(Documento(empresa_id=empresa.id, origen="sii", periodo="2026-10", libro="ventas", tipo_dte=33,
                            particion_hash=sobre.huella("documentos.particion", empresa.id, "2026-10", "ventas"),
                            folio=str(i), neto=1000 + i, iva=190, total=1190 + i))
        s.commit()
    return ids


def _contenidos(b) -> dict:
    """Lo que dice cada sobre de cada tabla, abierto con las llaves cargadas."""
    T = b.tablas()
    salida = {}
    with b.migrador.connect() as con:
        for m in sobre.REGISTRO:
            t = T[m.__tablename__]
            pk = list(t.primary_key.columns)[0].name
            salida[m.__tablename__] = {
                f[pk]: sobre.abrir_suelto(m, None if m.__dueno__ is None else f[m.__dueno__[1]], f["sello"], f[m.__sobre__])
                for f in con.execute(sa.select(t)).mappings()}
    return salida


def _ids_de_llave(b) -> dict[str, set[str]]:
    with b.migrador.connect() as con:
        return {m.__tablename__: {v.split(".")[1] for v in con.execute(sa.text(
            f"SELECT {m.__sobre__} FROM {m.__tablename__}")).scalars()} for m in sobre.REGISTRO}


# ---------------------------------------------------------------- recifrar

def test_recifrar_cubre_todas_las_columnas_cifradas():
    cubiertas = {(m.__tablename__, col) for m, col in admin.columnas_cifradas()}
    cifradas = {(t.name, c.name) for t in Base.metadata.tables.values() for c in t.columns
                if isinstance(c.type, Text) and "cifrad" in c.name and not c.name.startswith("sii_")}
    assert cifradas == cubiertas and len(cubiertas) == 24
    assert ("notificaciones_sii", "datos_cifrados") in cubiertas
    assert ("f29_declaraciones", "datos_cifrados") in cubiertas and ("giros_sii", "datos_cifrados") in cubiertas
    assert ("diagnosticos_prescripcion", "datos_cifrados") in cubiertas
    assert ("trabajadores", "datos_cifrados") in cubiertas
    assert ("conversaciones", "historial_cifrado") in cubiertas and ("cuentas", "nombre_cifrado") in cubiertas


def test_recifrar_con_la_misma_llave_no_toca_nada_ni_se_cae_con_una_causa_sin_datos(al_dia, capsys):
    b = al_dia
    with b.sesiones()() as s:
        u = Usuario(email_hash=cifrador().indice("recifrar@example.com", "email"))
        u.sellar({"nombre": "R", "password_hash": "x"})
        s.add(u)
        s.flush()
        d = DiagnosticoPrescripcion(usuario_id=u.id, categoria="jpl")
        s.add(d)
        s.flush()
        s.add(CausaPrescripcion(diagnostico_id=d.id, usuario_id=u.id, categoria="jpl"))  # causa sin datos propios
        s.commit()
    antes = b.volcar()
    r = admin.recifrar()
    assert r["filas"] == 0 and r["quedan"] == 0 and r["testigos"] == 0
    salida = capsys.readouterr().out
    assert "0 sobres vueltos a sellar" in salida and "no existe" in salida
    ahora = b.volcar()
    assert {t: f for t, f in ahora.items() if t != "auditoria"} == {t: f for t, f in antes.items() if t != "auditoria"}


def test_recifrar_por_lotes_con_llave_nueva_y_rehace_la_fila_testigo(al_dia, otras_llaves, capsys):  # noqa: F811
    """Rotación de la llave de datos: con la nueva activa y la anterior todavía configurada, `recifrar` vuelve a
    sellar todo por lotes (también las tablas cuya llave primaria no es `id` o es texto) y rehace la fila testigo.
    Después se puede quitar la llave anterior y todo sigue abriendo."""
    b = al_dia
    ids = _sembrar_modelos(b)
    assert ct.ejecutar(b.app).ok  # en una base ya contraída solo deja la fila testigo
    anterior = cifrador().id_activa
    assert all(v == {anterior} for v in _ids_de_llave(b).values())
    contenidos = _contenidos(b)
    with b.migrador.connect() as con:
        version_conversacion, testigo = con.execute(sa.text("SELECT version FROM conversaciones")).scalar_one(), \
            con.execute(sa.text("SELECT sello, sobre, huella FROM llaves_testigo")).one()
        total = sum(con.execute(sa.text(f"SELECT count(*) FROM {m.__tablename__}")).scalar_one() for m in sobre.REGISTRO)

    otras_llaves(llave_datos=LLAVE_NUEVA, llaves_anteriores=[LLAVE_DE_PRUEBAS])
    nueva = cifrador().id_activa
    assert nueva != anterior
    r = admin.recifrar(lote=3)  # 8 documentos en lotes de 3: varios lotes, una transacción cada uno
    assert r == {"filas": total, "quedan": 0, "testigos": 1, "llave": nueva}
    assert all(v == {nueva} for v in _ids_de_llave(b).values())
    assert f"{total} sobres vueltos a sellar con la llave {nueva}. Quedan 0" in capsys.readouterr().out
    with b.migrador.connect() as con:
        assert con.execute(sa.text("SELECT version FROM conversaciones")).scalar_one() == version_conversacion
        nuevo_testigo = con.execute(sa.text("SELECT sello, sobre, huella FROM llaves_testigo")).one()
        evento = con.execute(sa.text("SELECT detalle FROM auditoria WHERE evento = 'recifrar'")).scalar_one()
    assert nuevo_testigo.sobre != testigo.sobre and nuevo_testigo.sobre.startswith(f"v2.{nueva}.")
    assert (evento if isinstance(evento, dict) else __import__("json").loads(evento)) == {"filas": total, "llave": nueva}

    otras_llaves(llave_datos=LLAVE_NUEVA, llaves_anteriores=[])  # se quita la llave anterior
    with b.sesiones()() as s:
        cifrado.autoprueba(s)  # la fila testigo rehecha calza con la llave nueva sola
        assert s.get(Usuario, ids["usuario"]).rol == "abogado" and s.get(Empresa, ids["empresa"]).tasa_ppm == Decimal("0.25")
        assert s.get(ConfigRemuneraciones, ids["config"]).abrir()["mutual"] == "ACHS"  # llave primaria empresa_id
        assert s.get(Contacto, ids["contacto"]).abrir()["interes"] == "fiscalización"  # llave primaria de texto
        assert sorted(d.neto for d in s.scalars(select(Documento)))[:3] == [1000, 1001, 1002]
    assert _contenidos(b) == contenidos, "ningún sobre cambió de contenido"
    assert admin.recifrar(lote=3)["filas"] == 0  # repetir no vuelve a sellar nada

    # Control: sin rehacer la fila testigo, al quitar la llave anterior ningún proceso arrancaría
    with b.migrador.begin() as con:
        con.execute(sa.text("UPDATE llaves_testigo SET sello = :s, sobre = :o"), {"s": testigo.sello, "o": testigo.sobre})
    with b.sesiones()() as s, pytest.raises(RuntimeError, match="no abre el sobre testigo"):
        cifrado.autoprueba(s)


def test_recifrar_reintenta_una_vez_un_lote_que_choca_con_otro_proceso(al_dia, monkeypatch):
    b = al_dia
    _sembrar_modelos(b, documentos=2)
    original, llamadas = admin._recifrar_lote, []

    def con_un_choque(modelo, ultimo, lote):
        llamadas.append(modelo.__tablename__)
        if llamadas.count("documentos") == 1 and modelo is Documento:
            raise StaleDataError("otro proceso cambió la fila")
        return original(modelo, ultimo, lote)

    monkeypatch.setattr(admin, "_recifrar_lote", con_un_choque)
    assert admin.recifrar()["filas"] == 0
    assert llamadas.count("documentos") == 2  # el lote que chocó se repitió una vez
    monkeypatch.setattr(admin, "_recifrar_lote", lambda *a: (_ for _ in ()).throw(StaleDataError("siempre")))
    with pytest.raises(StaleDataError):
        admin.recifrar()  # si vuelve a chocar, no se esconde


# ---------------------------------------------------------------- escrituras cruzadas en rol y mandato

def test_rol_abogado_reintenta_si_otro_proceso_cambio_la_cuenta(al_dia, monkeypatch):
    b = al_dia
    correo = "abogada@example.invalid"
    with b.sesiones()() as s:
        u = Usuario(email_hash=cifrador().indice(correo, "email"))
        u.sellar({"nombre": "A", "email": correo, "password_hash": "!", "email_verificado": True})
        s.add(u)
        s.commit()
        uid = u.id
    auditar, intentos = admin._auditar, []

    def otro_proceso_escribe(s, evento, **claves):
        intentos.append(evento)
        if len(intentos) == 1:  # entre que la orden leyó la cuenta y la guarda, la web cambia la cuenta
            with b.sesiones()() as otra:
                otra.get(Usuario, uid).telefono_verificado = True
                otra.commit()
        auditar(s, evento, **claves)

    monkeypatch.setattr(admin, "_auditar", otro_proceso_escribe)
    assert admin.rol_abogado(correo) is True
    assert len(intentos) == 2
    with b.sesiones()() as s:
        u = s.get(Usuario, uid)
        assert (u.rol, u.telefono_verificado) == ("abogado", True), "no se pierde ninguno de los dos cambios"
        assert s.scalar(select(sa.func.count()).select_from(Auditoria).where(Auditoria.evento == "rol_abogado_asignado")) == 1
    assert admin.rol_abogado(correo, quitar=True) and admin.rol_abogado("nadie@example.invalid") is False
    with b.sesiones()() as s:
        assert s.get(Usuario, uid).rol is None


def test_verificar_mandato_escribe_la_marca_del_sobre_y_reintenta(al_dia, monkeypatch):
    b = al_dia
    with b.sesiones()() as s:
        u = Usuario()
        u.sellar({"nombre": "M", "password_hash": "!"})
        s.add(u)
        s.flush()
        e = Empresa(usuario_id=u.id, rut_hash="a" * 64)
        e.sellar({"nombre": "Pyme", "rut": "76.123.456-7"})
        s.add(e)
        s.commit()
        eid = e.id
    auditar, intentos = admin._auditar, []

    def chocar_una_vez(s, evento, **claves):
        intentos.append(evento)
        if len(intentos) == 1:
            raise StaleDataError("otro proceso cambió la fila")
        auditar(s, evento, **claves)

    monkeypatch.setattr(admin, "_auditar", chocar_una_vez)
    assert admin.verificar_mandato(eid) is True and len(intentos) == 2
    with b.sesiones()() as s:
        est = s.scalars(select(SincronizacionSii).where(SincronizacionSii.empresa_id == eid)).one()
        assert est.verificado is True and est.mandatario_verificado is not None
    assert admin.verificar_mandato(eid, quitar=True)
    with b.sesiones()() as s:
        est = s.scalars(select(SincronizacionSii).where(SincronizacionSii.empresa_id == eid)).one()
        assert est.verificado is False and est.mandatario_verificado is None
    assert admin.verificar_mandato(eid + 999) is False and admin.mandatos_por_verificar() == []


# ---------------------------------------------------------------- resumen del feedback

def test_resumen_feedback_abre_los_ultimos_votos_y_deja_los_que_traen_motivo(al_dia, monkeypatch, capsys):
    b = al_dia
    vacio = admin.resumen_feedback()
    assert vacio == {"util": 0, "no_util": 0, "total": 0, "porcentaje_util": None, "ultimos_motivos": []}
    with b.sesiones()() as s:
        s.add(FeedbackChat(util=False, motivo="antiguo", respuesta_id="a" * 12 + "-0"))
        for i in range(1, 9):
            s.add(FeedbackChat(util=i % 2 == 0, motivo=f"motivo_{i}" if i in (2, 5, 7) else None,
                               respuesta_id="a" * 12 + f"-{i}"))
        s.commit()
    with b.migrador.connect() as con:  # todo voto lleva sobre, con o sin motivo: la columna no dice cuál lo trae
        assert con.execute(sa.text("SELECT count(*) FROM feedback_chat WHERE motivo_cifrado IS NULL")).scalar_one() == 0
    r = admin.resumen_feedback(ultimos=2)
    assert (r["util"], r["no_util"], r["total"], r["porcentaje_util"]) == (4, 5, 9, 44.4)
    hoy = datetime.now(timezone.utc).date().isoformat()
    assert r["ultimos_motivos"] == [{"fecha": hoy, "util": False, "motivo": "motivo_7"},
                                    {"fecha": hoy, "util": False, "motivo": "motivo_5"}]
    assert [m["motivo"] for m in admin.resumen_feedback()["ultimos_motivos"]] == ["motivo_7", "motivo_5", "motivo_2", "antiguo"]
    monkeypatch.setattr(admin, "ULTIMOS_VOTOS", 5)  # solo se abren los últimos votos
    assert [m["motivo"] for m in admin.resumen_feedback()["ultimos_motivos"]] == ["motivo_7", "motivo_5"]
    monkeypatch.setattr(admin, "ULTIMOS_VOTOS", 200)
    # La orden imprime solo los totales: los motivos son texto de las personas y la salida de un trabajo va al registro
    capsys.readouterr()
    admin.main(["feedback-chat"])
    salida = capsys.readouterr().out
    assert salida.strip() == "Feedback del chat: 4 me sirvió, 5 no me sirvió (44.4 % útil, 9 votos)."
    admin.main(["feedback-chat", "--motivos"])  # pedidos, pero la salida no es una terminal: tampoco
    salida = capsys.readouterr().out
    assert "4 me sirvió" in salida and "motivo_" not in salida and "antiguo" not in salida
    assert "solo se muestran en una terminal" in salida
    with monkeypatch.context() as en_terminal:  # pedidos y en una terminal: ahí sí
        en_terminal.setattr(sys.stdout, "isatty", lambda: True, raising=False)
        admin.main(["feedback-chat", "--motivos"])
        salida = capsys.readouterr().out
        assert "- motivo_7" in salida and "+ motivo_2" in salida and "- antiguo" in salida
        admin.main(["feedback-chat"])  # en una terminal, sin pedirlos: solo los totales
        assert "motivo_" not in capsys.readouterr().out


# ---------------------------------------------------------------- órdenes con y sin llaves

def test_la_lista_de_ordenes_sin_llaves_y_la_autoprueba(al_dia, monkeypatch):
    assert admin.SIN_LLAVES == {"migrar", "respaldar", "parametros-remu", "compactar", "generar-llaves", "limpiar",
                                "limpiar-identity"}
    validaciones, autopruebas = [], []
    monkeypatch.setattr(admin, "config", type("C", (), {"validar_trabajo": lambda self, con_llaves=True:
                                                         validaciones.append(con_llaves)})())
    monkeypatch.setattr(admin.cifrado, "autoprueba", lambda sesion=None: autopruebas.append(sesion))
    for orden in sorted(admin.SIN_LLAVES):
        admin._preparar(orden)
    assert validaciones == [False] * 7 and autopruebas == [], "las órdenes sin llaves no cargan el cifrado"
    for orden in ("verificar-base", "recifrar", "exportar-firmas", "feedback-chat", "buscar-firma", "borrar-firma",
                  "abogado", "verificar-mandato", "cifrado-total"):
        admin._preparar(orden)
    assert validaciones[7:] == [True] * 9 and len(autopruebas) == 9
    assert all(s is not None for s in autopruebas[:-1]), "la autoprueba recibe una sesión: lee la fila testigo"
    # cifrado-total: el traspaso hace sus propias comprobaciones contra la base (testigo si existe; si no, llaves
    # contra los datos) y es la orden que crea el testigo: la autoprueba de partida va sin sesión (revisión cripto 7)
    assert autopruebas[-1] is None


def test_limpiar_identity_sin_llaves_lee_solo_reservas_y_usa_google_separado(al_dia, monkeypatch, capsys):
    """La orden no abre sobres: lee reservas por columnas y usa credenciales propias del ejecutor."""
    import json
    from dataclasses import replace
    from datetime import timedelta
    from types import SimpleNamespace
    import google.auth
    from app.miva import verificacion_sms as sms

    def no_cifrado(*_a, **_k):
        raise AssertionError("el barrido no debe cargar llaves ni abrir sobres")

    validaciones, consultas, solicitudes = [], [], []
    monkeypatch.setattr(admin, "config", SimpleNamespace(validar_trabajo=lambda con_llaves: validaciones.append(con_llaves)))
    monkeypatch.setattr(admin.cifrado, "autoprueba", no_cifrado)
    monkeypatch.setattr(sms, "cifrador", no_cifrado)
    monkeypatch.setattr(sms, "sesion", al_dia.sesiones().begin)
    monkeypatch.setattr(sms, "config", replace(sms.config, identity_platform_project_id="proyecto",
                                               identity_platform_tenant_id="tenant-temporal"))
    viejo = str(int((sms.base.ahora() - timedelta(days=3)).timestamp() * 1000))
    def transporte_google(url, method="GET", **kw):
        solicitudes.append((url, method))
        if method == "GET":
            datos = {"users": [{"localId": "temporal", "phoneNumber": "+56911111111", "createdAt": viejo,
                                 "lastLoginAt": viejo}]}
        else:
            datos = {}
        return SimpleNamespace(status=200, data=json.dumps(datos).encode())
    monkeypatch.setattr(sms, "_transporte_google", lambda: transporte_google)
    monkeypatch.setattr(google.auth, "default", lambda **_: (SimpleNamespace(token="falso", refresh=lambda _: None), None))
    def registrar(_con, _cursor, sentencia, _params, _contexto, _muchos):
        consultas.append(sentencia)
    sa.event.listen(al_dia.app, "before_cursor_execute", registrar)
    try:
        admin.main(["limpiar-identity", "--edad-horas", "48"])
    finally:
        sa.event.remove(al_dia.app, "before_cursor_execute", registrar)
    assert validaciones == [False] and "retiradas: 1" in capsys.readouterr().out
    assert len(solicitudes) == 2 and all("/tenants/tenant-temporal/" in u for u, _ in solicitudes)
    assert any("codigos_acceso" in sql for sql in consultas)
    assert not any("datos_cifrados" in sql or "sello" in sql for sql in consultas)


def _correr(orden: list[str], entorno: dict) -> subprocess.CompletedProcess:
    limpio = {k: v for k, v in os.environ.items() if k not in (
        "LLAVE_DATOS", "LLAVE_HMAC", "LLAVE_SII", "KMS_LLAVE", "LLAVES_MODO", "DATABASE_URL", "ENTORNO",
        "CLOUD_SQL_INSTANCIA", "K_SERVICE", "CLOUD_RUN_JOB")}
    return subprocess.run([sys.executable, "-B", "-m", "app.admin", *orden], cwd=RAIZ, capture_output=True, text=True,
                          timeout=180, env={**limpio, "PYTHON_DOTENV_DISABLED": "1", **entorno})


def test_migrar_sin_llaves_termina_bien_y_una_orden_con_datos_no_arranca(tmp_path):
    """El trabajo de migración corre con la cuenta del migrador y no recibe LLAVE_DATOS ni LLAVE_HMAC."""
    entorno = {"ENTORNO": "pruebas", "DATABASE_URL": f"sqlite:///{tmp_path / 'sin-llaves.db'}"}
    r = _correr(["migrar"], entorno)
    assert r.returncode == 0 and "Migraciones aplicadas." in r.stdout, r.stderr[-800:]
    with sa.create_engine(entorno["DATABASE_URL"]).connect() as con:
        assert con.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one() == "0017"
    for orden in (["limpiar"], ["compactar"]):  # las otras órdenes sin llaves que no salen a la red
        r = _correr(orden, entorno)
        assert r.returncode == 0, (orden, r.stderr[-800:])
    for orden in (["recifrar"], ["verificar-base"], ["cifrado-total", "verificar"], ["feedback-chat"]):
        r = _correr(orden, entorno)
        assert r.returncode != 0 and "Falta una llave de cifrado" in r.stderr, (orden, r.stderr[-800:])


@pytest.mark.skipif(_url_admin() is None, reason="requiere PostgreSQL")
def test_en_produccion_migrar_corre_sin_llaves_y_lo_demas_las_exige(base):  # noqa: F811
    if not base.pg:
        pytest.skip("solo PostgreSQL: en producción la base tiene que ser PostgreSQL")
    b = base
    entorno = {"ENTORNO": "produccion", "DATABASE_URL": b.migrador.url.render_as_string(hide_password=False),
               "APP_DB_ROL": os.environ["APP_DB_ROL"], "SII_DB_ROL": os.environ["SII_DB_ROL"], "DB_TIMEOUT_CONSULTA_MS": "0"}
    r = _correr(["migrar"], entorno)
    assert r.returncode == 0 and "Migraciones aplicadas." in r.stdout, r.stderr[-800:]
    assert b.revision() == "0017"
    r = _correr(["compactar", "--solo-analizar"], entorno)
    assert r.returncode == 0 and "ANALYZE en" in r.stdout, r.stderr[-800:]
    for orden in (["verificar-base"], ["recifrar"], ["cifrado-total", "ejecutar"]):
        r = _correr(orden, entorno)
        assert r.returncode != 0 and "Configuración de producción incompleta" in r.stderr and "LLAVE_DATOS" in r.stderr
    en_cloud_run = _correr(["migrar"], {**entorno, "ENTORNO": "desarrollo", "CLOUD_RUN_JOB": "kickoffiva-migrar"})
    assert en_cloud_run.returncode != 0 and "ENTORNO=produccion" in en_cloud_run.stderr


# ---------------------------------------------------------------- verificar-base y compactar

def test_verificar_base_y_compactar_no_aplican_en_sqlite(al_dia, capsys):
    if al_dia.pg:
        pytest.skip("caso de SQLite")
    r = admin.verificar_base()
    assert [(n, ok) for n, ok, _ in r] == [("migraciones al día", True), ("permisos y triggers", None),
                                           ("base 2.0: valores fuera de formato", True),  # lote 2C.3
                                           ("filas", True)]
    assert admin.compactar() is True and "no aplica en sqlite" in capsys.readouterr().out


def test_verificar_base_con_las_restricciones_nuevas(base, capsys):  # noqa: F811
    """PostgreSQL, con la cuenta de la aplicación: en la 0014 antes y después del traspaso, y en la 0015."""
    if not base.pg:
        pytest.skip("solo PostgreSQL: SQLite no tiene restricciones de formato ni permisos")
    b = base
    en_la_0014(b)

    def revisar() -> dict:
        return {nombre: (ok, detalle) for nombre, ok, detalle in admin.verificar_base()}

    r = revisar()  # 0014 recién aplicada: todavía no hay sellos ni sobres nuevos
    assert r["sin permiso de DDL"][0] and r["auditoría no se modifica"][0] and r["auditoría no se vacía"][0]
    assert r["triggers"][0] and "lineas_cuadradas" in r["triggers"][1] and "auditoria_sin_truncate" in r["triggers"][1]
    assert r["valores fuera de formato"][0] is False and "documentos=12" in r["valores fuera de formato"][1]
    assert r["restricciones de formato"] == (True, "25 de 25")
    assert r["columnas antiguas eliminadas"][0] is None and r["migraciones al día"][0] is None

    assert ct.ejecutar(b.app).ok
    r = revisar()
    assert r["valores fuera de formato"] == (True, "0 en sellos, sobres y huellas nuevas de las 15 tablas")
    assert not [n for n, (ok, _) in r.items() if ok is False]
    traspasar(b)
    b.subir("0015")
    r = revisar()
    assert not [n for n, (ok, _) in r.items() if ok is False], r
    assert r["restricciones de formato"] == (True, "34 de 34") and r["columnas antiguas eliminadas"] == (True, "ninguna queda")
    assert "lineas_cuadradas" not in r["triggers"][1] and r["triggers"][0], "después de la 0015 ya no se exige"
    admin.main(["verificar-base"])
    assert "[FALLA]" not in capsys.readouterr().out

    with b.migrador.begin() as con:  # si alguien quita una restricción o un disparador, se nota
        con.execute(sa.text("ALTER TABLE documentos DROP CONSTRAINT ck_documentos_datos_cifrados_v2"))
        con.execute(sa.text("DROP TRIGGER auditoria_sin_truncate ON auditoria"))
        con.execute(sa.text("UPDATE documentos SET datos_cifrados = 'texto legible' WHERE id = (SELECT min(id) FROM documentos)"))
    r = revisar()
    assert r["restricciones de formato"][0] is False and "ck_documentos_datos_cifrados_v2" in r["restricciones de formato"][1]
    assert r["triggers"][0] is False and "faltan: auditoria_sin_truncate" in r["triggers"][1]
    assert r["valores fuera de formato"] == (False, "documentos=1")
    with pytest.raises(SystemExit):
        admin.main(["verificar-base"])


def test_compactar_y_las_estadisticas_que_deja_limpiar(base, capsys):  # noqa: F811
    """PostgreSQL 16: la cuenta de la aplicación no puede rehacer las estadísticas (no es dueña de las tablas), así
    que después de «limpiar» siguen guardando valores de muestra de lo vaciado hasta que el migrador corre
    «compactar». De una tabla que quedó vacía (lineas_asiento) no se pueden rehacer: se van con la 0015."""
    if not base.pg:
        pytest.skip("solo PostgreSQL")
    b = base
    en_la_0014(b)
    with b.migrador.begin() as con:
        con.exec_driver_sql("ANALYZE")  # como las deja el servidor con el uso normal

    def muestras(columna: str, tabla: str) -> str | None:
        with b.app.connect() as con:  # las ve cualquiera que pueda leer la tabla
            return con.execute(sa.text("SELECT histogram_bounds::text FROM pg_stats WHERE tablename = :t AND attname = :c"),
                               {"t": tabla, "c": columna}).scalar()

    assert "ZZMARCAGLOSA" in muestras("glosa", "asientos") and "918273641" in muestras("debe", "lineas_asiento")
    assert ct.ejecutar(b.app).ok and ct.verificar(b.app).ok
    limpia = ct.limpiar(b.app)
    assert limpia.ok and any(n.startswith("PENDIENTE: las estadísticas") for n in limpia.notas), limpia.lineas()
    assert "ZZMARCAGLOSA" in muestras("glosa", "asientos"), "el ANALYZE de la cuenta de la aplicación no tuvo efecto"
    revision = {n: ok for n, ok, _ in admin.verificar_base()}
    assert revision["estadísticas sin valores antiguos"] is False

    assert admin.compactar() is False  # con la cuenta de la aplicación se niega y lo dice
    assert "no es dueña de" in capsys.readouterr().out
    b._monkeypatch.setattr(db, "motor", lambda: b.migrador)  # ahora, como el migrador
    b._monkeypatch.setattr(db, "_fabrica", lambda: sessionmaker(bind=b.migrador, expire_on_commit=False))
    assert admin.compactar(solo_analizar=True) is True
    salida = capsys.readouterr().out
    assert "ANALYZE en 17 de 17 tablas" in salida and "lineas_asiento está vacía" in salida
    assert muestras("glosa", "asientos") is None and muestras("neto", "documentos") is None
    assert "918273641" in muestras("debe", "lineas_asiento"), "PostgreSQL no rehace las estadísticas de una tabla vacía"
    assert admin.compactar() is True and "VACUUM (FULL, ANALYZE) en 17 de 17 tablas" in capsys.readouterr().out
    b._monkeypatch.setattr(db, "motor", lambda: b.app)
    b._monkeypatch.setattr(db, "_fabrica", lambda: sessionmaker(bind=b.app, expire_on_commit=False))
    revision = {n: ok for n, ok, _ in admin.verificar_base()}
    assert revision["estadísticas sin valores antiguos"] is True

    b.subir("0015")
    assert muestras("debe", "lineas_asiento") is None  # la tabla ya no existe
    b._monkeypatch.setattr(db, "motor", lambda: b.migrador)
    b._monkeypatch.setattr(db, "_fabrica", lambda: sessionmaker(bind=b.migrador, expire_on_commit=False))
    assert admin.compactar() is True and "en 16 de 16 tablas" in capsys.readouterr().out
    with b.migrador.connect() as con:
        eventos = [d if isinstance(d, dict) else __import__("json").loads(d) for d in con.execute(sa.text(
            "SELECT detalle FROM auditoria WHERE evento = 'compactar' ORDER BY id")).scalars()]
    assert eventos == [{"estado": "solo_analizar"}, {"estado": "completo"}, {"estado": "completo"}]


# ---------------------------------------------------------------- las órdenes del traspaso desde la línea de comandos

def test_cifrado_total_desde_la_linea_de_comandos(base, capsys):  # noqa: F811
    b = base
    b.subir("0013")
    with pytest.raises(SystemExit) as salida:
        admin.main(["cifrado-total", "ejecutar"])
    assert "necesita la migración 0014" in str(salida.value.code)
    b.bajar("base")
    en_la_0014(b)
    capsys.readouterr()
    for orden in ("ejecutar", "verificar", "limpiar"):
        admin.main(["cifrado-total", orden])
        texto = capsys.readouterr().out
        assert f"cifrado-total {orden}: terminó bien." in texto and "tiempo total" in texto
        assert not [m for m in MARCAS if m in texto], "una orden imprimió contenido"
    T = b.tablas()
    with b.migrador.begin() as con:
        con.execute(T["cuentas"].update().values(sello=None).where(T["cuentas"].c.id == 1))
    with pytest.raises(SystemExit) as salida:
        admin.main(["cifrado-total", "verificar"])
    assert salida.value.code == 1 and "TERMINÓ CON ERROR" in capsys.readouterr().out


# ---------------------------------------------------------------- lo que imprimen y auditan las demás órdenes

def test_buscar_exportar_y_limpiar_no_imprimen_datos_personales(al_dia, capsys, tmp_path, monkeypatch):
    b = al_dia
    rut = "11.111.111-1"
    with b.sesiones()() as s:
        # día fijo (no `date.today()`): la prueba no puede depender del día en que se corre, porque más abajo exige
        # que en el listado no aparezcan ciertas fechas
        f = Firma(rut_hash=cifrador().indice("11111111-1", "rut"), version_peticion="1", ip_hash="b" * 64,
                  confirmada=datetime(2026, 11, 20, 15, 0, tzinfo=timezone.utc), confirmada_dia=date(2026, 11, 20))
        f.sellar({"nombre": "Fulana Firmante", "rut": "11111111-1", "email": "fulana@example.invalid", "region": "Maule",
                  "revisar_caso": False, "noticias": False})
        s.add(f)
        s.commit()
    admin.buscar_firma(rut)
    salida = capsys.readouterr().out
    assert salida.startswith("Firmó: creada") and "confirmada" in salida
    assert "Fulana" not in salida and "example.invalid" not in salida and "Maule" not in salida
    admin.main(["buscar-firma", rut, "--datos"])  # la salida de la prueba no es una terminal: tampoco los muestra
    salida = capsys.readouterr().out
    assert "Fulana" not in salida and "solo se muestran en una terminal" in salida
    with monkeypatch.context() as en_terminal:
        en_terminal.setattr(sys.stdout, "isatty", lambda: True, raising=False)
        admin.buscar_firma(rut, datos=True)
        assert "Fulana Firmante · fulana@example.invalid · Maule" in capsys.readouterr().out
    admin.buscar_firma("22.222.222-2")
    assert capsys.readouterr().out.strip() == "Ese RUT no ha firmado."

    # el listado para presentar la petición: nombre, región y día de confirmación; el RUT y el correo no van (el
    # texto de adhesión que aceptó cada persona solo autoriza a incluir su nombre y su región)
    with b.sesiones()() as s:
        # dos firmas más: una confirmada a las 21:30 de Chile del 24-11-2026 (en UTC ya era el día 25) y una antigua
        # sin el día guardado, confirmada a las 21:00 de Chile del 01-07-2026 (en UTC, la 01:00 del día 2)
        for rut_n, nombre, region, instante, dia in (
                ("33333333-3", "Zutana Tarde", "Ñuble", datetime(2026, 11, 25, 0, 30, tzinfo=timezone.utc), date(2026, 11, 24)),
                ("44444444-4", "Mengano Antiguo", "Biobío", datetime(2026, 7, 2, 1, 0, tzinfo=timezone.utc), None)):
            otra = Firma(rut_hash=cifrador().indice(rut_n, "rut"), version_peticion="1", ip_hash="b" * 64,
                         confirmada=instante, confirmada_dia=dia)
            otra.sellar({"nombre": nombre, "rut": rut_n, "email": "otra@example.invalid", "region": region,
                         "revisar_caso": True, "noticias": True})
            s.add(otra)
        s.commit()
    archivo = tmp_path / "firmas.csv"
    admin.exportar_firmas(str(archivo))
    impreso = capsys.readouterr().out
    assert impreso.strip() == f"3 firmas exportadas a {archivo}. El RUT y el correo no se exportan."
    contenido = archivo.read_text(encoding="utf-8-sig")
    lineas = contenido.splitlines()
    assert lineas[0] == "nombre,region,fecha_confirmacion"
    assert lineas[1] == "Fulana Firmante,Maule,2026-11-20"  # el día guardado en `confirmada_dia`
    # la fecha es el día de Chile en que se confirmó, no la fecha UTC del instante (que cae en el día siguiente)
    assert lineas[2:] == ["Zutana Tarde,Ñuble,2026-11-24", "Mengano Antiguo,Biobío,2026-07-01"]
    for dato in ("11.111.111-1", "11111111-1", "111111111", "11111111", "33333333", "33.333.333", "44444444", "rut",
                 "fulana@example.invalid", "example", "2026-11-25", "2026-07-02"):
        assert dato not in contenido, dato
    # la ayuda de la orden dice lo mismo
    for pedido in (["-h"], ["exportar-firmas", "-h"]):
        with pytest.raises(SystemExit) as salida_ayuda:
            admin.main(pedido)
        ayuda = " ".join(capsys.readouterr().out.split())
        assert salida_ayuda.value.code == 0 and "nombre, región y día de confirmación" in ayuda and "sin RUT ni correo" in ayuda
    assert "nombre, región y día de confirmación" in admin.__doc__ and "sin RUT ni correo" in admin.__doc__
    admin.limpiar()
    admin.borrar_firma(rut)
    assert "Fulana" not in capsys.readouterr().out
    with b.sesiones()() as s:
        registrados = [(a.evento, a.actor, a.detalle) for a in s.scalars(select(Auditoria).order_by(Auditoria.id))]
    assert [e for e, _, _ in registrados] == ["buscar_firma", "buscar_firma", "buscar_firma", "buscar_firma",
                                              "exportar_firmas", "limpiar", "borrar_firma"]
    assert {actor for _, actor, _ in registrados} == {"consola"}, "nunca el usuario del computador"
    for evento, _, detalle in registrados:  # todo detalle pasa por el catálogo cerrado
        assert detalle_auditoria(evento, **detalle) == detalle
    monkeypatch.setenv("CLOUD_RUN_JOB", "kickoffiva-limpiar")
    assert admin._actor() == "kickoffiva-limpiar"


def test_borrar_firma_borra_tambien_el_contacto_que_nacio_de_su_casilla_de_revision(al_dia, capsys):
    """Quien firmó con «revisar mi caso» y confirmó tiene, además de la firma, un contacto LEA- con su nombre, RUT,
    correo y la constancia de que firmó (app/rutas/firmas.py, _contacto_de_revision). La supresión borra los dos en
    la misma transacción y no toca la revisión gratis que la misma persona pidió por otro camino ni el contacto de
    otro RUT. La salida trae solo el código LEA-; la auditoría, el id de la firma y cuántos contactos se borraron."""
    from app.rutas import firmas as rf

    assert admin.ORIGEN_FIRMA == rf.ORIGEN
    b = al_dia
    rut, rut_n, otro, otro_n = "11.111.111-1", "11111111-1", "22.222.222-2", "22222222-2"
    with b.sesiones()() as s:
        f = Firma(rut_hash=cifrador().indice(rut_n, "rut"), version_peticion="1", ip_hash="b" * 64,
                  confirmada=datetime(2026, 11, 20, 15, 0, tzinfo=timezone.utc), confirmada_dia=date(2026, 11, 20))
        f.sellar({"nombre": "Fulana Firmante", "rut": rut_n, "email": "fulana@example.invalid", "region": "Maule",
                  "revisar_caso": True, "noticias": False})
        s.add(f)
        propio = rf._contacto_de_revision(s, {"nombre": "Fulana Firmante", "rut": rut_n, "email": "fulana@example.invalid"})
        ajeno = rf._contacto_de_revision(s, {"nombre": "Otra Persona", "rut": otro_n, "email": "otra@example.invalid"})
        revision = Contacto(id="LEA-0000beef", tipo="lead", canal="web")  # la revisión gratis, pedida aparte
        revision.sellar({"canal": "web", "usuario": "fulana@example.invalid", "nombre": "Fulana Firmante", "rut": rut_n,
                         "correo": "fulana@example.invalid", "telefono": "", "interes": "revision_tributaria",
                         "resumen": "Quiere revisar su IVA.", "mandato_digital": False, "origen": "revision"})
        s.add(revision)
        s.flush()
        id_firma = f.id
        s.commit()
    capsys.readouterr()
    admin.main(["borrar-firma", rut])
    salida = capsys.readouterr().out
    # la primera línea es la entrada del registro de supresiones (lote 2C.1, JSON sin datos: tests/test_e2_2C.py)
    assert [l for l in salida.splitlines() if not l.startswith('{"severity"')] == ["Firma borrada.", f"También se borró el contacto de la revisión pedida al firmar: {propio}."
                                   " Si el equipo ya lo estaba atendiendo, que lo cierre."]
    for dato in ("Fulana", "example.invalid", "11111111", "11.111.111", "Maule"):
        assert dato not in salida, dato
    with b.sesiones()() as s:
        assert s.scalar(select(Firma)) is None
        assert set(s.scalars(select(Contacto.id))) == {ajeno, "LEA-0000beef"}
    admin.borrar_firma(rut)
    assert capsys.readouterr().out.strip() == "Ese RUT no ha firmado."
    # un contacto que quedó huérfano (su firma se borró antes de que esta orden borrara también el contacto)
    admin.borrar_firma(otro)
    assert capsys.readouterr().out.splitlines()[1] == "Ese RUT no tenía firma."
    with b.sesiones()() as s:
        assert set(s.scalars(select(Contacto.id))) == {"LEA-0000beef"}
        detalles = [a.detalle for a in s.scalars(select(Auditoria).where(Auditoria.evento == "borrar_firma")
                                                 .order_by(Auditoria.id))]
    assert detalles == [{"id": id_firma, "contactos": 1}, {"id": 0, "contactos": 1}]
    for d in detalles:
        assert detalle_auditoria("borrar_firma", **d) == d
    ayuda = " ".join(admin.__doc__.split())
    assert "borra la firma de un RUT y el contacto que nació de su casilla «revisar_caso»" in ayuda
