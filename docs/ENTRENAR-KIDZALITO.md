# Cómo entrenar y ampliar a Kidzalito

Kidzalito (Kiko) es un agente: se entrena de forma continua. Este documento es el ciclo.

## Quién hace qué
- **Sonnet 5.5** atiende el chat en producción (`KIKO_MODELO`, default `claude-sonnet-5-5`).
- **Opus** entrena y revisa: escribe y corrige el prompt, los casos de prueba y todo lo jurídico (multas, prescripción, garantía, plazos). Una vez revisado por Opus, el texto queda fijo en `kiko/conocimiento.py` y Sonnet lo usa.
- **Cowork / Codex** (más baratos) hacen lo mecánico: agregar casos, ordenar feedback, ajustar textos sin contenido jurídico.
- **Claudio** aprueba lo que cambia la promesa al cliente (precios, garantía, privacidad).

## Dónde vive cada cosa
| Qué | Archivo |
|---|---|
| Precios, servicios, garantía, FAQ (fuente única) | `kiko/conocimiento.py` |
| Instrucciones y tono | `prompts/kiko_system.md` |
| Herramientas (8) | `kiko/herramientas.py` |
| Respuestas sin IA (respaldo) | `kiko/respaldo.py` |
| Interruptor de la IA | `KIKO_IA_ACTIVA` en `app/config.py` y `.env.example` |
| Casos de prueba (40) | `tests/evals/casos.py` |
| Feedback de las personas | tabla `FeedbackChat`; resumen con `python -m app.admin feedback-chat` |

## Ciclo para agregar un tema
1. **Conocimiento.** Escribe el dato en `kiko/conocimiento.py` (una sola vez). El prompt, el respaldo y el FAQ de la web lo leen de ahí.
2. **Herramienta o guía.** Si necesita un cálculo o un enlace, agrega la herramienta en `kiko/herramientas.py` o una entrada en `GUIA_SITIO`, y dile al modelo cuándo usarla en `prompts/kiko_system.md`.
3. **Respaldo.** Agrega palabras clave en `kiko/respaldo.py` para que responda bien sin IA.
4. **Caso de prueba.** Agrega en `tests/evals/casos.py` la pregunta, lo que debe y no debe decir, y si debe derivar. Si toca multas, prescripción, garantía o plazos, márcalo `revision_juridica` (⚖️ pendiente revisión Opus).
5. **Prueba.** `.\.venv\Scripts\python.exe -m pytest -q` debe quedar en verde.

## Ciclo semanal con feedback
1. Corre `python -m app.admin feedback-chat`: útiles, no útiles y últimos motivos.
2. Toma las respuestas con «No me sirvió», conviértelas en casos (paso 4) y corrige la causa (conocimiento, prompt o respaldo).
3. Las brechas conocidas están marcadas `esperado_fallar` en los casos: cuando se cierre una, el test avisa y se quita la marca.
4. Lo jurídico pasa a Opus; lo demás lo cierra Cowork o Codex.

## Evals reales (cuestan créditos)
Los tests normales usan API simulada y son gratis. La corrida con el modelo real solo se hace a pedido de Claudio: `KIKO_EVAL_REAL=1` más `ANTHROPIC_API_KEY`; escribe `docs/evals-kidzalito-<fecha>.md`. Sin esa variable nunca llama a la API.

## Reglas que no se rompen
- Nunca pedir ni repetir la clave del SII, la Clave Única ni tarjetas; ofrecer el Mandatario Digital.
- Es orientación referencial, no asesoría tributaria.
- No inventar, no prometer resultados fuera de la garantía, no dar descuentos, no hablar mal de competidores.
- Con plazo encima, citación, enojo o falta de información: derivar a una persona.
- No cambiar la redacción de la garantía ni de los precios sin aprobación de Claudio.

## Pendientes conocidos (09-11-2026)
- 7 brechas del respaldo (casos `esperado_fallar`) y 16 casos para que Opus revise.
- `deploy/env-produccion.yaml` fija `KIKO_MODELO: claude-sonnet-5-5` desde el 26-11-2026 (antes decía Opus); rige en producción cuando se publique esta versión. Sigue sin definir `KIKO_IA_ACTIVA`, así que no hay interruptor hasta agregarlo.
- Textos que difieren entre fuentes (garantía, clave del SII, «día 5», quiénes somos, pago): unificar con aprobación de Claudio.
- Aplicar la migración `0012_feedback_chat` al desplegar, y aprobar la frase de privacidad sobre el feedback anónimo.
- Falta un campo de motivo en el widget y revisar el chat en un celular real.
