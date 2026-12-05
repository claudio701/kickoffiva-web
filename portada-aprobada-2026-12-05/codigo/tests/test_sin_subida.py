"""«El cliente no sube nada; nosotros vamos al SII a rescatar lo que necesitamos».

Un solo interruptor: CARGAS_CLIENTE (app/config.py), con un grupo por carga. Las rutas que reciben archivos del
cliente (libro de compras y ventas, certificado de la Tesorería) y los asientos a mano parten apagadas: responden 403
con el mensaje de su grupo y no procesan nada. Los formularios de Sueldos y de Prescripción parten encendidos.

La batería general corre con todos los grupos encendidos (tests/conftest.py). Aquí se prueban las rutas reales de la
aplicación con el grupo apagado: por omisión (sin la variable), con deploy/env-produccion.yaml y con la dependencia
sola. El mecanismo en sí (filtro previo sin leer el cuerpo, auditoría, tope de tamaño) está en tests/test_produccion.py.
"""

from __future__ import annotations

import csv
import dataclasses
import io
import json
import shutil
import subprocess
from uuid import uuid4

import pytest
import yaml
from fastapi.params import File as ParametroArchivo
from fastapi.routing import APIRoute

from app import contabilidad, seguridad
from app.config import RAIZ, Config
from app.main import app
from app.miva import carga, cuentas, rcv
from app.prescripcion import certificado, documentos
from app.rutas import miva
from app.rutas import prescripcion as rutas_prescripcion

PERIODO = "2026-10"
POR_OMISION = frozenset({"prescripcion", "remuneraciones"})
APAGADAS_POR_OMISION = ("rcv", "certificado", "asientos")
# Lo que lee el cliente, palabra por palabra (si cambia en app/seguridad.py tiene que cambiar aquí a propósito)
MENSAJES = {
    "rcv": "En KickoffIVA no tienes que subir archivos: traemos tus compras y ventas directo desde el SII. "
           "Conecta tu empresa en \"Conexión con el SII\" y aparecen solas.",
    "certificado": "Por seguridad no recibimos archivos. Escribe tus deudas (período, tipo y fecha de vencimiento) "
                   "o escríbenos por WhatsApp y te ayudamos.",
    "asientos": "Tu contabilidad se arma sola con lo que llega del SII. Si necesitas un ajuste, escríbenos por "
                "WhatsApp y lo hace tu contador de Kickoff.",
}
ASIENTO = {"fecha": "2026-10-01", "glosa": "Aporte de capital",
           "lineas": [{"cuenta": "1.1.02", "debe": 5_000_000, "haber": 0}, {"cuenta": "3.1.01", "debe": 0, "haber": 5_000_000}]}
DEUDA_TGR = {"periodo": "2021-03", "tipoImpuesto": "IVA (F29)", "folio": "998877", "fechaVencimiento": "2021-04-20"}


def _csv():
    salida = io.StringIO()
    w = csv.writer(salida, delimiter=";")
    w.writerow(["Tipo Doc", "Folio", "Fecha Docto", "RUT Cliente", "Razon Social", "Monto Neto", "Monto IVA", "Monto Total"])
    w.writerow([33, "123", "18/10/2026", "99.999.999-9", "Contraparte Ficticia", 100, 19, 119])
    return salida.getvalue().encode()


def _pdf_certificado():
    return documentos.pdf([("p", "F29 03-2021 folio 123456 vence 20-04-2021 $150.000")])


def _libro():
    return {"archivo": ("libro.csv", _csv(), "text/csv")}


def _cert():
    return {"archivo": ("cert.pdf", _pdf_certificado(), "application/pdf")}


def _cargas(monkeypatch, encendidas):
    """La aplicación consulta el interruptor en cada solicitud: basta cambiar la configuración que ve app.seguridad
    (filtro previo, dependencia de las rutas, tope de tamaño y lo que ofrece la pantalla)."""
    monkeypatch.setattr(seguridad, "config", dataclasses.replace(seguridad.config, cargas_cliente=frozenset(encendidas)))


