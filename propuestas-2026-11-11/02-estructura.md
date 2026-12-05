# Estructura de la página única de kickoffiva.cl

Base: `kickoffiva-gcp\templates\inicio.html` (publicada). Solo lectura: no se tocó ningún archivo. Nota: la plantilla tiene 3 accesos rápidos; los 5 que se mencionaron son los enlaces del menú.

## (a) Cambios por impacto

1. **Subir la campaña.** Hoy `<section class="campana">` queda en el puesto 9 de 13. Va justo después del hero, con el titular "Juntemos las 50.000 firmas: nunca más solo frente al SII" y un botón a `/firma`. Motivo: es el objetivo del dueño y hoy queda escondido. El contador sigue mostrando "Sé de los primeros en firmar" mientras esté en 0.
2. **Un solo CTA principal en el hero.** En `<div class="hero-ctas">` "Crear cuenta gratis" y "Saber mi IVA" llevan al mismo `/mi-iva#registro`. Dejar "Revisa tu caso gratis" y "Saber mi IVA". Motivo: dos botones al mismo destino confunden.
3. **Sacar la línea "Como se vio en".** Sin respaldo: no encontré notas enlazadas y la auditoría indica que no enlazan. Volver a poner la prensa cuando haya enlaces. Motivo: una cita sin respaldo es riesgo legal y de confianza. Lo mismo para "+8 años · +5.000 empresas" (hero y "Quiénes están detrás"): sin respaldo verificado; marcar hasta confirmar.
4. **Quitar la foto repetida de Kidzalito del hero.** El `<aside class="hero-kidz">` repite la misma imagen y texto de `#kidzalito`. Motivo: se ve dos veces lo mismo en la primera pantalla.
5. **Fusionar garantía dentro de precios.** El `.panel` de garantía pasa a una línea bajo "Servicios puntuales". Motivo: la frase de los 10 días aparece tres veces (hero, precios, garantía).
6. **Revisar que `ld_faq` y las preguntas visibles salgan de la misma fuente.** Motivo: los datos estructurados deben coincidir con lo que se ve.

## Orden final

1. Hero (con los dos CTA de arriba). Queda.
2. Campaña de firmas. Sube desde el puesto 9.
3. Tres accesos rápidos. Quedan: son la entrada por necesidad.
4. Diagnóstico gratis. Queda: es lo que diferencia la página.
5. Calculadora. Queda: responde "cuánto me cuesta".
6. Cómo funciona y calendario del IVA. Queda.
7. Precios con garantía en una línea. Fusión.
8. Tus datos y clave SII. Queda, con las tarjetas de v2.
9. Quiénes están detrás. Queda, sin prensa hasta tener enlaces.
10. Historias reales. Rescate de v3: se muestra solo si hay videos o fotos con permiso por escrito.
11. Kidzalito, una sola vez. Queda.
12. Preguntas frecuentes. Queda.
13. Cierre con dos botones. Queda.

## Rescatar (solo ideas, no diseño)

- De v2: tres tarjetas de confianza ("Clave SII opcional", "Cifras honestas", "Datos exportables"). Antes de publicar, verificar los datos técnicos que citan.
- De v3: bloque de historias reales que solo aparece con contenido. Y la lista de rubros atendidos, sin rotar las etiquetas. Confirmar cada rubro antes: "Costura" y "Gasfíteres" no tienen respaldo.
- De v3: el formulario de firma no va al home; ya existe `/firma`. Así no se piden datos personales en la portada.

## Sacar o mover

- Prensa: sacar hasta tener enlaces.
- Formulario de firma completo: queda solo en `/firma`.
- Las "tres verdades" de v3: no como sección propia. Si se usan, son tres frases dentro de "Cómo funciona", con cifras revisadas.

## (b) No tocar

- Colores, tipografía y botones de la página publicada.
- Precios: $500.000 plan; desde $500.000, $189.000, $129.000 y $249.000.
- Textos legales: aviso de "no constituye asesoría tributaria", notas de la calculadora (art. 97 y 53).
- Barra móvil fija y la lógica de la calculadora.
- Las promesas de clave SII: no se pide por chat.

## (c) Dudas para el dueño

1. ¿Acepta que Kidzalito aparezca una sola vez, fuera del hero?
2. ¿Hay notas de prensa con enlace y cifras de "+8 años" y "+5.000 empresas" que se puedan respaldar?
3. ¿El equipo legal aprueba los datos técnicos de la tarjeta de confianza antes de publicarlos?
