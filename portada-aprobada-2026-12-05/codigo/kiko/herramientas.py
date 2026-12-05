"""Herramientas que Kiko puede usar. Se crean por conversación para que los
registros lleven el canal y el contacto sin que el modelo tenga que repetirlos."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import quote

from datetime import date, datetime
from zoneinfo import ZoneInfo

from anthropic import beta_tool

from app import consentimientos
from app.cifrado import cifrador
from app.db import sesion
from app.prescripcion import calculo as presc  # solo lectura: se importa y se llama, no se modifica

from . import calculos, config, conocimiento, registro

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")
OMITIDA = "[clave omitida]"
ORIGEN_REVISION = "revision-gratis"
# 03-12-2026 (decisión del dueño): sin Mandatario Digital; la clave la ingresa la persona dentro de su cuenta de Mi IVA
AVISO_CLAVE = ("La persona escribió algo que parece una clave y se omitió del registro. No la repitas: dile que no la "
               "comparta por chat, que la cambie en sii.cl y explícale que, si quiere la revisión con sus datos del SII, "
               "la ingresa ella misma en su cuenta de Mi IVA después de un código; nunca se la pasa a nadie, ni a nosotros.")

# «mi clave es X», «clave: X», «contraseña = X» (con separador: se omite lo que sigue) o «clave X1234» (sin separador:
# solo si lo que sigue lleva un dígito, para no tapar frases como «no te doy mi clave por chat»). Entre la palabra y
# el separador caben hasta 5 palabras («mi clave para el SII es X», «clave sii de 12.345.678-5: X»), y «es la
# siguiente:» cuenta como separador.
_PALABRA = (r"clave(?:\s+(?:tributaria|del\s+sii|sii|[uú]nica))?|contrase[ñn]a(?:\s+(?:tributaria|del\s+sii|sii))?"
            r"|password|pass|pwd")
_ENTRE = r"(?:\s+[^\s:=,;!?]*[^\s:=,.;!?]){0,5}?"
_SEPARADOR = r"\s+es\b(?:\s+(?:la|el)(?:\s+siguiente)?)?\s*:?\s*|\s*(?:[:=]|->|→|–|—|-)\s*(?:es\s+)?"
_CLAVE = re.compile(rf"(?i)\b({_PALABRA})(?:({_ENTRE})({_SEPARADOR})(\S+)|(\s+)(\S*\d\S*))")
# Mensaje que anuncia la clave sin escribirla («te paso mi clave del sii es»): la clave puede venir sola en el siguiente
_ANUNCIO = re.compile(rf"(?i)\b(?:{_PALABRA}){_ENTRE}(?:\s+es|\s*[:=])?\s*$")


def sin_claves(texto: str) -> tuple[str, bool]:
    """Quita de un texto libre lo que parezca una clave (la persona la escribió por error). Devuelve (texto, hubo)."""
    hubo = False

    def _tapar(m: re.Match) -> str:
        nonlocal hubo
        hubo = True
        if m.group(4) is not None:
            return f"{m.group(1)}{m.group(2)}{m.group(3)}{OMITIDA}"
        return f"{m.group(1)}{m.group(5)}{OMITIDA}"

    return _CLAVE.sub(_tapar, unicodedata.normalize("NFC", texto or "")), hubo


def clave_suelta(anterior: str, texto: str) -> bool:
    """¿`texto` es una clave sola, escrita justo después de un mensaje que la anunciaba sin escribirla?"""
    return bool(_ANUNCIO.search(unicodedata.normalize("NFC", anterior or ""))
                and re.fullmatch(r"(?=\S*\d)\S{4,64}", (texto or "").strip()))


def _hoy() -> date:
    return datetime.now(ZoneInfo("America/Santiago")).date()


def _fecha(valor: str, campo: str) -> date:
    try:
        return date.fromisoformat((valor or "").strip())
    except ValueError:
        raise ValueError(f"{campo} debe tener formato AAAA-MM-DD (por ejemplo 2022-03-15).") from None


def prescripcion_referencial(categoria: str, fecha_base: str, tipo_titulo: str = "ordinaria", base_multa: str = "anotacion",
                             sin_declaracion: bool = False, ultimo_pago: str = "", hoy: date | None = None) -> dict:
    """Llama al calculador de app/prescripcion (solo lectura) con los datos mínimos y arma la respuesta de Kiko.
    Levanta ValueError si falta o es inválido algún dato."""
    hoy = hoy or _hoy()
    base = _fecha(fecha_base, "fecha_base")
    if base > hoy:
        raise ValueError("fecha_base no puede ser futura.")
    pagos = [_fecha(ultimo_pago, "ultimo_pago")] if ultimo_pago else []
    if categoria == presc.TESORERIA:
        r = presc.calcular_tesoreria(presc.DeudaFiscal("", "Impuesto", base, sin_declaracion=sin_declaracion,
                                                      reconocimientos=pagos), hoy)
    elif categoria == presc.JPL:
        if base_multa not in ("anotacion", "infraccion", "sentencia"):
            raise ValueError("base_multa debe ser anotacion, infraccion o sentencia.")
        m = presc.MultaJPL("transito", base)
        if base_multa == "anotacion":
            m.fecha_anotacion = base
        elif base_multa == "sentencia":
            m.fecha_sentencia_firme = base
        r = presc.calcular_jpl(m, hoy)
    elif categoria == presc.CONSUMO:
        if tipo_titulo not in presc.TITULOS:
            raise ValueError(f"tipo_titulo debe ser uno de: {', '.join(presc.TITULOS)}.")
        r = presc.calcular_consumo(presc.DeudaConsumo(tipo_titulo, base, reconocimientos=pagos), hoy)
    elif categoria == presc.AUTOPISTA:
        r = presc.calcular_peaje(presc.DeudaPeaje(base, reconocimientos=pagos), hoy)
    else:
        raise ValueError("categoria debe ser tesoreria, jpl, consumo o autopista.")
    d = r.json()
    estados = {"prescrita": "Posiblemente prescrita", "no_prescrita": "Todavía no prescrita",
               "parcial": "Prescrita solo la acción ejecutiva", "en_juicio": "Hay juicio en curso: no se puede fechar"}
    return {
        "resultado": estados.get(d["estado"], d["estado"]),
        "fecha_termino_plazo": d["fechaPrescripcion"],
        "prescrita_desde": d["prescritaDesde"],
        "pasos": d["pasos"],
        "podria_cambiar_si": [c for c in d["causales"] if not c.startswith("✔")],
        "avisos": d["advertencias"],
        "normas": d["normas"],
        "revision": "Lo revisa un abogado de Kickoff antes de presentar cualquier escrito.",
        "advertencia": conocimiento.ADVERTENCIA_PRESCRIPCION,
        "enlace": f"{config.SITIO}{conocimiento.GUIA_SITIO['prescripcion']['ruta']}",
    }


@dataclass
class Contexto:
    canal: str  # "whatsapp" o "web"
    usuario: str  # teléfono en WhatsApp, id de sesión en la web
    nombre_perfil: str = ""


def crear_herramientas(ctx: Contexto) -> list:
    @beta_tool
    def estimar_costo_atraso(iva_mes: float, meses_atraso: int, situacion: str = "no_pague") -> str:
        """Estima la multa y el interés por el atraso de un F29, con la misma fórmula de la calculadora de kickoffiva.cl (art. 97 N° 2 y N° 11, art. 53 del Código Tributario). Resultado referencial, no asesoría tributaria.

        Args:
            iva_mes: IVA a pagar del mes atrasado, en pesos chilenos.
            meses_atraso: Meses de atraso de ese F29.
            situacion: no_pague si declaró pero no pagó; no_declare si no declaró.
        """
        try:
            r = calculos.estimar_costo_atraso(iva_mes, meses_atraso, situacion)
        except ValueError as e:
            return f"Error: {e}"
        return json.dumps(
            {
                "multa": f"{calculos.formatear_pesos(r['multa'])} ({r['multa_porcentaje']}% del impuesto)",
                "interes_estimado": calculos.formatear_pesos(r["interes"]),
                "total_por_atraso": calculos.formatear_pesos(r["total_por_atraso"]),
                "nota": (f"Estimación referencial con interés anual de {calculos.TASA_INTERES_ANUAL_REFERENCIAL:g}%; "
                         "no incluye reajuste IPC ni condonaciones y no constituye asesoría tributaria."),
            },
            ensure_ascii=False,
        )

    @beta_tool
    def calcular_vencimiento_f29(periodo: str, facturador_electronico: bool = True) -> str:
        """Calcula la fecha de vencimiento del F29 de un período tributario.

        Args:
            periodo: Mes del período en formato AAAA-MM, por ejemplo 2026-10 para las ventas de octubre de 2026.
            facturador_electronico: true si la empresa emite documentos electrónicos (vence el día 20); false si no (vence el día 12).
        """
        try:
            vence = calculos.vencimiento_f29(periodo, facturador_electronico, config.FERIADOS)
        except ValueError as e:
            return f"Error: {e}"
        return json.dumps(
            {
                "periodo": periodo,
                "vence": vence.isoformat(),
                "nota": "Si cae en fin de semana o feriado se corre al día hábil siguiente. Confirmar contra el calendario del SII.",
            },
            ensure_ascii=False,
        )

    @beta_tool
    def validar_rut(rut: str) -> str:
        """Valida el dígito verificador de un RUT chileno y lo devuelve normalizado.

        Args:
            rut: RUT tal como lo escribió la persona, con o sin puntos y guion.
        """
        normal = calculos.normalizar_rut(rut)
        return json.dumps({"valido": normal is not None, "rut": normal}, ensure_ascii=False)

    @beta_tool
    def registrar_lead(
        nombre: str,
        interes: str,
        resumen: str,
        acepta_recordatorios_whatsapp: str,
        empresa: str = "",
        rut_empresa: str = "",
        correo: str = "",
        telefono: str = "",
    ) -> str:
        """Registra a una persona interesada en contratar o cotizar, para que el equipo comercial la contacte.

        Args:
            nombre: Nombre de la persona.
            interes: Servicio de interés: plan_todo_evento, levantamiento_anotacion, rebaja_multa, regularizacion_f29, convenio_tesoreria u otro.
            resumen: Dos o tres frases con la situación de la empresa y lo que necesita.
            acepta_recordatorios_whatsapp: Respuesta de la persona sobre recibir recordatorios tributarios por WhatsApp: si, no o no_preguntado.
            empresa: Razón social o nombre de fantasía, si lo dio.
            rut_empresa: RUT de la empresa ya validado, si lo dio.
            correo: Correo de contacto, si lo dio.
            telefono: Teléfono de contacto, si lo dio. En WhatsApp se completa solo.
        """
        if acepta_recordatorios_whatsapp not in ("si", "no", "no_preguntado"):
            return "Error: acepta_recordatorios_whatsapp debe ser si, no o no_preguntado."
        if rut_empresa and not calculos.normalizar_rut(rut_empresa):
            return "Error: el RUT no es válido. Pide a la persona que lo revise."
        if ctx.canal == "whatsapp" and not telefono:
            telefono = ctx.usuario
        if not (correo or telefono):
            return "Error: falta un medio de contacto. Pide correo o teléfono."
        resumen, hubo_clave = sin_claves(resumen)
        id_ = registro.guardar(
            "lead",
            {
                "canal": ctx.canal,
                "usuario": ctx.usuario,
                "nombre": nombre,
                "empresa": empresa,
                "rut_empresa": calculos.normalizar_rut(rut_empresa) if rut_empresa else "",
                "correo": correo,
                "telefono": telefono,
                "interes": interes,
                "resumen": resumen,
                "acepta_recordatorios_whatsapp": acepta_recordatorios_whatsapp,
            },
        )
        # Prueba del consentimiento (o de su rechazo) para los recordatorios por WhatsApp: solo del número que escribe
        # por WhatsApp, el único comprobado. Un teléfono que dicta el modelo (de un tercero, o en la web) no se registra.
        if (ctx.canal == "whatsapp" and telefono and re.sub(r"\D", "", telefono) == re.sub(r"\D", "", ctx.usuario)
                and acepta_recordatorios_whatsapp in ("si", "no")):
            with sesion() as s:
                consentimientos.registrar(s, cifrador().indice(re.sub(r"\D", "", telefono), "telefono"),
                                          "recordatorios_whatsapp", acepta_recordatorios_whatsapp == "si", "kiko")
        respuesta = {"registrado": True, "id": id_}
        if hubo_clave:
            respuesta["aviso_clave"] = AVISO_CLAVE
        return json.dumps(respuesta, ensure_ascii=False)

    @beta_tool
    def pedir_revision_gratis(
        nombre: str,
        rut: str,
        correo: str,
        que_pasa: str,
        acepta_revision: str,
        telefono: str = "",
    ) -> str:
        """Deja lista la solicitud de revisión gratis de la situación tributaria (origen revision-gratis), igual que el formulario de kickoffiva.cl/revision-gratis. Úsala solo si la persona lo pide y primero lee y acepta este texto: «Pido que Consultora Kickoff (RUT 78.433.573-9) revise gratis mi situación tributaria con los datos que entrego y, si yo la otorgo, con el Mandatario Digital del SII, y que me contacte con el resultado. Puedo revocar el mandato cuando quiera.» Nunca pidas ni uses la clave del SII.

        Args:
            nombre: Nombre de la persona (solo letras).
            rut: RUT de la persona o de su empresa.
            correo: Correo de contacto.
            que_pasa: Dos o tres frases con lo que le pasa con el SII. Sin claves.
            acepta_revision: si únicamente cuando la persona aceptó expresamente el texto de autorización; no en otro caso.
            telefono: Teléfono de contacto, si lo dio. En WhatsApp se completa solo.
        """
        if acepta_revision != "si":
            return ("Error: sin la autorización expresa de la persona no se registra la solicitud. Léele el texto "
                    "de autorización y pregúntale si lo acepta; mientras tanto, mándala al formulario "
                    f"{config.SITIO}{conocimiento.GUIA_SITIO['revision_gratis']['ruta']}")
        nombre = re.sub(r"\s+", " ", nombre).strip()
        correo = correo.strip().lower()
        if len(nombre) < 2 or re.search(r"\d", nombre):
            return "Error: el nombre debe tener solo letras. Pídeselo de nuevo."
        rut_n = calculos.normalizar_rut(rut)
        if not rut_n:
            return "Error: el RUT no es válido. Pide a la persona que lo revise."
        if not EMAIL_RE.match(correo):
            return "Error: el correo no es válido. Pide a la persona que lo revise."
        if ctx.canal == "whatsapp" and not telefono:
            telefono = ctx.usuario
        telefono = re.sub(r"[^\d+]", "", telefono)
        que_pasa, hubo_clave = sin_claves(que_pasa.strip())
        with sesion() as s:  # primero la prueba de la autorización: nunca queda un caso guardado sin ella
            consentimientos.registrar(s, cifrador().indice(correo, "email"), "revision_gratis", True, ORIGEN_REVISION)
        id_ = registro.guardar(
            "lead",
            {
                "canal": ctx.canal,
                "usuario": ctx.usuario,
                "nombre": nombre,
                "rut": rut_n,
                "correo": correo,
                "telefono": telefono,
                "interes": "revision_tributaria",
                "resumen": que_pasa,
                "mandato_digital": False,
                "origen": ORIGEN_REVISION,
            },
        )
        respuesta = {"registrado": True, "id": id_, "origen": ORIGEN_REVISION,
                     "siguiente": "El equipo te contacta por correo con el resultado. Tu clave del SII no se la pasas a "
                                  "nadie de Kickoff: si quieres la revisión con tus compras y ventas, la ingresas tú en "
                                  "tu cuenta de Mi IVA, después de un código."}
        if hubo_clave:
            respuesta["aviso_clave"] = AVISO_CLAVE
        return json.dumps(respuesta, ensure_ascii=False)

    @beta_tool
    def calcular_prescripcion(categoria: str, fecha_base: str, tipo_titulo: str = "ordinaria", base_multa: str = "anotacion",
                              sin_declaracion: bool = False, ultimo_pago: str = "") -> str:
        """Calcula de forma referencial cuándo prescribe una deuda, con el mismo calculador de kickoffiva.cl/mi-iva (Código Tributario, Código Civil, Ley 18.287 y otras). Es orientación, no asesoría: siempre dilo y di que lo revisa un abogado de Kickoff. Pide solo los datos mínimos; no inventes fechas.

        Args:
            categoria: tesoreria (impuestos que cobra la Tesorería), jpl (multa de tránsito de Policía Local), consumo (banco, tarjeta, casa comercial, pagaré) o autopista (peaje o TAG impago).
            fecha_base: Fecha desde la que se cuenta el plazo, AAAA-MM-DD. Tesorería: el día en que debió pagarse el impuesto. jpl: la fecha indicada en base_multa. consumo: el vencimiento de la cuota impaga. autopista: el vencimiento de la boleta.
            tipo_titulo: Solo consumo: ejecutivo (pagaré ante notario, sentencia), pagare_letra (pagaré, letra o cheque), mercantil (tarjeta de casa comercial, crédito de consumo) u ordinaria (préstamo o cuenta impaga).
            base_multa: Solo jpl: a qué corresponde fecha_base: anotacion (anotación en el Registro de Multas, la más común), infraccion o sentencia (sentencia firme).
            sin_declaracion: Solo tesoreria: true si el impuesto no se declaró (el plazo sube a 6 años).
            ultimo_pago: Fecha AAAA-MM-DD del último pago, abono, convenio o reconocimiento escrito de la deuda, si hubo; reinicia el plazo.
        """
        try:
            r = prescripcion_referencial(categoria, fecha_base, tipo_titulo, base_multa, sin_declaracion, ultimo_pago)
        except ValueError as e:
            return f"Error: {e}"
        return json.dumps(r, ensure_ascii=False)

    @beta_tool
    def guia_sitio(tema: str) -> str:
        """Entrega la página de kickoffiva.cl que corresponde, qué es y el paso siguiente. Úsala cuando la persona quiera crear su cuenta, ver sueldos o Previred, pedir la revisión gratis o revisar una prescripción por su cuenta, o cuando pregunte por la petición «No más abusos». No pide ningún dato.

        Args:
            tema: mi_iva (cuenta y cálculo del IVA), remuneraciones (sueldos y Previred), revision_gratis, prescripcion o firma (petición «No más abusos»: solo si la persona pregunta por ella o quiere firmar; firmar es voluntario).
        """
        g = conocimiento.GUIA_SITIO.get((tema or "").strip().lower())
        if g is None:
            return f"Error: tema debe ser uno de: {', '.join(conocimiento.GUIA_SITIO)}."
        que_es, paso, extra = g["que_es"], g["paso_siguiente"], {}
        if "que_es_preparacion" in g:  # mi_iva: cambia mientras ninguna vía para conectar la empresa con el SII funcione
            from app.miva.verificacion_sms import conexion_sii_lista  # se lee en cada llamada, como la portada

            if not conexion_sii_lista():
                que_es, paso = g["que_es_preparacion"], g["paso_siguiente_preparacion"]
                if ctx.canal == "web":  # «Escríbenos»: el WhatsApp del equipo, como en derivar_a_humano
                    texto = "Hola, quiero conectar mi empresa con el SII. ¿Me ayudan?"
                    extra["whatsapp_equipo"] = f"https://wa.me/{config.WHATSAPP_HUMANO}?text={quote(texto)}"
        return json.dumps(
            {
                "tema": tema.strip().lower(),
                "enlace": f"{config.SITIO}{g['ruta']}",
                "que_es": que_es,
                "paso_siguiente": paso.format(**conocimiento.VALORES),
                **extra,
            },
            ensure_ascii=False,
        )

    @beta_tool
    def derivar_a_humano(motivo: str, resumen: str, urgencia: str, nombre: str = "", contacto: str = "") -> str:
        """Deriva la conversación al equipo de Kickoff (contadores, tributaristas o abogados).

        Args:
            motivo: Categoría: multa, anotacion, fiscalizacion, f29_atrasado, convenio, juicio, cotizacion, reclamo, pide_humano u otro.
            resumen: Resumen completo para el especialista: situación, montos, fechas, documentos que mencionó y qué espera la persona.
            urgencia: alta si hay un plazo que vence hoy o mañana, una notificación o citación del SII o un juicio; media si vence esta semana; normal en otro caso.
            nombre: Nombre de la persona o empresa, si lo dio.
            contacto: Correo o teléfono, si lo dio. En WhatsApp se completa solo.
        """
        if urgencia not in ("alta", "media", "normal"):
            return "Error: urgencia debe ser alta, media o normal."
        if ctx.canal == "whatsapp" and not contacto:
            contacto = ctx.usuario
        resumen, hubo_clave = sin_claves(resumen)
        id_ = registro.guardar(
            "derivacion",
            {
                "canal": ctx.canal,
                "usuario": ctx.usuario,
                "nombre": nombre or ctx.nombre_perfil,
                "contacto": contacto,
                "motivo": motivo,
                "urgencia": urgencia,
                "resumen": resumen,
            },
        )
        respuesta = {"derivado": True, "id": id_, "plazo_respuesta": "24 horas hábiles"}
        if hubo_clave:
            respuesta["aviso_clave"] = AVISO_CLAVE
        if ctx.canal == "web":
            texto = f"Hola, vengo del chat de la web (caso {id_})."
            respuesta["link_whatsapp_equipo"] = f"https://wa.me/{config.WHATSAPP_HUMANO}?text={quote(texto)}"
        return json.dumps(respuesta, ensure_ascii=False)

    return [estimar_costo_atraso, calcular_vencimiento_f29, validar_rut, registrar_lead, pedir_revision_gratis,
            calcular_prescripcion, guia_sitio, derivar_a_humano]