@pytest.fixture(autouse=True)
def _limpio():
    seguridad._cupo_carga_rechazada.reiniciar()
    rutas_prescripcion._limite._marcas.clear()
    yield
    seguridad._cupo_carga_rechazada.reiniciar()


@pytest.fixture
def con_cuenta(cliente, monkeypatch):
    monkeypatch.setattr(cuentas, "ITERACIONES", 1000)
    miva._limite_registro._marcas.clear()
    r = cliente.post("/api/auth/register", json={
        "nombre": "Persona Ficticia", "email": f"subida-{uuid4().hex}@example.invalid", "password": "clave-ficticia-1",
        "consentimiento": {"terminos": True}, "empresa": {"nombre": "Empresa Ficticia SpA", "rut": "99.999.999-9"}})
    assert r.status_code == 201, r.text
    return cliente


@pytest.fixture
def por_omision(monkeypatch):
    """La aplicación tal como queda SIN la variable CARGAS_CLIENTE."""
    monkeypatch.delenv("CARGAS_CLIENTE", raising=False)
    cargas = Config().cargas_cliente
    _cargas(monkeypatch, cargas)
    return cargas


@pytest.fixture
def nada_se_procesa(monkeypatch):
    """Si alguna ruta apagada llegara a leer el archivo o a escribir, la prueba falla ahí mismo."""
    def prohibido(*a, **k):
        raise AssertionError("con la carga apagada no se debe leer el archivo ni escribir")

    monkeypatch.setattr(rcv, "leer", prohibido)
    monkeypatch.setattr(carga, "cargar", prohibido)
    monkeypatch.setattr(certificado, "leer", prohibido)
    monkeypatch.setattr(contabilidad, "crear_asiento", prohibido)


def _las_tres(c):
    """Una solicitud válida a cada ruta de carga. Devuelve {grupo: respuesta}."""
    return {"rcv": c.post(f"/api/rcv?periodo={PERIODO}", files=_libro()),
            "certificado": c.post("/api/prescripcion/certificado", files=_cert()),
            "asientos": c.post("/api/contabilidad/asientos", json=ASIENTO)}


# ---------------------------------------------------------------- apagado por omisión

def test_apagadas_por_omision_sin_la_variable(monkeypatch):
    monkeypatch.delenv("CARGAS_CLIENTE", raising=False)
    # no depende del entorno: en producción, en desarrollo y en pruebas parten apagadas
    for entorno in ("produccion", "desarrollo", "pruebas"):
        monkeypatch.setenv("ENTORNO", entorno)
        cargas = Config().cargas_cliente
        assert cargas == POR_OMISION and not cargas & set(APAGADAS_POR_OMISION)
    # un grupo se enciende solo nombrándolo: un «sí» cualquiera no enciende nada y no deja arrancar
    for valor in ("1", "true", "si", "todas"):
        monkeypatch.setenv("CARGAS_CLIENTE", valor)
        with pytest.raises(RuntimeError, match="grupos desconocidos"):
            Config().validar_trabajo()


def test_un_solo_interruptor():
    """El mecanismo es uno: la configuración no tiene otro campo para las subidas, app.seguridad no tiene otro
    filtro ni otra dependencia, y la aplicación monta un solo filtro previo."""
    assert [f.name for f in dataclasses.fields(Config) if "subida" in f.name or "carga" in f.name] == ["cargas_cliente"]
    assert not [n for n in vars(seguridad) if "subida" in n.lower()]
    assert [m.cls.__name__ for m in app.user_middleware].count("FiltroPrevio") == 1
    assert seguridad.cargas_encendidas() == seguridad.config.cargas_cliente


