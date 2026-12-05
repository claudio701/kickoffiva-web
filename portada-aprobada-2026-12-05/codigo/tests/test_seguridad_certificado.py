"""Auditoría 21-11-2026, hallazgo A-03: el lector del certificado (ruta sin sesión) debe costar tiempo lineal y
memoria acotada, y no correr dentro del bucle de eventos."""

import time
import zlib

from app.prescripcion import certificado, documentos


def test_muchos_stream_sin_cierre_es_lineal():
    # antes: 64 KB tardaban ~5 s y el tiempo se cuadruplicaba al duplicar el tamaño (5 MB = horas de CPU)
    datos = b"%PDF-1.4\n" + b"stream\n" * (2 * 1024 * 1024 // 7)
    t = time.perf_counter()
    assert certificado.leer(datos) == []
    assert time.perf_counter() - t < 2


def test_muchos_flujos_cerrados_tiene_tope():
    datos = b"%PDF-1.4\n" + b"stream\n(x) Tj\nendstream\n" * 50_000
    t = time.perf_counter()
    certificado.leer(datos)
    assert time.perf_counter() - t < 5


def test_bomba_de_descompresion_queda_acotada():
    bomba = zlib.compress(b"\0" * (300 * 1024 * 1024), 9)  # ~300 KB que se inflan a 300 MB
    pdf = b"%PDF-1.4\nstream\n" + bomba + b"\nendstream\n"
    assert len(certificado._descomprimir(bomba, certificado.MAX_FLUJO)) == certificado.MAX_FLUJO
    assert certificado.leer(pdf) == []


def test_un_certificado_normal_se_sigue_leyendo():
    filas = certificado.leer(documentos.pdf([("p", "F29 Folio 123456 periodo 03/2019 vencimiento 12/04/2019 $ 150.000")]))
    assert filas and filas[0]["periodo"] == "2019-03" and filas[0]["fechaVencimiento"] == "2019-04-12"
    comprimido = b"%PDF-1.4\nstream\n" + zlib.compress(b"BT (F29 periodo 03/2019 vence 12/04/2019) Tj ET") + b"\nendstream\n"
    assert certificado.leer(comprimido)[0]["periodo"] == "2019-03"


def test_la_ruta_no_bloquea_el_bucle_de_eventos():
    import inspect

    from app.rutas import prescripcion

    assert "run_in_threadpool(certificado.leer" in inspect.getsource(prescripcion.leer_certificado)


def test_por_omision_la_ruta_responde_403_con_su_mensaje_y_la_pantalla_no_ofrece_el_certificado(monkeypatch):
    """«El cliente no sube nada»: sin nombrar «certificado» en CARGAS_CLIENTE la subida responde 403 con el mensaje
    del grupo, el archivo no se lee y la pantalla no dibuja el bloque. Encendido el grupo, vuelve a leer."""
    import dataclasses

    from fastapi.testclient import TestClient

    from app import seguridad
    from app.config import Config
    from app.main import app
    from app.rutas import prescripcion

    def cargas(encendidas):
        monkeypatch.setattr(seguridad, "config", dataclasses.replace(seguridad.config, cargas_cliente=frozenset(encendidas)))

    def prohibido(*a, **k):
        raise AssertionError("con la carga apagada no se debe leer el archivo")

    monkeypatch.delenv("CARGAS_CLIENTE", raising=False)
    por_omision = Config().cargas_cliente
    assert "certificado" not in por_omision and "prescripcion" in por_omision
    seguridad._cupo_carga_rechazada.reiniciar()
    prescripcion._limite._marcas.clear()
    c = TestClient(app, headers={"Origin": "http://testserver"})
    archivo = {"archivo": ("cert.pdf", documentos.pdf([("p", "F29 03-2021 folio 123456 vence 20-04-2021 $150.000")]), "application/pdf")}
    cargas(por_omision)
    with monkeypatch.context() as m:
        m.setattr(certificado, "leer", prohibido)
        r = c.post("/api/prescripcion/certificado", files=archivo)
        assert r.status_code == 403
        assert r.json() == {"error": "Por seguridad no recibimos archivos. Escribe tus deudas (período, tipo y fecha de "
                                     "vencimiento) o escríbenos por WhatsApp y te ayudamos."}
        # apagar «prescripcion» no enciende el certificado, y el certificado no depende de «prescripcion»
        cargas(set())
        assert c.post("/api/prescripcion/certificado", files=archivo).status_code == 403
    cargas(por_omision)
    pantalla = c.get("/mi-iva").text
    assert "pr-cert" not in pantalla and 'type="file"' not in pantalla and "Leer certificado" not in pantalla
    # decisión del dueño 03-12-2026: fuera de la primera versión. Antes seguía el formulario de deudas a mano (f-presc,
    # pr-deudas) y, con su grupo encendido, el bloque del certificado (pr-cert); la sección salió de Mi IVA
    assert 'id="f-presc"' not in pantalla and 'id="pr-deudas"' not in pantalla
    cargas({"certificado"})
    r = c.post("/api/prescripcion/certificado", files=archivo)
    assert r.status_code == 200 and r.json()["deudas"][0]["periodo"] == "2021-03"
    assert 'id="pr-cert"' not in c.get("/mi-iva").text
