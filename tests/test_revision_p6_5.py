"""Hallazgo 5: el navegador elegía que el consentimiento nuevo de la revisión gratis dijera origen «firma».

El encargo de P6 pide guardar el origen de la revisión gratis «como `web`, nunca texto del navegador». El navegador
elegía entre dos valores: si mandaba exactamente "firma", la tabla de prueba legal (solo agregar) registraba como venido
de la petición un consentimiento que llegó por el formulario de la revisión gratis: una procedencia falsa e
incorregible. Los consentimientos de la petición los registra solo app/rutas/firmas.py, con su propio origen «firma».

Integración final (21-11-2026): copiada de /home/claude/rev/f-p6/ENTREGA/pruebas/test_hallazgo_5.py; con la corrección 5 aplicada, pasa."""

from sqlalchemy import select

from app.cifrado import cifrador
from app.db import sesion
from app.modelos import Consentimiento
from app.rutas import revision as rv

BUENA = {"nombre": "Rosa Díaz", "rut": "11.111.111-1", "email": "hallazgo5@example.com", "telefono": "+56 9 1234 5678",
         "que_pasa": "Me llegó una multa", "mandato": False, "acepta": True}


def test_consentimiento_nuevo_de_la_revision_nunca_dice_firma(cliente):
    rv._limite._marcas.clear()
    r = cliente.post("/api/revision", json={**BUENA, "origen": "firma"})
    assert r.status_code == 201, r.text
    with sesion() as s:
        (c,) = s.scalars(select(Consentimiento).where(
            Consentimiento.titular_hash == cifrador().indice(BUENA["email"], "email")))
    assert c.origen == "web", f"origen guardado: {c.origen!r}"
