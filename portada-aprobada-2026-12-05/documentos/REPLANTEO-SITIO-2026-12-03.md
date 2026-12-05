# Replanteo de www.kickoffiva.cl (03-12-2026) · para que elijas

Pedido tuyo: replantear el sitio de nuevo, respetando los colores. No partimos de la última portada de Hallmark ni de la v4. Este documento trae el nuevo mapa del sitio (con el equipo de SEO), qué sale de la portada, y **tres planteamientos de portada** para que elijas uno. Los dibujos están en `replanteo\planteamientos-portada.html`.

Lo que se mantiene sí o sí: negro `#0A0A0A`, verde lima `#A8FF1A`, hueso `#F4F4F0`; Archivo Black en títulos e Inter en texto; el logo de la diana; todos los textos, precios, enlaces, formularios y funciones de hoy (con las correcciones del semáforo del brief, cuando las apruebes). Registro de marca: `_archivo\copias-de-trabajo\hallmark-sitio-2026-12-03\.hallmark\brand-spec.md`.

## 1. El problema del sitio de hoy, en una frase

Todo vive en la portada (11 bloques, unas 1.500 palabras, 12 pantallas) y casi nada tiene página propia: Google no sabe a qué página mandar a quien busca «multa SII cuánto es» o «F29 atrasado qué pasa», y la persona asustada tiene que bajar 12 pantallas para encontrar lo suyo.

## 2. Nuevo mapa del sitio (SEO)

Se mantienen las 11 URL que existen. Se agregan 8 con un trabajo claro. Cada página apunta a una consulta real de Google Chile (revisadas hoy: en multas y F29 ganan las FAQ del SII y blogs con calculadora; en prescripción de Tesorería no hay ninguna guía práctica, es una oportunidad; en Mandatario Digital domina el SII, no se compite, se enlaza).

