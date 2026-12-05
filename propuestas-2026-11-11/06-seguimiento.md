# Seguimiento después de firmar o registrarse

## Lo que hoy se pide (firma.html)
Nombre, RUT, región, correo. **No hay teléfono**, así que hoy solo se puede escribir por correo. Casillas: adhesión (obligatoria), privacidad (obligatoria), "revisar mi caso" (opcional) y "noticias" (opcional). Ya existe en el código un consentimiento "recordatorios_whatsapp", pero no está en el formulario de firma. Esos textos están en `app/consentimientos.py`.

## Secuencia: 5 mensajes en 30 días
Regla: solo se envía si la firma está confirmada. Los mensajes 2 a 5 solo van a quien marcó "noticias" o "revisar caso" (ver consentimiento). Cada correo lleva link de baja.

**1. Día 0, correo (transaccional: confirmar la firma)**
Asunto: Confirma tu firma en un clic
- Gracias por sumarte a «No más abusos». Tu firma cuenta cuando la confirmas.
- Confirma aquí y comparte con otro dueño de pyme.

**2. Día 2, correo (calculadora)**
Asunto: ¿Cuánto IVA te toca este mes?
- Prueba la calculadora: mueve tres barras y ves el monto, con la ley en la mano.
- Toma un minuto y no pide clave del SII.

**3. Día 7, correo (cuenta gratis)**
Asunto: Guarda tu IVA mes a mes, gratis
- Crea tu cuenta gratis y ve tu IVA del mes sin planillas.
- Es el mismo camino "Saber mi IVA" de la página de inicio.

**4. Día 14, correo (problema puntual)**
Asunto: ¿Tienes una anotación, multa o F29 atrasado?
- Si te pasa algo así, cuéntanos cuál. Hay servicios puntuales: rebaja de multa $189.000, F29 $129.000, convenio Tesorería $249.000, levantamiento de anotación desde $500.000.
- Si no tienes recursos, postula a uno de los 5 casos gratis del mes.

**5. Día 30, correo (y WhatsApp solo si hay consentimiento)**
Asunto: Un mes después: así va la campaña
- Contador real de firmas (hoy es 0; no afirmar avance que no exista).
- Recordatorio de calculadora, cuenta y servicio puntual, con un solo botón.

## Consentimiento a pedir en el formulario
1. **Casilla propia, no premarcada, para correos de seguimiento y ofertas** (hoy "noticias" solo habla de "noticias de la campaña"). Texto sugerido: "Quiero recibir por correo avisos de la calculadora, mi cuenta y servicios de Kickoff. Puedo darme de baja cuando quiera."
2. **Teléfono opcional + casilla separada de WhatsApp**, reutilizando el texto ya existente "recordatorios_whatsapp". Sin esa casilla, no escribir por WhatsApp.
3. Guardar por cada casilla texto, versión y fecha (el sistema ya lo hace) y un link de baja en cada correo.
4. El mensaje 1 es de servicio (confirmar la firma) y no depende de la casilla de noticias. Los demás sí.

## Normas: lo que sé y lo que no
- Debe aplicarse la Ley 19.628 sobre protección de la vida privada. Sé que existe y que exige consentimiento informado para tratar datos. **No estoy seguro** de los artículos exactos ni del alcance de la reforma de datos personales (Ley 21.719) y de cuándo entra en vigencia: no cito números.
- La Ley 19.496 (protección al consumidor) tiene reglas sobre publicidad y comunicaciones comerciales. **No estoy seguro** del artículo ni de la regla exacta sobre baja de listas: no lo afirmo.
- Todo esto debe validarlo un abogado antes de lanzar. Además, el texto actual de privacidad no fue revisado por mí.

## Qué NO tocar
Casillas y textos actuales de adhesión y privacidad; el aviso de que firmar es gratis; las cifras de precios publicadas.

## Dudas para el dueño
1. ¿Quiere pedir teléfono en la firma, aunque baje un poco la conversión?
2. ¿Quién envía los correos hoy (hay herramienta de envío con baja automática)?
3. ¿Puede un abogado confirmar el texto de consentimiento antes de usarlo?
