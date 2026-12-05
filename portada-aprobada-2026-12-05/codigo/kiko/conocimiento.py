"""Fuente única del conocimiento del Asistente de KickoffIVA (antes «Kidzalito»): precios, límites del plan, garantía y preguntas frecuentes.

La leen tres consumidores, para que un cambio se haga una sola vez:
- kiko/respaldo.py (respuestas sin IA): usa VALORES dentro de sus textos con str.format.
- app/rutas/paginas.py (FAQ de la portada): usa FAQ tal cual (y FAQ_PREPARACION mientras no haya conexión con el SII).
- prompts/kiko_system.md (la IA): se renderiza con Jinja usando VALORES (ver prompt_sistema()).

Los textos publicados (garantía, precios, FAQ) no se reescriben aquí: se movieron tal cual estaban. Hay frases
sobre el mismo hecho que difieren entre el FAQ, el respaldo y el prompt; no se armonizaron a propósito
(decisión de contenido pendiente), solo se centralizaron las cifras.
"""

from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, StrictUndefined

RAIZ = Path(__file__).resolve().parent.parent

# Precios publicados: finales, con IVA incluido.
PRECIOS = {
    "plan_todo_evento": "$500.000",  # al mes, sin permanencia
    "levantamiento_anotacion": "$500.000",  # desde; el precio exacto se cotiza según el caso
    "rebaja_multa": "$189.000",
    "regularizacion_f29": "$129.000",
    "convenio_tesoreria": "$249.000",
}

# Límites del Plan a Todo Evento
PLAN = {"ventas_uf_mes": "1.000", "trabajadores": 5}

# Garantía del levantamiento de anotaciones (cláusula 3 de los términos y del contrato)
GARANTIA = {"dias_habiles": 10, "porcentaje_fee": 50, "clausula": 3}

# Valores que usan respaldo.py (str.format) y el prompt (Jinja)
VALORES = {
    "precio_plan": PRECIOS["plan_todo_evento"],
    "precio_anotacion": PRECIOS["levantamiento_anotacion"],
    "precio_multa": PRECIOS["rebaja_multa"],
    "precio_f29": PRECIOS["regularizacion_f29"],
    "precio_convenio": PRECIOS["convenio_tesoreria"],
    "plan_uf": PLAN["ventas_uf_mes"],
    "plan_trabajadores": PLAN["trabajadores"],
    "garantia_dias": GARANTIA["dias_habiles"],
    "garantia_pct": GARANTIA["porcentaje_fee"],
    "garantia_clausula": GARANTIA["clausula"],
}

