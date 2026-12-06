"""Configuración de Kiko: toma los valores de la configuración central (app.config)."""

from __future__ import annotations

from app.config import RAIZ, config as _c

PROVEEDOR = _c.kiko_proveedor
VERTEX_PROYECTO = _c.vertex_proyecto
VERTEX_REGION = _c.vertex_region
MODELO = _c.kiko_modelo
ESFUERZO = _c.kiko_esfuerzo
IA_ACTIVA = _c.kiko_ia_activa  # False = el chat va directo al respaldo local (kiko/respaldo.py), sin llamar a la IA
HORAS_SESION = _c.kiko_horas_sesion
WHATSAPP_HUMANO = _c.whatsapp_humano
URL_NOTIFICACION = _c.kiko_url_notificacion
SITIO = _c.sitio  # para los links del respaldo local

WA_TOKEN = _c.wa_token
WA_PHONE_NUMBER_ID = _c.wa_phone_number_id
WA_APP_SECRET = _c.wa_app_secret
WA_VERIFY_TOKEN = _c.wa_verify_token
WA_API_VERSION = _c.wa_api_version

FERIADOS = set(_c.feriados)

__all__ = ["RAIZ", "MODELO", "IA_ACTIVA", "ESFUERZO", "HORAS_SESION", "WHATSAPP_HUMANO", "URL_NOTIFICACION", "WA_TOKEN",
           "WA_PHONE_NUMBER_ID", "WA_APP_SECRET", "WA_VERIFY_TOKEN", "WA_API_VERSION", "FERIADOS"]
