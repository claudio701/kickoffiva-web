"""Kiko: cálculos, herramientas (con base de datos), webhook de WhatsApp, chat web, un turno completo contra una
API de Claude simulada, y lo que el cifrado total exige: contactos y conversaciones dentro de su sobre, aviso al
equipo sin datos de la persona, huella con llave del mensaje de WhatsApp y registros sin contenido."""

import hashlib
import hmac
import json
import logging
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace as NS

import httpx
import pytest
from sqlalchemy import event, select, text, update

from app import sobre
from app.cifrado import cifrador
from app.db import motor, sesion
from app.modelos import Consentimiento, Contacto, Conversacion, MensajeProcesado
from kiko import agente, calculos, registro, whatsapp
from kiko import config as kcfg
from kiko.herramientas import Contexto, crear_herramientas


# ---------- cálculos ----------

def test_calculadora_igual_al_sitio():
    # Valores por defecto del sitio: IVA $570.000, 2 meses, declaró sin pagar, 7,7% anual
    r = calculos.estimar_costo_atraso(570_000, 2, "no_pague")
    assert r["multa_porcentaje"] == 14 and r["multa"] == 79_800 and r["interes"] == 7_315
    assert r["total_por_atraso"] == 87_115
    assert calculos.multa_porcentaje(24, "no_pague") == 30  # tope legal
    assert calculos.multa_porcentaje(5, "no_declare") == 10 and calculos.multa_porcentaje(7, "no_declare") == 14
    with pytest.raises(ValueError):
        calculos.estimar_costo_atraso(1, 1, "otra")


def test_vencimiento_f29():
    assert calculos.vencimiento_f29("2026-10", True) == date(2026, 11, 20)
    assert calculos.vencimiento_f29("2026-10", False) == date(2026, 11, 12)
    assert calculos.vencimiento_f29("2026-12", True) == date(2027, 1, 20)
    assert calculos.vencimiento_f29("2026-08", True) == date(2026, 9, 21)
    assert calculos.vencimiento_f29("2026-08", True, {date(2026, 9, 21)}) == date(2026, 9, 22)


# ---------- herramientas ----------

def _h(canal="whatsapp", usuario="56911112222", nombre="Ana"):
    return {t.name: t for t in crear_herramientas(Contexto(canal, usuario, nombre))}


def test_esquemas():
    assert set(_h()) == {"estimar_costo_atraso", "calcular_vencimiento_f29", "validar_rut", "registrar_lead", "derivar_a_humano",
                         "pedir_revision_gratis", "calcular_prescripcion", "guia_sitio"}  # las 3 nuevas: tests/test_kiko_herramientas.py


def test_lead_guardado_cifrado_y_consentimiento():
    r = json.loads(_h()["registrar_lead"].call({"nombre": "Ana", "interes": "rebaja_multa", "resumen": "Multa por F29.",
                                               "acepta_recordatorios_whatsapp": "si", "rut_empresa": "76.086.428-5"}))
    assert r["registrado"]
    guardado = registro.leer(r["id"])
    assert guardado["telefono"] == "56911112222" and guardado["rut_empresa"] == "76086428-5"
    with sesion() as s:
        c = s.scalars(select(Consentimiento).where(Consentimiento.tipo == "recordatorios_whatsapp")).all()
    assert c and c[-1].otorgado is True and c[-1].origen == "kiko"


def test_contacto_todo_va_en_el_sobre_sin_columnas_de_categoria_ni_urgencia():
    r = json.loads(_h("web", "sesion1234567890ab", "")["derivar_a_humano"].call(
        {"motivo": "fiscalizacion", "resumen": "Citación del SII para el viernes.", "urgencia": "alta",
         "nombre": "Marta Rojas", "contacto": "marta@example.com"}))
    assert set(Contacto.__table__.columns.keys()) == {"id", "tipo", "canal", "sello", "version", "datos_cifrados",
                                                      "estado", "creado"}
    with sesion() as s:
        c = s.get(Contacto, r["id"])
        assert (c.tipo, c.canal) == ("derivacion", "web")
        assert not hasattr(c, "categoria") and not hasattr(c, "urgencia")
        d = c.abrir()
        fila = s.execute(text("SELECT * FROM contactos WHERE id = :id"), {"id": r["id"]}).mappings().one()
    assert (d["motivo"], d["urgencia"], d["nombre"], d["contacto"]) == ("fiscalizacion", "alta", "Marta Rojas", "marta@example.com")
    todo = " ".join(str(v) for v in fila.values())
    for dato in ("fiscalizacion", "alta", "Marta", "marta@example.com", "Citación", "viernes"):
        assert dato not in todo, dato
    assert registro.leer(r["id"]) == d and registro.leer("DER-noexiste") is None