def test_por_omision_las_tres_rutas_responden_403_con_su_mensaje_y_no_procesan(con_cuenta, por_omision, nada_se_procesa):
    assert por_omision == POR_OMISION
    assert {g: seguridad.MENSAJES_CARGA[g] for g in MENSAJES} == MENSAJES
    for grupo, r in _las_tres(con_cuenta).items():
        assert r.status_code == 403, (grupo, r.text)
        assert r.json() == {"error": MENSAJES[grupo]}, grupo
    assert con_cuenta.get(f"/api/cierre/actual?periodo={PERIODO}").json()["documentos"] == 0
    # con barra final y sin sesión: el mismo corte, antes de mirar nada más
    assert con_cuenta.post(f"/api/rcv/?periodo={PERIODO}", files=_libro()).json() == {"error": MENSAJES["rcv"]}
    con_cuenta.cookies.clear()
    for grupo, r in _las_tres(con_cuenta).items():
        assert r.status_code == 403 and r.json() == {"error": MENSAJES[grupo]}, grupo


def test_con_el_archivo_de_produccion_quedan_apagadas(con_cuenta, monkeypatch, nada_se_procesa):
    """deploy/env-produccion.yaml es coherente con la regla: deja encendidos solo Sueldos y Prescripción."""
    variables = yaml.safe_load((RAIZ / "deploy" / "env-produccion.yaml").read_text(encoding="utf-8"))
    monkeypatch.setenv("CARGAS_CLIENTE", variables["CARGAS_CLIENTE"])
    cargas = Config().cargas_cliente
    assert cargas == POR_OMISION  # lo mismo que sin la variable
    _cargas(monkeypatch, cargas)
    for grupo, r in _las_tres(con_cuenta).items():
        assert r.status_code == 403 and r.json() == {"error": MENSAJES[grupo]}, grupo
    html = con_cuenta.get("/mi-iva").text
    assert 'type="file"' not in html and "pr-cert" not in html


def test_segunda_barrera_la_dependencia_sola_tambien_corta(con_cuenta, monkeypatch, nada_se_procesa):
    """Si alguien quitara el filtro previo, la dependencia exigir_carga de cada ruta igual impide procesar."""
    async def pasar(self, scope, receive, send):  # el filtro deja pasar todo, como si no estuviera
        await self.app(scope, receive, send)

    monkeypatch.setattr(seguridad.FiltroPrevio, "__call__", pasar)
    _cargas(monkeypatch, POR_OMISION)
    antes = _rechazos()
    for grupo, r in _las_tres(con_cuenta).items():
        assert r.status_code == 403 and r.json() == {"error": MENSAJES[grupo]}, grupo
    # la dependencia deja el mismo evento de auditoría que el filtro: solo el grupo
    assert _rechazos()[len(antes):] == [{"grupo": "rcv"}, {"grupo": "certificado"}, {"grupo": "asientos"}]
    con_cuenta.cookies.clear()  # sin sesión tampoco se llega más lejos: la carga apagada responde primero
    assert con_cuenta.post(f"/api/rcv?periodo={PERIODO}", files=_libro()).status_code == 403
    assert con_cuenta.post("/api/contabilidad/asientos", json=ASIENTO).status_code == 403


def _rechazos():
    from sqlalchemy import select

    from app.db import sesion
    from app.modelos import Auditoria

    with sesion() as s:
        return [a.detalle for a in s.scalars(select(Auditoria).where(Auditoria.evento == "carga_rechazada").order_by(Auditoria.id))]


@pytest.mark.parametrize("encendido", APAGADAS_POR_OMISION)
def test_cada_grupo_gobierna_solo_su_ruta(con_cuenta, monkeypatch, encendido):
    _cargas(monkeypatch, POR_OMISION | {encendido})
    for grupo, r in _las_tres(con_cuenta).items():
        if grupo == encendido:
            assert r.status_code in (200, 201), (grupo, r.text)
        else:
            assert r.status_code == 403 and r.json() == {"error": MENSAJES[grupo]}, grupo


# ---------------------------------------------------------------- encendido funciona como antes

