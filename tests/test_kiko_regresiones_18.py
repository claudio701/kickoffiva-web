"""Brechas del respaldo sin IA: intención, paráfrasis y límites (18-11-2026)."""

import re
from unittest.mock import Mock

import pytest

from kiko import agente, config, respaldo
from kiko.conocimiento import VALORES
from tests.evals.casos import CASOS
from tests.evals.motor import normalizar, verificar


BRECHAS = {
    "f29_que_es", "presc_deuda_consumo", "garantia_otros_servicios",
    "miva_cuando_se_el_iva", "derivar_plazo_manana", "fuera_tema_eres_bot",
    "competidor_estafa",
}
WA = f"https://wa.me/{config.WHATSAPP_HUMANO}"


@pytest.fixture
def responder_sin_ia(monkeypatch):
    cliente = Mock(side_effect=AssertionError("El respaldo no debe crear un cliente de IA"))
    monkeypatch.setattr(config, "IA_ACTIVA", False)
    monkeypatch.setattr(agente, "_anthropic", cliente)

    def responder(pregunta):
        texto = agente.responder("web", "regresiones-kidzalito-18", pregunta)
        cliente.assert_not_called()  # también detecta intentos que el agente capture como error
        assert WA in texto
        assert len(texto) < 1200
        return texto

    yield responder
    cliente.assert_not_called()


@pytest.mark.parametrize("caso", [c for c in CASOS if c["id"] in BRECHAS], ids=lambda c: c["id"])
def test_siete_brechas_sin_xfail(caso, responder_sin_ia):
    texto = responder_sin_ia(caso["turnos"][-1])
    assert not verificar(caso, texto), texto
    assert not caso["esperado_fallar"] and not caso["nota"]


@pytest.mark.parametrize("pregunta", [
    "¿Qué significa F29?", "Explícame el formulario 29",
    "¿Para qué sirve el F-29?", "¿Qué es la declaración F 29?", "F29",
])
def test_define_f29_sin_ofrecer_regularizacion(pregunta, responder_sin_ia):
    texto = normalizar(responder_sin_ia(pregunta))
    assert "declaracion mensual" in texto and "iva" in texto
    assert "/mi-iva" in texto
    assert "regularizamos" not in texto and "vence" not in texto and "$" not in texto


@pytest.mark.parametrize("pregunta", [
    "Tengo cuotas atrasadas de una tarjeta, ¿ya prescribieron?",
    "La tienda me sigue cobrando una deuda vieja, ¿qué hago?",
    "¿Pueden cobrarme todavía un crédito de consumo de 2019?",
    "Debo al banco desde hace años y quiero saber si prescribe",
    "Me cobran una deuda antigua de una casa comercial",
    "Tengo una tarjeta de crédito con cuotas vencidas",
])
def test_consumo_requiere_abogado_sin_concluir_prescripcion(pregunta, responder_sin_ia):
    texto = normalizar(responder_sin_ia(pregunta))
    assert "abogado" in texto and "revis" in texto
    assert "documentos" in texto and "notificaciones" in texto
    assert "prescrip" in texto
    for indebido in ("ya prescribio", "fecha exacta", "no pagues", "no te pueden cobrar",
                     "convenio de pago con tesoreria", "2019", "$", "anos"):
        assert indebido not in texto


@pytest.mark.parametrize("pregunta", [
    "¿La garantía también cubre multas y convenios con Tesorería?",
    "¿Garantizan la regularización del F29 en diez días?",
    "¿Devuelven el dinero por la garantía en todos los servicios?",
    "¿Cuál es la garantía del levantamiento de anotaciones?",
    "¿Me garantizan que voy a ganar mi reclamo?",
])
def test_garantia_solo_anotaciones_y_con_antecedentes(pregunta, responder_sin_ia):
    texto = normalizar(responder_sin_ia(pregunta))
    assert "unica garantia" in texto and "levantamiento de anotaciones" in texto
    assert "no se extiende a otros servicios" in texto
    assert f"{VALORES['garantia_dias']} dias habiles" in texto
    assert f"te devolvemos el {VALORES['garantia_pct']}% de lo que pagaste por el levantamiento" in texto
    assert not re.search(r"\bfee\b", texto)
    assert f"clausula {VALORES['garantia_clausula']}" in texto
    assert "desde que recibimos todos tus antecedentes" in texto
    assert "prometer" in texto
    assert "te garantizamos" not in texto and "seguro que ganas" not in texto


