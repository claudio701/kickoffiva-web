"""Canario del cifrado total (diseño j.1 y correcciones P8). La promesa es «todo cifrado»: en la base no queda
ningún dato personal ni tributario legible. Esta prueba lo demuestra de punta a punta, sin depender de que alguien
se acuerde de una columna:

1. Usa las funciones del sistema, por sus rutas reales, con datos que llevan marcas inconfundibles
   (tests/canario/marcas.py): dos titulares, A y B, con todos sus valores distintos.
2. Después busca cada marca, en todas sus formas, en TODAS las tablas y columnas de la base (descubiertas por
   reflexión), en el volcado y en el archivo de la base, en los registros, en lo que imprimen las órdenes, en lo
   que se envía hacia afuera y en lo que se responde a quien no es dueño de los datos. Si aparece una, falla y
   dice dónde.
3. Lo único que puede quedar en claro está declarado columna por columna, con su motivo, en
   tests/canario/declaradas.py; una columna nueva sin declarar hace fallar la prueba.

El buscador se prueba a sí mismo (sección «control»): una marca plantada en una columna en claro, en un registro o
en una salida se encuentra; la misma marca dentro de un sobre sellado no. Sin ese control, un canario que no
encuentra nada no probaría nada.

Corre sobre una base aparte (SQLite: archivo nuevo; PostgreSQL: base nueva migrada, con
tests/canario/ejecutar_postgresql.py o con el ejecutor del repositorio), así que no deja nada en la base que usan
las demás pruebas.

RECORRIDOS QUE ESPERAN A OTRO PAQUETE. Cada recorrido es una función aparte. Los que hoy no pueden terminar porque
su paquete todavía no entrega están en `ESPERA`, con el paquete y el motivo: se ejecutan igual, quedan como «falla
esperada» y el resumen del final de la corrida dice en qué paso se detuvo cada uno. Una falla esperada solo cubre
«no pudo terminar» (`RecorridoIncompleto`). Lo que hoy sí queda a la vista por código sin convertir está, una por
una, en `HALLAZGOS_EN_ESPERA` y `PROBLEMAS_EN_ESPERA`, también con su paquete. EN LA INTEGRACIÓN ESOS TRES
DICCIONARIOS SE VACÍAN Y TODO TIENE QUE PASAR."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import MetaData, Table, select, text
from sqlalchemy.orm import Session

import tests.canario as canario
from tests.canario import buscador, declaradas
from tests.canario import marcas as M
from tests.canario.ambiente import HallazgoCanario, RecorridoIncompleto, montar, revisar_salida
from tests.canario.buscador import Buscador, informe, revisar_base
from tests.canario.red import ANTHROPIC, AVISOS, RESEND, URL_AVISOS, WHATSAPP

RAIZ = Path(__file__).resolve().parent.parent
DIR_SII = Path(__file__).resolve().parent / "canario" / "sii"

# ---------------------------------------------------------------- lo que espera a otro paquete
# EN LA INTEGRACIÓN ESTOS TRES DICCIONARIOS QUEDAN VACÍOS Y TODO TIENE QUE PASAR.
#
# ESPERA: recorrido -> (paquete, por qué hoy no puede terminar). Se ejecuta igual y queda como falla esperada solo
# si no pudo terminar (RecorridoIncompleto); una marca a la vista es una falla de verdad también hoy.
ESPERA: dict[str, tuple[str, str]] = {}

# HALLAZGOS_EN_ESPERA: (lugar, comienzo del nombre de la marca) -> (paquete, qué falta). Marcas que hoy SÍ quedan
# a la vista por código que su paquete todavía no convierte. Se anotan en el resumen de la corrida y no hacen
# fallar; cualquier otra marca, en cualquier otro lugar, falla.
HALLAZGOS_EN_ESPERA: dict[tuple[str, str], tuple[str, str]] = {}

# PROBLEMAS_EN_ESPERA: trozo del problema -> (paquete, qué falta). Lo mismo para la auditoría con claves prohibidas.
PROBLEMAS_EN_ESPERA: dict[str, tuple[str, str]] = {}


def espera(nombre: str):
    """Marca un recorrido que está en `ESPERA` como falla esperada, nombrando al paquete."""
    def decorar(fn):
        if nombre not in ESPERA:
            return fn
        paquete, motivo = ESPERA[nombre]
        return pytest.mark.xfail(raises=RecorridoIncompleto, strict=False, reason=f"espera {paquete}: {motivo}")(fn)
    return decorar


RECORRIDOS = ["cuentas", "empresa", "empleador", "sii[A]", "sii[B]", "libros[A]", "libros[B]", "clasificar con IA",
              "subida a mano", "remuneraciones[A]", "remuneraciones[B]", "prescripcion[A]", "prescripcion[B]",
              "revision gratis", "firma", "chat", "whatsapp", "proveedores con error", "administracion", "cruces"]


@pytest.fixture(scope="module")
def amb():
    with montar() as ambiente:
        ambiente.hallazgos_en_espera, ambiente.problemas_en_espera = HALLAZGOS_EN_ESPERA, PROBLEMAS_EN_ESPERA
        yield ambiente
        for nombre in RECORRIDOS:
            estado = ambiente.estado.get(nombre, "no se ejecutó")
            if estado != "completo":
                base_ = nombre.split("[")[0]
                quien = f" (espera {ESPERA[base_][0]})" if base_ in ESPERA else " (SIN ANOTAR EN ESPERA)"
                canario.RESUMEN.append(f"recorrido «{nombre}»{quien}: {estado}")
        for texto_, veces in sorted(ambiente.tolerados.items()):
            canario.RESUMEN.append(f"a la vista hoy, {veces} veces: {texto_}")


def _limpio(t: str) -> str:
    return re.sub(r"\s+", " ", t).strip()


def _codigo_por_whatsapp(amb, telefono: str) -> str:
    for s in reversed(amb.red.hacia(WHATSAPP)):
        d = s.json() or {}
        if d.get("to") == telefono and d.get("type") == "template":
            return d["template"]["components"][0]["parameters"][0]["text"]
    raise RecorridoIncompleto("el código de ingreso no salió por WhatsApp")


def _codigo_por_correo(amb, email: str) -> str:
    for c in reversed(amb.red.correos()):
        m = re.match(r"(\d{6})\b", c["subject"])
        if c["to"] == email and m:
            return m.group(1)
    raise RecorridoIncompleto("el código de ingreso no salió por correo")


def _empresa(j) -> dict:
    return {"nombre": j.empresa_nombre, "rut": j.empresa_rut}


# ================================================================ las marcas y los archivos

def test_las_marcas_no_se_confunden_entre_si():
    """Ninguna forma de una marca aparece dentro de otra marca: un hallazgo siempre dice de quién es el dato."""
    assert M.confusiones() == []
    assert len({m.nombre for m in M.TODAS}) == len(M.TODAS)
    from app import rut

    for m in M.TODAS:
        if m.tipo == "rut":
            assert rut.valido(m.valor) and 40_000_000 <= int(m.valor.split("-")[0]) < 50_000_000, m


def test_los_archivos_simulados_del_sii_traen_las_marcas():
    """Los libros de tests/canario/sii/ son los que lee el conector simulado; tienen que calzar con las marcas."""
    from app.miva import rcv

    for j in (M.A, M.B):
        for libro, documentos in (("ventas", j.ventas), ("compras", j.compras)):
            archivo = DIR_SII / f"{j.empresa_rut_norm}_{j.libros_periodo}_{libro}.csv"
            leido, lineas = rcv.leer(archivo.read_bytes())
            assert leido == libro and len(lineas) == len(documentos)
            for linea, d in zip(lineas, documentos):
                assert (linea.rut, linea.razon_social, linea.folio, linea.neto, linea.iva, linea.total) == \
                    (d.rut_norm, d.razon, d.folio, d.neto, d.iva, d.total)
                assert linea.fecha.strftime("%Y-%m") == j.libros_periodo and linea.total == linea.neto + linea.iva
        ilegible = (DIR_SII / f"{j.empresa_rut_norm}_{j.periodo_ilegible}_compras.csv").read_bytes()
        assert j.celda_ilegible.encode() in ilegible
        with pytest.raises(rcv.RCVInvalido):
            rcv.leer(ilegible)
    b = Buscador(M.TODAS)
    for archivo in DIR_SII.glob("*.csv"):
        assert b.en_texto(archivo.read_text(encoding="utf-8"), "archivo"), archivo.name


# ================================================================ control del propio canario
# Marcas de control, distintas de las de los recorridos: lo que se planta aquí no ensucia el resto.

CONTROL = M.inferir({
    "control.nombre": "Zqxtestigoñandú", "control.rut": "40.521.867-4", "control.monto": 918273641,
    "control.telefono": "+56 9 4152 6379", "control.correo": "zqxcontrol@canario.invalid", "control.periodo": "2016-02",
    "control.fecha": "2016-02-29", "control.frase": "Zqxplantada dos palabras"}, "X")


def _control() -> dict:
    return {m.nombre.split(".")[1]: m for m in CONTROL}


def _insertar(con, tabla: str, **valores) -> None:
    """INSERT directo en una tabla de la base (reflejada: sin pasar por los modelos)."""
    con.execute(Table(tabla, MetaData(), autoload_with=con).insert().values(**valores))


def _borrar_tabla(amb, tabla: str) -> None:
    """En SQLite una tabla creada dentro de una transacción puede sobrevivir a su vuelta atrás: se borra a mano."""
    with amb.base.motor_lectura.begin() as con:
        con.execute(text(f"DROP TABLE IF EXISTS {tabla}"))


def _fila_auditoria(con, detalle: dict, actor: str = "canario", evento: str = "control_canario") -> None:
    _insertar(con, "auditoria", evento=evento, actor=actor, detalle=detalle, creado=datetime.now(timezone.utc))


@pytest.mark.parametrize("que, sembrar, esperadas", [
    ("texto con ñ dentro de un JSON", lambda c: {"nota": "ZQXTESTIGOÑANDÚ"}, {"control.nombre"}),
    ("período y fecha", lambda c: {"periodo": "2016-02", "dia": "29/02/2016"}, {"control.periodo", "control.fecha"}),
    ("monto como número", lambda c: {"documentos": 918273641}, {"control.monto"}),
    ("monto con puntos de miles", lambda c: {"total": "$ 918.273.641"}, {"control.monto"}),
    ("RUT sin puntos ni guion", lambda c: {"rut": "405218674"}, {"control.rut"}),
    ("RUT con puntos", lambda c: {"rut": "40.521.867-4"}, {"control.rut"}),
    ("teléfono con espacios", lambda c: {"tel": "+56 9 4152 6379"}, {"control.telefono"}),
    ("correo", lambda c: {"para": "ZqxControl@Canario.Invalid"}, {"control.correo"}),
    ("base64 simple", lambda c: {"x": base64.b64encode("rut 40521867-4 de Zqxtestigoñandú".encode()).decode()},
     {"control.rut", "control.nombre"}),
    ("hexadecimal", lambda c: {"x": "zqxcontrol@canario.invalid".encode().hex()}, {"control.correo"}),
])
def test_control_una_marca_plantada_en_una_columna_en_claro_se_encuentra(amb, que, sembrar, esperadas):
    """Se planta en `auditoria.detalle` (columna declarada en claro) y se deshace al terminar."""
    with amb.base.motor_lectura.connect() as con:
        tx = con.begin()
        try:
            assert not revisar_base(con, CONTROL).hallazgos
            _fila_auditoria(con, sembrar(con))
            r = revisar_base(con, CONTROL)
            assert {h.marca.nombre for h in r.hallazgos} >= esperadas, (que, r.informe())
            assert all(h.donde == "base: auditoria.detalle" for h in r.hallazgos), r.informe()
            assert "auditoria" in r.tablas and r.celdas > 0
        finally:
            tx.rollback()


def test_control_la_marca_se_encuentra_en_cualquier_columna_y_tipo(amb):
    """Otras columnas en claro, con otros tipos: texto corto, entero, fecha. El buscador no tiene lista de
    columnas: las descubre, así que una columna nueva queda cubierta sola (aquí, una tabla recién creada)."""
    c = _control()
    with amb.base.motor_lectura.connect() as con:
        tx = con.begin()
        try:
            _fila_auditoria(con, {}, actor=c["frase"].valor.upper())
            _insertar(con, "parametros_mensuales", periodo=c["periodo"].valor, datos={}, fuente="teléfono 941526379",
                      actualizado=datetime.now(timezone.utc))
            _insertar(con, "codigos_acceso", telefono_hash="a" * 64, codigo_hash="a" * 64, intentos=int(c["monto"].valor),
                      usado=False, vence=datetime(2016, 2, 29, 12, tzinfo=timezone.utc),
                      creado=datetime(2016, 2, 29, 12, tzinfo=timezone.utc))
            con.execute(text("CREATE TABLE canario_tabla_nueva (id INTEGER PRIMARY KEY, columna_nueva TEXT)"))
            con.execute(text("INSERT INTO canario_tabla_nueva (id, columna_nueva) VALUES (1, :v)"), {"v": c["correo"].valor})
            r = revisar_base(con, CONTROL)
            lugares = {(h.donde, h.marca.nombre) for h in r.hallazgos}
            assert ("base: auditoria.actor", "control.frase") in lugares, r.informe()
            assert ("base: parametros_mensuales.periodo", "control.periodo") in lugares
            assert ("base: parametros_mensuales.fuente", "control.telefono") in lugares
            assert ("base: codigos_acceso.intentos", "control.monto") in lugares
            assert ("base: codigos_acceso.vence", "control.fecha") in lugares
            assert ("base: canario_tabla_nueva.columna_nueva", "control.correo") in lugares
            # y el inventario se queja de la columna que nadie declaró
            assert any("canario_tabla_nueva.columna_nueva" in p for p in declaradas.revisar_inventario(declaradas.columnas_de(con)))
        finally:
            tx.rollback()
            _borrar_tabla(amb, "canario_tabla_nueva")
    assert "canario_tabla_nueva" not in declaradas.columnas_de(amb.base.motor_lectura)


def test_control_una_marca_dentro_de_un_sobre_sellado_no_se_encuentra(amb):
    """Las mismas marcas, todas juntas, dentro de sobres de verdad: para el buscador son texto al azar. Y para
    que conste que estaban ahí: al abrir el sobre (con la llave) aparecen todas."""
    from app.modelos import Contacto, Usuario

    contenido = {m.nombre: m.valor for m in CONTROL} | {"lista": [m.valor for m in CONTROL]}
    b = Buscador(CONTROL)
    with amb.base.motor_lectura.connect() as con:
        tx = con.begin()
        try:
            with Session(bind=con) as s:
                u = Usuario()
                u.sellar(contenido)
                k = Contacto(id="LEA-control", tipo="lead", canal="web")
                k.sellar(contenido)
                s.add_all([u, k])
                s.flush()
                r = revisar_base(con, b)
                assert r.hallazgos == [] and r.tablas["usuarios"] >= 1 and r.tablas["contactos"] >= 1, r.informe()
                s.expire_all()
                abierto = json.dumps(s.get(Usuario, u.id).abrir(), ensure_ascii=False)
                assert {h.marca.nombre for h in b.en_texto(abierto, "sobre abierto")} == {m.nombre for m in CONTROL}
                # la misma fila, con el contenido copiado a una columna en claro: ahora sí
                _fila_auditoria(con, contenido)
                assert {h.marca.nombre for h in revisar_base(con, b).hallazgos} == {m.nombre for m in CONTROL}
        finally:
            tx.rollback()


def test_control_una_marca_plantada_en_un_registro_se_encuentra(amb):
    c = _control()
    antes = len(amb.registros)
    registro = logging.getLogger("kickoffiva.control_canario")
    registro.info("Cliente %s pidió su libro", c["nombre"].valor)
    registro.warning("RUT %s", "40521867-4")
    registro.error("Monto inválido: %s", f"{int(c['monto'].valor):,}".replace(",", "."))
    try:
        raise ValueError(f"Monto inválido: {int(c['monto'].valor):,}".replace(",", "."))
    except ValueError:
        # Desde la revisión criptográfica (hallazgo 6) el mensaje de una excepción nunca llega al registro: solo su
        # clase y el camino de llamadas. Esta marca NO tiene que aparecer.
        registro.exception("Error en el trabajo")
    registro.info("sin datos: empresa=%s estado=%s", 12, "ok")
    nuevos = amb.registros[antes:]
    assert len(nuevos) == 5
    b = Buscador(CONTROL)
    encontradas = [{h.marca.nombre for h in b.en_texto(t, "registro")} for _, t in nuevos]
    assert encontradas == [{"control.nombre"}, {"control.rut"}, {"control.monto"}, set(), set()]
    assert "ValueError" in nuevos[3][1]  # la excepción sí quedó registrada, sin su mensaje
    # los registros de los recorridos se revisan con las marcas de los recorridos: estas de control no estorban
    assert not amb.buscador.en_texto("\n".join(t for _, t in nuevos), "registro")


def test_control_una_marca_que_sale_hacia_afuera_se_encuentra(amb):
    """Algo enviado a un destino cualquiera, y lo permitido y lo no permitido en un correo."""
    import httpx

    c = _control()
    b = Buscador(CONTROL)
    antes = len(amb.red.salidas)
    httpx.post(URL_AVISOS, json={"id": "LEA-1", "tipo": "lead", "canal": "web"}, timeout=5)
    httpx.post(URL_AVISOS, json={"id": "LEA-1", "nombre": c["nombre"].valor}, timeout=5)
    httpx.post("https://api.resend.com/emails", json={"to": [c["correo"].valor], "subject": "RUT 40.521.867-4",
                                                      "text": "Hola"}, timeout=5)
    limpia, con_nombre, correo = amb.red.salidas[antes:]
    assert revisar_salida(b, limpia) == []
    assert {h.marca.nombre for h in revisar_salida(b, con_nombre)} == {"control.nombre"}
    # la dirección del propio destinatario se permite; un RUT en el asunto, no
    assert {h.marca.nombre for h in revisar_salida(b, correo)} == {"control.rut"}
    r = httpx.get("https://destino-sin-simular.invalid/x", timeout=5)
    assert r.status_code == 599 and amb.red.desconocidos[-1].endswith("destino-sin-simular.invalid/x")
    amb.red.desconocidos.pop()  # era parte del control
    del amb.red.salidas[antes:]


def test_control_una_marca_ajena_en_una_respuesta_se_encuentra(amb):
    """Lo que hacen los cruces: una respuesta entregada a B que trae un dato de A se encuentra; lo propio de B no
    cuenta; el mes que iba en la propia pregunta se puede dejar pasar (`salvo`), y nada más que eso."""
    rut_a, rut_b, mes_a = (M.por_nombre(n).valor for n in ("a.empresa.rut", "b.empresa.rut", "a.libros.periodo"))
    propia = '200\n{"empresa": {"rut": "%s"}}' % rut_b
    mezclada = '200\n' + json.dumps({"empresa": {"rut": rut_b}, "otra": {"rut": rut_a.replace("-", "")}, "periodo": mes_a})

    def nombres(letras, texto, salvo=()):
        return {h.marca.nombre for h in amb.revisar_ajena("control", "respuesta a B", letras, texto, salvo)}

    assert nombres(("A",), propia) == set()
    assert nombres(("A",), mezclada) == {"a.empresa.rut", "a.libros.periodo"}
    assert nombres(("A",), mezclada, (".libros.periodo",)) == {"a.empresa.rut"}
    assert nombres(("A", "B"), mezclada) == {"a.empresa.rut", "a.libros.periodo", "b.empresa.rut"}  # a quien no tiene sesión
    # y por el camino de siempre: anotada con `ajena`, la revisión siguiente la informa (y se retira: era el control)
    antes = len(amb.ajenas)
    amb.ajena("control", mezclada, "A")
    etapa, que, letras, texto, salvo = amb.ajenas.pop()
    assert len(amb.ajenas) == antes and (que, letras, salvo) == ("control", ("A",), ())
    assert {h.donde for h in amb.revisar_ajena(etapa, que, letras, texto, salvo)} == {"respuesta a quien no corresponde (control)"}


def test_control_el_esquema_tambien_se_revisa(amb):
    """PostgreSQL: comentarios de columnas y valores por omisión. SQLite: las definiciones del esquema."""
    c = _control()
    with amb.base.motor_lectura.connect() as con:
        tx = con.begin()
        try:
            if amb.base.dialecto == "postgresql":
                con.execute(text(f"COMMENT ON COLUMN auditoria.actor IS 'antes guardaba a {c['nombre'].valor}'"))
                con.execute(text(f"ALTER TABLE auditoria ALTER COLUMN actor SET DEFAULT '{c['correo'].valor}'"))
                r = revisar_base(con, CONTROL)
                assert {(h.donde, h.marca.nombre) for h in r.hallazgos} == {
                    ("esquema: comentarios", "control.nombre"), ("esquema: valores por omisión", "control.correo")}, r.informe()
            else:
                con.execute(text(f"CREATE TABLE canario_tabla_nueva (x TEXT DEFAULT '{c['correo'].valor}')"))
                r = revisar_base(con, CONTROL)
                assert {(h.donde, h.marca.nombre) for h in r.hallazgos} == {("esquema: definiciones", "control.correo")}
        finally:
            tx.rollback()
            _borrar_tabla(amb, "canario_tabla_nueva")
    r = revisar_base(amb.base.motor_lectura, CONTROL)
    assert r.hallazgos == [] and r.extras and not r.ilegibles, r.informe()


def test_control_el_volcado_y_el_archivo_de_la_base_tambien_se_revisan(amb):
    """Lo que ve quien se lleva un respaldo: `pg_dump` en PostgreSQL, el archivo en SQLite. Aquí la marca queda
    confirmada en una tabla de control, se busca, y la tabla se borra."""
    c = _control()
    b = Buscador(CONTROL)
    motor = amb.base.motor_lectura
    with motor.begin() as con:
        con.execute(text("CREATE TABLE canario_control (id INTEGER PRIMARY KEY, texto TEXT, numero BIGINT)"))
        con.execute(text("INSERT INTO canario_control (id, texto, numero) VALUES (1, :t, :n)"),
                    {"t": f"{c['nombre'].valor} / {c['rut'].valor}", "n": int(c["monto"].valor)})
    try:
        if amb.base.dialecto == "postgresql":
            if buscador.ruta_pg_dump() is None or not amb.base.url_volcado:
                pytest.skip("sin pg_dump o sin cuenta de administración: el volcado no se puede probar aquí")
            encontrado = buscador.revisar_volcado(buscador.volcar_postgresql(amb.base.url_volcado), b)
            assert {h.marca.nombre for h in encontrado} == {"control.nombre", "control.rut", "control.monto"}
        else:
            encontrado = buscador.revisar_archivo_sqlite(motor, b)
            assert {h.marca.nombre for h in encontrado} == {"control.nombre", "control.rut"}  # el entero: revisar_base
            assert {h.marca.nombre for h in revisar_base(motor, b).hallazgos} >= {"control.monto"}
    finally:
        with motor.begin() as con:
            con.execute(text("DROP TABLE canario_control"))


def test_control_la_funcion_para_el_traspaso_revisa_una_base_cualquiera(tmp_path):
    """Lo que usa la prueba del traspaso de datos antiguos: una base que no es la de la aplicación (aquí, una
    SQLite con la forma antigua: columnas en claro), valores sembrados a mano y `marcas.inferir`. Antes de
    «limpiar» las marcas se encuentran, columna por columna; después de vaciar las columnas y compactar, no."""
    from sqlalchemy import create_engine

    motor = create_engine(f"sqlite:///{tmp_path}/antigua.db")
    sembrado = {"nombre": "Ana Pérez Canaria", "rut": "40.521.867-4", "neto": 918273641, "periodo": "2016-02",
                "glosa": "Venta DTE 33 N° 7391537", "correo": "ana.canaria@example.invalid"}
    lo_sembrado = M.inferir(sembrado)
    assert {m.nombre: m.tipo for m in lo_sembrado} == {"nombre": "texto", "rut": "rut", "neto": "monto", "periodo": "periodo",
                                                       "glosa": "texto", "correo": "correo"}
    with motor.begin() as con:
        con.execute(text("CREATE TABLE documentos (id INTEGER PRIMARY KEY, periodo TEXT, neto BIGINT, datos_cifrados TEXT)"))
        con.execute(text("CREATE TABLE asientos (id INTEGER PRIMARY KEY, glosa TEXT, detalle TEXT)"))
        con.execute(text("INSERT INTO documentos (periodo, neto, datos_cifrados) VALUES (:p, :n, :d)"),
                    {"p": sembrado["periodo"], "n": sembrado["neto"], "d": "v2.0a1b2c3d." + "A" * 60})
        con.execute(text("INSERT INTO asientos (glosa, detalle) VALUES (:g, :d)"),
                    {"g": sembrado["glosa"], "d": json.dumps({"cliente": sembrado["nombre"], "rut": "405218674",
                                                              "correo": sembrado["correo"]})})
    antes = buscador.revisar_completo(motor, lo_sembrado)
    assert {(h.donde, h.marca.nombre) for h in antes.hallazgos if h.donde.startswith("base")} == {
        ("base: documentos.periodo", "periodo"), ("base: documentos.neto", "neto"), ("base: asientos.glosa", "glosa"),
        ("base: asientos.detalle", "nombre"), ("base: asientos.detalle", "rut"), ("base: asientos.detalle", "correo")}
    assert any(h.donde == "archivo" for h in antes.hallazgos) and "archivo de la base" in antes.extras
    with motor.begin() as con:  # «limpiar»: las columnas antiguas quedan vacías
        con.execute(text("UPDATE documentos SET periodo = NULL, neto = NULL"))
        con.execute(text("UPDATE asientos SET glosa = NULL, detalle = NULL"))
        borrado_seguro = con.execute(text("PRAGMA secure_delete")).scalar()
    assert buscador.revisar_base(motor, lo_sembrado).hallazgos == []
    # …pero el archivo todavía guarda lo borrado en sus páginas libres, hasta que se compacta (salvo en un SQLite
    # compilado con borrado seguro, que lo pisa con ceros)
    if not borrado_seguro:
        assert {h.marca.nombre for h in buscador.revisar_archivo_sqlite(motor, lo_sembrado)} >= {"glosa", "correo"}
    with motor.connect().execution_options(isolation_level="AUTOCOMMIT") as con:
        con.execute(text("VACUUM"))
    assert buscador.revisar_completo(motor, lo_sembrado).hallazgos == []
    motor.dispose()


def test_control_lo_que_aparece_por_azar_no_cuenta_y_lo_demas_si():
    """Dos textos técnicos arman números por azar y el buscador no se deja engañar: una huella de 64 hexadecimales
    (trae corridas de dígitos) y una marca de tiempo (sus microsegundos más el desfase horario forman «2019-03»).
    Fuera de esos dos casos exactos, lo mismo sí cuenta. Y medio millón de caracteres al azar no dan ni un hallazgo."""
    import secrets

    b = Buscador(M.TODAS + CONTROL)
    huella = hashlib.sha256(b"x").hexdigest()
    con_numero = huella[:20] + "40521867" + huella[28:]  # el cuerpo del RUT de control, dentro de una huella
    assert b.en_texto(con_numero, "x") == []
    assert {h.marca.nombre for h in b.en_texto(con_numero + "0", "x")} == {"control.rut"}  # 65: ya no es una huella
    assert {h.marca.nombre for h in b.en_texto(f"rut={con_numero[20:28]};", "x")} == {"control.rut"}
    for hora in ("2026-11-21 19:56:08.572019-03", "2026-11-21 19:56:08.2019-03", "19:56:08.572016-02:00"):
        assert b.en_texto(hora, "x") == [], hora
    assert {h.marca.nombre for h in b.en_texto("libro-ventas-2019-03.csv", "x")} == {"a.libros.periodo"}
    assert {h.marca.nombre for h in b.en_texto("2019-03-05 00:00:00.000000-03", "x")} == {"a.libros.periodo", "a.venta1.fecha"}
    assert {h.marca.nombre for h in b.en_texto('{"periodo": "2016-02"}', "x")} == {"control.periodo"}
    azar = [hashlib.sha256(secrets.token_bytes(8)).hexdigest() for _ in range(3000)]
    azar += ["v2.0a1b2c3d." + base64.urlsafe_b64encode(secrets.token_bytes(600)).decode().rstrip("=") for _ in range(400)]
    azar += [secrets.token_urlsafe(16) for _ in range(3000)]
    assert sum(len(b.en_texto(x, "x")) for x in azar) == 0
    assert b.en_bytes(secrets.token_bytes(300_000), "x") == []


def test_control_una_tabla_que_no_se_puede_leer_no_pasa_por_limpia(amb):
    """Un canario que no pudo mirar una tabla no puede decir que está limpia: lanza."""
    if amb.base.dialecto != "postgresql":
        pytest.skip("solo PostgreSQL tiene cuentas con permisos por tabla")
    from app import db

    with db.motor().connect() as con:  # la cuenta de la aplicación no lee alembic_version
        usuario = con.execute(text("SELECT current_user")).scalar()
        puede = con.execute(text("SELECT has_table_privilege(current_user, 'alembic_version', 'SELECT')")).scalar()
        if puede:
            pytest.skip(f"la cuenta {usuario} lee todas las tablas")
        with pytest.raises(PermissionError, match="alembic_version"):
            revisar_base(con, CONTROL)
        r = revisar_base(con, CONTROL, exigir_lectura=False)
        assert any("alembic_version" in t for t in r.ilegibles)


# ================================================================ el inventario: qué puede quedar en claro

def test_toda_columna_de_la_base_esta_declarada(amb):
    """Cada columna que existe en la base es un sobre, un sello, una huella, la clave del SII cifrada o está
    declarada en claro con su motivo (tests/canario/declaradas.py). Una columna nueva sin declarar falla aquí."""
    columnas = declaradas.columnas_de(amb.base.motor_lectura)
    assert declaradas.revisar_inventario(columnas) == []
    assert len(columnas) >= 22 and all(declaradas.EN_CLARO.values())
    en_claro = [c for t, cs in columnas.items() for c in (f"{t}.{x}" for x in cs) if declaradas.clase_de(c) == "en claro"]
    assert len(en_claro) == len(declaradas.EN_CLARO) + sum(c in en_claro for c in declaradas.OPCIONALES)


def test_las_columnas_antiguas_en_claro_ya_no_existen(amb):
    """Corrección P8.2 y diseño a: lo que pasó al sobre no sigue además como columna."""
    columnas = declaradas.columnas_de(amb.base.motor_lectura)
    antiguas = {"usuarios": {"password_hash", "rol"}, "empresas": {"tasa_ppm"},
                "documentos": {"periodo", "libro", "tipo_dte", "folio", "fecha", "exento", "neto", "iva", "total",
                               "cuenta_codigo", "contraparte" + "_cifrada"},
                "asientos": {"fecha", "periodo", "glosa", "origen", "estado"}, "cuentas": {"nombre"},
                "remu_empresas": {"datos"}, "remuneraciones_mes": {"periodo"},
                "diagnosticos_prescripcion": {"categoria", "total", "prescritas"},
                "causas_prescripcion": {"categoria", "documento", "plazo", "plazo_motivo", "urgente", "pauta",
                                        "historial", "presentada"},
                "firmas": {"region", "revisar_caso", "noticias", "ref"}, "contactos": {"categoria", "urgencia"},
                "feedback_chat": {"motivo"},
                "sincronizaciones_sii": {"mensaje", "documentos", "huellas", "alertas", "situacion"}}
    for tabla, nombres in antiguas.items():
        assert not nombres & set(columnas[tabla]), tabla
    assert "lineas_asiento" not in columnas
    assert not [f"{t}.{c}" for t, cs in columnas.items() for c in cs if c.endswith("_v1")]


# ================================================================ el largo del sobre no delata los montos

def test_el_largo_del_sobre_no_cambia_con_los_digitos_de_los_montos(amb):
    """Corrección P8.3 (H10): dos documentos y dos asientos que solo difieren en la cantidad de dígitos de sus
    montos miden lo mismo en la base. Si no, el largo de `datos_cifrados` diría el orden de magnitud."""
    from app import db, sobre
    from app.modelos import Asiento, Documento, Empresa, Usuario

    def documento(empresa_id, monto):
        return Documento(empresa_id=empresa_id, origen="sii", particion_hash=sobre.huella("documentos.particion", empresa_id, "2026-10", "ventas"),
                         periodo="2026-10", libro="ventas", tipo_dte=33, folio="1001", fecha=date(2026, 10, 5),
                         rut="76123456-0", razon_social="Cliente de Prueba Ltda", exento=0, neto=monto,
                         iva=round(monto * 19 / 100), total=monto + round(monto * 19 / 100))

    def asiento(empresa_id, monto):
        iva = round(monto * 19 / 100)
        return Asiento(empresa_id=empresa_id, periodo_hash=sobre.huella("asientos.periodo", empresa_id, "2026-10"),
                       grupo_hash=sobre.huella("asientos.grupo", empresa_id, "2026-10", "rcv", "ventas"),
                       fecha=date(2026, 10, 5), periodo="2026-10", glosa="Venta DTE 33 N° 1001", origen="rcv",
                       lineas=[["1.1.03", monto + iva, 0], ["4.1.01", 0, monto], ["2.1.02", 0, iva]])

    montos = (1000, 100_000_000, 9_000_000_000_000)  # 4, 9 y 13 dígitos
    with Session(db.motor()) as s:
        try:
            u = Usuario()
            s.add(u)
            s.flush()
            e = Empresa(usuario_id=u.id, rut_hash="c" * 64)
            s.add(e)
            s.flush()
            filas = [f(e.id, m) for f in (documento, asiento) for m in montos]
            s.add_all(filas)
            s.flush()
            for modelo in (Documento, Asiento):
                largos = s.execute(text(f"SELECT length({modelo.__sobre__}) FROM {modelo.__tablename__} "
                                        "WHERE empresa_id = :e ORDER BY id"), {"e": e.id}).scalars().all()
                assert len(largos) == 3 and len(set(largos)) == 1, (modelo.__tablename__, largos)
            assert [d.neto for d in filas[:3]] == list(montos)  # y los montos siguen ahí al abrir
        finally:
            s.rollback()


# ================================================================ recorridos

@espera("cuentas")
def test_recorrido_cuentas_registro_por_las_tres_vias_ingreso_y_supresion(amb):
    with amb.recorrido("cuentas"):
        for j in (M.A, M.B):
            t = amb.titular(j)
            yo = amb.pedir(t.c, "GET", "/api/auth/yo").json()["user"]
            amb.exigir((yo["nombre"], yo["email"]) == (_limpio(j.nombre), j.email), "el dueño no ve su nombre y su correo")
        a = amb.titular(M.A)
        amb.pedir(a.c, "POST", "/api/auth/salir")
        amb.ajena("sesión cerrada", a.c.get("/api/auth/yo"), "A", "B")
        amb.pedir(a.c, "POST", "/api/auth/login", json={"email": M.A.email, "password": M.A.password})
        r = amb.cliente().post("/api/auth/login", json={"email": M.A.email, "password": M.B.password})
        amb.exigir(r.status_code == 401, "se pudo entrar con la contraseña de otra cuenta")
        amb.ajena("ingreso con otra contraseña", r, "A", "B")
        amb.ajena("sin sesión", amb.cliente().get("/api/auth/yo"), "A", "B")

        # con el celular: código por WhatsApp, cuenta nueva con su empresa, volver a entrar y suprimir la cuenta
        c = amb.cliente()
        amb.pedir(c, "POST", "/api/auth/codigo", json={"telefono": M.C.telefono_})
        pase = amb.pedir(c, "POST", "/api/auth/codigo/verificar", json={
            "telefono": M.C.telefono_, "codigo": _codigo_por_whatsapp(amb, M.C.telefono_digitos)}).json()["pase"]
        amb.pedir(c, "POST", "/api/auth/registro-celular", 201, json={
            "pase": pase, "telefono": M.C.telefono_, "nombre": M.C.nombre, "email": M.C.email,
            "consentimiento": {"terminos": True, "whatsapp": True}, "empresa": _empresa(M.C)})
        c2 = amb.cliente()
        amb.pedir(c2, "POST", "/api/auth/codigo", json={"telefono": M.C.telefono_})
        r = amb.pedir(c2, "POST", "/api/auth/codigo/verificar", json={
            "telefono": M.C.telefono_, "codigo": _codigo_por_whatsapp(amb, M.C.telefono_digitos)}).json()
        amb.exigir(r.get("user", {}).get("nombre") == _limpio(M.C.nombre), "el segundo código no abrió la cuenta del celular")
        amb.pedir(c2, "POST", "/api/cuenta/eliminar", json={"confirmar": "ELIMINAR"})
        amb.exigir(c.get("/api/auth/yo").status_code == 401, "la otra sesión de la cuenta suprimida sigue abierta")

        # con un código al correo: cuenta nueva con su empresa y volver a entrar
        c = amb.cliente()
        amb.pedir(c, "POST", "/api/auth/codigo-correo", json={"email": M.E.email})
        pase = amb.pedir(c, "POST", "/api/auth/codigo-correo/verificar", json={
            "email": M.E.email, "codigo": _codigo_por_correo(amb, M.E.email)}).json()["pase"]
        amb.pedir(c, "POST", "/api/auth/registro-correo", 201, json={
            "pase": pase, "email": M.E.email, "nombre": M.E.nombre, "telefono": M.E.telefono_,
            "consentimiento": {"terminos": True, "whatsapp": True}, "empresa": _empresa(M.E)})
        c2 = amb.cliente()
        amb.pedir(c2, "POST", "/api/auth/codigo-correo", json={"email": M.E.email})
        r = amb.pedir(c2, "POST", "/api/auth/codigo-correo/verificar", json={
            "email": M.E.email, "codigo": _codigo_por_correo(amb, M.E.email)}).json()
        amb.exigir(r.get("user", {}).get("email") == M.E.email, "el segundo código no abrió la cuenta del correo")


@espera("empresa")
def test_recorrido_empresa(amb):
    with amb.recorrido("empresa"):
        a, b = amb.titular(M.A), amb.titular(M.B)
        amb.pedir(a.c, "PUT", "/api/empresa", json={"tasaPpm": 1.375})
        e = amb.pedir(a.c, "GET", "/api/empresa").json()
        amb.exigir((e["nombre"], e["rut"], e["giro"], e["comuna"], e["tasaPpm"]) ==
                   (_limpio(M.A.empresa_nombre), M.A.empresa_rut, M.A.empresa_giro, M.A.empresa_comuna, 1.375),
                   "el dueño no ve los datos de su empresa")
        lista = amb.pedir(a.c, "GET", "/api/empresas").json()["empresas"]
        amb.exigir([x["id"] for x in lista] == [a.empresa_id], "la lista de empresas de A no trae la suya")
        r = b.c.post(f"/api/empresas/{a.empresa_id}/activar")
        if r.status_code != 404:
            raise HallazgoCanario(f"B pudo activar la empresa de A (respondió {r.status_code})")
        amb.ajena("B activa la empresa de A", r, "A")
        amb.ajena("B lista sus empresas", b.c.get("/api/empresas"), "A")


def _empleador(amb, j) -> None:
    t = amb.titular(j)
    amb.pedir(t.c, "PUT", "/api/remuneraciones/empleador", json={
        "domicilio": j.empleador_domicilio, "representante_nombre": j.empleador_representante,
        "representante_rut": j.empleador_representante_rut, "email": j.empleador_email})
    d = amb.pedir(t.c, "GET", "/api/remuneraciones/empleador").json()
    amb.exigir((d["domicilio"], d["representante_nombre"], d["representante_rut"], d["email"]) ==
               (j.empleador_domicilio, j.empleador_representante, j.empleador_representante_rut, j.empleador_email),
               "el dueño no ve los datos del empleador que guardó")
    # y los datos de siempre de la empresa siguen ahí (cambiar unas claves no borra las demás)
    amb.exigir(amb.pedir(t.c, "GET", "/api/empresa").json()["nombre"] == _limpio(j.empresa_nombre),
               "guardar los datos del empleador borró el nombre de la empresa")


@espera("empleador")
def test_recorrido_empleador(amb):
    """Domicilio y representante legal de la empresa: van dentro del sobre de la empresa."""
    with amb.recorrido("empleador"):
        _empleador(amb, M.A)


def _conector_simulado(j):
    from app.miva.conector_sii import ConectorSimulado

    conector = ConectorSimulado(directorio=DIR_SII)
    conector.avisos[(j.empresa_rut_norm, j.libros_periodo)] = {
        "pendientes": {"documentos": 3, "iva": j.alerta_pendientes_iva},
        "observados": {"documentos": 2, "iva": j.alerta_observados_iva}}
    conector.situaciones = {j.empresa_rut_norm: {
        "f29": [{"periodo": j.libros_periodo, "estado": "vencido"}],
        "dj": [{"nombre": j.dj_nombre, "anio": "2018", "estado": "no_declarada"}],
        "avisos": [{"tipo": "multa", "texto": j.aviso_texto, "fecha": "2020-01-11", "monto": j.aviso_monto}]}}
    return conector


@espera("sii")
@pytest.mark.parametrize("j", [M.A, M.B], ids=["A", "B"])
def test_recorrido_sii_libros_traidos_por_el_trabajo_con_el_conector_simulado(amb, j):
    """El cliente no sube nada: guarda su clave del SII, el trabajo baja sus libros (aquí, los archivos de
    tests/canario/sii/), carga documentos y asientos, y guarda avisos y situación tributaria."""
    from app.miva import sincronizar_sii as sync

    with amb.recorrido(f"sii[{j.de}]"):
        t = amb.titular(j)
        # Base de datos 2.0: sin el código por SMS confirmado en esta sesión no se guarda la clave (403)
        amb.pedir(t.c, "PUT", "/api/empresa/sii", espera=403, json={"rutSii": j.sii_rut, "claveSii": j.sii_clave})
        from tests.ayuda_sms import verificar_sms

        verificar_sms(t.c, telefono=j.telefono_, pedir=amb.pedir)  # va al celular que anotó al registrarse
        amb.pedir(t.c, "PUT", "/api/empresa/sii", json={"rutSii": j.sii_rut, "claveSii": j.sii_clave})
        amb.exigir(amb.pedir(t.c, "GET", "/api/sii/estado").json()["estado"] == "pendiente", "la conexión no quedó pendiente")
        amb.pedir(t.c, "POST", "/api/sii/mandatario")  # avisa el mandato (sin verificar: el trabajo usa su clave)
        conector = _conector_simulado(j)
        with amb.directo("trabajo del SII"):
            resultado = sync.sincronizar_empresa(t.empresa_id, conector, periodos=[j.libros_periodo])
        amb.exigir(resultado == "ok", f"el trabajo del SII terminó en «{resultado}»")
        amb.exigir({(via, rut_) for via, rut_, _, _ in conector.llamadas} == {("clave", j.empresa_rut_norm)},
                   "el trabajo no pidió los libros de la empresa con la clave de la persona")
        amb.libros_por[j.de] = "sii"
        e = amb.pedir(t.c, "GET", "/api/sii/estado").json()
        amb.exigir((e["estado"], e["via"], e["documentos"]) == ("ok", "clave", 4), "el estado no quedó en ok con 4 documentos")
        aviso = (e["situacion"].get("avisos") or [{}])[0]
        amb.exigir(e["alertas"].get("pendientes", {}).get("iva") == j.alerta_pendientes_iva
                   and (aviso.get("texto"), aviso.get("monto")) == (j.aviso_texto, j.aviso_monto)
                   and (e["situacion"].get("dj") or [{}])[0].get("nombre") == j.dj_nombre,
                   "el dueño no ve sus avisos ni su situación tributaria")
        cierre = amb.pedir(t.c, "GET", f"/api/cierre/actual?periodo={j.libros_periodo}").json()
        amb.exigir((cierre["documentos"], cierre["debitoFiscal"], cierre["creditoFiscal"]) == (4, j.debito, j.credito),
                   "el cierre del mes no calza con los libros traídos del SII")
        # un libro con una celda que no se puede leer: queda en error, y la celda no llega a ningún registro
        with amb.directo("trabajo del SII (archivo ilegible)"):
            resultado = sync.sincronizar_empresa(t.empresa_id, conector, periodos=[j.periodo_ilegible])
        amb.exigir(resultado == "error", f"con un archivo ilegible el trabajo terminó en «{resultado}» y no en «error»")
        e = amb.pedir(t.c, "GET", "/api/sii/estado").json()
        amb.exigir(e["estado"] == "error" and e["mensaje"] == sync.MENSAJES["archivo_raro"],
                   "el estado no avisa del archivo que no se pudo leer")
        with amb.directo("orden «pendientes» del trabajo del SII"):
            sync.main(["pendientes"])


def _libros(amb, j) -> None:
    """Deja cargados los libros del titular. Si no los trajo el trabajo del SII (recorrido aparte), se cargan por
    la subida manual, que en las pruebas está encendida: así este recorrido depende solo de Mi IVA."""
    t = amb.titular(j)
    if j.de in amb.libros_por:
        return
    for libro in ("ventas", "compras"):
        archivo = DIR_SII / f"{j.empresa_rut_norm}_{j.libros_periodo}_{libro}.csv"
        r = amb.pedir(t.c, "POST", f"/api/rcv?periodo={j.libros_periodo}",
                      files={"archivo": (f"{libro}.csv", archivo.read_bytes(), "text/csv")}).json()
        amb.exigir((r["libro"], r["documentos"]) == (libro, 2), f"la subida del libro de {libro} no cargó 2 documentos")
    amb.libros_por[j.de] = "subida"


@espera("libros")
@pytest.mark.parametrize("j", [M.A, M.B], ids=["A", "B"])
def test_recorrido_libros_cierre_del_mes_contabilidad_y_clasificacion_de_un_gasto(amb, j):
    from app import db
    from app.modelos import Documento

    with amb.recorrido(f"libros[{j.de}]"):
        t = amb.titular(j)
        _libros(amb, j)
        p = j.libros_periodo
        cierre = amb.pedir(t.c, "GET", f"/api/cierre/actual?periodo={p}").json()
        amb.exigir((cierre["documentos"], cierre["debitoFiscal"], cierre["creditoFiscal"]) == (4, j.debito, j.credito),
                   "el cierre del mes no calza con los libros")
        for clave, valor in cierre.items():  # lo que el sistema calculó tampoco puede quedar sumado en claro
            if isinstance(valor, int) and not isinstance(valor, bool):
                amb.agregar_marca(f"{j.de.lower()}.cierre.{clave}", valor, "monto", j.de)
        for libro, documentos in (("ventas", j.ventas), ("compras", j.compras)):
            csv_ = amb.pedir(t.c, "GET", f"/api/libros/{libro}?periodo={p}").text
            amb.exigir(all(d.razon in csv_ and d.folio in csv_ and str(d.neto) in csv_ for d in documentos),
                       f"el libro de {libro} en CSV no trae los documentos del dueño")
        plan = amb.pedir(t.c, "GET", "/api/contabilidad/plan").json()["cuentas"]
        amb.exigir(len(plan) >= 20 and all(c["nombre"] for c in plan), "el plan de cuentas no trae sus nombres")
        balance = amb.pedir(t.c, "GET", f"/api/contabilidad/balance?desde={p}&hasta={p}").json()
        amb.exigir(balance["cuentas"], "el balance del mes está vacío")
        amb.pedir(t.c, "GET", f"/api/contabilidad/resultados?desde={p}&hasta={p}")
        amb.pedir(t.c, "GET", f"/api/contabilidad/balance-general?hasta={p}")
        diario = amb.pedir(t.c, "GET", f"/api/contabilidad/diario?periodo={p}").json()["asientos"]
        amb.exigir(len(diario) >= 4 and j.ventas[0].folio in json.dumps(diario, ensure_ascii=False),
                   "el libro diario no trae los asientos de los documentos")
        # clasificar un gasto: la persona elige la cuenta de una compra y su asiento se rehace
        with Session(db.motor()) as s:
            compras = [d.id for d in s.scalars(select(Documento).where(Documento.empresa_id == t.empresa_id))
                       if d.libro == "compras" and d.folio == j.compras[0].folio]
        amb.exigir(len(compras) == 1, "no se encontró la compra para clasificarla")
        amb.pedir(t.c, "PUT", f"/api/contabilidad/documentos/{compras[0]}/cuenta", json={"cuenta": "5.1.01"})
        # asiento a mano (el grupo «asientos» está encendido en las pruebas)
        r = amb.pedir(t.c, "POST", "/api/contabilidad/asientos", 201, json={
            "fecha": j.asiento_fecha, "glosa": j.glosa,
            "lineas": [{"cuenta": plan[0]["codigo"], "debe": j.asiento_monto, "haber": 0},
                       {"cuenta": plan[1]["codigo"], "debe": 0, "haber": j.asiento_monto}]}).json()
        diario = json.dumps(amb.pedir(t.c, "GET", f"/api/contabilidad/diario?periodo={p}").json(), ensure_ascii=False)
        amb.exigir(r["periodo"] == p and j.glosa in diario and str(j.asiento_monto) in diario,
                   "el asiento a mano no aparece en el libro diario de su dueño")


@espera("clasificar con IA")
def test_recorrido_clasificar_con_ia_apagado_no_sale_nada_y_encendido_solo_nombres(amb):
    """Diseño h: con CLASIFICADOR_IA apagado nada sale; encendido salen solo nombres de proveedores (nunca RUT,
    folios ni montos exactos). Lo revisa la lista corta de salidas permitidas del ambiente."""
    from app.config import config

    j = M.A
    with amb.recorrido("clasificar con IA"):
        t = amb.titular(j)
        _libros(amb, j)
        previo = config.clasificador_ia
        try:
            object.__setattr__(config, "clasificador_ia", False)
            antes = len(amb.red.hacia(ANTHROPIC))
            amb.pedir(t.c, "POST", f"/api/contabilidad/clasificar?periodo={j.libros_periodo}", (200, 403, 409))
            if len(amb.red.hacia(ANTHROPIC)) != antes:
                raise HallazgoCanario("con CLASIFICADOR_IA apagado salió una solicitud al proveedor del asistente")

            def respuesta(salida):  # clasifica todo lo que le pregunten
                pregunta = json.dumps(salida.json()["messages"], ensure_ascii=False)
                ids = sorted({int(x) for x in re.findall(r'\\?"id\\?": ?(\d+)', pregunta)})
                return [{"type": "text", "text": json.dumps({"clasificaciones": [{"id": i, "cuenta": "5.2.01"} for i in ids]})}]

            object.__setattr__(config, "clasificador_ia", True)
            amb.red.guion_ia = [respuesta]
            r = amb.pedir(t.c, "POST", f"/api/contabilidad/clasificar?periodo={j.libros_periodo}").json()
            amb.exigir(len(amb.red.hacia(ANTHROPIC)) == antes + 1 and r.get("clasificadas", 0) >= 1,
                       "con CLASIFICADOR_IA encendido no se clasificó ninguna compra pendiente")
        finally:
            object.__setattr__(config, "clasificador_ia", previo)
            amb.red.guion_ia = []


@espera("subida a mano")
def test_recorrido_subida_a_mano_del_libro(amb):
    """La subida manual queda apagada en producción; con el grupo encendido (como en las pruebas) guarda lo mismo
    que el trabajo del SII, con la procedencia `rcv_csv`."""
    j = M.A
    with amb.recorrido("subida a mano"):
        t = amb.titular(j)
        a, m = j.subida_periodo.split("-")
        archivo = ("Nro;Tipo Doc;Tipo Compra;RUT Proveedor;Razon Social;Folio;Fecha Docto;Fecha Recepcion;Fecha Acuse;"
                   "Monto Exento;Monto Neto;Monto IVA Recuperable;Monto Iva No Recuperable;Codigo IVA No Rec.;Monto Total\n"
                   f"1;33;Del Giro;{j.subida_rut_norm};{j.subida_razon};{j.subida_folio};07/{m}/{a};07/{m}/{a};;0;"
                   f"{j.subida_neto};{j.subida_iva};0;;{j.subida_total}\n")
        r = amb.pedir(t.c, "POST", f"/api/rcv?periodo={j.subida_periodo}",
                      files={"archivo": ("compras.csv", archivo.encode(), "text/csv")}).json()
        amb.exigir((r["libro"], r["documentos"], r["cierre"]["creditoFiscal"]) == ("compras", 1, j.subida_iva),
                   "la subida a mano no cargó la compra")
        csv_ = amb.pedir(t.c, "GET", f"/api/libros/compras?periodo={j.subida_periodo}").text
        amb.exigir(j.subida_razon in csv_ and j.subida_folio in csv_, "el libro en CSV no trae la compra subida")
        with amb.base.motor_lectura.connect() as con:
            origenes = set(con.execute(text("SELECT origen FROM documentos WHERE empresa_id = :e"), {"e": t.empresa_id}).scalars())
        amb.exigir("rcv_csv" in origenes and origenes <= {"sii", "rcv_csv"}, f"procedencias inesperadas: {origenes}")


def _indicadores(amb, periodo: str) -> None:
    """Indicadores previsionales (públicos) para un mes del canario: los del archivo del programa, con otro mes.
    Los carga la cuenta de administración, como en producción."""
    from app.remuneraciones import parametros

    contenido = json.loads(parametros.ARCHIVO_INICIAL.read_text(encoding="utf-8"))
    with Session(amb.base.motor_lectura) as s:
        parametros.cargar(s, {"periodos": [dict(contenido["periodos"][-1], periodo=periodo)]})
        s.commit()


def _ficha(j) -> dict:
    return {"rut": j.trabajador_rut, "nombres": j.trabajador_nombres, "apellido_paterno": j.trabajador_paterno,
            "apellido_materno": j.trabajador_materno, "sexo": "F", "nacionalidad": "0", "fecha_ingreso": "2018-03-01",
            "fecha_termino": "", "contrato": "indefinido", "tipo_trabajador": "0", "afp": "05", "salud": "07",
            "jornada": "1", "horas_semanales": 42, "sueldo_base": j.sueldo, "gratificacion": "legal",
            "colacion": j.colacion, "movilizacion": j.movilizacion, "cargas_simples": 0, "cargas_maternales": 0,
            "cargas_invalidas": 0, "tramo": "", "fecha_nacimiento": "1985-07-23", "domicilio": j.trabajador_domicilio,
            "cargo": j.trabajador_cargo, "funciones": "Atender la bodega y el despacho", "lugar_trabajo": j.empleador_domicilio,
            "distribucion_jornada": "Lunes a viernes de 9:00 a 18:24", "email": j.trabajador_email,
            "forma_pago": "transferencia"}


def _mes(j, trabajador_id: int) -> dict:
    return {"items": [{"trabajador_id": trabajador_id, "dias": 30, "horas_extra": 0, "bonos": 0, "otros_no_imponibles": 0,
                       "anticipo": j.anticipo, "ausencia": "",
                       "haberes_extra": [{"nombre": j.bono_nombre, "monto": j.bono_monto, "imponible": False}]}]}


@espera("remuneraciones")
@pytest.mark.parametrize("j", [M.A, M.B], ids=["A", "B"])
def test_recorrido_remuneraciones_trabajador_mes_liquidacion_y_documentos(amb, j):
    with amb.recorrido(f"remuneraciones[{j.de}]"):
        t = amb.titular(j)
        p = j.remu_periodo
        with amb.directo("carga de indicadores previsionales"):
            _indicadores(amb, p)
        _empleador(amb, j)
        amb.pedir(t.c, "PUT", "/api/remuneraciones/config", json={"mutual": "00", "ccaf": "00", "sucursal_mutual": "0"})
        trabajador = amb.pedir(t.c, "POST", "/api/remuneraciones/trabajadores", 201, json=_ficha(j)).json()
        tid = trabajador["id"]
        lista = amb.pedir(t.c, "GET", "/api/remuneraciones/trabajadores").json()["trabajadores"]
        amb.exigir([(x["rut"], x["nombres"], x["sueldo_base"]) for x in lista] == [(j.trabajador_rut, j.trabajador_nombres, j.sueldo)],
                   "el dueño no ve la ficha de su trabajador")
        amb.pedir(t.c, "PUT", f"/api/remuneraciones/mes?periodo={p}", json=_mes(j, tid))
        mes = amb.pedir(t.c, "GET", f"/api/remuneraciones/mes?periodo={p}").json()
        liquidacion = mes["filas"][0]["liquidacion"]
        amb.exigir(liquidacion and mes["filas"][0]["trabajador"]["rut"] == j.trabajador_rut, "el mes no trae la liquidación calculada")
        for clave, valor in liquidacion.items():  # el líquido, el imponible, el impuesto…: tampoco en claro
            if isinstance(valor, int) and not isinstance(valor, bool):
                amb.agregar_marca(f"{j.de.lower()}.liquidacion.{clave}", valor, "monto", j.de)
        for ruta in (f"/api/remuneraciones/liquidacion/{tid}?periodo={p}", f"/api/remuneraciones/liquidaciones?periodo={p}",
                     f"/api/remuneraciones/libro?periodo={p}&formato=pdf",
                     f"/api/remuneraciones/trabajadores/{tid}/contrato?formato=pdf",
                     f"/api/remuneraciones/trabajadores/{tid}/contrato?formato=docx"):
            amb.exigir(len(amb.pedir(t.c, "GET", ruta).content) > 500, f"{ruta.split('?')[0]} entregó un documento vacío")
        planilla = amb.pedir(t.c, "GET", f"/api/remuneraciones/libro?periodo={p}&formato=csv").text
        amb.exigir(j.trabajador_paterno.upper() in planilla.upper(), "el libro de remuneraciones no trae al trabajador")
        previred = amb.pedir(t.c, "GET", f"/api/remuneraciones/previred?periodo={p}").content.decode("latin-1")
        amb.exigir(j.trabajador_rut_norm.split("-")[0] in previred, "el archivo de Previred no trae el RUT del trabajador")
        finiquito = {"causal": "161-1", "fecha_termino": "2020-02-15", "aviso_dado": False, "feriado_pendiente": 5}
        amb.pedir(t.c, "POST", f"/api/remuneraciones/trabajadores/{tid}/finiquito", json=finiquito)
        amb.pedir(t.c, "POST", f"/api/remuneraciones/trabajadores/{tid}/finiquito/documento?formato=pdf", json=finiquito)
        # volver a calcular el mes no duplica el asiento de sueldos (corrección P4.3)
        amb.pedir(t.c, "PUT", f"/api/remuneraciones/mes?periodo={p}", json=_mes(j, tid))
        amb.pedir(t.c, "PUT", f"/api/remuneraciones/mes?periodo={p}", json=_mes(j, tid))
        diario = amb.pedir(t.c, "GET", f"/api/contabilidad/diario?periodo={p}").json()["asientos"]
        amb.exigir(len(diario) == 1, f"el asiento de remuneraciones del mes tiene que ser uno solo y hay {len(diario)}")


def _persona(j) -> dict:
    return {"nombre": j.presc_nombre, "rut": j.presc_rut, "domicilio": j.presc_domicilio, "comuna": j.presc_comuna,
            "correo": j.presc_correo, "profesion": j.presc_profesion}


def _aprobar(amb, ab, causa_id: int) -> None:
    ficha = amb.pedir(ab.c, "GET", f"/api/abogado/causas/{causa_id}").json()
    for item in ficha["pauta"]:
        amb.pedir(ab.c, "PUT", f"/api/abogado/causas/{causa_id}/pauta", json={"item": item["id"], "ok": True})
    r = amb.pedir(ab.c, "POST", f"/api/abogado/causas/{causa_id}/aprobar").json()
    amb.exigir(r["estado"] == "aprobada", "la causa no quedó aprobada")


@espera("prescripcion")
@pytest.mark.parametrize("j", [M.A, M.B], ids=["A", "B"])
def test_recorrido_prescripcion_diagnostico_causa_respuesta_y_bandeja_del_abogado(amb, j):
    from app.prescripcion import tramite

    with amb.recorrido(f"prescripcion[{j.de}]"):
        t, ab = amb.titular(j), amb.abogado()
        hoy = tramite.hoy().isoformat()
        d = amb.pedir(t.c, "POST", "/api/prescripcion/diagnosticos", 201, json={
            "categoria": "tesoreria", "persona": _persona(j), "destino": j.presc_destino,
            "deudas": [{"periodo": j.presc_periodo, "tipoImpuesto": j.presc_impuesto, "folio": j.presc_folio,
                        "fechaVencimiento": j.presc_vencimiento, "monto": j.presc_monto}]}).json()
        amb.exigir(d["prescritas"] == 1 and len(d["causas"]) == 1, "la deuda prescrita no abrió su causa")
        cid = d["causas"][0]["id"]
        lista = amb.pedir(t.c, "GET", "/api/prescripcion/diagnosticos").json()["diagnosticos"]
        ver = amb.pedir(t.c, "GET", f"/api/prescripcion/diagnosticos/{d['id']}").json()
        amb.exigir(lista[0]["prescritas"] == 1 and ver["persona"]["rut"] == j.presc_rut and ver["deudas"][0]["monto"] == j.presc_monto,
                   "el dueño no ve su diagnóstico")
        amb.exigir(len(amb.pedir(t.c, "GET", f"/api/prescripcion/diagnosticos/{d['id']}/escrito.pdf").content) > 500,
                   "el borrador del escrito salió vacío")
        # bandeja del abogado: el abogado sí ve el caso (es su trabajo); pide un antecedente
        bandeja = amb.pedir(ab.c, "GET", "/api/abogado/causas").json()
        amb.exigir(any(c["id"] == cid and c["rut"] == j.presc_rut for c in bandeja["causas"]), "la causa no está en la bandeja")
        r = amb.pedir(ab.c, "POST", f"/api/abogado/causas/{cid}/observar", json={"texto": j.presc_observacion}).json()
        causa = amb.pedir(t.c, "GET", f"/api/prescripcion/diagnosticos/{d['id']}").json()["causas"][0]
        amb.exigir(r["estado"] == "observada" and causa["pide"] == j.presc_observacion, "el cliente no ve lo que pide el abogado")
        amb.pedir(t.c, "POST", f"/api/prescripcion/causas/{cid}/responder", json={"texto": j.presc_respuesta})
        ficha = amb.pedir(ab.c, "GET", f"/api/abogado/causas/{cid}").json()
        amb.exigir(ficha["estado"] == "por_revisar" and ficha["respuestas"][0]["texto"] == j.presc_respuesta
                   and ficha["observaciones"][0]["texto"] == j.presc_observacion, "el abogado no ve la respuesta del cliente")
        _aprobar(amb, ab, cid)
        amb.exigir(len(amb.pedir(ab.c, "GET", f"/api/abogado/causas/{cid}/escrito.pdf").content) > 500, "el escrito salió vacío")
        # la solicitud a Tesorería la presenta el propio cliente y avisa aquí
        texto_ = amb.pedir(t.c, "GET", f"/api/prescripcion/causas/{cid}/texto").json()["texto"]
        amb.exigir(j.presc_nombre.upper() in texto_.upper(), "el texto para copiar no trae el nombre del deudor")
        amb.pedir(t.c, "GET", f"/api/prescripcion/causas/{cid}/escrito.docx")
        r = amb.pedir(t.c, "POST", f"/api/prescripcion/causas/{cid}/presentada", json={"fecha": hoy, "numero": j.presc_ingreso}).json()
        amb.exigir(r["estado"] == "presentada" and r["ingreso"] == j.presc_ingreso, "la causa no quedó presentada con su número")
        r = amb.pedir(ab.c, "POST", f"/api/abogado/causas/{cid}/resultado", json={"acogida": False}).json()
        amb.exigir(r["estado"] == "rechazada", "el resultado no quedó registrado")
        # autopista: carta que el abogado envía por correo a la cobranza, y multas al juzgado
        d2 = amb.pedir(t.c, "POST", "/api/prescripcion/diagnosticos", 201, json={
            "categoria": "autopista", "persona": _persona(j), "destino": j.presc_concesionaria, "juzgado": j.presc_juzgado,
            "deudas": [{"tipoAutopista": "peaje", "fechaVencimiento": j.presc_peaje_vencimiento, "monto": j.presc_peaje_monto,
                        "concesionaria": j.presc_concesionaria, "cobranza": j.presc_cobranza},
                       {"tipoAutopista": "multa_tag", "fechaInfraccion": "2018-03-01", "fechaAnotacion": "2018-06-15",
                        "patente": j.presc_patente, "rol": j.presc_rol}]}).json()
        cartas = [c["id"] for c in d2["causas"] if c["nombre"].startswith("Carta")]
        amb.exigir(len(cartas) == 1, "el peaje prescrito no abrió la carta a la autopista")
        _aprobar(amb, ab, cartas[0])
        r = amb.pedir(ab.c, "POST", f"/api/abogado/causas/{cartas[0]}/enviar-carta", json={"correo": j.presc_correo_destino}).json()
        enviados = [c for c in amb.red.correos() if c["to"] == j.presc_correo_destino]
        amb.exigir(r["estado"] == "presentada" and r["correoDestino"] == j.presc_correo_destino and len(enviados) == 1
                   and j.presc_rut in enviados[0]["text"], "la carta no salió a la cobranza con el RUT en el cuerpo")
        with amb.directo("tarea diaria de prescripción"):
            tramite.main(["diario"])
        amb.exigir(any(c["to"] == M.K.abogado_email for c in amb.red.correos()), "el abogado no recibió ningún aviso")


@espera("revision gratis")
def test_recorrido_revision_gratis(amb):
    with amb.recorrido("revision gratis"):
        from kiko import registro

        avisos = len(amb.red.hacia(AVISOS))
        r = amb.pedir(amb.cliente(), "POST", "/api/revision", 201, json={
            "nombre": M.P.revision_nombre, "rut": M.P.revision_rut, "email": M.P.revision_email,
            "telefono": M.P.revision_telefono, "que_pasa": M.P.revision_que_pasa, "mandato": True, "acepta": True,
            "origen": M.P.revision_origen}).json()
        amb.exigir(r["ok"] and re.fullmatch(r"LEA-[0-9a-f]{8}", r["id"]), "la solicitud no devolvió su código")
        amb.exigir(len(amb.red.hacia(AVISOS)) == avisos + 1, "no salió el aviso de contacto nuevo al equipo")
        with amb.directo("lectura del contacto"):
            guardado = registro.leer(r["id"])
        amb.exigir(guardado["rut"] == M.P.revision_rut_norm and guardado["resumen"] == M.P.revision_que_pasa,
                   "el contacto guardado no se lee completo")


def _confirmadas(amb) -> int:
    with amb.base.motor_lectura.connect() as con:
        return con.execute(text("SELECT count(*) FROM firmas WHERE confirmada IS NOT NULL")).scalar()


def _enlace_de_confirmacion(amb, antes: int) -> str:
    """El token del último correo de confirmación que salió hacia el firmante después de los `antes` primeros."""
    nuevos = [c for c in amb.red.correos()[antes:] if c["to"] == M.P.firma_email]
    encontrado = re.search(r"/firma/confirmar\?t=([0-9a-f]{48})(?![0-9a-f])", nuevos[-1]["text"]) if nuevos else None
    if encontrado is None:
        raise RecorridoIncompleto("el correo de confirmación de la firma no salió hacia el firmante con su enlace")
    return encontrado.group(1)


def _fila_de_la_firma(amb, rut_hash: str) -> dict:
    with amb.base.motor_lectura.connect() as con:
        return dict(con.execute(text("SELECT * FROM firmas WHERE rut_hash = :h"), {"h": rut_hash}).mappings().one())


def _codigos_de_contacto(amb) -> set[str]:
    with amb.base.motor_lectura.connect() as con:
        return set(con.execute(text("SELECT id FROM contactos")).scalars())


@espera("firma")
def test_recorrido_firma_firmar_confirmar_y_repetir(amb):
    """La petición es voluntaria (decisión del dueño, 24-11-2026; estuvo cerrada desde el 21-11): se firma por
    `POST /api/firmas` con marcas en todos los campos y sale el correo de confirmación (al firmante: un saludo sin
    nombre y el enlace, nada de lo que escribió). Otra persona escribe el mismo RUT con otro correo, al tiro y pasado
    el tiempo de espera: no sale ningún correo y la firma pendiente no cambia. El firmante repite con su mismo correo
    (enlace nuevo), abre la página del enlace y confirma por `POST /api/firmas/confirmar`: recién ahí quedan sus
    cuatro consentimientos y, como marcó la casilla de la revisión gratis, el contacto para el equipo (sellado) con
    su aviso (solo el código). Ya confirmada, otra dirección no recibe nada y la suya recibe el aviso de que ya había
    firmado. Ninguna respuesta repite lo que la persona escribió. La firma confirmada queda en `firmas`, sellada:
    sobre esa fila real trabajan después las órdenes de administración (`buscar-firma`, `exportar-firmas`) y la
    revisa el veredicto."""
    with amb.recorrido("firma"):
        from app.cifrado import cifrador
        from app.db import sesion
        from app.modelos import Firma
        from app.rutas import firmas as rf
        from kiko import registro

        c = amb.cliente()
        pendiente = {"ok": True, "pendiente": True,
                     "mensaje": "Te enviamos un correo para confirmar tu firma. Revisa tu bandeja (y spam)."}
        firma = {"nombre": M.P.firma_nombre, "rut": M.P.firma_rut, "region": "Maule", "email": M.P.firma_email,
                 "adhesion": True, "privacidad": True, "revisar_caso": True, "noticias": True, "ref": M.P.firma_ref}
        otra_persona = firma | {"nombre": "Otra Persona", "email": "otra.persona@example.invalid", "ref": ""}
        rut_hash = cifrador().indice(M.P.firma_rut_norm, "rut")
        firmas, confirmadas, enviados = _contar(amb, "firmas"), _confirmadas(amb), len(amb.red.correos())
        aceptaciones, contactos, avisos_equipo = _contar(amb, "consentimientos"), _codigos_de_contacto(amb), len(amb.red.hacia(AVISOS))

        # firmar: queda pendiente y sale un correo. Todavía no se anota ningún consentimiento ni nace ningún contacto:
        # eso ocurre al confirmar, que es cuando la firma cuenta
        r = amb.pedir(c, "POST", "/api/firmas", 201, json=firma)
        amb.exigir(r.json() == pendiente, "la respuesta al firmar no es la de siempre")
        amb.ajena("respuesta al firmar", r, "P")
        amb.exigir((_contar(amb, "firmas"), _confirmadas(amb)) == (firmas + 1, confirmadas), "la firma no quedó pendiente")
        amb.exigir(_contar(amb, "consentimientos") == aceptaciones, "firmar, sin confirmar, ya anotó consentimientos")
        amb.exigir(_codigos_de_contacto(amb) == contactos, "firmar, sin confirmar, ya creó un contacto")
        amb.exigir(len(amb.red.correos()) == enviados + 1, "al firmar no salió exactamente un correo")
        primero = _enlace_de_confirmacion(amb, enviados)
        amb.exigir(amb.red.correos()[enviados]["text"].startswith("Hola:\n\n"), "el correo de confirmación no saluda sin nombre")
        pendiente_1 = _fila_de_la_firma(amb, rut_hash)

        # el mismo RUT de nuevo, al tiro y escrito por otra persona: misma respuesta, sin correo y sin tocar la firma
        r = amb.pedir(amb.cliente(), "POST", "/api/firmas", 201, json=otra_persona)
        amb.exigir(r.json() == pendiente, "el RUT repetido no recibe la misma respuesta que una firma nueva")
        amb.ajena("respuesta al RUT repetido", r, "P")
        amb.exigir(len(amb.red.correos()) == enviados + 1, "el RUT repetido dentro de 10 minutos envió otro correo")
        # y pasado el tiempo de espera, con el enlace del firmante todavía vigente: lo mismo. Otra dirección no le
        # anula el enlace ni le cambia los datos a quien firmó
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(rf, "REENVIO_MIN", timedelta(0))
            r = amb.pedir(amb.cliente(), "POST", "/api/firmas", 201, json=otra_persona)
        amb.exigir(r.json() == pendiente, "el RUT repetido con otro correo no recibe la misma respuesta que una firma nueva")
        amb.ajena("respuesta al RUT repetido con otro correo", r, "P")
        amb.exigir(len(amb.red.correos()) == enviados + 1 and _fila_de_la_firma(amb, rut_hash) == pendiente_1,
                   "otra dirección cambió la firma pendiente o recibió un correo")

        # el firmante, con su mismo correo y pasado el tiempo de espera: la firma pendiente se vuelve a sellar y sale un
        # enlace nuevo; el anterior ya no sirve
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(rf, "REENVIO_MIN", timedelta(0))
            r = amb.pedir(c, "POST", "/api/firmas", 201, json=firma)
        amb.exigir(r.json() == pendiente and len(amb.red.correos()) == enviados + 2, "la firma pendiente repetida no reenvió el enlace")
        token = _enlace_de_confirmacion(amb, enviados + 1)
        amb.exigir(token != primero and _contar(amb, "firmas") == firmas + 1, "el reenvío no cambió el enlace o duplicó la firma")
        r = amb.pedir(c, "POST", "/api/firmas/confirmar", 303, data={"t": primero}, follow_redirects=False)
        amb.exigir(r.headers["location"] == "/firma?estado=invalida#firma-form" and _confirmadas(amb) == confirmadas,
                   "el enlace anterior al reenvío todavía confirma")

        # abrir el enlace no confirma (los antivirus de correo lo abren solos) y la página no trae nada del firmante
        pagina = amb.pedir(c, "GET", f"/firma/confirmar?t={token}")
        amb.ajena("página de confirmar", pagina, "P")
        amb.exigir(f'name="t" value="{token}"' in pagina.text and _confirmadas(amb) == confirmadas, "abrir el enlace confirmó la firma")
        # un token que no es de nadie tampoco
        r = amb.pedir(amb.cliente(), "POST", "/api/firmas/confirmar", 303, data={"t": "0" * 48}, follow_redirects=False)
        amb.exigir(r.headers["location"] == "/firma?estado=invalida#firma-form" and _confirmadas(amb) == confirmadas,
                   "un token inventado confirmó una firma")
        amb.exigir(_contar(amb, "consentimientos") == aceptaciones and _codigos_de_contacto(amb) == contactos
                   and len(amb.red.hacia(AVISOS)) == avisos_equipo,
                   "antes de confirmar ya quedó un consentimiento, un contacto o un aviso al equipo")
        # el botón de la página sí, una sola vez
        r = amb.pedir(c, "POST", "/api/firmas/confirmar", 303, data={"t": token}, follow_redirects=False)
        amb.ajena("respuesta al confirmar", r, "P")
        amb.exigir(r.headers["location"] == "/firma?estado=confirmada#firma-form" and _confirmadas(amb) == confirmadas + 1,
                   "la firma no quedó confirmada")
        # al confirmar: los cuatro consentimientos, a nombre de la huella del RUT y con lo que la persona marcó
        with amb.base.motor_lectura.connect() as con:
            dados = [(tipo, bool(otorgado), origen) for tipo, otorgado, origen in con.execute(text(
                "SELECT tipo, otorgado, origen FROM consentimientos WHERE titular_hash = :h ORDER BY id"), {"h": rut_hash})]
        amb.exigir(_contar(amb, "consentimientos") == aceptaciones + 4 and dados == [
            ("adhesion_peticion", True, "firma"), ("privacidad", True, "firma"), ("revisar_caso", True, "firma"),
            ("noticias", True, "firma")], "al confirmar no quedaron los cuatro consentimientos de la firma")
        # y, por la casilla de la revisión gratis, el contacto para el equipo: sellado, con su aviso (solo el código)
        nuevos = sorted(_codigos_de_contacto(amb) - contactos)
        amb.exigir(len(nuevos) == 1 and re.fullmatch(r"LEA-[0-9a-f]{8}", nuevos[0]),
                   "la casilla de la revisión gratis no dejó un contacto al confirmar la firma")
        avisados = [s.json() for s in amb.red.hacia(AVISOS)[avisos_equipo:]]
        amb.exigir(avisados == [{"id": nuevos[0], "tipo": "lead", "canal": "web"}],
                   "no salió al equipo exactamente un aviso del contacto nuevo, con solo su código")
        with amb.directo("lectura del contacto de la firma"):
            contacto = registro.leer(nuevos[0])
        amb.exigir((contacto["nombre"], contacto["rut"], contacto["correo"], contacto["interes"], contacto["origen"])
                   == (M.P.firma_nombre, M.P.firma_rut_norm, M.P.firma_email, "revision_tributaria", "firma"),
                   "el contacto de la firma no se lee completo")
        r = amb.pedir(c, "POST", "/api/firmas/confirmar", 303, data={"t": token}, follow_redirects=False)
        amb.exigir(r.headers["location"] == "/firma?estado=invalida#firma-form" and _confirmadas(amb) == confirmadas + 1,
                   "el enlace sirvió dos veces")
        amb.exigir(_contar(amb, "consentimientos") == aceptaciones + 4 and len(_codigos_de_contacto(amb) - contactos) == 1
                   and len(amb.red.hacia(AVISOS)) == avisos_equipo + 1,
                   "repetir el botón volvió a anotar consentimientos, a crear el contacto o a avisar al equipo")

        # ya confirmada y repetida más tarde por otra persona, con otro correo: misma respuesta y ningún correo a nadie
        # (a esa dirección no se le dice que ese RUT ya firmó)
        confirmada_1 = _fila_de_la_firma(amb, rut_hash)
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(rf, "REENVIO_MIN", timedelta(0))
            r = amb.pedir(amb.cliente(), "POST", "/api/firmas", 201, json=otra_persona)
        amb.ajena("respuesta al repetir una firma confirmada con otro correo", r, "P")
        amb.exigir(r.json() == pendiente and len(amb.red.correos()) == enviados + 2
                   and _fila_de_la_firma(amb, rut_hash) == confirmada_1,
                   "otra dirección recibió un correo por un RUT que ya firmó, o cambió esa firma")
        # y por el firmante, con su mismo correo: sale el aviso de que ya había firmado (sin nombre y sin enlace)
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(rf, "REENVIO_MIN", timedelta(0))
            r = amb.pedir(c, "POST", "/api/firmas", 201, json=firma)
        amb.ajena("respuesta al repetir una firma confirmada", r, "P")
        avisos = [x for x in amb.red.correos()[enviados + 2:] if x["to"] == M.P.firma_email]
        amb.exigir(r.json() == pendiente and len(amb.red.correos()) == enviados + 3 and len(avisos) == 1
                   and "/firma/confirmar" not in avisos[0]["text"] and avisos[0]["text"].startswith("Hola:\n\n"),
                   "la firma confirmada repetida no recibió solo el aviso")
        amb.exigir((_contar(amb, "firmas"), _confirmadas(amb)) == (firmas + 1, confirmadas + 1), "repetir cambió las firmas guardadas")
        amb.exigir(_contar(amb, "consentimientos") == aceptaciones + 4 and len(_codigos_de_contacto(amb) - contactos) == 1,
                   "repetir una firma confirmada anotó consentimientos o creó otro contacto")

        # lo guardado: en claro solo huellas y fechas; con la llave, el sobre abre con todo lo que la persona escribió
        fila = _fila_de_la_firma(amb, rut_hash)
        amb.exigir(fila["confirmada"] is not None and fila["token_hash"] is None and fila["datos_cifrados"].startswith("v2."),
                   "la firma confirmada no quedó sellada y sin token")
        with amb.directo("lectura de la firma guardada"):
            with sesion() as s:
                guardado = s.scalar(select(Firma).where(Firma.rut_hash == rut_hash)).abrir()
        amb.exigir(guardado == {"nombre": M.P.firma_nombre, "rut": M.P.firma_rut_norm, "email": M.P.firma_email,
                                "region": "Maule", "ref": M.P.firma_ref, "revisar_caso": True, "noticias": True,
                                "textos": rf._textos_vigentes()},
                   "la firma guardada no se lee completa al abrir su sobre (con la versión de los textos que vio)")


def _lead_y_derivacion() -> list:
    return [
        [{"type": "tool_use", "id": "toolu_canario_1", "name": "registrar_lead", "input": {
            "nombre": M.P.lead_nombre, "interes": M.P.lead_interes, "resumen": M.P.lead_resumen,
            "acepta_recordatorios_whatsapp": "si", "empresa": M.P.lead_empresa, "rut_empresa": M.P.lead_rut,
            "correo": M.P.lead_correo}}],
        [{"type": "tool_use", "id": "toolu_canario_2", "name": "derivar_a_humano", "input": {
            "motivo": M.P.derivacion_motivo, "resumen": M.P.derivacion_resumen, "urgencia": "alta",
            "nombre": M.P.lead_nombre, "contacto": M.P.derivacion_contacto}}],
        [{"type": "text", "text": M.P.chat_respuesta}],
    ]


def _contar(amb, tabla: str) -> int:
    with amb.base.motor_lectura.connect() as con:
        return con.execute(text(f"SELECT count(*) FROM {tabla}")).scalar()


@espera("chat")
def test_recorrido_chat_del_asistente_con_contacto_y_comentario(amb):
    with amb.recorrido("chat"):
        c = amb.cliente()
        avisos, contactos = len(amb.red.hacia(AVISOS)), _contar(amb, "contactos")
        amb.red.guion_ia = _lead_y_derivacion()
        try:
            r = amb.pedir(c, "POST", "/api/chat", json={
                "sesion": M.P.chat_sesion, "mensaje": f"{M.P.chat_mensaje}. Mi clave es {M.P.chat_clave}"}).json()
            amb.exigir(r["respuesta"] == M.P.chat_respuesta and amb.red.guion_ia == [],
                       "el asistente respondió con el respaldo local: el turno con la IA no terminó")
            amb.exigir(_contar(amb, "contactos") == contactos + 2 and len(amb.red.hacia(AVISOS)) == avisos + 2,
                       "las herramientas del asistente no registraron el contacto y la derivación")
            amb.exigir(_contar(amb, "conversaciones") >= 1, "la conversación no quedó guardada")
            # segundo mensaje: la conversación guardada se vuelve a abrir y viaja completa
            amb.red.guion_ia = [[{"type": "text", "text": "Con gusto."}]]
            amb.pedir(c, "POST", "/api/chat", json={"sesion": M.P.chat_sesion, "mensaje": "Gracias"})
            amb.exigir(M.P.chat_mensaje in amb.red.hacia(ANTHROPIC)[-1].cuerpo, "el segundo turno no retomó la conversación guardada")
        finally:
            amb.red.guion_ia = []
        # comentario: texto libre no se acepta (ni se guarda ni se registra); un motivo de la lista, sí
        r = c.post("/api/chat/feedback", json={"sesion": M.P.chat_sesion, "util": False, "motivo": M.P.chat_comentario})
        amb.exigir(r.status_code == 422, f"el comentario con texto libre respondió {r.status_code} y no 422")
        amb.pedir(c, "POST", "/api/chat/feedback", json={"sesion": M.P.chat_sesion, "util": False, "motivo": "no_respondio"})
        amb.pedir(c, "POST", "/api/chat/feedback", json={"sesion": M.P.chat_sesion, "util": True})
        amb.exigir(_contar(amb, "feedback_chat") == 2, "los dos votos del chat no quedaron guardados")


def _mensaje_whatsapp(id_mensaje: str, texto: str) -> tuple[bytes, dict]:
    from kiko import config as kcfg

    cuerpo = json.dumps({"object": "whatsapp_business_account", "entry": [{"id": "1", "changes": [{
        "field": "messages", "value": {"messaging_product": "whatsapp",
                                       "contacts": [{"wa_id": M.P.wa_telefono_digitos, "profile": {"name": M.P.wa_perfil}}],
                                       "messages": [{"from": M.P.wa_telefono_digitos, "id": id_mensaje, "timestamp": "1",
                                                     "type": "text", "text": {"body": texto}}]}}]}]}).encode()
    firma = "sha256=" + hmac.new(kcfg.WA_APP_SECRET.encode(), cuerpo, hashlib.sha256).hexdigest()
    return cuerpo, {"X-Hub-Signature-256": firma, "Content-Type": "application/json"}


@espera("whatsapp")
def test_recorrido_mensaje_de_whatsapp(amb):
    with amb.recorrido("whatsapp"):
        amb.red.guion_ia = [[{"type": "text", "text": M.P.wa_respuesta}]]
        try:
            cuerpo, cabeceras = _mensaje_whatsapp(M.P.wa_id_mensaje, M.P.wa_mensaje)
            amb.pedir(amb.cliente(), "POST", "/webhook/whatsapp", content=cuerpo, headers=cabeceras)
            respuestas = [s.json() for s in amb.red.hacia(WHATSAPP) if (s.json() or {}).get("type") == "text"]
            amb.exigir(respuestas and respuestas[-1]["text"]["body"] == M.P.wa_respuesta
                       and respuestas[-1]["to"] == M.P.wa_telefono_digitos, "la respuesta del asistente no salió por WhatsApp")
            amb.exigir(_contar(amb, "conversaciones") >= 1, "la conversación de WhatsApp no quedó guardada")
            # el mismo mensaje repetido (Meta reintenta) no se atiende dos veces
            antes = len(amb.red.salidas)
            amb.pedir(amb.cliente(), "POST", "/webhook/whatsapp", content=cuerpo, headers=cabeceras)
            amb.exigir(len(amb.red.salidas) == antes, "un mensaje repetido se atendió dos veces")
        finally:
            amb.red.guion_ia = []


@espera("proveedores con error")
def test_recorrido_proveedores_que_responden_con_error(amb):
    """Diseño h: cuando el proveedor de correo o WhatsApp responde con error, en el registro queda solo el código
    de respuesta. Aquí los proveedores simulados devuelven, como los de verdad, el dato en su mensaje de error.
    Con el correo caído se intenta una firma de la petición (que además no puede quedar guardada: nadie recibió su
    enlace) y un código de acceso. El proveedor rechaza la dirección (422): la firma responde lo de siempre (201,
    «Te enviamos un correo…»), para que ese rechazo no sirva para saber si un RUT ya firmó (app/rutas/firmas.py)."""
    with amb.recorrido("proveedores con error"):
        try:
            amb.red.fallas[RESEND] = (422, json.dumps({"name": "validation_error",
                                                       "message": f"Invalid `to` field: {M.P.falla_email}"}))
            enviados, firmas = len(amb.red.hacia(RESEND)), _contar(amb, "firmas")
            aceptaciones, contactos = _contar(amb, "consentimientos"), _codigos_de_contacto(amb)
            r = amb.cliente().post("/api/firmas", json={
                "nombre": M.P.falla_nombre, "rut": M.P.falla_rut, "region": "Maule", "email": M.P.falla_email,
                "adhesion": True, "privacidad": True, "revisar_caso": True, "noticias": False})
            amb.exigir(r.status_code == 201, f"POST /api/firmas con la dirección rechazada respondió {r.status_code} y no 201")
            amb.ajena("respuesta a la firma cuyo correo no salió", r, "P")
            amb.exigir(len(amb.red.hacia(RESEND)) == enviados + 1, "la confirmación de la firma no se intentó enviar al proveedor de correo")
            amb.exigir(_contar(amb, "firmas") == firmas, "la firma cuyo correo no salió quedó guardada")
            amb.exigir(_contar(amb, "consentimientos") == aceptaciones and _codigos_de_contacto(amb) == contactos,
                       "la firma cuyo correo no salió dejó un consentimiento o un contacto")
            enviados = len(amb.red.hacia(RESEND))
            r = amb.cliente().post("/api/auth/codigo-correo", json={"email": M.P.falla_email})
            amb.exigir(r.status_code == 503, f"POST /api/auth/codigo-correo con el correo caído respondió {r.status_code} y no 503")
            amb.exigir(len(amb.red.hacia(RESEND)) == enviados + 1, "el código no se intentó enviar al proveedor de correo")
            del amb.red.fallas[RESEND]
            amb.red.fallas[WHATSAPP] = (400, json.dumps({"error": {
                "message": f"(#131030) Recipient phone number {M.P.wa_telefono_digitos} not in allowed list", "code": 131030}}))
            amb.red.guion_ia = [[{"type": "text", "text": M.P.wa_respuesta}]]
            cuerpo, cabeceras = _mensaje_whatsapp("wamid.CANARIO-SEGUNDO", "Hola de nuevo")
            amb.pedir(amb.cliente(), "POST", "/webhook/whatsapp", content=cuerpo, headers=cabeceras)
        finally:
            amb.red.fallas.clear()
            amb.red.guion_ia = []


@espera("administracion")
def test_recorrido_ordenes_de_administracion(amb):
    """Las órdenes corren como trabajos: lo que imprimen va al registro de Cloud Run. Ni la salida ni la
    auditoría (`actor`, `detalle`) pueden llevar datos de personas ni el usuario del computador."""
    from app import admin

    with amb.recorrido("administracion"):
        t = amb.titular(M.A)
        carpeta = tempfile.mkdtemp(prefix="canario-firmas-")  # (la carpeta de pytest lleva el nombre del usuario)
        ordenes = [["limpiar"], ["feedback-chat"], ["buscar-firma", M.P.firma_rut], ["buscar-firma", M.A.empresa_rut],
                   ["exportar-firmas", f"{carpeta}/firmas.csv"], ["recifrar"], ["verificar-mandato"],
                   ["verificar-mandato", str(t.empresa_id)]]
        fallidas = []
        for orden in ordenes:  # se intentan todas: lo que cada una imprima o escriba se revisa igual
            try:
                with amb.directo(f"orden «{orden[0]}»"):
                    admin.main(orden)
            except RecorridoIncompleto as x:
                fallidas.append(str(x))
        try:
            # «verificar-base»: aquí importa que corra y lo que deja escrito, no su veredicto (una base de prueba
            # creada con los modelos no tiene registro de migraciones)
            with amb.directo("orden «verificar-base»"):
                amb.exigir(len(admin.verificar_base()) >= 3, "verificar-base no entregó sus revisiones")
        except RecorridoIncompleto as x:
            fallidas.append(str(x))
        amb.exigir(not fallidas, "; ".join(fallidas))


@espera("cruces")
def test_recorrido_cruces_lo_de_una_empresa_no_aparece_en_lo_que_recibe_otra(amb):
    """B pide todo lo suyo y lo de A (por número interno); una persona sin sesión pide lo de ambos. En ninguna
    respuesta puede venir una marca de A. Al revés para A con las marcas de B."""
    with amb.recorrido("cruces"):
        a, b = amb.titular(M.A), amb.titular(M.B)
        fallidas = []

        def lecturas(j) -> list[str]:
            return ["/api/auth/yo", "/api/empresa", "/api/empresas", "/api/sii/estado",
                    f"/api/cierre/actual?periodo={j.libros_periodo}", f"/api/libros/ventas?periodo={j.libros_periodo}",
                    f"/api/libros/compras?periodo={j.libros_periodo}", "/api/contabilidad/plan",
                    f"/api/contabilidad/balance?desde={j.libros_periodo}&hasta={j.libros_periodo}",
                    f"/api/contabilidad/resultados?desde={j.libros_periodo}&hasta={j.libros_periodo}",
                    f"/api/contabilidad/balance-general?hasta={j.remu_periodo}",
                    f"/api/contabilidad/diario?periodo={j.libros_periodo}", f"/api/contabilidad/diario?periodo={j.remu_periodo}",
                    "/api/remuneraciones/config", "/api/remuneraciones/empleador", "/api/remuneraciones/trabajadores",
                    f"/api/remuneraciones/mes?periodo={j.remu_periodo}", "/api/prescripcion/diagnosticos"]

        for quien, propio, ajeno in ((b, M.B, M.A), (a, M.A, M.B)):
            for ruta in lecturas(propio):
                r = quien.c.get(ruta)
                amb.ajena(f"{propio.de} pide {ruta}", r, ajeno.de)
                if r.status_code >= 500:
                    fallidas.append(f"{propio.de} GET {ruta.split('?')[0]} -> {r.status_code}")
            for ruta in lecturas(ajeno):  # los meses del otro: solo vuelve el mes que iba en la pregunta
                r = quien.c.get(ruta)
                amb.ajena(f"{propio.de} pide {ruta}", r, ajeno.de, salvo=(".libros.periodo", ".remu.periodo"))
        # lo de A por su número interno, pedido por B
        with amb.base.motor_lectura.connect() as con:
            def ids(tabla, columna="empresa_id", valor=a.empresa_id):
                return list(con.execute(text(f"SELECT id FROM {tabla} WHERE {columna} = :v ORDER BY id"), {"v": valor}).scalars())
            documentos, trabajadores = ids("documentos"), ids("trabajadores")
            diagnosticos = ids("diagnosticos_prescripcion", "usuario_id", a.usuario_id)
            causas = ids("causas_prescripcion", "usuario_id", a.usuario_id)
        p = M.A.remu_periodo
        intentos = [("POST", f"/api/empresas/{a.empresa_id}/activar", None)]
        intentos += [("PUT", f"/api/contabilidad/documentos/{i}/cuenta", {"cuenta": "5.1.01"}) for i in documentos[:2]]
        for i in trabajadores[:1]:
            intentos += [("GET", f"/api/remuneraciones/liquidacion/{i}?periodo={p}", None),
                         ("GET", f"/api/remuneraciones/trabajadores/{i}/contrato", None),
                         ("PUT", f"/api/remuneraciones/trabajadores/{i}", _ficha(M.B)),
                         ("POST", f"/api/remuneraciones/trabajadores/{i}/finiquito", {"causal": "161-1", "fecha_termino": "2020-02-15"})]
        for i in diagnosticos[:2]:
            intentos += [("GET", f"/api/prescripcion/diagnosticos/{i}", None),
                         ("GET", f"/api/prescripcion/diagnosticos/{i}/escrito.pdf", None)]
        for i in causas[:2]:
            intentos += [("GET", f"/api/prescripcion/causas/{i}/texto", None),
                         ("POST", f"/api/prescripcion/causas/{i}/responder", {"texto": "respuesta de otro"}),
                         ("GET", f"/api/abogado/causas/{i}", None)]
        intentos += [("GET", "/api/abogado/causas", None)]
        for metodo, ruta, cuerpo in intentos:
            r = b.c.request(metodo, ruta, json=cuerpo)
            amb.ajena(f"B pide lo de A: {metodo} {ruta}", r, "A")
            if r.status_code >= 500:
                fallidas.append(f"B {metodo} {ruta.split('?')[0]} -> {r.status_code}")
            elif r.status_code < 400:
                raise HallazgoCanario(f"B pudo {metodo} {ruta} sobre datos de A (respondió {r.status_code})")
        anonimo = amb.cliente()
        for ruta in lecturas(M.A) + ["/api/abogado/causas"]:
            r = anonimo.get(ruta)
            if r.status_code != 401:
                raise HallazgoCanario(f"sin sesión, GET {ruta} respondió {r.status_code} y no 401")
            amb.ajena(f"sin sesión: {ruta}", r, "A", "B")
        for ruta in ("/", "/mi-iva", "/firma", "/firma?estado=confirmada", "/firma/confirmar", "/abogado", "/revision-gratis",
                     "/salud", "/no-existe"):
            amb.ajena(f"página pública {ruta}", anonimo.get(ruta), "A", "B", "C", "E", "P")
        amb.exigir(not fallidas, f"{len(fallidas)} lecturas respondieron con error del servidor, así que el cruce no quedó "
                                 f"probado en ellas: {'; '.join(fallidas[:6])}")
        hechos = [n for n in ("libros[A]", "libros[B]", "remuneraciones[A]", "prescripcion[A]") if amb.estado.get(n) == "completo"]
        amb.exigir(len(hechos) == 4, "el cruce solo prueba algo cuando A y B ya tienen libros, sueldos y causas; "
                                     f"terminaron: {', '.join(hechos) or 'ninguno'}")


# ================================================================ cargas del cliente (corrección P8.1)

def test_las_pruebas_corren_con_todas_las_cargas_del_cliente_encendidas():
    """Corrección P8.1 (H20): tests/conftest.py enciende todos los grupos de CARGAS_CLIENTE antes de cargar la
    aplicación; las pruebas de «apagado» cambian `seguridad.config` (como la de abajo)."""
    from app import config as modulo
    from app.config import config

    assert config.cargas_cliente == frozenset(modulo.GRUPOS_CARGA)
    assert set(os.environ["CARGAS_CLIENTE"].split(",")) == set(modulo.GRUPOS_CARGA)


def test_con_las_cargas_apagadas_lo_que_el_cliente_intenta_subir_no_deja_rastro(amb, monkeypatch):
    """«El cliente no sube nada»: con la configuración de producción (solo prescripción y remuneraciones), el
    libro, el certificado y el asiento a mano responden 403; y lo que venía en esas solicitudes (con marcas) no
    queda en la base ni en los registros."""
    import dataclasses

    from app import seguridad
    from app.config import config

    j = M.A
    t = amb.titular(j)
    amb.nuevo()  # lo anterior ya se revisó en su recorrido
    monkeypatch.setattr(seguridad, "config", dataclasses.replace(config, cargas_cliente=frozenset({"prescripcion", "remuneraciones"})))
    amb.red.etapa = "cargas apagadas"
    try:
        filas = _contar(amb, "documentos"), _contar(amb, "asientos")
        archivo = (DIR_SII / f"{j.empresa_rut_norm}_{j.libros_periodo}_ventas.csv").read_bytes()
        respuestas = [
            t.c.post(f"/api/rcv?periodo={j.libros_periodo}", files={"archivo": ("ventas.csv", archivo, "text/csv")}),
            t.c.post("/api/prescripcion/certificado", files={"archivo": ("certificado.pdf", archivo, "application/pdf")}),
            t.c.post("/api/contabilidad/asientos", json={"fecha": j.asiento_fecha, "glosa": j.glosa, "lineas": [
                {"cuenta": "1.1.01", "debe": j.asiento_monto, "haber": 0}, {"cuenta": "3.1.01", "debe": 0, "haber": j.asiento_monto}]}),
        ]
        assert [r.status_code for r in respuestas] == [403, 403, 403]
        assert [r.json()["error"] for r in respuestas] == [seguridad.MENSAJES_CARGA[g] for g in ("rcv", "certificado", "asientos")]
        assert (_contar(amb, "documentos"), _contar(amb, "asientos")) == filas
    finally:
        amb.red.etapa = ""
    hs, problemas = amb.nuevo()
    assert not hs and not problemas, informe(hs) + "\n" + "\n".join(problemas)


# ================================================================ sesiones y llaves (correcciones P8.5 y P8.6)

@espera("sesion sembrada")
def test_una_sesion_sembrada_por_sql_con_el_sha256_de_un_token_no_abre(amb):
    """Corrección P8.5 (H09): quien puede escribir en la base no puede fabricarse una sesión. La huella del token
    se calcula con la llave de huellas; una fila con el SHA-256 de un token conocido no sirve, y la forma antigua
    no se acepta ni temporalmente (decisión del coordinador)."""
    from app import db

    t = amb.titular(M.A)
    token = "token-conocido-por-quien-escribe-en-la-base"
    ahora = datetime.now(timezone.utc)
    with db.motor().begin() as con:
        _insertar(con, "sesiones", token_hash=hashlib.sha256(token.encode()).hexdigest(), usuario_id=t.usuario_id,
                  creada=ahora, vence=ahora + timedelta(days=1))
    try:
        con_cookie = amb.cliente()
        con_cookie.cookies.set("kio_sesion", token)
        respuestas = [con_cookie.get("/api/auth/yo"), amb.cliente().get("/api/auth/yo", headers={"Authorization": f"Bearer {token}"})]
        if [r.status_code for r in respuestas] != [401, 401]:
            raise RecorridoIncompleto("una fila de `sesiones` con el SHA-256 de un token conocido todavía abre sesión")
        amb.exigir(t.c.get("/api/auth/yo").status_code == 200, "la sesión de verdad dejó de servir")
    finally:
        with db.motor().begin() as con:
            con.execute(text("DELETE FROM sesiones WHERE token_hash = :h"), {"h": hashlib.sha256(token.encode()).hexdigest()})


def test_con_otra_llave_de_huellas_la_aplicacion_no_arranca(tmp_path):
    """Corrección P8.6 (H13): la fila de `llaves_testigo` se llena con unas llaves; con una LLAVE_HMAC distinta,
    `app.main` termina al cargar y no atiende nada. Con las mismas llaves, arranca. Corre en un proceso aparte, con
    su propia base, sin tocar la de las pruebas."""
    llave = lambda b: base64.b64encode(b * 32).decode()  # noqa: E731 - llaves ficticias
    entorno = {k: v for k, v in os.environ.items() if not k.startswith(("LLAVE", "KMS_", "CLOUD_", "K_SERVICE"))}
    entorno.update({"ENTORNO": "pruebas", "LLAVES_MODO": "local", "DATABASE_URL": f"sqlite:///{tmp_path}/testigo.db",
                    "LLAVE_DATOS": llave(b"d"), "LLAVE_HMAC": llave(b"h"), "LLAVE_SII": llave(b"s"),
                    "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(RAIZ)})

    def correr(codigo: str, **cambios):
        return subprocess.run([sys.executable, "-c", codigo], cwd=RAIZ, env=entorno | cambios, capture_output=True,
                              text=True, timeout=120)

    sembrar = ("from app.db import motor, sesion\nfrom app.modelos import Base, LlaveTestigo\nfrom app import cifrado\n"
               "Base.metadata.create_all(motor())\n"
               "with sesion() as s:\n    s.add(LlaveTestigo(**cifrado.testigo_nuevo()))\n")
    r = correr(sembrar)
    assert r.returncode == 0, r.stderr[-600:]
    arrancar = "import app.main\nprint('ARRANCO')"
    bien = correr(arrancar)
    assert bien.returncode == 0 and "ARRANCO" in bien.stdout, bien.stderr[-600:]
    for variable, valor in (("LLAVE_HMAC", llave(b"x")), ("LLAVE_DATOS", llave(b"y"))):
        mal = correr(arrancar, **{variable: valor})
        assert mal.returncode != 0 and "ARRANCO" not in mal.stdout, variable
        assert "Autoprueba de cifrado fallida" in mal.stderr
        assert valor not in mal.stderr + mal.stdout and entorno[variable] not in mal.stderr + mal.stdout


# ================================================================ veredicto

def test_canario_completo_ninguna_marca_en_la_base_ni_en_su_respaldo(amb):
    """El veredicto, después de todos los recorridos: la base entera (tablas, columnas y texto del esquema), su
    volcado o su archivo, el formato de cada sobre, sello y huella, y la auditoría. Y la cuenta de qué recorridos
    llegaron al final: los que no, tienen que estar anotados en `ESPERA` con su paquete."""
    hs, problemas = amb.nuevo()
    r = revisar_base(amb.base.motor_lectura, amb.buscador)
    permitida = lambda h: any(h.donde == f"base: {c}" and h.marca.nombre.startswith(p) for c, p in declaradas.MARCAS_PERMITIDAS)  # noqa: E731
    en_base = amb.separar([h for h in r.hallazgos if not permitida(h)], anotar=False)
    indicador = lambda h: h.marca.nombre.endswith(".remu.periodo")  # noqa: E731 - mes de un indicador público
    en_espera = {m for _, m in HALLAZGOS_EN_ESPERA}
    if amb.base.dialecto == "postgresql" and amb.base.url_volcado and buscador.ruta_pg_dump():
        volcado = buscador.volcar_postgresql(amb.base.url_volcado)
        respaldo = [h for h in buscador.revisar_volcado(volcado, amb.buscador)
                    if not (indicador(h) and h.detalle.endswith("tabla parametros_mensuales"))]
        canario.RESUMEN.append(f"volcado de PostgreSQL revisado: {len(volcado):,} caracteres".replace(",", "."))
    elif amb.base.dialecto == "sqlite":
        respaldo = [h for h in buscador.revisar_archivo_sqlite(amb.base.motor_lectura, amb.buscador) if not indicador(h)]
        tamano = sum(a.stat().st_size for a in buscador.archivos_sqlite(amb.base.motor_lectura))
        canario.RESUMEN.append(f"archivo de SQLite revisado: {tamano:,} bytes".replace(",", "."))
    else:
        respaldo = []
        canario.RESUMEN.append("respaldo de la base NO revisado: falta pg_dump o la cuenta de administración")
    respaldo = [h for h in respaldo if not h.marca.nombre.startswith(tuple(en_espera) or ("\0",))]
    formatos = declaradas.revisar_formatos(amb.base.motor_lectura) if amb.base.limpia else []
    canario.RESUMEN.insert(0, f"base {amb.base.dialecto}{'' if amb.base.limpia else ' (compartida)'}: " + r.informe().splitlines()[0]
                           + f"; {len(amb.marcas)} marcas en {sum(len(M.formas(m)) for m in amb.marcas)} formas; "
                             f"{len(amb.registros)} registros, {len(amb.red.salidas)} salidas hacia afuera y "
                             f"{len(amb.ajenas)} respuestas a quien no era dueño")
    assert not r.ilegibles
    assert not en_base, "MARCAS LEGIBLES EN LA BASE\n" + informe(en_base)
    assert not respaldo, "MARCAS LEGIBLES EN EL RESPALDO DE LA BASE\n" + informe(respaldo)
    assert not formatos, "COLUMNAS FUERA DE FORMATO\n" + "\n".join(formatos)
    assert not hs and not problemas, informe(hs) + "\n" + "\n".join(problemas)
    pendientes = {n: amb.estado.get(n, "no se ejecutó") for n in RECORRIDOS if amb.estado.get(n) != "completo"}
    sin_anotar = {n: e for n, e in pendientes.items() if n.split("[")[0] not in ESPERA}
    assert not sin_anotar, f"Recorridos que no terminaron y no están anotados en ESPERA: {sin_anotar}"
    assert set(ESPERA) <= {n.split("[")[0] for n in RECORRIDOS} | {"sesion sembrada"}, "ESPERA nombra un recorrido que no existe"