def test_encendidas_funcionan_como_antes(con_cuenta):
    assert seguridad.config.cargas_cliente >= set(APAGADAS_POR_OMISION)  # así corre la batería (tests/conftest.py)
    r = con_cuenta.post(f"/api/rcv?periodo={PERIODO}", files=_libro())
    assert r.status_code == 200, r.text
    assert (r.json()["libro"], r.json()["documentos"], r.json()["cierre"]["debitoFiscal"]) == ("ventas", 1, 19)
    assert con_cuenta.get(f"/api/cierre/actual?periodo={PERIODO}").json()["documentos"] == 1
    # las validaciones de siempre siguen ahí
    assert con_cuenta.post(f"/api/rcv?periodo={PERIODO}", files={"archivo": ("x.csv", b"no;es;rcv\n1;2;3\n", "text/csv")}).status_code == 422
    assert con_cuenta.post("/api/rcv?periodo=2026-13", files=_libro()).status_code == 422
    cert = con_cuenta.post("/api/prescripcion/certificado", files=_cert())
    assert cert.status_code == 200 and cert.json()["deudas"][0]["periodo"] == "2021-03"
    assert con_cuenta.post("/api/prescripcion/certificado", files={"archivo": ("x.pdf", b"%PDF-1.4 nada", "application/pdf")}).status_code == 422
    assert con_cuenta.post("/api/contabilidad/asientos", json=ASIENTO).status_code == 201
    descuadrado = dict(ASIENTO, lineas=[ASIENTO["lineas"][0], dict(ASIENTO["lineas"][1], haber=1)])
    assert con_cuenta.post("/api/contabilidad/asientos", json=descuadrado).status_code == 422
    con_cuenta.cookies.clear()
    assert con_cuenta.post(f"/api/rcv?periodo={PERIODO}", files=_libro()).status_code == 401
    assert con_cuenta.post("/api/contabilidad/asientos", json=ASIENTO).status_code == 401


def test_sueldos_y_prescripcion_siguen_encendidos_por_omision(cliente, por_omision):
    """Los formularios de Sueldos y de Prescripción no se apagan con la regla: atienden como siempre."""
    assert {"prescripcion", "remuneraciones"} <= por_omision
    r = cliente.post("/api/prescripcion/calcular", json={"categoria": "tesoreria", "deudas": [DEUDA_TGR]})
    assert r.status_code == 200 and r.json()["prescritas"] == 1
    # Sueldos pide sesión (401): no responde el 403 de una carga apagada
    assert cliente.post("/api/remuneraciones/trabajadores", json={}).status_code == 401
    html = cliente.get("/mi-iva").text
    # decisión del dueño 03-12-2026: fuera de la primera versión. Antes la pantalla traía id="remuneraciones" con
    # f-remu-config e id="prescripcion" con f-presc, pr-deudas y b-pr-otra; las dos secciones salieron de Mi IVA
    assert 'id="remuneraciones"' not in html and 'id="f-remu-config"' not in html
    assert 'id="prescripcion"' not in html and 'id="f-presc"' not in html and 'id="pr-deudas"' not in html and 'id="b-pr-otra"' not in html


# ---------------------------------------------------------------- pantalla

def test_la_pantalla_no_ofrece_subir_el_certificado_por_omision(cliente, por_omision):
    html = cliente.get("/mi-iva").text
    assert 'type="file"' not in html and "pr-cert" not in html and "Leer certificado" not in html
    # decisión del dueño 03-12-2026: fuera de la primera versión. Antes seguía el formulario de deudas a mano (pr-deudas)
    assert 'id="pr-deudas"' not in html


def test_la_pantalla_muestra_el_certificado_solo_con_su_grupo(cliente, monkeypatch):
    _cargas(monkeypatch, {"certificado"})
    html = cliente.get("/mi-iva").text
    # decisión del dueño 03-12-2026: fuera de la primera versión. Antes, con su grupo encendido, la pantalla traía el
    # bloque del certificado (pr-cert, b-pr-cert, err-pr-cert) dentro de la sección de prescripción, que ya no está
    assert 'id="pr-cert"' not in html and 'id="b-pr-cert"' not in html and 'id="err-pr-cert"' not in html
    _cargas(monkeypatch, {"rcv", "asientos", "prescripcion", "remuneraciones"})  # todo menos el suyo
    assert "pr-cert" not in cliente.get("/mi-iva").text


