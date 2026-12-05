# 04 – Videos (celular, sin testimonios inventados)

Regla: todo video lo dice una persona real, con firma de autorización. Ninguna cifra ni resultado sin respaldo. Formato vertical 9:16, luz de ventana, sin música fuerte, subtítulos. Sirven para YouTube y TikTok.

## 1. Los 5 primeros videos

**V1. "Por qué juntamos 50.000 firmas"** (45 s, la voz del dueño)
1. "Soy [nombre], de Kickoff."
2. "Muchas pymes enfrentan solas una multa o una anotación del SII."
3. "Queremos juntar 50.000 firmas para llevar esa voz al SII, Hacienda y el Congreso."
4. "Hoy el contador parte desde cero. Tú puedes ser de los primeros."
CTA: "Firma en kickoffiva.cl/firma."

**V2. "Así se firma en 1 minuto"** (40 s, pantalla del celular)
1. Abrir la página. 2. Tocar "Firmar la petición". 3. Llenar los datos. 4. Mostrar la confirmación.
5. Decir: "Nunca te pedimos la clave del SII."
CTA: "Firma ahora y comparte con otro dueño de pyme."

**V3. "Cómo calcular lo que te cuesta el atraso"** (60 s)
1. Mostrar la calculadora con un ejemplo, dicho como ejemplo.
2. Mover los deslizadores. 3. Leer el resultado en voz alta.
4. Aclarar que es referencial.
CTA: "Revisa tu caso gratis."

**V4. "Una pyme cuenta su caso"** (60 a 90 s, cliente real que firme la autorización)
1. Quién es y qué vende. 2. Qué le pasó con el SII. 3. Qué hizo. 4. Qué cambió, solo lo que él pueda comprobar. 5. Qué le diría a otro dueño.
CTA: "Cuéntanos tu caso por WhatsApp."

**V5. "Desde Curicó, Los Ángeles y más"** (30 s por región, mismo formato)
1. Mostrar el local o taller. 2. "Soy [nombre], de [ciudad]." 3. "Vendo [rubro]." 4. "Firmo porque…" (frase suya, sin guion). 
CTA: "Firma tú también."

## 2. Dónde va cada uno (archivo `templates\inicio.html`)
- V1: sección "Petición ciudadana «No más abusos»" (`id="campana"`), sobre el contador. Es el video principal de la página.
- V2: misma sección, bajo los botones "Firmar la petición". También en `firma.html`.
- V3: sección "¿Cuánto te está costando el atraso?" (`id="calculadora"`).
- V4: sección "Personas con nombre, no un algoritmo". Una tarjeta por cliente.
- V5: nueva franja "Pymes de todo Chile" justo antes de "Lo que pregunta toda pyme antes de partir" (`id="preguntas"`). Fotos y videos en grilla derecha, 3 columnas, sin inclinar.

## 3. Mientras no hay videos
- No mostrar tarjetas de testimonio. Mostrar una sola tarjeta sobria: "Aquí irán las historias reales de pymes de todo Chile. ¿Quieres ser la primera de tu zona?" con botón de WhatsApp (el de la página, 56990014371).
- Mostrar el contador real ("Sé de los primeros en firmar"), que ya existe.
- Usar los 5 casos gratis al mes y la garantía de 10 días, que ya están publicados.
- Fotos del equipo real de Kickoff, solo con su permiso.
- Prohibido: fotos de stock presentadas como clientes, nombres o frases inventadas.

## 4. Autorización de uso de imagen (para firmar)
1. Yo, [nombre completo], RUT [____], dueño o representante de [negocio], autorizo a Consultora Kickoff a grabar y usar mi imagen, voz y nombre.
2. Los usará en kickoffiva.cl, YouTube, TikTok y redes de KickoffIVA, para la campaña de las 50.000 firmas.
3. Lo que diga en el video es mío y verdadero; no recibo pago por esta autorización.
4. Puedo retirarla cuando quiera escribiendo a [correo], y quitarán el video en un plazo de [__] días.
5. Vigencia: [__] años. Ciudad y fecha: [____]. Firma: [____]

(Revisión de un abogado antes de usarla.)

## 5. Qué NO tocar
Colores, tipografías y botones píldora de la página publicada. Nada inclinado ni manuscrito. Los precios.

## 6. Dudas para el dueño
1. ¿Quién habla en V1: usted o Kidzalito (niño, necesita permiso de sus padres)?
2. ¿Qué clientes reales aceptarían grabar en Curicó y Los Ángeles?
3. La franja "Como se vio en Diario Financiero / El Mercurio" de la sección "Quiénes están detrás" no tiene respaldo en lo que leí. ¿Existe la nota? Si no, sacarla.
