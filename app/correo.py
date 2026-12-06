"""Envío de correos transaccionales con Resend (requiere el dominio kickoffiva.cl verificado en Resend).

En los registros no queda nada del correo: ni destinatario, ni asunto, ni texto, ni la respuesta del proveedor
(que repite lo enviado). Solo el código de respuesta o el nombre del error. La única excepción es el modo de
desarrollo sin llave de correo, fuera de Cloud Run, que escribe el correo en la consola para poder probar.

Remitente por omisión: `config.remitente_avisos` (variable REMITENTE_AVISOS; por omisión «KickoffIVA
<avisos@kickoffiva.cl>», decisión del dueño del 21-11-2026). Con ese nombre salen los avisos de prescripción, las
cartas al acreedor y los correos de la petición «No más abusos» (app/prescripcion/tramite.py, app/rutas/abogado.py,
app/rutas/firmas.py). El código de acceso sale con
`config.remitente_acceso`. Quien necesite otro remitente lo pasa con `remitente=`.
"""

from __future__ import annotations

import logging

import httpx

from .config import config, en_cloud_run

log = logging.getLogger("kickoffiva.correo")


class CorreoNoEnviado(Exception):
    pass


def enviar(para: str, asunto: str, texto: str, remitente: str | None = None) -> None:
    if not config.resend_api_key:
        if config.produccion or en_cloud_run():
            raise CorreoNoEnviado("RESEND_API_KEY no configurada")
        # Solo en un computador de desarrollo: en Cloud Run esta línea iría al registro con el correo completo
        log.warning("[desarrollo] correo NO enviado a %s… asunto=%r\n%s", para[:3], asunto, texto)
        return
    try:
        r = httpx.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {config.resend_api_key}"},
            json={"from": remitente or config.remitente_avisos, "to": [para], "subject": asunto, "text": texto},
            timeout=10,
        )
    except httpx.HTTPError as e:
        raise CorreoNoEnviado(str(e)) from e  # error de conexión: no trae nada de lo enviado
    if r.is_error:
        log.error("Resend respondió %s", r.status_code)  # sin el cuerpo: repite destinatario y texto
        raise CorreoNoEnviado(f"Resend {r.status_code}")