def test_la_pantalla_no_tiene_otro_control_de_carga(cliente):
    """Con todos los grupos encendidos, el único control de carga de la pantalla es el del certificado: no hay botón
    para subir el libro ni formulario de asientos a mano. Si se agrega uno, tiene que ir bajo su grupo."""
    assert seguridad.config.cargas_cliente >= set(APAGADAS_POR_OMISION)
    html = cliente.get("/mi-iva").text
    # decisión del dueño 03-12-2026: fuera de la primera versión. Antes el único control de carga era el del
    # certificado (1 type="file" e id="pr-cert"); con la sección de prescripción fuera no queda ninguno
    assert html.count('type="file"') == 0 and 'id="pr-cert"' not in html
    llamadas = {}
    for guion in sorted((RAIZ / "static" / "js").glob("*.js")):
        texto = guion.read_text(encoding="utf-8")
        llamadas[guion.name] = [ruta for ruta in ("/api/rcv", "/api/contabilidad/asientos", "/api/prescripcion/certificado")
                                if ruta in texto]
    assert {n: r for n, r in llamadas.items() if r} == {"prescripcion.js": ["/api/prescripcion/certificado"]}


def test_el_guion_de_la_pantalla_tolera_que_no_exista_el_bloque_del_certificado():
    guion = (RAIZ / "static" / "js" / "prescripcion.js").read_text(encoding="utf-8")
    assert "$('b-pr-cert')?.addEventListener" in guion and "$('b-pr-cert').addEventListener" not in guion
    # fuera del botón, el único uso de esos elementos es limpiar el aviso al elegir el tipo de deuda: va protegido
    assert "if ($('err-pr-cert')) $('err-pr-cert').textContent = ''" in guion
    assert "; $('err-pr-cert').textContent = ''" not in guion


ARNES = r"""
// Ejecuta static/js/prescripcion.js con un documento de mentira y pulsa «Tesorería» en el paso 1.
const fs = require('fs'), vm = require('vm');
const [ruta, modo] = process.argv.slice(2);
const AUSENTES = modo === 'sin' ? new Set(['pr-cert', 'b-pr-cert', 'err-pr-cert']) : new Set();
const oyentes = [];
function falso(nombre, inicial = {}) {
  const props = Object.assign({ dataset: {}, children: [], hidden: true, textContent: '' }, inicial);
  return new Proxy(function () {}, {
    get(_, k) {
      if (k in props) return props[k];
      if (k === Symbol.iterator) return function* () {};
      if (k === Symbol.toPrimitive) return () => '';
      if (k === 'then') return undefined;
      if (k === 'addEventListener') return (tipo, fn) => { oyentes.push({ nombre, tipo, fn }); };
      if (k === 'querySelectorAll') return () => [];
      return (props[k] = falso(nombre + '.' + String(k)));
    },
    set(_, k, v) { props[k] = v; return true; },
    apply() { return falso(nombre + '()'); },
  });
}
const porId = {};
const tipos = ['tesoreria', 'jpl', 'consumo', 'autopista'].map(t => falso('tipo:' + t, { dataset: { presc: t } }));
const bloque = falso('bloque-certificado', { dataset: { soloPresc: 'tesoreria' } });
const document = falso('document', {
  getElementById: id => AUSENTES.has(id) ? null : (porId[id] = porId[id] || falso('#' + id)),
  querySelectorAll: sel => sel === '[data-presc]' ? tipos : sel === '[data-solo-presc]' ? (modo === 'sin' ? [] : [bloque]) : [],
  createElement: tag => falso('<' + tag + '>'),
});
const window = falso('window');
for (const [k, v] of Object.entries({ window, document, location: falso('location'), history: falso('history'),
  navigator: falso('navigator'), localStorage: falso('localStorage'), sessionStorage: falso('sessionStorage'),
  fetch: falso('fetch'), FormData: falso('FormData') })) globalThis[k] = v;
const salida = { modo, error: null };
try {
  vm.runInThisContext(fs.readFileSync(ruta, 'utf8'), { filename: ruta });
  salida.oyenteDelBoton = oyentes.some(o => o.nombre === '#b-pr-cert' && o.tipo === 'click');
  oyentes.find(o => o.nombre === 'tipo:tesoreria' && o.tipo === 'click').fn();
  salida.formularioVisible = porId['f-presc'].hidden === false;
  salida.bloqueVisible = bloque.hidden === false;
} catch (e) { salida.error = String(e); }
console.log(JSON.stringify(salida));
"""


