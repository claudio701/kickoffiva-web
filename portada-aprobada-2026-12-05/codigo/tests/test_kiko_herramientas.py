"""Herramientas nuevas de Kiko: calcular_prescripcion, pedir_revision_gratis, guia_sitio; que la clave no se repita;
y las respuestas del respaldo (sin IA) para prescripción, revisión gratis, remuneraciones y la petición «No más
abusos», que es voluntaria: el asistente la explica y da su página solo si le preguntan por ella, sin insistir y
sin decir cuántas firmas van, y sigue ofreciendo la revisión gratis."""

import json
import re
from datetime import date

import pytest
from sqlalchemy import select

from app.db import sesion
from app.modelos import Consentimiento
from kiko import conocimiento, registro, respaldo
from kiko import config as kcfg
from kiko.herramientas import Contexto, crear_herramientas, prescripcion_referencial, sin_claves

HOY = date(2026, 11, 9)
CLAVE = "Zorro-8841"
# Lo que el asistente no dice de la petición: nada que apure o empuje a firmar, ni la meta de la campaña
PRESION = ("firma ya", "firma ahora", "firma hoy", "tienes que firmar", "debes firmar", "necesitamos tu firma", "ayúdanos",
           "súmate", "no te quedes", "urgente", "comparte", "compártela", "50.000", "!")


def _h(canal="web", usuario="sesion1234567890ab", nombre=""):
    return {t.name: t for t in crear_herramientas(Contexto(canal, usuario, nombre))}


def _revision(**extra):
    datos = {"nombre": "Ana Pérez", "rut": "76.086.428-5", "correo": "Ana@Correo.cl", "acepta_revision": "si",
             "que_pasa": "Me llegó una multa del SII por un F29 atrasado."}
    datos.update(extra)
    return datos


# ---------- esquemas ----------

def test_esquemas_nuevos():
    h = _h()
    esquemas = {n: t.to_dict()["input_schema"] for n, t in h.items()}
    assert set(esquemas["calcular_prescripcion"]["required"]) == {"categoria", "fecha_base"}
    assert set(esquemas["pedir_revision_gratis"]["required"]) == {"nombre", "rut", "correo", "que_pasa", "acepta_revision"}
    assert esquemas["guia_sitio"]["required"] == ["tema"]
    # ninguna herramienta pide una clave
    for n, e in esquemas.items():
        assert not any("clave" in campo or "password" in campo for campo in e["properties"]), n
    for n in ("calcular_prescripcion", "pedir_revision_gratis", "guia_sitio"):
        assert h[n].to_dict()["description"]


# ---------- calcular_prescripcion ----------

def test_prescripcion_tesoreria_prescrita():
    r = prescripcion_referencial("tesoreria", "2018-04-12", hoy=HOY)
    assert r["resultado"] == "Posiblemente prescrita"
    assert r["fecha_termino_plazo"] == "2021-04-12" and r["prescrita_desde"] == "2021-04-13"
    assert "abogado de Kickoff" in r["revision"] and "referencial" in r["advertencia"]
    assert r["enlace"] == f"{kcfg.SITIO}/revision-gratis"  # 03-12-2026: la herramienta de prescripción salió de Mi IVA


def test_prescripcion_no_prescrita_y_causales():
    r = prescripcion_referencial("consumo", "2025-06-01", tipo_titulo="mercantil", hoy=HOY)
    assert r["resultado"] == "Todavía no prescrita" and r["fecha_termino_plazo"] == "2029-06-01"
    assert r["podria_cambiar_si"] and "abogado" in r["advertencia"]


def test_prescripcion_pago_reinicia_plazo():
    sin = prescripcion_referencial("consumo", "2019-01-10", tipo_titulo="mercantil", hoy=HOY)
    con = prescripcion_referencial("consumo", "2019-01-10", tipo_titulo="mercantil", ultimo_pago="2022-12-01", hoy=HOY)
    assert sin["resultado"] == "Posiblemente prescrita"
    assert con["resultado"] == "Todavía no prescrita" and con["fecha_termino_plazo"] == "2026-12-01"
    # un pago posterior al término no lo reinicia, pero queda el aviso para el abogado
    tarde = prescripcion_referencial("consumo", "2019-01-10", tipo_titulo="mercantil", ultimo_pago="2024-03-05", hoy=HOY)
    assert tarde["resultado"] == "Posiblemente prescrita" and tarde["avisos"]


@pytest.mark.parametrize("categoria,extra", [("jpl", {"base_multa": "anotacion"}), ("autopista", {}), ("tesoreria", {"sin_declaracion": True})])
def test_prescripcion_otras_categorias(categoria, extra):
    r = prescripcion_referencial(categoria, "2020-02-10", hoy=HOY, **extra)
    assert r["fecha_termino_plazo"] and r["normas"] and r["pasos"]


