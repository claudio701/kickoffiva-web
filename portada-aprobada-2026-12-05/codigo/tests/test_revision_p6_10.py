"""Hallazgo 10: sin IA, cualquier pregunta con «firma» o «firmar» recibe «La petición … está cerrada».

El tema `peticion_cerrada` de kiko/respaldo.py heredó las palabras genéricas del tema `firma` (firma 3, firmar 4,
sobre un umbral de 2). Quien pregunta por la firma electrónica o si tiene que firmar algo para el Mandatario
Digital (el paso que el propio sitio pide) recibe el aviso de una campaña cerrada.

Integración final (21-11-2026): copiada de /home/claude/rev/f-p6/ENTREGA/pruebas/test_hallazgo_10.py; con la corrección 10 aplicada, pasa.

24-11-2026: la petición volvió como algo voluntario y el tema del respaldo se llama `peticion` (explica la petición y
da /firma). La corrección sigue valiendo: esas preguntas no pueden recibir la respuesta de la petición."""

import pytest

from kiko import respaldo


@pytest.mark.parametrize("pregunta", [
    "¿tengo que firmar algo para el Mandatario Digital?",
    "¿cómo saco mi firma electrónica?",
    "necesito firma electrónica avanzada para el SII",
    "firma digital para emitir facturas",
])
def test_firma_en_otro_sentido_no_recibe_el_aviso_de_la_peticion(pregunta):
    assert "peticion" in {t.clave for t in respaldo.TEMAS}  # el tema existe con ese nombre: la comparación de abajo vale
    r = respaldo.buscar(pregunta)
    assert r is None or r.tema != "peticion", (pregunta, r.texto[:80])
    assert "/firma" not in respaldo.responder(pregunta) and "No más abusos" not in respaldo.responder(pregunta)