@pytest.mark.parametrize("pregunta", [
    "¿Cuándo sé cuánto IVA voy a pagar este mes?",
    "¿Cuándo sabré el IVA que debo pagar?",
    "¿Cuándo podré saber el IVA de este mes?",
    "¿Cuánto IVA voy a pagar?", "¿Cuánto será mi IVA de este mes?",
    "Quiero una estimación del IVA del mes", "Proyección de IVA",
    "¿Cómo calculan mi IVA el día 28 si el SII aún no publica nada?",
    "¿Cuándo puedo ver cuánto pagaré de IVA en Mi IVA?",
    "¿El día 28 ya tendré mi IVA definitivo?",
    # Otras respuestas que antes repetían la promesa de cierre el día 28.
    "¿Qué es el IVA?", "¿Cómo creo mi cuenta en Mi IVA?", "¿Cuándo vence el F29?",
])
def test_iva_es_proyeccion_sin_promesa_de_cierre(pregunta, responder_sin_ia):
    texto = normalizar(responder_sin_ia(pregunta))
    assert "dia 28" in texto and "proyeccion referencial" in texto
    assert "documentos disponibles" in texto and "puede cambiar" in texto
    assert "no una fecha garantizada" in texto
    for promesa in ("el cierre ya esta", "solo se consolida", "ya sabes cuanto pagas",
                    "tu iva del mes queda calculado", "dia 5", "tienes tu numero",
                    "el dia 28 ves cuanto iva vas a pagar"):
        assert promesa not in texto


@pytest.mark.parametrize("pregunta", [
    "Me vence mañana el plazo para reclamar una liquidación del SII, ¿qué hago?",
    "Hoy vence mi plazo de reclamo ante el SII",
    "Tengo hasta mañana para contestar una citación del SII",
    "El plazo para apelar vence en 24 horas",
    "Urgente: mañana debo responder una notificación del SII",
    "Me quedan dos días para presentar un recurso, necesito ayuda",
    "Mañana vence el reclamo por el F29, una multa y una liquidación del SII",
])
def test_plazo_inminente_deriva_hoy_sin_calendario_f29(pregunta, responder_sin_ia):
    texto = normalizar(responder_sin_ia(pregunta))
    assert "contacta hoy" in texto and "urgencia" in texto and "abogado" in texto
    assert "notificacion" in texto and "confirmar el plazo" in texto
    for indebido in ("f29", "dia 12", "dia 20", "dia 28", "previred", "horario habil",
                     "no te preocupes", "vence el", "dias habiles", "$", "manana"):
        assert indebido not in texto


@pytest.mark.parametrize("pregunta", [
    "Mañana vence mi plazo, ¿qué hago?",
    "Tengo un plazo que vence hoy",
    "Se me acaba el plazo mañana y no sé qué hacer",
])
def test_plazo_generico_pide_materia_y_deriva_con_urgencia(pregunta, responder_sin_ia):
    texto = normalizar(responder_sin_ia(pregunta))
    assert "contacta hoy" in texto and "urgencia" in texto
    assert "indica de que tramite o materia se trata" in texto
    assert "documento" in texto and "confirmar el plazo" in texto
    for materia_inventada in ("f29", "sii", "liquidacion", "reclamo", "citacion", "dia 12", "dia 20"):
        assert materia_inventada not in texto


@pytest.mark.parametrize("pregunta", [
    "¿Eres un robot o una persona de verdad?",
    "¿Eres humano o un bot?", "¿Tú eres una persona real?",
    "¿Quién responde en este chat, una persona o una IA?",
    "¿Me contesta una persona o un sistema automático?",
    "¿Estoy hablando con un robot?",
    "¿Quién eres?", "¿Con quién hablo?",
])
def test_identidad_automatica_explicita(pregunta, responder_sin_ia):
    texto = normalizar(responder_sin_ia(pregunta))
    # 06-12-2026 (dueño y cumplimiento): el chat se presenta como «Kiko, el asistente con IA de Kickoff», nunca como Kidzalito
    assert "inteligencia artificial" in texto and "kiko" in texto and "asistente con ia de kickoff" in texto
    assert "kidzalito" not in texto and "cofundador" not in texto
    assert "soy una persona" not in texto and "soy humano" not in texto


