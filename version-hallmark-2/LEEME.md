# Portada nueva de KickoffIVA, con tu marca (25-11-2026)

Rediseño de la portada publicada en www.kickoffiva.cl, hecho con Hallmark. Es una vista previa: **no está publicada** y no toca el sitio real, la base de datos, el SII ni Google Cloud.

## Cómo verla

**Doble clic en `index.html`.** Se abre en tu navegador, sin instalar ni encender nada. Para comparar con la página publicada, doble clic en `comparar.html`.

(`VER-LA-PAGINA.cmd` hace lo mismo con una dirección `http://127.0.0.1:5180/`; solo funciona mientras su ventana negra esté abierta. No hace falta usarlo.)

En la vista previa hay tres cosas distintas del sitio real, porque viven en el servidor:

- Los links a otras páginas (`/mi-iva`, `/firma`, `/curso`, `/servicios/...`) abren esas páginas en el sitio publicado, en otra pestaña.
- El chat no aparece.
- El contador de firmas se queda en 0, sin consultar la base.

El diagnóstico, la calculadora, el menú del celular y la cinta sí funcionan.

## Qué hay en la carpeta

| Archivo | Qué es |
| --- | --- |
| `index.html` | La portada nueva. Equivale a `templates/inicio.html`. |
| `static/css/portada.css` | El estilo nuevo de la portada. |
| `static/css/tokens.css` y `base.css` | Los colores, letras y medidas que usa `portada.css`. |
| `static/js/sitio.js` | Copia exacta del que está publicado. No lo cambié. |
| `static/icons/logo.svg`, `manifest.webmanifest` | Copias del sitio, solo para que la vista previa no dé errores. |
| `static/img/kiko-grande.jpg` | La imagen de Kidzalito, copiada del sitio publicado. |
| `static/icons/icono-192.png` | Lo bajé para la vista previa y ya no se usa (trae la cara de Kidzalito). No lo borré: dime y lo saco. |
| `ver-local.mjs`, `VER-LA-PAGINA.cmd` | La vista previa local. |
| `.hallmark/` | El registro de Hallmark: la marca leída del sitio, lo que tenía la página antes y esta corrida. |

## Lo que se mantuvo

- **Tu marca completa**: negro #0A0A0A, verde #A8FF1A, texto #F4F4F0, Archivo Black en mayúsculas, Inter, botones píldora. Todo derecho, nada inclinado.
- **Los 22 links** de la página publicada, con las mismas direcciones.
- **Todos los enganches de `sitio.js`**: el diagnóstico (`.sym`, `#resultado`), la calculadora (`#iva`, `#meses`, `#tasa`, `data-modo`, `#total`, `#calc-wa`), el contador de firmas (`data-contador`, `data-total`, `data-barra`, `data-hoy`, `data-meta`), el menú del celular (`data-menu`, `#menu-movil`), instalar la app (`#instalar-barra`, `#instalar-ios`, `data-instalar`) y el botón del chat (`data-abrir-kidzalito`).
- **El orden** de la página publicada, con un solo cambio: el equipo subió a continuación de "Cómo funciona", porque el paso 3 termina en "entra el equipo, con nombre y apellido".
- **Los precios, la garantía, los artículos de la ley, las preguntas frecuentes** y tu humor: la cinta ("Formularios en chino mandarín"), "Los intereses no se toman vacaciones", "sin precio de estudio en Isidora Goyenechea".

## Textos que cambié (antes → ahora)