def test_contacto_exige_tipo_y_canal_de_lista_cerrada():
    with sesion() as s:
        antes = len(s.scalars(select(Contacto.id)).all())
    for tipo, datos in (("otro", {"canal": "web"}), ("lead", {"canal": "telegram"}), ("lead", {}),
                        ("lead", {"canal": "Juan Pérez 12.345.678-5"})):
        with pytest.raises(ValueError):
            registro.guardar(tipo, {**datos, "nombre": "Ana"})
    with sesion() as s:
        assert len(s.scalars(select(Contacto.id)).all()) == antes


def test_aviso_al_equipo_no_lleva_nombre_ni_categoria(monkeypatch, caplog):
    enviados = []

    def post(url, **kw):
        enviados.append((url, kw))
        return NS(raise_for_status=lambda: None)

    monkeypatch.setattr(registro.config, "URL_NOTIFICACION", "https://avisos.example/gancho/secreto-del-gancho")
    monkeypatch.setattr(registro.httpx, "post", post)
    h = _h("whatsapp", "56911112222", "Ana Perfil")
    der = json.loads(h["derivar_a_humano"].call({"motivo": "fiscalizacion", "resumen": "Citación del SII mañana.",
                                                 "urgencia": "alta", "nombre": "Marta Rojas"}))
    lead = json.loads(h["registrar_lead"].call({"nombre": "Pedro Soto", "interes": "rebaja_multa", "resumen": "Multa.",
                                                "acepta_recordatorios_whatsapp": "no_preguntado"}))
    assert [kw["json"] for _, kw in enviados] == [
        {"id": der["id"], "tipo": "derivacion", "canal": "whatsapp"},
        {"id": lead["id"], "tipo": "lead", "canal": "whatsapp"}]
    todo = json.dumps([kw for _, kw in enviados], ensure_ascii=False)
    for dato in ("Marta", "Pedro", "Ana Perfil", "fiscalizacion", "rebaja_multa", "alta", "Citación", "56911112222",
                 "nombre", "categoria", "urgencia"):
        assert dato not in todo, dato

    # si el aviso falla, el contacto queda guardado igual y el registro no trae la dirección ni datos de la persona
    def cae(url, **kw):
        raise httpx.ConnectError(f"no se pudo conectar con {url}")

    monkeypatch.setattr(registro.httpx, "post", cae)
    with caplog.at_level(logging.DEBUG):
        r = json.loads(h["derivar_a_humano"].call({"motivo": "multa", "resumen": "Multa de $400.000", "urgencia": "media",
                                                   "nombre": "Marta Rojas"}))
    assert registro.leer(r["id"])["urgencia"] == "media"
    registrado = "\n".join(x.getMessage() + (x.exc_text or "") + str(x.exc_info or "") for x in caplog.records)
    assert r["id"] in registrado and "ConnectError" in registrado
    for dato in ("secreto-del-gancho", "avisos.example", "Marta", "400.000", "56911112222"):
        assert dato not in registrado, dato


def test_lead_web_sin_contacto():
    r = _h("web", "sesion1234567890ab")["registrar_lead"].call(
        {"nombre": "Ana", "interes": "otro", "resumen": "x", "acepta_recordatorios_whatsapp": "no_preguntado"})
    assert "falta un medio de contacto" in r


def test_derivar_web_da_link():
    r = json.loads(_h("web", "sesion1234567890ab")["derivar_a_humano"].call(
        {"motivo": "multa", "resumen": "Multa de $400.000", "urgencia": "alta"}))
    assert r["link_whatsapp_equipo"].startswith(f"https://wa.me/{kcfg.WHATSAPP_HUMANO}?text=")


def test_herramienta_calculadora():
    r = json.loads(_h()["estimar_costo_atraso"].call({"iva_mes": 570000, "meses_atraso": 2, "situacion": "no_pague"}))
    assert r["total_por_atraso"] == "$87.115"


# ---------- WhatsApp ----------

