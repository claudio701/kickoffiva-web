# Decisiones del dueño sobre la portada y la primera versión (03-12-2026)

Dictadas por Claudio en la sesión del 03-12-2026 y **aprobadas por él a las ~04:30** («Apruebo»). Mandan sobre cualquier texto o decisión anterior de la portada (incluidas las del 22, 24, 25, 26 y 30-11). Dónde está el trabajo: copia aparte `_archivo\copias-de-trabajo\hallmark-sitio-2026-12-03` (worktree de `VERSION-3\codigo`, rama `portada/hallmark-sitio-2026-12-03` desde `main` 3f67c44), servidor local `hallmark-sitio` en `http://localhost:8083`. **Commit `84cf8af` en esa rama (05-12-2026, con el OK de Claudio); sin publicar, sin tocar `main`.** Respaldo y guía de traspaso: `_archivo\respaldos\portada-aprobada-2026-12-05\` y `TRASPASO-PORTADA-2026-12-05.md`.

## Lo que decidió

1. **Replanteo completo, respetando solo los colores** (negro `#0A0A0A`, lima `#A8FF1A`, hueso; Archivo Black + Inter). No partir de las portadas Hallmark anteriores.
2. **Nada que no sea verdad hoy.** Toda promesa dice el canal y la condición. Fuera: «Respuesta en 24 h hábiles», «+8 años y +5.000 empresas», «Como se vio en Diario Financiero y El Mercurio», «Tranquilo: por esto no te vamos a multar», «desde $129.000» suelto, «Personas con nombre, no un algoritmo».
3. **La revisión gratis es con registro.** La persona se registra (Mi IVA), le llega un código, ingresa ella misma su clave del SII en su cuenta y con eso el sistema trae sus compras y ventas. Lo único gratis y sin registro es la calculadora de multas.
4. **Sin Mandatario Digital.** «Eso no lo vamos a hacer.» Sale de la portada, de Mi IVA, de la revisión gratis, del servicio F29 y de Kiko. El backend se conserva sin usar.
5. **Nunca pedimos la clave.** «Él la ingresa en su cuenta. Nunca nos pasa la clave a nosotros.» Prohibido en el sitio: «te pedimos tu clave», «necesitamos tu clave», «danos / pásanos tu clave».
6. **El SII manda correos, no cartas.** En el sitio: «correo o aviso del SII» (cumplimiento evitó el absoluto «ya no manda cartas»).
7. **Primera versión solo con lo del SII y el curso de Kidzalito.** Fuera del menú y de Mi IVA: Tesorería (prescripción), Juzgado de Policía Local, autopistas/TAG, sueldos y remuneraciones. Las cuatro guías (Tesorería, RR.HH./PREVIRED, Policía Local, autopistas) **borradas del código**.
8. **Se queda:** el servicio «Convenio con Tesorería» ($249.000) en precios, diagnóstico, pie y su página; la línea «Remuneraciones de hasta 5 trabajadores» del Plan a Todo Evento.
9. **El equipo:** el CEO primero (Claudio Carrasco L., Carlos Gutiérrez, Marcelo Ramírez, Carla Ibarra, Diego Fuentealba, Carlos Pérez de Arce).
10. Dos versiones de cada texto que depende de la conexión con el SII (`sii_conectable`): «en preparación» (producción hoy) y «cuando funcione» (se enciende sola con la conexión real).

## Quién hizo qué (agentes)

Narrativa (`product-marketing:product-narrative-lead`) escribió los textos; SEO (`content-marketing:content-strategist`) título, meta y encabezados; cumplimiento (`financial-services:trust-compliance-director`) revisó frase por frase (33 + 20 + 7 cambios); el constructor (agente general con Hallmark) lo montó: 33 archivos, +770/−1.439, pruebas actualizadas con comentario «decisión del dueño 03-12-2026».

## Pendientes que solo Claudio puede cerrar

- Textos legales que aún nombran al Mandatario: `app/consentimientos.py:28` (casilla de la revisión gratis), `templates/privacidad.html:17`, `templates/terminos.html:36`, `templates/firma.html:96`; y el mensaje `app/rutas/miva.py:557`.
- Uso de la clave del SII de un tercero (clave personal e intransferible según el SII): revisar antes de encender la versión «cuando funcione». Confirmar «nadie del equipo la ve» con quien administra las llaves (KMS, logs, respaldos).
- Criterio de admisión («si tomamos tu caso») y qué se le dice a quien no se toma; plazo de respuesta (hoy no se promete ninguno).
- Política de privacidad actualizada a la Ley 21.719 (vigente desde el 01-12-2026): finalidad, conservación, proveedores (SMS, KMS), derechos; consentimiento separado para guardar y usar la clave.
- Qué cuenta como «levantamiento» en la garantía y qué hace variar el «desde $500.000».
- Respaldo de «+8 años», «+5.000 empresas» y prensa, si quiere que vuelvan.
- Tasa de la calculadora (7,70%) vence el 31-12-2026.
- Material: fotos del equipo, casos con autorización, correo público.

## Para publicar

Lo hace la sesión «Kickoffiva.cl nueva versión» cuando Claudio diga, desde esta rama, con la clave `PROXY_SECRETO` puesta en Cloudflare (ver `..\INFORME-ESTADO-2026-11-30.md`, punto 3). Antes: juntar la rama en `main` con el escritor único y volver a congelar huellas.