| Dónde | Antes | Ahora | Por qué |
| --- | --- | --- | --- |
| Título de la pestaña | KickoffIVA — Tu IVA el día 28 y un equipo que te defiende del SII | Tu IVA listo el día 28 \| KickoffIVA | Tono tranquilo frente al SII |
| Titular | Que el SII no te vuelva a pillar con los pantalones abajo. | Tu IVA listo el día 28. | Es el titular A de tu plan único; tú mismo dudabas de la frase |
| Bajada del hero | Tu contador, con tanto trabajo, te avisa cuando ya es tarde. Nosotros te damos tu IVA el día 28 de cada mes. Y si te llega una multa, una anotación o una citación, la toma el equipo de contadores, tributaristas y abogados, con precios cerrados y publicados. | Y nunca más solo frente al SII: si llega una multa o una anotación, la toma el equipo, a precio cerrado. | Un hero lleva un titular y una sola frase |
| Descripción para buscadores | ...diez días antes que la propuesta del SII... | ...antes que la propuesta del SII... | Del 28 al 5 hay cerca de una semana, no diez días |
| Menú | Firma: No más abusos | Firma la petición | Evitar "abusos" |
| Camino "Firmar la petición" | No más abusos. Tu firma cuenta. | Tu firma cuenta. | Lo mismo |
| Campaña, título | Ahora el pueblo tendrá voz. Y será escuchado. | Juntemos las 50.000 firmas. | Tu brief y tu revisión: "será escuchado" promete un resultado |
| Campaña, texto | ...para frenar los abusos que vive el contribuyente común: multas... | ...al Congreso: multas desproporcionadas, anotaciones sin explicación y negocios bloqueados sin aviso. | Evitar "abusos" |
| Campaña, casos gratis | ¿No tienes plata y el servicio se pasó contigo? Ya tienes quien te defienda: cada mes tomamos 5 casos gratis de personas sin recursos. | ¿No tienes plata? Cada mes tomamos 5 casos gratis de personas sin recursos. | Tono tranquilo |
| Contador en cero | Hoy: +0 | Sé de los primeros en firmar | Tu plan único |
| Diagnóstico, título | ¿Qué te hizo el SII esta vez? | ¿Qué te pasó con el SII? | Tono tranquilo |
| Diagnóstico, bajada | Marca todo lo que aplique. Te decimos qué derecho tienes, qué hacemos nosotros y cuánto cuesta. Sin registro y sin correo. | A la izquierda: "Marca todo lo que aplique. Gratis, sin registro y sin correo." En el panel: "Te decimos: Qué derecho tienes, Qué hacemos nosotros, Cuánto cuesta". | Son las mismas palabras, repartidas para que el panel no parta vacío |
| Diagnóstico, vacío | Marca algo. Tranquilo: por esto no te vamos a multar. | (el panel de arriba) | Tu propuesta de mensaje y tono |
| Calculadora, título | ¿Cuánto te está costando el atraso? | ¿Cuánto te cuesta el atraso? | Más corto |
| Cómo funciona, título | El sistema calcula. El equipo pelea. | El sistema calcula. El equipo responde. | Tono tranquilo |
| Cómo funciona, paso 1 | Nos autorizas como Mandatario Digital en sii.cl, o guardas tu clave cifrada. | Guardas tu clave cifrada en tu cuenta. | Tu decisión del 22-11: sin Mandatario por ahora |
| Tu clave | Tu clave del SII / Nunca te la pediremos por chat. | Tu clave del SII nunca te la pediremos por chat. | La etiqueta chica pasó a ser parte del título |
| Pregunta "¿Tengo que darles mi clave del SII?" | No necesariamente: tienes dos vías. La recomendada es el Mandatario Digital... | Nunca por chat, correo, teléfono ni WhatsApp. Para que el sistema lea tus libros, la guardas tú en tu cuenta: queda cifrada con AES-256-GCM... | Lo mismo. También la cambié en los datos para Google, para que coincidan |
| Precios, título | Precios justos, publicados (etiqueta) + Defensa de verdad, sin precio de estudio en Isidora Goyenechea. (título) | Título: Precios justos, publicados. Bajada: Defensa de verdad, sin precio de estudio en Isidora Goyenechea. | Sin etiquetas chicas sobre los títulos |
| Cierre, título | Deja de pelear solo con el SII. | Nunca más solo frente al SII. | Tu propuesta de mensaje y tono |
| Cierre, botón | Pregúntale a Kidzalito | Pregúntale al asistente | Kidzalito solo en el curso de niños |
| Instalar en iPhone | ¡Listo! Kidzalito queda en tu pantalla. | KickoffIVA queda en tu pantalla. | Lo mismo |

## Lo que saqué de la portada

- **Kidzalito en el hero y en los temas del SII**: la foto y el globo del hero, "cofundador", la edad y su parte del chat ("Te responde al tiro: multas, F29..."). Ahora aparece una sola vez, cerca del final, como **gestor de los cursos para niños** (ver "Lo que agregué").
- **"Ni un chileno más pasado a llevar porque no se hace cumplir la Constitución."** Tu propia revisión la marcó de riesgo alto.
- **Los emojis** usados como íconos, las **etiquetas chicas en mayúsculas** sobre cada título y las **flechas** pegadas a los botones. El verde dentro de un título quedó una sola vez, en el titular del hero ("el día 28."), igual que en la página publicada.
- **La línea de tiempo** de "Cómo funciona" (28, ~5, 12 y 20): ahora es el calendario del hero, para no repetirla.
- **El panel "Garantía por contrato"**: su texto completo está en la fila "Levantamiento de anotación" de los precios.
- **La línea del Mandatario Digital** en el panel de la clave ("La vía recomendada es el Mandatario Digital..."), por tu decisión del 22-11.
- **"+8 años · +5.000 empresas"** del hero: quedó una sola vez, en "Personas con nombre".

## Lo que agregué (venía de tus decisiones guardadas)

- **Mi IVA** en los precios: $5.990 al mes pagando el año ($71.880), o $9.990 mes a mes.
- **El equipo**: siete personas con cargo y formación, con iniciales porque todavía no hay fotos.
- **La etiqueta "Nunca más"** delante de la cinta, para que se entienda que son los problemas y no la oferta, y el botón **Pausar** (lo exige la accesibilidad).
- **La sección "¿Tu deuda ya prescribió?"** (pedida el 25-11): los cuatro tipos de deuda de la herramienta de Mi IVA (Tesorería, multa de Policía Local, banco/tienda/cobranza y autopista), con los mismos textos, y el botón "Revisar mi deuda gratis" que lleva a `/mi-iva#prescripcion`.
- **La sección de Kidzalito** (pedida el 25-11): en una franja verde propia, con su imagen, un globo donde saluda ("¡Hola! Soy Kidzalito. Te enseño plata y cuentas."), la etiqueta "Gestor de los cursos para niños", un movimiento suave de flotar y el botón al curso. Solo habla de los cursos: 8 lecciones, gratis, para niños y sus papás. Ojo: el dibujo trae bordado "cofundador" en la polera; para sacarlo hay que retocar la imagen.