# Preguntas frecuentes de la portada (y del JSON-LD FAQPage). Texto publicado: no modificar sin aprobación.
# Aprobado por el dueño el 26-11-2026: «Con tu empresa conectada al SII,» al comienzo de la respuesta del día 28 (B1).
FAQ = [
    {"pregunta": "¿Cómo calculan mi IVA el día 28 si el SII aún no publica nada?",
     "respuesta": "Con tu empresa conectada al SII, el sistema lee tus documentos tributarios electrónicos todos los "
                  "días. El día 28 el cierre ya está procesado: solo se consolida. El SII publica su propuesta recién el "
                  "día 5 del mes siguiente; para entonces tú ya tienes tu número."},
    # 03-12-2026 (decisión del dueño, texto de cumplimiento): sin Mandatario Digital; la clave la ingresa la persona
    # en su cuenta de Mi IVA, nunca se la pasa a nadie del equipo
    {"pregunta": "¿Tengo que darles mi clave del SII?",
     "respuesta": "No: nunca se la pasas a nadie de nuestro equipo. Si quieres la revisión con tus compras y ventas "
                  "del SII, la ingresas tú, dentro de tu cuenta de Mi IVA y después de un código; nunca por chat, "
                  "WhatsApp ni correo. Se cifra en tu computador o celular antes de enviarse, se guarda cifrada en "
                  "nuestro sistema y nadie del equipo la ve. El sistema la usa solo para entrar a tu cuenta del SII y "
                  "traer tus compras y ventas. En «Mi SII» ves cuándo se usó, y la borras cuando quieras. Si prefieres "
                  "no ingresarla, escríbenos por WhatsApp y cotizamos sin ella."},
    {"pregunta": "¿Qué pasa si no levantan mi anotación en 10 días hábiles?",
     "respuesta": "Te devolvemos el 50% de lo que pagaste por el levantamiento (cláusula 3 de los términos y tu "
                  "contrato). Los 10 días hábiles se cuentan desde que recibimos todos tus antecedentes; si falta "
                  "alguno, el plazo no corre."},
    {"pregunta": "¿Los precios tienen IVA incluido?",
     "respuesta": "Sí, todos los precios publicados son finales, con IVA incluido. Te enviamos el link de pago y te "
                  "contamos el avance de tu caso por WhatsApp."},
    {"pregunta": "¿Esto reemplaza a mi contador?",
     "respuesta": "Con el Plan a Todo Evento, sí: incluye contabilidad completa, F29 y remuneraciones. Con un servicio "
                  "puntual, trabajamos junto a tu contador."},
    {"pregunta": "¿Ustedes son el SII o la Defensoría del Contribuyente?",
     "respuesta": "No. KickoffIVA es un servicio de la Consultora Kickoff (RUT 78.433.573-9). No somos parte del SII ni "
                  "de la Defensoría del Contribuyente (DEDECON), que es un servicio público y gratuito al que también "
                  "puedes acudir."},
    {"pregunta": "¿Me pueden prometer que gano?",
     "respuesta": "No. Nadie serio puede prometer el resultado de un reclamo: eso lo decide el SII o el tribunal. Lo "
                  "que sí comprometemos son los plazos, el trabajo y precios cerrados."},
]

# Respuestas de la portada mientras ninguna vía para conectar la empresa con el SII funcione
# (app.miva.verificacion_sms.conexion_sii_lista() da False). app/rutas/paginas.py las pone en lugar de la de FAQ, en lo
# que se ve y en el JSON-LD; con conexión vuelve sola la de FAQ. Aprobado por el dueño el 26-11-2026 (A4); texto
# reemplazado el 03-12-2026 (decisión del dueño: sin Mandatario Digital; texto de cumplimiento).
FAQ_PREPARACION = {
    "¿Tengo que darles mi clave del SII?":
        "No. Hoy no hay dónde ingresarla: la conexión con el SII está en preparación y no tiene fecha. Nadie de Kickoff "
        "te la pedirá por chat, WhatsApp ni correo.",
}

# Lo que dice el asistente si alguien pregunta por la petición «No más abusos» o quiere firmarla, y solo entonces: no
# la nombra por su cuenta. Firmar es voluntario (decisión del dueño, 24-11-2026). Es lo publicado en /firma; nunca se
# dice ni se estima cuántas firmas van (ese número no se publica).
PETICION = ("La petición «No más abusos» pide que se cumplan los derechos que la ley reconoce a los contribuyentes. "
            "Kickoff la presenta ante el SII, el Ministerio de Hacienda y el Congreso. Firmar es voluntario y gratis.")

