"""Hallazgo 9: el asistente sigue afirmando dos frases que la portada retiró (tests/test_sitio.py:57-58 las prohíbe).

prompts/kiko_system.md:50 «Se logra en el 99% de los casos» y :56 «el SII redujo los requisitos de verificación…».
kiko/respaldo.py dice que el asistente no agrega promesas que no estén publicadas en el sitio; el prompt sí las
agrega. P6 lo dejó anotado en «Para mirar», pero el archivo es suyo.

Integración final (21-11-2026): copiada de /home/claude/rev/f-p6/ENTREGA/pruebas/test_hallazgo_9.py; con la corrección 9 aplicada, pasa."""

from kiko import conocimiento


def test_el_prompt_no_dice_lo_que_la_portada_retiro():
    p = conocimiento.prompt_sistema()
    for retirada in ("99%", "redujo los requisitos"):
        assert retirada not in p, retirada
