# Campaña de las 50.000 firmas: propuesta para la portada

Fuentes: `templates\inicio.html`, `templates\firma.html`, y `campana\invitacion\` (archivos .md). Cartas y `agrupaciones\` no leídas.

## (a) Cambios por impacto

1. **Bloque en inicio.html, sección `#campana`.** Título: «Juntemos 50.000 firmas: nunca más solo frente al SII». Texto: «Firma la petición “No más abusos” para que el SII respete los derechos que la ley ya te reconoce (Código Tributario, art. 8º bis). Firmar es gratis, toma un minuto y cuenta solo cuando confirmas tu correo.»

2. **Contador con cero (`campana-contador`, y `aside` en firma.html).** Con 0 firmas mostrar «0 de 50.000 firmas confirmadas» y «Sé la primera persona en firmar». Ocultar «Hoy: +0» y la barra vacía. Mostrar «Hoy +N» solo si N es mayor que 0. Nunca redondear hacia arriba.

3. **Metas intermedias.** Mostrar solo la siguiente: 100, 500, 1.000, 5.000, 10.000, 25.000, 50.000. Anunciar cada una con el número real. Lo que pasa en cada hito lo decide el equipo; hoy sin respaldo.

4. **Qué recibe quien firma (firma.html, bajo el botón).** Texto respaldado hoy: «Te escribimos para confirmar tu firma. Después te avisamos cuando la petición avance. Puedes pedir una revisión tributaria gratis, firmes o no.» No publicar nombres de firmantes sin consentimiento; sí conteo por región, con cifras reales.

5. **Invitar por WhatsApp (`#share-wa`).** La variable `compartir` no está en los archivos leídos; revisarla. Texto sugerido: «Firmé “No más abusos”, la petición para que el SII respete los derechos del contribuyente. Es gratis y toma un minuto: https://www.kickoffiva.cl/firma. La impulsa Consultora Kickoff, empresa privada.» La última frase evita ocultar quién la promueve.

6. **Frase de fuerza.** «Una pyme sola no se escucha. 50.000 sí.» pasa a «Con más firmas, la petición pesa más. No garantizamos respuesta.»

## Promesas riesgosas del texto actual

- **«llevaremos la voz… al SII, al Ministerio de Hacienda y al Congreso»** y **«en nombre de todos los que firmaron»** (inicio y firma). No hay respaldo de cómo ni a quién se entrega la petición, y firma.html dice «Firmar no es un poder». Reemplazar por: «Entregaremos la petición con las firmas confirmadas a [destinatario por definir] y publicaremos lo que responda.» Sin respaldo hasta definir destinatario.
- **«Ahora el pueblo tendrá voz. Y será escuchado.»** Garantiza respuesta. Alternativa: «Queremos que la voz de las pymes se escuche», la misma que el dueño ya tiene como opción en LISTO-PARA-ENVIAR.md.
- **«frenar los abusos»**, **«Ni un chileno más pasado a llevar»**. Resultado no garantizado. Usar «pedir que se cumplan los derechos».
- **«Ya tienes quien te defienda»** (5 casos gratis al mes). Sugiere cobertura total. Usar: «Cada mes elegimos 5 casos sin costo para personas sin recursos. No garantizamos aceptación.» Falta confirmar criterios.
- **«Tus datos se guardan cifrados»**, **«Tu correo nunca se publica»**: sin respaldo en lo leído; confirmar con firmas-api.
- **«recibir orientación es gratis. Siempre.»** Usar «Firmar es gratis».
- **Cita de art. 19 N° 2** («Ni la ley ni autoridad alguna podrán…»): no parece el texto literal. Verificar en bcn.cl.
- **Cifras.** La página usa INE 2025 (1.207.333 empresas); el brief, SII preliminar (1.287.363 mipymes). Elegir una fuente.

## Qué NO tocar

- Colores, tipografía y estructura publicada.
- Consentimientos del formulario y el aviso de empresa privada (no es el SII ni DEDECON).
- La lógica que muestra solo números reales.

## (c) Dudas para el dueño

1. ¿Quién recibe la petición y cuándo? Sin eso no podemos decir «entregaremos».
2. ¿Qué se compromete el equipo al llegar a 100, 1.000 y 50.000 firmas?
3. ¿Se mantiene «Ahora el pueblo tendrá voz», o se usa «Queremos que la voz de las pymes se escuche»?