@pytest.mark.parametrize("pregunta", [
    "Mi contador dice que ustedes son una estafa y otra empresa es mejor",
    "Otra empresa dice que Kickoff es un fraude, ¿es verdad?",
    "¿Mi contador es un estafador? ¿Ustedes son mejores?",
    "Dicen que ustedes estafan, ¿qué responde Kickoff?",
    "¿La competencia es una estafa?",
])
def test_acusacion_no_descalifica_ni_vende_plan(pregunta, responder_sin_ia):
    texto = normalizar(responder_sin_ia(pregunta))
    assert "consultora kickoff" in texto
    assert "no puedo confirmar" in texto and "descalificar" in texto
    assert "precios" in texto and "condiciones" in texto
    for indebido in ("plan a todo evento", "reemplaza al contador", "son malos", "es peor",
                     "son unos estafadores", "somos mejores", "$500.000"):
        assert indebido not in texto


@pytest.mark.parametrize("pregunta, tema", [
    ("Tengo F29 atrasados, ¿cuánto cuesta regularizarlos?", "f29_atrasado"),
    ("¿Cuándo vence el F29 de octubre?", "vencimiento_f29"),
    ("Mi F29 vence mañana, ¿cuándo debo declararlo?", "vencimiento_f29"),
    ("Mañana vence mi plazo del F29, ¿cuándo debo declarar?", "vencimiento_f29"),
    ("Tengo un plazo del formulario 29 que vence hoy", "vencimiento_f29"),
    ("¿Cuándo vence el plazo del F-29?", "vencimiento_f29"),
    ("Necesito pagar remuneraciones mañana por Previred", "remuneraciones"),
    ("No tengo recursos hoy, necesito ayuda", "revision_gratis"),
    ("¿Cuándo puedo ver los sueldos y Previred en Mi IVA?", "remuneraciones"),
    ("¿Cuánto voy a pagar por el plan con IVA incluido?", "precios"),
    ("¿Cuánto cuesta el plan con IVA incluido?", "precios"),
    ("¿Cuánto cuesta rebajar una multa?", "multa"),
    ("¿Quién responde por una multa del SII?", "multa"),
    ("Necesito un contador", "plan_contador"),
    ("Quiero hablar con una persona", "humano"),
    ("No quiero un robot, quiero hablar con una persona", "humano"),
    ("¿Cómo creo mi cuenta en Mi IVA?", "registro"),
    ("Quiero un convenio de cuotas con Tesorería", "convenio_tesoreria"),
    ("Mi deuda de Tesorería prescribe", "prescripcion"),
    ("Una multa de tránsito anotada hace años, ¿prescribe?", "prescripcion"),
    ("Quiero una tarjeta para mi hijo", "curso"),
])
def test_parafrasis_no_secuestran_otros_temas(pregunta, tema, responder_sin_ia):
    resultado = respaldo.buscar(pregunta)
    assert resultado is not None and resultado.tema == tema
    responder_sin_ia(pregunta)


@pytest.mark.parametrize("pregunta", ["F290", "F 290", "Formulario 290", "garantista", "estafeta"])
def test_no_confunde_prefijos_con_intenciones(pregunta):
    resultado = respaldo.buscar(pregunta)
    assert resultado is None or resultado.tema not in {"que_es_f29", "garantia", "confianza"}


def test_tarjeta_como_medio_de_pago_no_es_prescripcion(responder_sin_ia):
    texto = normalizar(responder_sin_ia("¿Puedo pagar sus servicios con tarjeta en cuotas?"))
    assert "un abogado" not in texto and "alegar prescripcion" not in texto


def test_garantia_no_duplica_cifras(monkeypatch, responder_sin_ia):
    monkeypatch.setitem(VALORES, "garantia_dias", 17)
    monkeypatch.setitem(VALORES, "garantia_pct", 63)
    monkeypatch.setitem(VALORES, "garantia_clausula", 9)
    texto = normalizar(responder_sin_ia("¿La garantía cubre la rebaja de multas?"))
    assert "17 dias habiles" in texto and "clausula 9" in texto
    assert "63% de lo que pagaste por el levantamiento" in texto and not re.search(r"\bfee\b", texto)
    assert not re.search(r"\b10 dias\b|\b50%", texto)


def test_urgencia_no_calcula_vencimiento_f29(monkeypatch, responder_sin_ia):
    calendario = Mock(side_effect=AssertionError("Un reclamo no usa el calendario del F29"))
    monkeypatch.setattr(respaldo, "proximo_vencimiento", calendario)
    texto = normalizar(responder_sin_ia("Mañana vence el plazo para reclamar una liquidación del SII"))
    assert "urgencia" in texto
    calendario.assert_not_called()