# Guía del sitio para la herramienta guia_sitio: ruta, qué es y paso siguiente. Solo enlaces del propio sitio y
# texto ya publicado (no agrega precios ni promesas). Las rutas se unen con kiko.config.SITIO al usarlas.
GUIA_SITIO = {
    "mi_iva": {
        "ruta": "/mi-iva",
        # 03-12-2026 (decisión del dueño): sin Mandatario Digital; la clave la ingresa la persona dentro de su cuenta
        "que_es": "Mi IVA es el área de clientes: creas tu cuenta, te llega un código y, con otro código, ingresas tú tu "
                  "clave del SII dentro de tu cuenta (nunca se la pasas a nadie de Kickoff); el sistema trae tus compras "
                  "y ventas y calcula tu IVA del mes el día 28. Crear la cuenta es gratis para tu primera empresa.",
        "paso_siguiente": "Crea tu cuenta en el link: te llega un código y, con otro código, ingresas tú tu clave del SII "
                          "dentro de tu cuenta, cifrada. Nunca escribas la clave en este chat.",
        # mientras ninguna vía para conectar la empresa con el SII funcione (verificacion_sms.conexion_sii_lista())
        "que_es_preparacion": "Mi IVA es el área de clientes: ahí creas tu cuenta, gratis para tu primera empresa. La "
                              "conexión con el SII todavía está en preparación.",
        "paso_siguiente_preparacion": "Crea tu cuenta en el link. Escríbenos y te avisamos apenas puedas conectar tu "
                                      "empresa. Nunca escribas la clave en este chat.",
    },
    # 03-12-2026 (decisión del dueño): la herramienta de sueldos y la de deudas prescritas salieron de Mi IVA en la primera
    # versión; los dos temas apuntan a lo que sí existe (el plan y la revisión gratis)
    "remuneraciones": {
        "ruta": "/#precios",
        "que_es": "En esta primera versión el sitio no tiene una herramienta de sueldos ni de Previred. Las remuneraciones "
                  "de hasta {plan_trabajadores} trabajadores van incluidas en el Plan a Todo Evento ({precio_plan} al mes, "
                  "IVA incluido), junto con la contabilidad completa y el F29.",
        "paso_siguiente": "Mira el plan en el link: incluye las remuneraciones de hasta {plan_trabajadores} trabajadores. "
                          "Si te interesa, pregunta por él por WhatsApp.",
    },
    "revision_gratis": {
        "ruta": "/revision-gratis",
        "que_es": "Te revisamos gratis tu situación con el SII: deudas, multas, anotaciones y declaraciones atrasadas, "
                  "sin firmar nada y sin darnos tu clave.",
        "paso_siguiente": "Completa el formulario del link con tus datos de contacto. Si prefieres, puedo dejarte la "
                          "solicitud lista desde este chat, con tu autorización.",
    },
    "prescripcion": {
        "ruta": "/revision-gratis",
        "que_es": "En esta primera versión el sitio no tiene la herramienta para revisar por tu cuenta si una deuda ya "
                  "prescribió. Si tienes una deuda antigua, pide la revisión gratis y un abogado de Kickoff mira tu caso.",
        "paso_siguiente": "Completa el formulario del link con tus datos y cuenta de qué deuda se trata. Cada caso es "
                          "distinto, así que el resultado no se puede prometer.",
    },
    # Al final y solo a pedido: la petición es voluntaria (ver PETICION)
    "firma": {
        "ruta": "/firma",
        "que_es": PETICION + " Tus datos se guardan cifrados y tu correo nunca se publica.",
        "paso_siguiente": "Si quieres firmar, completa el formulario del link y confirma con el correo que te llega: la "
                          "firma cuenta solo cuando la confirmas. Firmes o no, te revisamos gratis tu situación con el SII.",
    },
}

# Advertencia que acompaña siempre a un cálculo de prescripción hecho por Kiko
ADVERTENCIA_PRESCRIPCION = (
    "Orientación referencial, no asesoría legal: la fecha depende de documentos que este asistente no ve (certificados, "
    "notificaciones, pagos) y de causales de interrupción. Lo revisa un abogado de Kickoff antes de presentar cualquier "
    "escrito, y el resultado final no se puede prometer."
)


# ---------- prompt del sistema ----------

_entorno = Environment(undefined=StrictUndefined, keep_trailing_newline=True, autoescape=False)


def prompt_sistema(ruta: Path | None = None) -> str:
    """prompts/kiko_system.md con las cifras de VALORES y `conexion_sii_lista` (¿se puede conectar hoy una empresa
    con el SII?). Falla al arrancar si la plantilla usa un valor inexistente."""
    from app.miva.verificacion_sms import conexion_sii_lista

    ruta = ruta or RAIZ / "prompts" / "kiko_system.md"
    return _entorno.from_string(ruta.read_text(encoding="utf-8")).render(**VALORES,
                                                                          conexion_sii_lista=conexion_sii_lista())