def test_prescripcion_herramienta_json_y_errores():
    h = _h()["calcular_prescripcion"]
    r = json.loads(h.call({"categoria": "tesoreria", "fecha_base": "2018-04-12"}))
    assert r["resultado"] == "Posiblemente prescrita" and "revision" in r
    assert h.call({"categoria": "otra", "fecha_base": "2018-04-12"}).startswith("Error:")
    assert h.call({"categoria": "tesoreria", "fecha_base": "12/04/2018"}).startswith("Error:")
    assert h.call({"categoria": "tesoreria", "fecha_base": "2999-01-01"}).startswith("Error:")
    assert h.call({"categoria": "consumo", "fecha_base": "2020-01-01", "tipo_titulo": "x"}).startswith("Error:")
    assert h.call({"categoria": "jpl", "fecha_base": "2020-01-01", "base_multa": "x"}).startswith("Error:")


# ---------- pedir_revision_gratis ----------

def test_revision_gratis_guardada_cifrada_con_consentimiento():
    r = json.loads(_h()["pedir_revision_gratis"].call(_revision()))
    assert r["registrado"] and r["origen"] == "revision-gratis"
    g = registro.leer(r["id"])
    assert g["origen"] == "revision-gratis" and g["interes"] == "revision_tributaria"
    assert g["rut"] == "76086428-5" and g["correo"] == "ana@correo.cl" and g["canal"] == "web"
    with sesion() as s:
        c = s.scalars(select(Consentimiento).where(Consentimiento.tipo == "revision_gratis")).all()
    assert c and c[-1].otorgado is True and c[-1].origen == "revision-gratis"
    assert c[-1].version_texto  # queda probado qué texto aceptó


@pytest.mark.parametrize("acepta", ["no", "no_preguntado", ""])
def test_revision_gratis_sin_consentimiento_no_registra(acepta):
    with sesion() as s:
        antes = len(s.scalars(select(Consentimiento)).all())
    r = _h()["pedir_revision_gratis"].call(_revision(acepta_revision=acepta))
    assert r.startswith("Error:") and "/revision-gratis" in r
    with sesion() as s:
        assert len(s.scalars(select(Consentimiento)).all()) == antes


def test_revision_gratis_valida_datos():
    h = _h()["pedir_revision_gratis"]
    assert "RUT" in h.call(_revision(rut="12.345.678-0"))
    assert "correo" in h.call(_revision(correo="sin-arroba"))
    assert "nombre" in h.call(_revision(nombre="Ana 123"))


def test_revision_gratis_whatsapp_completa_telefono():
    r = json.loads(_h("whatsapp", "56911112222")["pedir_revision_gratis"].call(_revision()))
    assert registro.leer(r["id"])["telefono"] == "56911112222"


# ---------- guia_sitio ----------

# 03-12-2026 (decisión del dueño): sueldos y prescripción salieron de Mi IVA; la guía apunta al plan y a la revisión gratis
@pytest.mark.parametrize("tema,ruta", [("mi_iva", "/mi-iva"), ("remuneraciones", "/#precios"),
                                       ("revision_gratis", "/revision-gratis"), ("prescripcion", "/revision-gratis"),
                                       ("firma", "/firma")])
def test_guia_sitio(tema, ruta):
    r = json.loads(_h()["guia_sitio"].call({"tema": tema}))
    assert r["enlace"] == f"{kcfg.SITIO}{ruta}" and r["que_es"] and r["paso_siguiente"]
    assert "{" not in r["paso_siguiente"]  # los valores de VALORES quedaron aplicados


def test_guia_sitio_da_la_pagina_de_la_peticion_sin_presionar_ni_dar_cifras():
    """La petición es voluntaria (24-11-2026): la herramienta la explica y entrega /firma cuando el modelo la pide (y
    el modelo la pide solo si la persona preguntó). El texto dice que firmar es voluntario, no empuja a firmar, no
    trae ninguna cifra de firmas y sigue ofreciendo la revisión gratis. Los demás temas no nombran la petición."""
    h = _h()["guia_sitio"]
    assert list(conocimiento.GUIA_SITIO) == ["mi_iva", "remuneraciones", "revision_gratis", "prescripcion", "firma"]  # al final
    r = json.loads(h.call({"tema": "firma"}))
    assert (r["tema"], r["enlace"]) == ("firma", f"{kcfg.SITIO}/firma")
    assert r["que_es"].startswith(conocimiento.PETICION) and "Firmar es voluntario y gratis" in r["que_es"]
    assert "Si quieres firmar" in r["paso_siguiente"] and "Firmes o no, te revisamos gratis" in r["paso_siguiente"]
    texto = (r["que_es"] + " " + r["paso_siguiente"]).lower()
    assert not re.search(r"\d", texto)  # ni cuántas firmas van ni la meta de la campaña
    for presion in PRESION:
        assert presion not in texto, presion
    # el esquema que ve el modelo: «firma» es el último tema y dice que es solo a pedido
    descripcion = h.to_dict()["input_schema"]["properties"]["tema"]["description"]
    assert descripcion.endswith("firma (petición «No más abusos»: solo si la persona pregunta por ella o quiere firmar; "
                                "firmar es voluntario).")
    # un tema que no existe: el error ofrece los cinco temas
    assert h.call({"tema": "peticion"}) == "Error: tema debe ser uno de: mi_iva, remuneraciones, revision_gratis, prescripcion, firma."
    for tema, g in conocimiento.GUIA_SITIO.items():
        if tema != "firma":
            assert not g["ruta"].startswith("/firma"), tema
            assert "petición" not in (g["que_es"] + g["paso_siguiente"]).lower() and "abusos" not in g["que_es"] + g["paso_siguiente"], tema


