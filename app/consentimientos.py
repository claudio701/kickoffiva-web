"""Textos de consentimiento versionados y registro de cada consentimiento (Ley 21.719).

Si cambias un texto, sube su versión: así queda probado qué texto exacto aceptó cada persona.
Los textos se muestran en los formularios desde aquí, nunca copiados a mano. Los de la petición «No más abusos»
(adhesion_peticion, privacidad, revisar_caso, noticias) son los del formulario de /firma (templates/firma.html):
firmar es voluntario y cada texto es la prueba de lo que aceptó la persona que firmó.

La tabla `consentimientos` va en claro y solo admite agregar filas. Por eso aquí no entra ningún texto libre:
`tipo` y `origen` salen de listas cerradas de este archivo, y la IP entra solo como huella con su propio contexto.
"""

from __future__ import annotations

import hashlib

from sqlalchemy.orm import Session

from .modelos import Consentimiento

TEXTOS: dict[str, tuple[str, str]] = {
    # tipo: (versión, texto)
    "adhesion_peticion": ("2026-11", "Adhiero a la petición «No más abusos» y autorizo a Consultora Kickoff a presentarla "
                                     "ante el SII, el Ministerio de Hacienda y el Congreso, incluyendo mi nombre y región "
                                     "entre los adherentes."),
    "privacidad": ("2026-11", "Acepto la política de privacidad. Mis datos se usan para esta petición y se guardan cifrados."),
    "revisar_caso": ("2026-11", "Además, quiero que Kickoff revise gratis mi situación con el SII y me contacte por correo."),
    "revision_gratis": ("2026-11-21", "Pido que Consultora Kickoff (RUT 78.433.573-9) revise gratis mi situación "
                                      "tributaria con los datos que entrego y, si yo la otorgo, con el Mandatario Digital "
                                      "del SII, y que me contacte con el resultado. Puedo revocar el mandato cuando quiera."),
    "noticias": ("2026-11", "Quiero recibir por correo noticias de la campaña. Puedo darme de baja cuando quiera."),
    "recordatorios_whatsapp": ("2026-11", "Acepto recibir recordatorios tributarios de KickoffIVA por WhatsApp."),
    "terminos_miva": ("2026-11-21", "Acepto los Términos de Servicio y la Política de Privacidad de KickoffIVA "
                                    "(Consultora Kickoff, RUT 78.433.573-9)."),
    "whatsapp_miva": ("2026-11-08", "Acepto recibir por WhatsApp mi IVA del mes y recordatorios tributarios de "
                                    "KickoffIVA al número que indiqué. Puedo darme de baja respondiendo BAJA."),
}


def texto(tipo: str) -> str:
    return TEXTOS[tipo][1]


# Formulario o canal donde se dio el consentimiento. Lista cerrada: la columna `origen` va en claro, así que nunca
# recibe un texto que venga del navegador ni de una conversación. Un origen nuevo se agrega aquí primero.
ORIGENES = frozenset({
    "firma",             # formulario de la petición «No más abusos» (/firma, app/rutas/firmas.py)
    "web",               # formulario de la revisión gratis
    "revision-gratis",   # revisión gratis pedida en el chat (kiko/herramientas.py)
    "kiko",              # recordatorios por WhatsApp aceptados o rechazados en el chat
    "registro", "registro_celular", "registro_correo",  # alta de la cuenta de Mi IVA (app/rutas/miva.py)
    "migracion",         # cuentas del sistema antiguo (deploy/migracion-antigua/migrar.py, sin pasar por registrar)
})

CONTEXTO_IP = "ip.consentimientos"  # propio de esta tabla: su huella de IP no calza con la de ninguna otra


def huella_ip(ip: str) -> str:
    """Huella de la IP para la columna `ip_hash` de esta tabla (HMAC con contexto propio)."""
    from .cifrado import cifrador  # import tardío: los textos se leen también sin llaves (armado del sitio estático)

    return cifrador().indice(ip, CONTEXTO_IP)


def registrar(s: Session, titular_hash: str, tipo: str, otorgado: bool, origen: str, ip_hash: str | None = None) -> None:
    """Agrega la prueba de un consentimiento (o de su rechazo). `tipo` es una clave de TEXTOS y `origen` una de
    ORIGENES; `ip_hash`, si se pasa, es `huella_ip(ip)`. Cualquier otro tipo u origen lanza un error y no guarda."""
    if origen not in ORIGENES:
        raise ValueError("Origen de consentimiento no admitido: debe ser uno de consentimientos.ORIGENES.")
    version, txt = TEXTOS[tipo]
    s.add(Consentimiento(
        titular_hash=titular_hash,
        tipo=tipo,
        otorgado=otorgado,
        version_texto=version,
        texto_hash=hashlib.sha256(txt.encode("utf-8")).hexdigest(),
        origen=origen,
        ip_hash=ip_hash,
    ))
