# KickoffIVA: tareas en paralelo para Cowork y Codex (09-11-2026)

Fuente: `docs/QA-2026-11-09.md`. Ya hechos hoy (no repetir): bloque «QA 2026-11-09» de `static/css/landing.css`; zonas táctiles de la calculadora y de «Firma tú también»; contador con 0 firmas (después se quitó el contador: el número de firmas ya no se publica); revisión al salir del campo en el registro; RUT de `/firma` con `KickoffValidar`; una sola consulta de sesión en `/mi-iva`.

**Reglas para ambos.** Estilo «súper simple, súper claro, súper grande». Tests: `.\.venv\Scripts\python.exe -m pytest -q` debe seguir en verde (328). Servidor local: `.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8080`; reiniciarlo tras tocar CSS/JS (el hash de caché se calcula al arrancar). Revisar a 375 y 1366 px. **No tocar:** `privacidad.html`, `terminos.html`, `servicios/levantamiento-anotaciones.html`, el texto de la garantía, `kiko/*.py`, `app/prescripcion`, remuneraciones, migraciones, `deploy/`. Nada de deploy, GCP ni envíos. Antes de empezar cada ítem, comprobar si ya está corregido: puede haberlo arreglado otra sesión.

**Cómo no pisarse.** Cada uno trabaja solo sus archivos (listados abajo). Si necesitas un archivo del otro, anótalo en el informe final en vez de editarlo.

## Cowork: contenido, plantillas y revisión visual
Archivos suyos: `templates/*.html` (menos los prohibidos), `templates/servicios/*` (menos levantamiento), `static/css/landing.css` (agregar al final del bloque «QA 2026-11-09», sin reescribir).
1. **S3-08.** Textos que dicen que Kidzalito «responde al tiro» mientras la IA está apagada: `templates/inicio.html` (≈línea 76) y `templates/curso.html` (≈línea 51). Usar «Pregúntale a Kidzalito y te conectamos con el equipo por WhatsApp», o dejar el texto atado a la bandera de la IA si ya existe.
2. **S3-10.** Alinear `inicio.html` y `mi-iva.html` (conexión automática del SII frente a carga manual del CSV). Si hay duda, no inventar: anotar la pregunta para Opus.
3. **S4-13.** `curso.html` (≈línea 54): «Revisar mi caso gratis» debe ir a `/revision-gratis`.
4. **S4-19.** Detalles de contenido: monto repetido en la calculadora, tasa por defecto frente al art. 53, «multa por día» en `regularizacion-f29.html`. Para lo jurídico (multa art. 97, tasa), marcar `⚖️ pendiente revisión Opus` y no decidir.
5. **S3-12 restante.** Revisar a mano que los enlaces del pie y de «Servicios puntuales» midan ≥44 px en 375 px, y las pestañas de `/mi-iva`.
6. Informe: lista de lo cambiado y lo que quedó con duda.

## Codex: JavaScript, rutas y pruebas
Archivos suyos: `static/js/*.js` (menos `validar.js`, ya tocado hoy; si hay que cambiarlo, hacerlo después de que Cowork cierre), `app/**/*.py` salvo lo prohibido, `tests/`.
1. **S4-14.** `sitio.js` (menú móvil) y `kiko-widget.js` (chat): cerrar con Escape y con toque fuera, y actualizar `aria-expanded` del botón flotante al cerrar.
2. **S3-12 chat.** Botones «✕» y «Nuevo» del panel de Kidzalito (`kiko-widget.js`, ≈línea 45): ≥44 px.
3. **S4-18 chat.** Pie del chat («No compartas tu clave del SII…»): 16 px y opacidad completa (`kiko-widget.js`, ≈línea 57).
4. **S4-16 resto.** Campo «Monto» de la prescripción acepta letras hasta el envío: filtrarlo mientras se escribe (`prescripcion.js`).
5. **S4-19 rutas.** `/servicios/` hoy da 404: redirigir a `/#precios` o hacer índice. `/favicon.ico` da 404: servirlo o redirigir a `/static/icons/icono-192.png`. Agregar test para cada una.
6. **S4-17 servidor (decisión previa).** Hoy `/api/auth/yo` responde 401 sin sesión y los tests lo exigen; dejarlo así salvo que Claudio u Opus aprueben cambiarlo a 200 `{user:null}` (en ese caso actualizar los tests).
7. Informe: archivos cambiados, tests nuevos y suite completa.

## Cambio de Opus en archivos de Cowork (09-11, pedido por Claudio)
Tono más sobrio en la portada. `templates/inicio.html`: nuevo H1 y bajada; CTA principal «Revisa tu caso gratis» (al diagnóstico) y secundario «Crear cuenta gratis»; caminos reducidos a 3 (sin petición ni curso); sin ticker; petición y Kidzalito movidos antes de las preguntas frecuentes; títulos «¿Qué problema tienes con el SII?» y «Precios cerrados, con IVA incluido»; sin la línea «Spoiler». `static/css/landing.css`: H2 sin mayúsculas (bloque «Tono sobrio», antes de «QA 2026-11-09»). Respaldo previo: `../_respaldo-2026-11-09-tono/`. Cowork: partir de esta versión, no de una copia anterior.

## Cambio de Opus en archivos de Codex (09-11, pedido por Claudio)
Suite en 441 verdes (había 8 rojas). `app/rutas/miva.py` (registro-celular): `canjear_pase` ahora recibe la sesión y corre dentro de la transacción que crea la cuenta; con otro número el pase se quema igual (`s.commit()` antes del 401). `tests/test_sincronizacion_sii.py`: los 3 tests del mandatario llaman `admin.verificar_mandato` antes de sincronizar (regla nueva: el mandato se usa solo verificado) y hay un test nuevo, `test_mandato_sin_verificar_no_usa_el_mandatario`. Falta un test de que un 409 (correo repetido) deja el pase vivo.

## Para los dos, al terminar
- Suite completa en verde.
- Verificar en un celular real (Android con Chrome, iPhone con Safari): barra de instalación de la app y los mensajes de error al salir del campo; en el navegador de pruebas solo se pudo emular.
- Con 0 firmas reales, mirar `/` y `/firma` (la base de desarrollo tiene 1 firma, así que ese estado se vio solo forzado). Superado al 25-11-2026: ya no hay contador y el número de firmas no se publica.