def _firmar(cuerpo: bytes) -> str:
    return "sha256=" + hmac.new(b"secreto-prueba", cuerpo, hashlib.sha256).hexdigest()


def _webhook(id_msg, texto="Hola", tipo="text"):
    m = {"from": "56911112222", "id": id_msg, "timestamp": "1", "type": tipo}
    if tipo == "text":
        m["text"] = {"body": texto}
    return {"object": "whatsapp_business_account", "entry": [{"id": "1", "changes": [{"field": "messages", "value": {
        "messaging_product": "whatsapp", "contacts": [{"wa_id": "56911112222", "profile": {"name": "Ana"}}],
        "messages": [m]}}]}]}


def test_firma_webhook():
    cuerpo = b'{"a":1}'
    assert whatsapp.firma_valida(cuerpo, _firmar(cuerpo))
    assert not whatsapp.firma_valida(cuerpo, _firmar(b"otro")) and not whatsapp.firma_valida(cuerpo, None)


def test_deduplica_en_la_base():
    p = _webhook("wamid.DEDUP1")
    [m] = whatsapp.extraer_mensajes(p)
    assert (m.telefono, m.nombre_perfil, m.texto) == ("56911112222", "Ana", "Hola")
    assert whatsapp.extraer_mensajes(p) == []  # reintento de Meta u otra instancia


def test_id_del_mensaje_se_guarda_como_huella_con_llave():
    id_msg = "wamid.HUELLA-CON-LLAVE-1"
    [_] = whatsapp.extraer_mensajes(_webhook(id_msg))
    con_llave = cifrador().indice(id_msg, "wa_mensaje")
    sin_llave = hashlib.sha256(id_msg.encode()).hexdigest()
    assert whatsapp.huella_mensaje(id_msg) == con_llave != sin_llave
    with sesion() as s:
        assert s.get(MensajeProcesado, con_llave) is not None
        assert s.get(MensajeProcesado, sin_llave) is None  # quien solo tiene la base no puede comprobar un id
    # otra llave de huellas da otra huella: no es un resumen que cualquiera pueda calcular
    assert hmac.new(b"otra llave", f"wa_mensaje|{id_msg}".encode(), hashlib.sha256).hexdigest() != con_llave


def test_error_de_whatsapp_no_deja_la_respuesta_de_meta_en_el_registro(monkeypatch, caplog):
    cuerpo = '{"error":{"message":"(#131030) Recipient phone number 56911112222 not in allowed list"}}'
    pedido = httpx.Request("POST", "https://graph.facebook.com/v/x/messages")
    monkeypatch.setattr(whatsapp.httpx, "post", lambda *a, **k: httpx.Response(400, text=cuerpo, request=pedido))
    with caplog.at_level(logging.DEBUG), pytest.raises(httpx.HTTPStatusError):
        whatsapp.enviar_texto("56911112222", "Tu IVA de octubre es $1.234.567")
    registrado = "\n".join(x.getMessage() for x in caplog.records)
    assert "400" in registrado
    for dato in ("56911112222", "131030", "allowed list", "1.234.567"):
        assert dato not in registrado, dato


@pytest.fixture()
def simulado(monkeypatch):
    from app.rutas import kiko as rk
    recibidos, enviados = [], []
    monkeypatch.setattr(rk.agente, "responder", lambda canal, usuario, texto, nombre="": recibidos.append((canal, usuario, texto, nombre)) or f"eco: {texto}")
    monkeypatch.setattr(rk.whatsapp, "enviar_texto", lambda tel, texto: enviados.append((tel, texto)))
    monkeypatch.setattr(rk.whatsapp, "marcar_leido", lambda _id: None)
    return recibidos, enviados