def test_guia_sitio_tema_desconocido_y_textos_publicados():
    assert _h()["guia_sitio"].call({"tema": "inventado"}).startswith("Error:")
    assert "5 trabajadores" in json.loads(_h()["guia_sitio"].call({"tema": "remuneraciones"}))["paso_siguiente"]
    # los textos publicados de garantía y precios siguen intactos
    assert conocimiento.PRECIOS["rebaja_multa"] == "$189.000" and conocimiento.GARANTIA["porcentaje_fee"] == 50


# ---------- la clave no se repite ----------

@pytest.mark.parametrize("texto", [f"mi clave es {CLAVE}", f"clave sii: {CLAVE}", f"contraseña = {CLAVE}", f"CLAVE {CLAVE}"])
def test_sin_claves(texto):
    limpio, hubo = sin_claves(texto)
    assert hubo and CLAVE not in limpio and "[clave omitida]" in limpio


def test_sin_claves_no_toca_frases_normales():
    t = "No te doy mi clave por chat, prefiero el Mandatario Digital"
    assert sin_claves(t) == (t, False)


def test_clave_no_se_guarda_ni_se_devuelve():
    h = _h()
    salidas = [
        h["registrar_lead"].call({"nombre": "Ana", "interes": "otro", "correo": "a@b.cl", "acepta_recordatorios_whatsapp": "no_preguntado",
                                  "resumen": f"Quiere cotizar. Mi clave es {CLAVE}"}),
        h["pedir_revision_gratis"].call(_revision(que_pasa=f"Multa. clave sii: {CLAVE}")),
        h["derivar_a_humano"].call({"motivo": "multa", "urgencia": "alta", "resumen": f"Urgente, contraseña = {CLAVE}"}),
    ]
    for s in salidas:
        assert CLAVE not in s
        d = json.loads(s)
        assert "aviso_clave" in d
        guardado = registro.leer(d["id"])
        assert CLAVE not in json.dumps(guardado, ensure_ascii=False)


def test_prompt_menciona_herramientas_y_regla_de_clave():
    p = conocimiento.prompt_sistema()
    for n in ("calcular_prescripcion", "pedir_revision_gratis", "guia_sitio"):
        assert f"`{n}`" in p
    assert "Nunca pidas, aceptes ni repitas la clave" in p


def test_prompt_dice_que_firmar_es_voluntario_y_que_la_peticion_se_explica_solo_si_preguntan():
    p = conocimiento.prompt_sistema()
    assert "está cerrada" not in p and "ya no recibimos firmas" not in p and "petición cerrada" not in p
    (parrafo,) = [x for x in p.split("\n") if "No más abusos" in x]  # la petición se describe en un solo párrafo
    assert parrafo.startswith("**Petición «No más abusos»:** existe y firmar es voluntario. No la menciones por tu cuenta.")
    assert "Solo si alguien pregunta por ella o quiere firmar" in parrafo and "en una o dos frases" in parrafo
    assert "kickoffiva.cl/firma" in parrafo and "`guia_sitio` con firma" in parrafo and p.count("/firma") == 1
    assert "No insistas ni presiones para que firme" in parrafo
    assert "nunca digas ni estimes cuántas firmas van: ese número no se publica" in parrafo
    assert not re.search(r"\d", parrafo)  # ninguna cifra: ni firmas ni metas
    # la revisión gratis se sigue ofreciendo como antes, firme o no
    assert "Firme o no, la revisión gratis" in parrafo and "`guia_sitio` con revision_gratis" in parrafo
    assert "`pedir_revision_gratis`" in parrafo and "deriva al equipo" in parrafo
    # la línea de la herramienta guia_sitio trae el tema, y los límites repiten que no es un tema que el asistente saque
    (guia,) = [x for x in p.split("\n") if x.startswith("- `guia_sitio`")]
    assert "pregunta por la petición (firma)" in guia and "revision_gratis" in guia
    assert "solo nombra la petición si te preguntan por ella" in p
    # fuera de esos tres lugares, el prompt no habla de la petición ni de firmarla
    resto = p.replace(parrafo, "").replace(guia, "")
    assert resto.lower().count("petición") == 1 and "firmar" not in resto and "firmas" not in resto