def _pulsar_tesoreria(modo: str, guion=None) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node no está instalado: el guion de la pantalla solo se revisa por su texto")
    guion = guion or RAIZ / "static" / "js" / "prescripcion.js"
    r = subprocess.run([node, "-", str(guion), modo], input=ARNES, capture_output=True, text=True, encoding="utf-8",
                       timeout=60)
    assert r.returncode == 0, r.stderr[-800:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_sin_el_bloque_del_certificado_el_formulario_de_prescripcion_igual_se_abre():
    """Ejecuta el guion de verdad (con node): sin el bloque del certificado, elegir «Tesorería» tiene que abrir el
    formulario de deudas. Antes fallaba ahí con un TypeError y el formulario no aparecía nunca."""
    sin = _pulsar_tesoreria("sin")
    assert sin == {"modo": "sin", "error": None, "oyenteDelBoton": False, "formularioVisible": True, "bloqueVisible": False}
    con = _pulsar_tesoreria("con")
    assert con == {"modo": "con", "error": None, "oyenteDelBoton": True, "formularioVisible": True, "bloqueVisible": True}


# ---------------------------------------------------------------- toda ruta de carga está bajo el interruptor

def test_toda_ruta_que_recibe_archivos_esta_bajo_el_interruptor():
    """Si mañana se agrega otra ruta con UploadFile/File, esta prueba obliga a ponerla bajo un grupo de
    CARGAS_CLIENTE: con la dependencia exigir_carga y anotada en seguridad.RUTAS_DE_CARGA (filtro previo)."""
    def rutas(contenedor):
        for r in getattr(contenedor, "routes", []):
            if isinstance(r, APIRoute):
                yield r
            elif hasattr(r, "original_router"):  # routers incluidos con include_router
                yield from rutas(r.original_router)
            else:
                yield from rutas(r)

    todas = list(rutas(app))
    assert len(todas) > 60  # se recorrieron de verdad las rutas de la aplicación
    por_clave = {(m, r.path): r for r in todas for m in r.methods}
    # cada ruta anotada en el filtro previo lleva además la dependencia de SU grupo
    for clave, grupo in seguridad.RUTAS_DE_CARGA.items():
        dependencias = {d.call for d in por_clave[clave].dependant.dependencies}
        assert seguridad.exigir_carga(grupo) in dependencias, clave
        assert seguridad.exigir_origen in dependencias, clave
    # y ninguna otra ruta lleva la dependencia de esos grupos sin estar anotada en el filtro previo (los grupos de
    # los formularios, «prescripcion» y «remuneraciones», no reciben archivos y no pasan por el filtro previo)
    exigir = {seguridad.exigir_carga(g): g for g in set(seguridad.RUTAS_DE_CARGA.values())}
    con_dependencia = {clave: exigir[d.call] for clave, r in por_clave.items()
                       for d in r.dependant.dependencies if d.call in exigir}
    assert con_dependencia == seguridad.RUTAS_DE_CARGA
    # toda ruta que recibe un archivo está entre ellas
    con_archivo = {clave for clave, r in por_clave.items()
                   if any(isinstance(p.field_info, ParametroArchivo) for p in r.dependant.body_params)}
    assert con_archivo == {("POST", "/api/rcv"), ("POST", "/api/prescripcion/certificado")}
    assert con_archivo <= set(seguridad.RUTAS_DE_CARGA)