def test_webhook_completo(cliente, simulado):
    recibidos, enviados = simulado
    ok = cliente.get("/webhook/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "token-prueba", "hub.challenge": "123"})
    assert (ok.status_code, ok.text) == (200, "123")
    cuerpo = json.dumps(_webhook("wamid.B1", "¿Cuándo vence mi F29?")).encode()
    r = cliente.post("/webhook/whatsapp", content=cuerpo, headers={"X-Hub-Signature-256": _firmar(cuerpo)})
    assert r.status_code == 200
    assert ("whatsapp", "56911112222", "¿Cuándo vence mi F29?", "Ana") in recibidos
    assert ("56911112222", "eco: ¿Cuándo vence mi F29?") in enviados
    assert cliente.post("/webhook/whatsapp", json=_webhook("wamid.B2")).status_code == 401


def test_chat_web(cliente, simulado):
    r = cliente.post("/api/chat", json={"sesion": "abcdef1234567890", "mensaje": "Hola Kiko"})
    assert r.json() == {"respuesta": "eco: Hola Kiko"}
    assert cliente.post("/api/chat", json={"sesion": "x", "mensaje": "Hola"}).status_code == 422
    assert cliente.post("/api/chat", json={"sesion": "abcdef1234567890", "mensaje": "Hola"},
                        headers={"Origin": "https://malo.example"}).status_code == 403


# ---------- turno completo ----------

def test_turno_completo_y_conversacion_cifrada():
    import anthropic
    try:
        import httpx2 as httpx  # el SDK de Anthropic 2.x usa httpx2
    except ImportError:
        import httpx

    peticiones = []

    def api(request):
        cuerpo = json.loads(request.content)
        peticiones.append(cuerpo)
        if len(peticiones) == 1:
            contenido = [{"type": "tool_use", "id": "toolu_1", "name": "calcular_vencimiento_f29",
                          "input": {"periodo": "2026-10", "facturador_electronico": True}}]
            parada = "tool_use"
        else:
            contenido = [{"type": "text", "text": "Tu F29 de octubre vence el *viernes 20 de noviembre*."}]
            parada = "end_turn"
        return httpx.Response(200, json={"id": f"msg_{len(peticiones)}", "type": "message", "role": "assistant",
                                         "model": kcfg.MODELO, "content": contenido, "stop_reason": parada,
                                         "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 10}})

    agente._cliente = anthropic.Anthropic(api_key="sk-prueba", http_client=httpx.Client(transport=httpx.MockTransport(api)))
    try:
        r1 = agente.responder("whatsapp", "56933334444", "¿Cuándo vence el F29 de octubre?", "Pedro")
        assert "20 de noviembre" in r1
        primera, segunda = peticiones
        assert primera["model"] == "claude-sonnet-5-5" and primera["fallbacks"] == "default"
        assert "Pedro" in primera["system"][1]["text"]
        assert segunda["messages"][-1]["content"][0]["type"] == "tool_result"

        # la conversación quedó en la base, cifrada y sin el teléfono en claro
        with sesion() as s:
            c = s.scalar(select(Conversacion).where(Conversacion.usuario_hash == agente.usuario_hash("whatsapp", "56933334444")))
        assert c is not None and "noviembre" not in c.historial_cifrado and "56933334444" not in c.usuario_hash
        # sobre v2 atado al sello de su fila; fila nueva con versión 0
        assert c.historial_cifrado.startswith("v2.") and len(c.sello) == 22 and c.version == 0
        guardado = sobre.abrir_suelto(Conversacion, None, c.sello, c.historial_cifrado)["mensajes"]
        assert [m["role"] for m in guardado] == ["user", "assistant", "user", "assistant"]
        assert "20 de noviembre" in guardado[-1]["content"][0]["text"]

        # el segundo mensaje continúa la conversación leyendo la base
        agente.responder("whatsapp", "56933334444", "Gracias")
        assert [m["role"] for m in peticiones[-1]["messages"]] == ["user", "assistant", "user", "assistant", "user"]
        with sesion() as s:
            c2 = s.scalar(select(Conversacion).where(Conversacion.usuario_hash == agente.usuario_hash("whatsapp", "56933334444")))
        assert (c2.sello, c2.version) == (c.sello, 1) and c2.historial_cifrado != c.historial_cifrado

        agente.reiniciar("whatsapp", "56933334444")
        with sesion() as s:
            assert s.scalar(select(Conversacion).where(Conversacion.usuario_hash == agente.usuario_hash("whatsapp", "56933334444"))) is None
    finally:
        agente._cliente = None


# ---------- conversación: sobre atado al sello, versión y respuestas simultáneas ----------

def _u(texto):
    return {"role": "user", "content": texto}


def _a(texto):
    return {"role": "assistant", "content": [{"type": "text", "text": texto}]}


def _textos(mensajes):
    return [m["content"] if isinstance(m["content"], str) else m["content"][0]["text"] for m in mensajes]


@pytest.fixture()
def conv():
    """Una conversación limpia de un canal y una persona de prueba: (canal, huella de la persona)."""
    canal, uh = "web", agente.usuario_hash("web", "conversacion-de-prueba-0001")
    with sesion() as s:
        s.execute(text("DELETE FROM conversaciones WHERE canal = :c AND usuario_hash = :u"), {"c": canal, "u": uh})
    yield canal, uh
    with sesion() as s:
        s.execute(text("DELETE FROM conversaciones WHERE canal = :c AND usuario_hash = :u"), {"c": canal, "u": uh})


def _fila(conv):
    with sesion() as s:
        return s.execute(text("SELECT sello, version, historial_cifrado FROM conversaciones WHERE canal = :c AND "
                              "usuario_hash = :u"), {"c": conv[0], "u": conv[1]}).first()


def test_conversacion_cargar_y_guardar_con_sello_y_version(conv):
    assert agente._cargar(*conv) == ([], None, None)
    agente._guardar(*conv, [], [_u("hola"), _a("¡Hola!")], None, None)
    mensajes, version, sello = agente._cargar(*conv)
    assert _textos(mensajes) == ["hola", "¡Hola!"] and version == 0 and len(sello) == 22
    agente._guardar(*conv, mensajes, [_u("¿y el F29?"), _a("Vence el 20.")], version, sello)
    mensajes2, version2, sello2 = agente._cargar(*conv)
    assert _textos(mensajes2) == ["hola", "¡Hola!", "¿y el F29?", "Vence el 20."]
    assert (version2, sello2) == (1, sello)  # la versión sube de a uno y el sello de la fila no cambia
    f = _fila(conv)
    assert f.historial_cifrado.startswith("v2.") and "F29" not in f.historial_cifrado
    # el sobre abre solo con el sello de su fila
    assert sobre.abrir_suelto(Conversacion, None, f.sello, f.historial_cifrado)["mensajes"] == mensajes2
    with pytest.raises(Exception):
        sobre.abrir_suelto(Conversacion, None, sobre.nuevo_sello(), f.historial_cifrado)


def test_dos_respuestas_simultaneas_no_pierden_el_historial(conv):
    agente._guardar(*conv, [], [_u("hola"), _a("¡Hola!")], None, None)
    # dos instancias leen la misma conversación y cada una responde un mensaje distinto
    leido_a = agente._cargar(*conv)
    leido_b = agente._cargar(*conv)
    assert leido_a == leido_b and leido_a[1] == 0
    agente._guardar(*conv, leido_a[0], [_u("pregunta A"), _a("respuesta A")], leido_a[1], leido_a[2])
    agente._guardar(*conv, leido_b[0], [_u("pregunta B"), _a("respuesta B")], leido_b[1], leido_b[2])  # versión ya vieja
    mensajes, version, sello = agente._cargar(*conv)
    assert _textos(mensajes) == ["hola", "¡Hola!", "pregunta A", "respuesta A", "pregunta B", "respuesta B"]
    assert [m["role"] for m in mensajes] == ["user", "assistant"] * 3  # sigue siendo una conversación válida
    assert version == 2 and sello == leido_a[2]


def test_dos_respuestas_a_la_vez_desde_dos_hilos_quedan_las_dos(conv):
    """Lo mismo con escrituras de verdad simultáneas (dos hilos, cada uno con su conexión), varias veces seguidas:
    primero las dos crean la conversación a la vez y después las dos escriben sobre la misma versión."""
    import threading

    def a_la_vez(leido_a, leido_b, ronda):
        partida, errores = threading.Barrier(2), []

        def escribir(leido, quien):
            try:
                partida.wait(timeout=10)
                agente._guardar(*conv, leido[0], [_u(f"pregunta {quien}{ronda}"), _a(f"respuesta {quien}{ronda}")], leido[1], leido[2])
            except Exception as e:  # pragma: no cover
                errores.append(e)

        hilos = [threading.Thread(target=escribir, args=(leido_a, "A")), threading.Thread(target=escribir, args=(leido_b, "B"))]
        for h in hilos:
            h.start()
        for h in hilos:
            h.join(timeout=30)
        assert not errores, errores

    esperados = set()
    for ronda in range(6):
        leido = agente._cargar(*conv)  # ronda 0: ([], None, None), las dos instancias creen que no hay conversación
        a_la_vez(leido, leido, ronda)
        esperados |= {f"pregunta A{ronda}", f"respuesta A{ronda}", f"pregunta B{ronda}", f"respuesta B{ronda}"}
        mensajes, version, _ = agente._cargar(*conv)
        assert set(_textos(mensajes)) == esperados and len(mensajes) == len(esperados), ronda  # nada perdido ni repetido
        assert [m["role"] for m in mensajes] == ["user", "assistant"] * (len(mensajes) // 2)
        assert version == 2 * ronda + 1  # una escritura por respuesta (la fila nace en 0)


def test_dos_primeras_respuestas_simultaneas_quedan_las_dos(conv):
    # las dos instancias leyeron «no hay conversación»; la segunda encuentra la fila ya creada
    agente._guardar(*conv, [], [_u("pregunta A"), _a("respuesta A")], None, None)
    agente._guardar(*conv, [], [_u("pregunta B"), _a("respuesta B")], None, None)
    mensajes, version, _ = agente._cargar(*conv)
    assert _textos(mensajes) == ["pregunta A", "respuesta A", "pregunta B", "respuesta B"] and version == 1
    with sesion() as s:
        assert len(s.scalars(select(Conversacion.id).where(Conversacion.canal == conv[0],
                                                           Conversacion.usuario_hash == conv[1])).all()) == 1


def test_los_update_de_la_conversacion_llevan_la_condicion_de_version_y_de_sello(conv):
    agente._guardar(*conv, [], [_u("hola"), _a("¡Hola!")], None, None)
    leido = agente._cargar(*conv)
    agente._guardar(*conv, leido[0], [_u("otra instancia"), _a("respondió")], leido[1], leido[2])
    sentencias = []

    def anotar(conn, cursor, sentencia, parametros, contexto, varios):
        if sentencia.lstrip().upper().startswith("UPDATE"):
            sentencias.append((" ".join(sentencia.split()), parametros))

    event.listen(motor(), "before_cursor_execute", anotar)
    try:
        agente._guardar(*conv, leido[0], [_u("pregunta B"), _a("respuesta B")], leido[1], leido[2])
    finally:
        event.remove(motor(), "before_cursor_execute", anotar)
    assert len(sentencias) == 2  # el que no calzó y el reintento, una sola vez
    for sentencia, _ in sentencias:
        donde = sentencia.split(" WHERE ")[1]
        for columna in ("canal", "usuario_hash", "version", "sello"):  # «columna = parámetro», en cualquier motor
            assert f"conversaciones.{columna} = " in donde, (columna, sentencia)
        assert sentencia.startswith("UPDATE conversaciones SET ") and "historial_cifrado" in sentencia.split(" WHERE ")[0]
    assert agente._cargar(*conv)[1] == 2


def test_fila_recreada_no_recibe_un_sobre_sellado_con_el_sello_viejo(conv):
    agente._guardar(*conv, [], [_u("conversación vieja"), _a("ok")], None, None)
    viejos, version, sello_viejo = agente._cargar(*conv)
    # mientras se responde, la conversación se borra y otra instancia crea una nueva: misma versión, otro sello
    with sesion() as s:
        s.execute(text("DELETE FROM conversaciones WHERE canal = :c AND usuario_hash = :u"), {"c": conv[0], "u": conv[1]})
    agente._guardar(*conv, [], [_u("conversación nueva"), _a("ok nueva")], None, None)
    f = _fila(conv)
    assert f.version == version == 0 and f.sello != sello_viejo
    agente._guardar(*conv, viejos, [_u("turno en vuelo"), _a("respuesta en vuelo")], version, sello_viejo)
    f = _fila(conv)
    mensajes = sobre.abrir_suelto(Conversacion, None, f.sello, f.historial_cifrado)["mensajes"]  # abre con el sello nuevo
    assert _textos(mensajes) == ["conversación nueva", "ok nueva", "turno en vuelo", "respuesta en vuelo"]
    assert "conversación vieja" not in json.dumps(mensajes, ensure_ascii=False)  # lo borrado no vuelve
    assert agente._cargar(*conv)[0] == mensajes and f.version == 1


def test_conversacion_borrada_mientras_se_responde_no_se_revive(conv, caplog):
    agente._guardar(*conv, [], [_u("mi rut es 12.345.678-5"), _a("ok")], None, None)
    previos, version, sello = agente._cargar(*conv)
    agente.reiniciar("web", "conversacion-de-prueba-0001")
    with caplog.at_level(logging.DEBUG):
        agente._guardar(*conv, previos, [_u("turno en vuelo"), _a("respuesta")], version, sello)
    assert _fila(conv) is None and agente._cargar(*conv) == ([], None, None)
    assert "12.345.678-5" not in caplog.text and "turno en vuelo" not in caplog.text


def test_sobre_que_no_abre_parte_con_historial_vacio_y_conserva_version_y_sello(conv, caplog):
    agente._guardar(*conv, [], [_u("mi clave era secreta-123"), _a("no la compartas")], None, None)
    _, version, sello = agente._cargar(*conv)
    # en la fila queda un sobre válido pero sellado para otra fila (lo que dejaba el defecto H25)
    ajeno = sobre.sellar_suelto(Conversacion, None, sobre.nuevo_sello(), {"mensajes": [_u("de otra fila: 76.086.428-5")]})
    with sesion() as s:
        s.execute(text("UPDATE conversaciones SET historial_cifrado = :h WHERE canal = :c AND usuario_hash = :u"),
                  {"h": ajeno, "c": conv[0], "u": conv[1]})
    with caplog.at_level(logging.DEBUG):
        assert agente._cargar(*conv) == ([], version, sello)
    assert "no se pudo abrir" in caplog.text and "InvalidTag" in caplog.text
    for dato in ("secreta-123", "76.086.428-5", "de otra fila", ajeno, sello, conv[1]):
        assert dato not in caplog.text, dato
    # para una solicitud de acceso no se responde «nada»: el error se ve
    with pytest.raises(Exception):
        agente.exportar_historial("web", "conversacion-de-prueba-0001")
    # el turno siguiente escribe sobre la misma fila un sobre que sí abre
    agente._guardar(*conv, [], [_u("hola de nuevo"), _a("¡Hola!")], version, sello)
    mensajes, version2, sello2 = agente._cargar(*conv)
    assert _textos(mensajes) == ["hola de nuevo", "¡Hola!"] and (version2, sello2) == (version + 1, sello)


def test_sesion_vencida_parte_de_cero_pero_lo_guardado_se_puede_exportar(conv):
    agente._guardar(*conv, [], [_u("consulta antigua"), _a("respuesta antigua")], None, None)
    hace_dias = datetime.now(timezone.utc) - timedelta(hours=kcfg.HORAS_SESION + 1)
    with sesion() as s:
        s.execute(update(Conversacion).where(Conversacion.canal == conv[0], Conversacion.usuario_hash == conv[1])
                  .values(actualizada=hace_dias))
    mensajes, version, sello = agente._cargar(*conv)
    assert mensajes == [] and version == 0 and sello  # se sigue escribiendo sobre la misma fila
    assert "consulta antigua" in agente.exportar_historial("web", "conversacion-de-prueba-0001")
    assert agente.exportar_historial("web", "nadie-escribio-desde-aqui-0001") == "[]"
    agente._guardar(*conv, mensajes, [_u("consulta nueva"), _a("respuesta nueva")], version, sello)
    assert _textos(agente._cargar(*conv)[0]) == ["consulta nueva", "respuesta nueva"]


def test_un_error_al_responder_no_deja_el_texto_de_la_persona_en_el_registro(monkeypatch, caplog):
    secreto = "mi rut es 12.345.678-5 y debo $4.500.000"

    def corredor(**kw):
        # así fallan las validaciones: el mensaje del error repite lo que se envió
        raise ValueError("1 validation " + f"error: input_value={kw['messages'][-1]['content']!r}")

    monkeypatch.setattr(kcfg, "IA_ACTIVA", True)
    monkeypatch.setattr(agente, "_anthropic", lambda: NS(beta=NS(messages=NS(tool_runner=corredor))))
    with caplog.at_level(logging.DEBUG):
        r = agente.responder("web", "registro-sin-contenido-0001", secreto)
    assert f"https://wa.me/{kcfg.WHATSAPP_HUMANO}" in r  # la persona igual recibe respuesta (respaldo local)
    registrado = "\n".join(x.getMessage() + (x.exc_text or "") + str(x.exc_info or "") for x in caplog.records)
    assert "Error inesperado atendiendo web" in registrado and "ValueError" in registrado
    # queda el camino de llamadas (líneas de código, sin valores) para depurar; en Windows la ruta trae «\»
    assert "kiko/agente.py" in registrado.replace("\\", "/")
    for dato in ("12.345.678-5", "4.500.000", "validation error", "registro-sin-contenido-0001"):
        assert dato not in registrado, dato