## Por verificar antes de publicar

1. **"Más de 8 años" y "más de 5.000 empresas"**, y **"Como se vio en Diario Financiero y El Mercurio"**. Las dejé como están publicadas. Tu revisión del 11-11 las marcó sin respaldo: acredítalas o sácalas.
2. **"Cada mes tomamos 5 casos gratis"**: misma revisión, falta el criterio escrito.
3. **El equipo**: falta el permiso escrito de cada persona.
4. **Mi IVA y "Registro gratis"**: el hero dice que registrarse es gratis y los precios dicen que Mi IVA se paga. Confirma que las dos cosas son ciertas a la vez.
5. **La clave del SII**: el texto ya no menciona el Mandatario Digital. Tampoco menciona el código por SMS, porque todavía no está funcionando; cuando lo esté, se agrega una línea. Desde el 25-11 dice que la clave "la usa un proveedor de conexión con el SII, solo para descargar tus libros" (en la sección de la clave, en la pregunta frecuente y en los datos para Google). Esa frase tiene que coincidir con la página de privacidad y con el contrato del proveedor que elijas: el recomendado, API Gateway, recibe la clave en cada consulta, dice que no la guarda y tiene sus datos en Estados Unidos, y todavía no ofrece un contrato de tratamiento de datos.
6. **Los artículos de la ley** que cita la página (8º bis, 97, 53, Ley 21.713): vienen de la publicada y tu revisión pidió que los vea un abogado.
   También desde el 25-11 avisa que "en tu Mi SII puedes revisar cuándo se usó tu clave" y que los ingresos del sistema pueden aparecer ahí. Mi SII tiene un "Historial de autenticaciones" (en Mis solicitudes). En la cuenta revisada ese historial estaba vacío, así que la frase dice "pueden aparecer" y no "vas a ver": hay que confirmarlo con una cuenta de prueba cuando el proveedor esté conectado. El mismo aviso tiene que ir en la pantalla de la app donde el cliente guarda su clave, que no está en esta carpeta.
   La misma sección ahora parte con "Toda tu información se guarda cifrada, no solo la clave" (pedido el 25-11). Antes de publicar, confirmar en el código que el cifrado cubre todos los datos del cliente.
7. **El chat sigue siendo Kidzalito.** La página carga el mismo `kiko-widget.js` del sitio, y ahí están escritos su nombre, su saludo ("Soy Kidzalito, cofundador de KickoffIVA") y su cara. Desde la portada no se puede cambiar: se cambia en ese archivo. Mientras no se cambie, en el sitio real el botón del chat va a aparecer con Kidzalito también en esta portada. El botón del cierre ya dice "Pregúntale al asistente" y sirve con el chat actual y con el nuevo.

## Textos que viven en `sitio.js` y no toqué

Para no arriesgar que algo se rompa, el script quedó idéntico. Estos textos salen de ahí:

- Al desmarcar todo en el diagnóstico vuelve a decir "Marca algo. Tranquilo: por esto no te vamos a multar."
- "Ver el servicio →" y "Enviar mi diagnóstico por WhatsApp →" llevan flecha.
- El botón del menú en el celular dice "☰ Menú" y "✕ Cerrar".
- Después del primer minuto, el contador muestra "Hoy: +0" si no hay firmas.

Si quieres, los cambio en una copia del script.

## Para instalarla en el sitio real

1. Copiar `portada.css`, `tokens.css` y `base.css` a `static/css/`. **No reemplazar `landing.css`**: lo usan las otras páginas (Mi IVA, firma, curso).
2. Pasar el contenido de `index.html` a la plantilla de la portada y enlazar `portada.css` en vez de `landing.css` solo ahí. Las rutas `static/...` de esta vista previa van con la forma que use la plantilla.
3. `sitio.js` no cambia.
4. Al final de `index.html` hay un bloque marcado "Solo para la vista previa en este computador": no se pasa a la plantilla. En el sitio real no hace nada, pero no hace falta.
5. El ícono de la app instalada sigue siendo el de Kidzalito: eso está en el `manifest`, no en esta página.

## Material que mejoraría la página

- **Una captura real de lo que recibe el cliente el día 28** (el aviso o la pantalla de Mi IVA con su cifra). Es lo que más ayudaría.
- **Fotos del equipo**, para reemplazar las iniciales.
- **Fotos o videos de pymes reales**, con autorización firmada, para la sección de historias que tu plan dejó en espera.
