"""Hallazgo 3: el asistente registra un consentimiento de recordatorios por WhatsApp a nombre de un tercero.

`registrar_lead` toma el teléfono que le pasa el modelo y, si `acepta_recordatorios_whatsapp` es «si», agrega a
`consentimientos` (tabla de prueba legal, solo agregar) una fila «otorgado» con la huella de ESE teléfono. Basta
con que la persona (o un texto inyectado) diga «el número de mi socio es +56 9 9999 8888 y acepta». En WhatsApp el
único teléfono comprobado es el del remitente (ctx.usuario); en la web no hay ninguno comprobado.

Integración final (21-11-2026): copiada de /home/claude/rev/f-p6/ENTREGA/pruebas/test_hallazgo_3.py; con la corrección 3 aplicada, pasa."""

import json

from sqlalchemy import select

from app.cifrado import cifrador
from app.db import sesion
from app.modelos import Consentimiento
from kiko.herramientas import Contexto, crear_herramientas

TERCERO = "56999998888"


def _consentimientos_de(telefono):
    with sesion() as s:
        return list(s.scalars(select(Consentimiento).where(
            Consentimiento.titular_hash == cifrador().indice(telefono, "telefono"),
            Consentimiento.tipo == "recordatorios_whatsapp")))


def _lead(canal, usuario, telefono):
    h = {t.name: t for t in crear_herramientas(Contexto(canal, usuario, "Ana"))}
    return json.loads(h["registrar_lead"].call({
        "nombre": "Ana", "interes": "otro", "resumen": "Quiere cotizar.", "telefono": telefono,
        "acepta_recordatorios_whatsapp": "si"}))


def test_whatsapp_no_registra_consentimiento_para_un_telefono_que_no_es_el_del_remitente():
    antes = len(_consentimientos_de(TERCERO))
    r = _lead("whatsapp", "56911112222", f"+56 9 {TERCERO[3:7]} {TERCERO[7:]}")
    assert r["registrado"]
    assert len(_consentimientos_de(TERCERO)) == antes, "quedó un consentimiento «otorgado» a nombre del tercero"


def test_web_no_registra_consentimiento_para_un_telefono_sin_comprobar():
    tercero = "56977776666"
    antes = len(_consentimientos_de(tercero))
    _lead("web", "sesion-web-hallazgo3-0001", tercero)
    assert len(_consentimientos_de(tercero)) == antes, "quedó un consentimiento «otorgado» para un teléfono no comprobado"
