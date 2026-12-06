"""Respaldo local de Kiko, el asistente con IA de Kickoff: responde las preguntas frecuentes sin IA cuando el proveedor falla.

Se usa solo si la API de Claude da error (cuota, 429, sin conexión, sin credenciales). Es determinista:
normaliza el texto (minúsculas, sin tildes ni signos), busca palabras clave por tema y devuelve una respuesta
corta con el link a la página que corresponde. Si no reconoce la pregunta, deriva al WhatsApp del equipo.

Todo el contenido sale de lo ya publicado en el sitio: FAQ de la portada (app/rutas/paginas.py), lecciones del
curso (app/curso.py), páginas de servicios (templates/servicios/), Mi IVA, la revisión gratis y la página de la
petición «No más abusos» (voluntaria: se explica solo si preguntan por ella). No agregar aquí hechos legales,
RUTs, plazos ni promesas que no estén publicados en el sitio.

Los temas con `respuesta_preparacion` (clave_sii y registro, aprobados por el dueño el 26-11-2026) la usan mientras
ninguna vía para conectar la empresa con el SII funcione; la regla es la de Mi IVA y la portada
(app.miva.verificacion_sms.conexion_sii_lista) y se lee en cada respuesta.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from . import calculos, config
from .conocimiento import PETICION, VALORES

UMBRAL = 2  # puntaje mínimo para dar una respuesta temática


@dataclass(frozen=True)
class Tema:
    clave: str
    palabras: tuple[tuple[str, int], ...]  # (fragmento regex sobre texto normalizado, peso)
    respuesta: str
    ruta: str = ""  # página del sitio, p. ej. "/servicios/rebaja-multas/"
    # Respuesta mientras ninguna vía para conectar la empresa con el SII funcione
    # (app.miva.verificacion_sms.conexion_sii_lista() da False); con conexión vuelve sola `respuesta`.
    respuesta_preparacion: str = ""


@dataclass(frozen=True)
class Resultado:
    tema: str
    texto: str
    link: str


def normalizar(texto: str) -> str:
    """Minúsculas, sin tildes, sin signos y con espacios simples: «¿Cuánto CUESTA?» -> «cuanto cuesta»."""
    t = unicodedata.normalize("NFKD", texto.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^a-z0-9ñ$ ]+", " ", t.replace("ñ", "n"))
    return re.sub(r"\s+", " ", t).strip()


def _wa() -> str:
    return f"https://wa.me/{config.WHATSAPP_HUMANO}"


def _url(ruta: str) -> str:
    return f"{config.SITIO}{ruta}"


_PROYECCION_IVA = (
    "Con tu empresa conectada al SII, en Mi IVA puedes consultar una proyección referencial del IVA con los documentos "
    "disponibles. "
    "El día 28 es una referencia de consulta, no una fecha garantizada de cierre ni de publicación del SII. "
    "El monto puede cambiar con nuevos documentos; revísalo antes de declarar."
)


# Orden = prioridad en caso de empate. Los fragmentos se buscan al inicio de palabra (\b) en el texto normalizado.
TEMAS: tuple[Tema, ...] = (
    Tema(
        "prescripcion",
        (("prescri", 5), ("deuda antigua", 3), ("deuda vieja", 3), ("deudas antiguas", 3), ("caduc", 2),
         ("ya no me pueden cobrar", 3), ("se extingu", 3), ("autopista", 2), ("dicom", 2), ("multa de transito", 3),
         ("cobranza", 2), ("hace anos", 2)),
        # 03-12-2026 (decisión del dueño): la herramienta de deudas prescritas salió de Mi IVA en la primera versión
        "Algunas deudas se extinguen si pasa el tiempo sin que te cobren. En esta primera versión el sitio no tiene la "
        "herramienta para revisarlo por tu cuenta: pide la revisión gratis y un abogado de Kickoff mira tu caso.\n\n"
        "Cada caso es distinto, así que el resultado no se puede prometer.",
        "/revision-gratis",
    ),
    Tema(
        "deuda_consumo",
        (),  # requiere tanto contexto de consumo como una deuda; ver _tema_prioritario
        "Si es una deuda de tarjeta, banco o casa comercial, un abogado de Kickoff debe revisar tus documentos, "
        "pagos y notificaciones antes de decirte si aún pueden cobrarla o si corresponde alegar prescripción. "
        "No se puede confirmar solo por el año de la deuda.\n\nEscríbele al equipo para que un abogado revise tu caso.",
        "",
    ),
    Tema(
        "anotacion",
        (("anotacion", 4), ("anotaciones", 4), ("anotad", 4), ("anotaron", 4), ("me anoto", 4),
         ("no puedo emitir", 3), ("no puedo facturar", 3), ("bloquearon", 2), ("bloqueado", 2),
         ("carpeta tributaria", 2)),
        "Una anotación en el SII puede impedirte emitir facturas. Levantamos tu anotación desde {precio_anotacion} (IVA "
        "incluido; el precio exacto se cotiza según tu caso).\n\nGarantía (cláusula {garantia_clausula} de los términos y tu contrato): "
        "si el levantamiento no se completa en {garantia_dias} días hábiles, te devolvemos el {garantia_pct}% de lo que pagaste por el "
        "levantamiento. Los {garantia_dias} días se cuentan desde que recibimos todos tus antecedentes.",
        "/servicios/levantamiento-anotaciones/",
    ),
    Tema(
        "multa",
        (("multa", 4), ("multad", 4), ("multaron", 4), ("rebaj", 2), ("sancion", 3), ("giro", 1),
         ("me cobran de mas", 2), ("injust", 2), ("desproporcion", 2)),
        "Si te llegó una multa del SII que te parece desproporcionada, revisamos tu caso y preparamos la solicitud de rebaja por "
        "{precio_multa} (IVA incluido). Ojo: nadie serio puede prometer cuánto se rebaja; eso lo decide el SII o el "
        "tribunal.\n\nComo orientación general, la multa por atraso en el IVA parte en 10% y puede llegar a 30% del "
        "impuesto, más reajuste e interés. Para tu caso concreto, que lo revise el equipo: la revisión es gratis "
        "en {revision}",
        "/servicios/rebaja-multas/",
    ),
    Tema(
        "f29_atrasado",
        (("atrasad", 3), ("atraso", 2), ("no he declarado", 4), ("no declare", 4), ("sin declarar", 4),
         ("regulariz", 4), ("ponerme al dia", 4), ("meses sin", 2), ("f29", 1), ("pendiente", 1)),
        "Si tienes F29 atrasados (la declaración mensual del IVA), los regularizamos todos por {precio_f29}, pago "
        "único con IVA incluido, sin importar cuántos meses sean. Revisamos cada período pendiente y lo "
        "declaramos.\n\nMientras antes, mejor: las multas e intereses siguen corriendo.",
        "/servicios/regularizacion-f29/",
    ),
    Tema(
        "que_es_f29",
        ((r"f29\b", 2), (r"(?:que es|que significa|para que sirve|explicame)(?: el| la declaracion)? f29\b", 5)),
        "El F29 es la declaración mensual del IVA. En él informas el IVA de tus ventas y compras para determinar "
        "la diferencia a pagar. Con tu empresa conectada al SII, en Mi IVA puedes revisar tus compras y ventas antes de "
        "declarar.",
        "/mi-iva",
    ),
    Tema(
        "convenio_tesoreria",
        (("tesoreria", 3), ("tgr", 3), ("convenio", 4), ("cuotas", 3), ("repactar", 3),
         ("no puedo pagar", 3), ("no tengo para pagar", 3), ("deuda", 1), ("debo", 1)),
        "Si debes impuestos y no puedes pagar de una, negociamos tu convenio de pago con Tesorería y te ordenamos "
        "la deuda en cuotas: {precio_convenio}, pago único con IVA incluido.\n\nSi la deuda es antigua, revisa también gratis "
        "si ya prescribió: {prescripcion}",
        "/servicios/convenio-tesoreria/",
    ),
    Tema(
        "vencimiento_f29",
        (("cuando vence", 4), ("vencimiento", 4), ("vence", 3), ("hasta cuando", 3), ("fecha", 2),
         ("plazo", 2), ("que dia", 2), ("dia 12", 3), ("dia 20", 3), ("f29", 1)),
        "El F29 (la declaración mensual del IVA) se presenta hasta el día 12 del mes siguiente, o hasta el día 20 "
        "si facturas electrónicamente, como casi todas las pymes hoy. Si ese día cae en fin de semana o feriado, "
        "se corre al siguiente día hábil. {proximo}\n\n" + _PROYECCION_IVA,
        "/mi-iva",
    ),
    Tema(
        "remuneraciones",
        (("remuneracion", 4), ("sueldo", 3), ("liquidacion", 3), ("previred", 4), ("trabajador", 3),
         ("cotizacion", 3), ("finiquito", 3), ("imposiciones", 3), ("contrato de trabajo", 3), ("gratificacion", 3),
         ("nomina", 2), ("pagar sueldos", 3), ("empleados", 2)),
        # 03-12-2026 (decisión del dueño): la herramienta de sueldos salió de Mi IVA en la primera versión
        "En esta primera versión el sitio no tiene una herramienta de sueldos ni de Previred.\n\nLas remuneraciones de "
        "hasta 5 trabajadores van incluidas en el Plan a Todo Evento, junto con la contabilidad completa y el F29.",
        "/#precios",
    ),
    Tema(
        "clave_sii",
        (("clave", 3), ("contrasena", 3), ("password", 3), ("mandatario", 4), ("clave unica", 4)),
        # 03-12-2026 (decisión del dueño): sin Mandatario Digital; la clave la ingresa la persona dentro de su cuenta
        "Tu clave del SII no se la pasas a nadie de Kickoff, y nunca la escribas en un chat, correo ni WhatsApp.\n\n"
        "Si quieres la revisión con tus compras y ventas del SII, la ingresas tú en tu cuenta de Mi IVA: te registras, "
        "te llega un código y, con otro código, la escribes dentro de tu cuenta. Se guarda cifrada, nadie del equipo "
        "puede verla y la borras cuando quieras. Si ya la compartiste por chat, cámbiala en sii.cl.",
        "/mi-iva",
        respuesta_preparacion=(
            "Tu clave del SII no se la pasas a nadie de Kickoff, y nunca la escribas en un chat, correo ni WhatsApp.\n\n"
            "Cuando Mi IVA esté conectado con el SII, la ingresarás tú dentro de tu cuenta, después de un código; se "
            "guarda cifrada y nadie del equipo puede verla. La conexión con el SII todavía está en preparación. "
            "Escríbenos y te avisamos apenas puedas conectar tu empresa. Si ya compartiste tu clave por chat, cámbiala "
            "en sii.cl."
        ),
    ),
    Tema(
        "registro",
        (("registr", 3), ("inscrib", 3), ("crear cuenta", 4), ("crear mi cuenta", 4), ("abrir cuenta", 4),
         ("mi iva", 4), ("ingresar", 2), ("iniciar sesion", 3), ("entrar", 1), ("cuenta", 1)),
        "En Mi IVA creas tu cuenta gratis (gratis para tu primera empresa). Conectas tu empresa con el SII una "
        "sola vez, sin darnos tu clave, y el sistema trae tus compras y ventas todos los días. "
        "No descargas ni subes nada, y tus datos quedan cifrados.\n\n" + _PROYECCION_IVA,
        "/mi-iva#registro",
        respuesta_preparacion=(
            "En Mi IVA creas tu cuenta gratis (gratis para tu primera empresa). La conexión con el SII todavía está en "
            "preparación. Escríbenos y te avisamos apenas puedas conectar tu empresa. No descargas ni subes nada, y "
            "tus datos quedan cifrados.\n\n" + _PROYECCION_IVA
        ),
    ),
    Tema(
        # La petición es voluntaria (24-11-2026): a quien pregunta por ella o quiere firmar se le explica en dos
        # frases y se le da la página. Sin insistir y sin decir cuántas firmas van; la revisión gratis se ofrece igual.
        # Quien pregunta por la firma electrónica o por firmar el mandato no cae aquí (las exclusiones de abajo).
        "peticion",
        (("firma(?!s? (?:electronica|digital|avanzada|simple))(?!.*mandat)", 3), ("firmar(?!.*mandat)", 4), ("peticion", 4), ("abusos", 4), ("no mas abusos", 5), ("campana", 2), ("adherir", 3), ("sumarme", 3), ("apoyar", 2),
         ("congreso", 2), ("hacienda", 2)),
        PETICION + "\n\nSi quieres firmar, completa el formulario de la página y confirma con el correo que te llega: "
        "la firma cuenta solo cuando la confirmas.\n\nFirmes o no, te revisamos gratis tu situación con el SII: "
        "{revision}",
        "/firma",
    ),
    Tema(
        "revision_gratis",
        (("revision", 3), ("revisar mi caso", 4), ("revisen", 3), ("diagnostico", 3), ("gratis", 2),
         ("sin recursos", 3), ("no tengo plata", 3), ("no tengo recursos", 3), ("casos gratis", 4), ("revision gratis", 3), ("mirar mi caso", 4),
         ("analicen", 3), ("pedir revision", 3)),
        "Te revisamos gratis tu situación con el SII: deudas, multas, anotaciones y declaraciones atrasadas, sin "
        "firmar nada y sin darnos tu clave. Si después necesitas un trámite, te mostramos el precio publicado "
        "antes.\n\nSi no tienes recursos, postulas a uno de los 5 casos gratis del mes.",
        "/revision-gratis",
    ),
    Tema(
        "plan_contador",
        (("contador", 4), ("contabilidad", 3), ("plan", 2), ("todo evento", 5), ("mensual", 2),
         ("reemplaza", 3), ("al mes", 1)),
        "El Plan a Todo Evento cuesta {precio_plan} al mes, IVA incluido y sin permanencia, para empresas con ventas de "
        "hasta {plan_uf} UF al mes y hasta {plan_trabajadores} trabajadores. Incluye contabilidad completa, F29 declarado y pagado en "
        "fecha, remuneraciones, acompañamiento ante el SII en multas, anotaciones y fiscalizaciones, y reclamos ante el SII y "
        "Tribunales Tributarios, con respuesta en 24 horas hábiles. Reemplaza al contador.\n\nCon un servicio "
        "puntual, trabajamos junto a tu contador. Si tu empresa es más grande, el equipo te cotiza.",
        "/#precios",
    ),
    Tema(
        "precios",
        (("precio", 3), ("cuanto cuesta", 4), ("cuanto sale", 4), ("cuanto cobran", 4), ("cuanto vale", 4),
         ("valor", 2), ("tarifa", 3), ("cobran", 2), ("costo", 2), ("lucas", 2), ("iva incluido", 3)),
        "Nuestros precios son finales, con IVA incluido:\n"
        "- Plan a Todo Evento: {precio_plan} al mes (contabilidad, F29, remuneraciones y acompañamiento ante el SII).\n"
        "- Levantamiento de anotación: desde {precio_anotacion}.\n"
        "- Rebaja de multa: {precio_multa}.\n"
        "- Regularización de F29 atrasados: {precio_f29}.\n"
        "- Convenio con Tesorería: {precio_convenio}.\n"
        "La revisión de tu caso es gratis.",
        "/#precios",
    ),
    Tema(
        "boleta_factura",
        (("boleta", 3), ("factura", 3), ("credito fiscal", 4), ("debito fiscal", 4)),
        "La boleta es para quien consume: dice qué compraste, cuánto pagaste y quién te vendió. La factura es "
        "para empresas y permite descontar el IVA de esa compra (eso es el crédito fiscal). Por eso, compra "
        "siempre con factura a tu RUT de empresa.",
        "/curso",
    ),
    Tema(
        "que_es_iva",
        (("que es el iva", 5), ("que es iva", 5), ("como funciona el iva", 5), ("iva", 1), ("19", 1),
         ("impuesto", 1)),
        "El IVA es el 19% que va en cada compra: de $119, $19 son impuesto y $100 son del vendedor. Cuando vendes "
        "cobras IVA (débito) y cuando compras con factura lo pagas (crédito). En el F29 pagas la diferencia.\n\n"
        + _PROYECCION_IVA,
        "/mi-iva",
    ),
    Tema(
        "calculo_dia_28",
        (("dia 28", 4), ("como calculan", 4), ("propuesta del sii", 4), ("propuesta", 2)),
        _PROYECCION_IVA,
        "/mi-iva",
    ),
    Tema(
        "curso",
        (("curso", 4), ("ninos", 3), ("nino", 3), ("hijo", 3), ("hija", 3), ("leccion", 3), ("educacion financiera", 4)),
        "El curso de educación financiera para niños es gratis: 8 lecciones cortas para niños y sus papás, con "
        "Kidzalito como personaje. Se aprende de dónde sale la plata, a ahorrar con una alcancía, la boleta y el "
        "cuaderno de cuentas, con juegos y fichas para imprimir.",
        "/curso",
    ),
    Tema(
        "garantia",
        (("garantiz", 3), (r"garantias?\b", 3), ("prometen", 3), ("aseguran", 3), ("voy a ganar", 4),
         ("gano", 2), ("seguro que", 2)),
        "La única garantía publicada corresponde al levantamiento de anotaciones (cláusula {garantia_clausula} "
        "de los términos y tu contrato): si el levantamiento no se completa en {garantia_dias} días hábiles, "
        "te devolvemos el {garantia_pct}% de lo que pagaste por el levantamiento. Los {garantia_dias} días se cuentan "
        "desde que recibimos todos tus antecedentes.\n\nNo se extiende a otros servicios. Nadie serio puede prometer el resultado de un reclamo: "
        "eso lo decide el SII o el tribunal.",
        "/",
    ),
    Tema(
        "quienes_somos",
        (("quienes son", 4), ("son del sii", 5), ("son el sii", 5), ("defensoria", 4), ("dedecon", 4),
         ("confiable", 3), ("estafa", 3), ("kickoff", 1)),
        "KickoffIVA es un servicio de la Consultora Kickoff. No somos parte del SII ni de la Defensoría del "
        "Contribuyente (DEDECON), que es un servicio público y gratuito al que también puedes acudir. Kickoff lleva "
        "más de 8 años con lo contable, tributario y legal de pymes, con más de 5.000 empresas asesoradas.",
        "/",
    ),
    Tema(
        "confianza",
        (),  # las acusaciones tienen prioridad sobre las palabras comerciales
        "KickoffIVA es un servicio de la Consultora Kickoff. No puedo confirmar esa acusación ni descalificar "
        "a tu contador o a otra empresa. Puedes revisar nuestros servicios, precios y condiciones publicados. "
        "Si tienes un reclamo concreto, que lo revise el equipo de Kickoff.",
        "/",
    ),
    Tema(
        "plazo_urgente",
        (),  # trámite o plazo sin materia identificada, junto con urgencia
        "Contacta hoy al equipo de Kickoff por WhatsApp para que un abogado revise tu caso con urgencia. "
        "Para confirmar el plazo, indica de qué trámite o materia se trata y ten a mano el documento y su notificación. "
        "Este chat no confirma el vencimiento ni reemplaza la revisión del caso.",
        "",
    ),
    Tema(
        "humano",
        (("hablar con", 3), ("una persona", 3), ("ejecutivo", 3), ("humano", 4), ("llamar", 2), ("telefono", 2),
         ("whatsapp", 3), ("contacto", 2)),
        "Te paso con el equipo de Kickoff: escríbeles por WhatsApp y te responden en horario hábil.",
        "",
    ),
    Tema(
        "eres_bot",
        (("eres un bot", 5), ("eres bot", 5), ("eres real", 4), ("eres una persona", 5), ("eres humano", 5),
         ("robot", 3), ("inteligencia artificial", 4)),
        "Soy Kiko, el asistente con IA de Kickoff. En este chat responde una inteligencia artificial, y detrás está el equipo "
        "de Kickoff.",
        "",
    ),
)

_SALUDO = re.compile(r"\b(hola|holi|buenas|buenos dias|buenas tardes|buenas noches|wena|wenas|alo|hey|saludos)\b")

SALUDO = (
    "Hola, soy Kiko, el asistente con IA de Kickoff. Te puedo contar de precios, multas, F29 atrasados, "
    "anotaciones, deudas con Tesorería, si tu deuda prescribió, Mi IVA y la revisión gratis. ¿Qué te pasa?"
)

_COMPILADOS = [(t, [(re.compile(r"\b" + f), p) for f, p in t.palabras]) for t in TEMAS]
_POR_CLAVE = {t.clave: t for t in TEMAS}

# Estas intenciones no deben perder ante la suma de palabras de otro servicio.
# Los límites de palabra evitan confundir F290, «estafeta», etc. con una pregunta.
_TRAMITE_LEGAL = re.compile(
    r"\b(?:reclam[oa]\w*|recurso|apelar|apelacion|impugna\w*|citacion|notificacion|demanda)\b"
    r"|\bliquidacion\b.*\bsii\b|\bsii\b.*\bliquidacion\b"
)
_INMINENTE = re.compile(
    r"\b(?:hoy|manana|urgente|(?:\d+|pocas|dos|tres) horas|me quedan (?:\d+|pocos|dos|tres) dias)\b"
)
_IDENTIDAD = re.compile(
    r"\beres (?:un |una )?(?:bot|robot|humano|persona|sistema automatico|inteligencia artificial)\b"
    r"|\b(?:quien eres|con quien hablo)\b"
    r"|\bquien (?:responde|contesta|me responde|me contesta)(?:$| (?:aqui|en (?:este|el) chat)\b)"
    r"|\b(?:me contesta|me responde|estoy hablando con) (?:un |una )?(?:persona|bot|robot|humano|sistema automatico)\b"
)
_ACUSACION = re.compile(r"\b(?:estaf(?:a|as|an|aron|ador(?:a)?s?)|fraude)\b")
_GARANTIA = re.compile(r"\b(?:garantias?|garantiza\w*)\b")
_CONSUMO = re.compile(r"\b(?:tarjetas?|casas? comercial(?:es)?|bancos?|tiendas?|(?:credito|prestamo) de consumo)\b")
_DEUDA = re.compile(
    r"\b(?:deudas?|debo|prescri\w*|cobranza|cobrar\w*|atrasad[oa]s?|vencid[oa]s?|impag[oa]s?|moros\w*)\b"
    r"|\b(?:no pague|sin pagar)\b"
)
_CONSULTA_PROYECCION = re.compile(
    r"\b(?:proyeccion|estimacion|estimar|dia 28|como calculan|propuesta del sii)\b"
    r"|\bcuando (?:se|sabre|conocere|(?:puedo|podre) (?:ver|saber)) (?:cuanto |el |mi )*iva\b"
    r"|\bcuanto (?:iva|sera|voy a pagar|debo pagar|tengo que pagar|pagare)\b"
)


def _tema_prioritario(texto: str) -> Tema | None:
    # «Plazo» solo no identifica el F29. Si se lo nombra expresamente, conserva
    # su calendario, salvo que el mensaje describa un reclamo u otro trámite legal.
    plazo_generico = re.search(r"\bplazos?\b", texto) and not re.search(r"\bf29\b", texto)
    if _INMINENTE.search(texto) and (_TRAMITE_LEGAL.search(texto) or plazo_generico):
        return _POR_CLAVE["plazo_urgente"]
    if _IDENTIDAD.search(texto):
        return _POR_CLAVE["eres_bot"]
    if _ACUSACION.search(texto):
        return _POR_CLAVE["confianza"]
    if _GARANTIA.search(texto):
        return _POR_CLAVE["garantia"]
    if _CONSUMO.search(texto) and _DEUDA.search(texto):
        return _POR_CLAVE["deuda_consumo"]
    if (re.search(r"\biva\b", texto) and _CONSULTA_PROYECCION.search(texto)
            and not re.search(r"\biva incluido\b", texto)):
        return _POR_CLAVE["calculo_dia_28"]
    return None


def _sin_coincidencia() -> str:
    return (
        "Esa pregunta prefiero que la vea una persona del equipo de Kickoff, así no te digo nada a medias. "
        f"Escríbeles por WhatsApp y te ayudan: {_wa()}\n\n"
        "Si quieres, también te puedo contar de precios, multas, F29 atrasados, anotaciones, Tesorería, "
        "prescripción, Mi IVA o la revisión gratis."
    )


MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def proximo_vencimiento(hoy: date | None = None) -> str:
    """Próximo vencimiento del F29 para quien factura electrónicamente (misma regla que calculos.py)."""
    hoy = hoy or datetime.now(ZoneInfo("America/Santiago")).date()
    anterior = date(hoy.year - 1, 12, 1) if hoy.month == 1 else date(hoy.year, hoy.month - 1, 1)
    for periodo in (anterior, date(hoy.year, hoy.month, 1)):
        venc = calculos.vencimiento_f29(f"{periodo:%Y-%m}", True, config.FERIADOS)
        if venc >= hoy:
            return (f"Por ejemplo, el F29 de {MESES[periodo.month - 1]} vence el {DIAS[venc.weekday()]} "
                    f"{venc.day} de {MESES[venc.month - 1]} si facturas electrónicamente.")
    return ""


def _puntaje(texto: str) -> list[tuple[int, int, Tema]]:
    puntajes = []
    for orden, (tema, patrones) in enumerate(_COMPILADOS):
        p = sum(peso for rx, peso in patrones if rx.search(texto))
        if p:
            puntajes.append((p, -orden, tema))
    return sorted(puntajes, key=lambda x: (x[0], x[1]), reverse=True)


def buscar(texto: str) -> Resultado | None:
    """Intención prioritaria o tema con mayor puntaje; None si no se reconoce."""
    n = re.sub(r"\b(?:f ?29|formulario 29)\b", "f29", normalizar(texto))
    if not n:
        return None
    tema = _tema_prioritario(n)
    if tema is None:
        candidatos = _puntaje(n)
        if not candidatos or candidatos[0][0] < UMBRAL:
            return None
        tema = candidatos[0][2]
    plantilla = tema.respuesta
    if tema.respuesta_preparacion:
        from app.miva.verificacion_sms import conexion_sii_lista  # se lee en cada respuesta, como la portada

        if not conexion_sii_lista():
            plantilla = tema.respuesta_preparacion
    cuerpo = plantilla.format(revision=_url("/revision-gratis"), prescripcion=_url("/revision-gratis"),  # 03-12-2026: sin #prescripcion
                              proximo=proximo_vencimiento() if "{proximo}" in plantilla else "", **VALORES)
    return Resultado(tema.clave, cuerpo, _url(tema.ruta) if tema.ruta else _wa())


def responder(texto: str) -> str:
    """Respuesta local completa: texto + link a la página + salida al equipo humano."""
    r = buscar(texto)
    if r is None:
        if _SALUDO.search(normalizar(texto)):
            return SALUDO
        return _sin_coincidencia()
    if r.tema == "humano":
        return f"{r.texto} {r.link}"
    partes = [r.texto]
    if r.link != _wa():
        partes.append(f"Más información aquí: {r.link}")
    partes.append(f"Si quieres que una persona del equipo vea tu caso, escríbele por WhatsApp: {_wa()}")
    return "\n\n".join(partes)