| URL | Trabajo de la persona | Consulta que apunta | `<title>` |
|---|---|---|---|
| / | Revisar su caso gratis | diagnóstico SII gratis | KickoffIVA: revisa tu caso con el SII gratis |
| /revision-gratis | Hacer el diagnóstico y entender qué pasa después | diagnóstico SII gratis | Diagnóstico gratis de tu caso con el SII |
| /servicios/levantamiento-anotaciones/ | Levantar una anotación | anotación SII, levantar anotación negativa SII | Levantar anotación SII desde $500.000 |
| /servicios/rebaja-multas/ | Rebajar una multa | rebaja de multa SII | Rebaja de multa SII por $189.000 |
| /servicios/regularizacion-f29/ | Ponerse al día con el F29 | F29 atrasado qué pasa, no declaré F29 | Regularizar F29 atrasado por $129.000 |
| /servicios/convenio-tesoreria/ | Pagar en cuotas | convenio de pago Tesorería | Convenio de pago con Tesorería, $249.000 |
| **/precios/** (nueva) | Ver todos los precios juntos: puntuales, plan mensual, Mi IVA | cuánto cuesta contador pyme | Precios cerrados, con IVA incluido |
| **/calculadora-multa/** (nueva) | Calcular multa e interés del atraso | multa SII cuánto es | Calculadora de multa e interés del SII |
| **/equipo/** (nueva) | Saber quién revisa su caso | equipo KickoffIVA | El equipo: contadores, tributaristas y abogados |
| /mi-iva | Ver su IVA del mes, entrar a la app | app IVA pymes | Mi IVA: tu IVA del mes el día 28 |
| /guias/ (existe, sin publicar) | Encontrar la guía de su problema | guías SII pymes | Guías para pymes: SII, Tesorería y multas |
| **/guias/f29-atrasado/** (nueva) | Entender y regularizar el F29 | F29 atrasado qué pasa | F29 atrasado: qué pasa y cómo ponerte al día |
| **/guias/citacion-sii/** (nueva) | Responder una citación | citación SII qué hacer | Citación del SII: qué hacer y en qué plazo |
| **/guias/prescripcion-tesoreria/** (nueva) | Revisar si su deuda prescribió | deuda Tesorería prescripción | Prescripción de deudas en Tesorería |
| **/guias/prescripcion-tag/** (nueva) | Revisar multas de TAG y autopistas | multa TAG prescripción | Multas del TAG: cuándo prescriben |
| **/guias/timbraje-restringido/** (nueva) | Entender la restricción | timbraje restringido SII | Timbraje restringido: qué hacer |
| /curso | Enseñar finanzas a sus hijos | curso educación financiera niños | Curso gratis de finanzas para niños |
| /firma | Firmar la petición (solo desde menú y pie) | petición no más abusos | Petición «No más abusos» |
| /privacidad/, /terminos/ | Legal | — | — |

Sin publicar hasta tener material: /casos (casos reales con autorización). Con `noindex`: /firma/confirmar y el interior de Mi IVA.

**Datos estructurados:** Organization + WebSite en la portada; Service con precio en CLP en cada servicio y en /precios; BreadcrumbList en servicios, guías y calculadora; Article con autor real del equipo en cada guía; FAQPage en guías y servicios. Nada de SoftwareApplication en Mi IVA mientras la conexión con el SII no esté publicada.

**SEO técnico (13 puntos):** title y meta únicos; un H1 por página con la consulta; canonical; sitemap solo con lo indexable; noindex donde corresponde; portada de 1.500 a unas 400 palabras; imágenes WebP con medidas y `alt`; chat y analítica con `defer`; enlazado servicio → guía → calculadora; una sola forma de URL (con o sin barra final) con 301; `lang="es-CL"` y Search Console; fecha de revisión visible en guías; celular sin scroll lateral y botones de 48 px.

**Calendario de guías (8 semanas):** F29 atrasado → calculadora de multa → citación → convenio Tesorería (reescrita) → prescripción Tesorería → multa TAG (tras revisión legal: los plazos en internet se contradicen) → timbraje restringido → Previred en pymes chicas. Cada una firmada por una persona real del equipo.

## 3. Qué sale de la portada y a dónde va

| Bloque de hoy | Va a |
|---|---|
| Calculadora del atraso | /calculadora-multa/ (en la portada queda el total grande como enlace; en el planteamiento C se queda entera) |
| Cómo funciona (3 pasos) | /revision-gratis |
| Precios detallados y garantía | /precios/ y cada servicio |
| Clave del SII y Mandatario Digital | /mi-iva (en la portada, una línea) |
| Preguntas frecuentes (8) | guías y servicios; en la portada quedan 4 |
| «Tú atiendes tu negocio» con fotos de referencia | se elimina hasta tener fotos reales |
| Equipo (6 personas) | /equipo/ (en la portada, los nombres) |
| Pro bono | /revision-gratis (una línea en portada) |
| Curso de Kidzalito | /curso (una línea y el dibujo en portada) |
| «Como se vio en prensa» | se elimina hasta tener enlaces |
| Petición «No más abusos» | solo menú y pie (regla del 24-11) |

## 4. Tres planteamientos de portada

Las tres respetan la marca y el único objetivo («Revisa tu caso gratis»). Cambia **qué manda** en la página.

### A · El índice
La portada **es la lista de problemas con su precio**. Arriba, una pregunta corta: «¿Qué te llegó del SII?», y debajo las siete filas (anotación, multa, F29, Tesorería, citación, devolución retenida, timbraje) con precio o «revisión gratis» y su enlace. Después: el calendario del 28 con Mi IVA; los seis nombres del equipo; cuatro preguntas; el cierre con WhatsApp y dirección.
- Firma: la lista de precios como portada.
- Fortaleza: quien llega asustado encuentra lo suyo en tres segundos; cada fila es un enlace a su página (SEO).
- Riesgo: se siente «menú» más que «equipo»; menos calor humano.

### B · La carta
La portada abre como **una carta corta del equipo** («Si te llegó una carta del SII, respira.»), unas 120 palabras en primera persona, firmada por las seis personas con nombre y título (con fotos cuando las tengamos). Después: lo que hacemos y cuánto cuesta (filas con precio); la calculadora como único control; el 28 y Mi IVA en una franja; cómo cuidamos tu clave; el cierre con WhatsApp.
- Firma: las firmas del equipo.
- Fortaleza: lo que ningún software ni «contador dedicado» puede copiar: personas con nombre que te hablan.
- Riesgo: la acción llega más abajo; hay que leer antes de actuar. Hallmark advierte que la carta rinde menos cuando el sitio vende algo transaccional.

### C · La entrevista (recomendada)
La portada son **las preguntas que hace una pyme asustada, en su orden, con respuesta corta**: «Me llegó algo del SII. ¿Y ahora qué?» (el hero, una sola columna centrada y el botón) → «¿Qué te llegó?» (el diagnóstico de siete casillas, respondiendo al lado) → «¿Cuánto cuesta?» (la tabla de precios en franja lima) → «¿Cuánto me está costando el atraso?» (la calculadora con el total grande) → «¿Quién va a ver mi caso?» (el equipo) → «¿Les tengo que dar mi clave?» → «¿Qué pasa el 28?» (el calendario y Mi IVA) → «¿Y si no puedo pagar?» (pro bono) → cierre con WhatsApp y dirección, como el final de una carta.
- Firma: las preguntas, enormes, en Archivo Black.
- Fortaleza: es la forma que Hallmark reserva para «productos que generan desconfianza, rubros regulados y páginas con precio»; la revisión de confianza dijo que las preguntas frecuentes de hoy son «el modelo de claridad del sitio»; cada pregunta es una pregunta real de Google (FAQPage); absorbe lo mejor de A (el diagnóstico como lista) y de B (las personas con nombre).
- Riesgo: hay que ser disciplinados con el largo de cada respuesta (dos frases, un enlace a la página que profundiza).

## 5. Cómo se construye (cuando elijas)

1. Sistema único para todas las páginas (`design.md`): marca, tipografía, espaciado, botones, estados; se fija una vez y las 19 páginas lo leen.
2. Portada primero, en la copia aparte (`_archivo\copias-de-trabajo\hallmark-sitio-2026-12-03`, rama `portada/hallmark-sitio-2026-12-03`, servidor local en `http://localhost:8083`). Te la muestro en computador y celular antes de seguir.
3. Después las páginas interiores, de la más visitada a la menos: servicios (4), precios, calculadora, equipo, revisión gratis, Mi IVA, guías (6), curso, firma, legales. Cada una con su title, meta, H1 y datos estructurados de la tabla.
4. Cada página pasa por: revisor automático de Hallmark, `stop-slop` (texto), accesibilidad, celular, y la batería de pruebas del proyecto (3.468 pruebas: ninguna se toca para que pase).
5. Nada se publica. Al final te entrego el antes y después, página por página, y el cambio del sitio real lo hace la sesión «Kickoffiva.cl nueva versión» cuando tú digas.

## 6. Decisiones que necesito de ti

1. **Planteamiento de portada:** A, B o C. (Recomiendo C.)
2. El brief (`BRIEF-MARKETING-2026-12-03.md`), sección 11: semáforo de textos, plan de entrada de Mi IVA, material.
3. Permiso para instalar `puppeteer-core` (paquete de npm, ~2 MB; usa el Chrome que ya tienes) para que el revisor de Hallmark saque capturas solo. Sin él, revisa el código y las capturas las saco yo a mano.