# ---------- respaldo sin IA ----------

@pytest.mark.parametrize("pregunta,tema,ruta", [
    # 03-12-2026 (decisión del dueño): sin herramienta de prescripción ni de sueldos en Mi IVA (plan y revisión gratis)
    ("¿Mi deuda ya prescribió?", "prescripcion", "/revision-gratis"),
    ("tengo una deuda con la autopista de hace años", "prescripcion", "/revision-gratis"),
    ("quiero la revisión gratis de mi caso", "revision_gratis", "/revision-gratis"),
    ("no tengo plata, ¿me pueden mirar mi caso?", "revision_gratis", "/revision-gratis"),
    ("quiero firmar la petición no más abusos", "peticion", "/firma"),
    ("¿cómo puedo sumarme a la campaña?", "peticion", "/firma"),
    ("¿cómo calculo los sueldos y Previred?", "remuneraciones", "/#precios"),
    ("necesito hacer las liquidaciones de mis trabajadores", "remuneraciones", "/#precios"),
])
def test_respaldo_nuevos_temas(pregunta, tema, ruta):
    r = respaldo.buscar(pregunta)
    assert r is not None and r.tema == tema and r.link == f"{kcfg.SITIO}{ruta}"
    assert r.link in respaldo.responder(pregunta)


def test_respaldo_prescripcion_no_promete():
    t = respaldo.buscar("¿ya prescribió mi deuda?").texto
    assert "no se puede prometer" in t and "abogado" in t


@pytest.mark.parametrize("pregunta", [
    "quiero firmar la petición no más abusos", "¿Dónde firmo «No más abusos»?", "¿cómo puedo sumarme a la campaña?",
    "quiero adherir a la petición", "¿Puedo apoyar la petición al Congreso?", "firmar", "¿De qué se trata la petición?",
    "¿Cuántas firmas llevan?", "¿cuántas personas han firmado la petición?",
])
def test_respaldo_explica_la_peticion_da_su_pagina_y_sigue_ofreciendo_la_revision_gratis(pregunta):
    """A quien pregunta por la petición o quiere firmar: qué es, que firmar es voluntario, la página y la revisión
    gratis de siempre. Sin apurar a nadie y sin ninguna cifra (tampoco cuando preguntan cuántas firmas van)."""
    r = respaldo.buscar(pregunta)
    assert r is not None and (r.tema, r.link) == ("peticion", f"{kcfg.SITIO}/firma")
    texto = respaldo.responder(pregunta)
    assert texto.startswith(conocimiento.PETICION) and "Firmar es voluntario y gratis" in texto
    assert f"Más información aquí: {kcfg.SITIO}/firma" in texto
    assert f"Firmes o no, te revisamos gratis tu situación con el SII: {kcfg.SITIO}/revision-gratis" in texto
    assert "cerrada" not in texto and "ya no recibimos" not in texto
    sin_enlaces = re.sub(r"https?://\S+", "", texto).lower()  # los únicos números son los de las direcciones
    assert not re.search(r"\d", sin_enlaces)
    for presion in PRESION:
        assert presion not in sin_enlaces, presion
    assert len(texto) < 1200


def test_el_respaldo_nombra_la_peticion_solo_cuando_le_preguntan_por_ella():
    """El asistente no saca el tema por su cuenta: un solo tema del respaldo lleva a /firma y ningún otro, ni el
    saludo ni la respuesta para lo que no entiende, nombra la petición."""
    def la_nombra(texto: str) -> bool:
        return "/firma" in texto or "petición" in texto.lower() or "abusos" in texto.lower()

    assert [t.clave for t in respaldo.TEMAS if la_nombra(t.ruta + " " + t.respuesta)] == ["peticion"]
    assert not la_nombra(respaldo.SALUDO) and not la_nombra(respaldo._sin_coincidencia())
    for pregunta in ("hola", "precios", "quiero una revisión gratis", "me llegó una multa injusta del SII", "asdf qwerty",
                     "tengo el F29 atrasado", "¿ustedes son del SII?", "necesito un contador", "quiero registrarme",
                     "¿mi deuda ya prescribió?", "no tengo plata, ¿me pueden mirar mi caso?", "el SII me tiene bloqueado",
                     "¿cómo saco mi firma electrónica?", "¿tengo que firmar algo para el Mandatario Digital?"):
        assert not la_nombra(respaldo.responder(pregunta)), pregunta
