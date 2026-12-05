# Traspaso: portada aprobada de KickoffIVA (05-12-2026)

Para quien siga con esta base (otra sesión de Claude u otra persona). Léelo entero: son 2 minutos.

## 1. Qué es

La portada nueva de www.kickoffiva.cl y la «primera versión» del sitio solo con lo del SII y el curso de Kidzalito, **aprobadas por Claudio el 03-12-2026** («Apruebo»). Sus decisiones, una por una, están en `DECISIONES-PORTADA-2026-12-03.md` y mandan sobre cualquier texto anterior.

## 2. Dónde está el código

- **Copia de trabajo (la base viva):** `_archivo\copias-de-trabajo\hallmark-sitio-2026-12-03`. Es un *worktree* de Git de `VERSION-3\codigo`, rama **`portada/hallmark-sitio-2026-12-03`**, creada desde `main` en `3f67c44`. Los cambios están **en el commit `84cf8af`** de esa rama (05-12-2026, 19:25; 38 archivos: 33 modificados, 2 borrados, 3 nuevos; árbol limpio). `main` no se tocó; la rama no se ha subido a ningún lado.
- **Respaldo congelado (por si la copia se pierde):** `_archivo\respaldos\portada-aprobada-2026-12-05\`:
  - `codigo-portada-aprobada-2026-12-05.zip`: la copia completa (345 archivos, sin `.git`, sin base de datos ni `.env`).
  - `cambios-vs-main-3f67c44.patch`: el diff exacto contra `main` (`git apply` sobre `3f67c44` lo reproduce; verificado con `git apply --check`).
  - `archivos-cambiados.txt`, `archivos-nuevos.txt`, `HUELLAS.txt` (SHA256).
  - `documentos\`: equipo de agentes, brief, replanteo SEO, decisiones, marca (`brand-spec.md`) y los tres planteamientos de portada.

## 3. Cómo verla en este computador

Servidor local `hallmark-sitio` (puerto 8083), definido en `marketing\kickoffiva\.claude\launch.json`: usa el `.venv` de `VERSION-3\codigo`, el `.env` de la copia y una base SQLite propia (`kickoffiva-hallmark.db`, se crea con `python -m app.admin migrar`). Si la copia se restaura desde el zip, hay que volver a crear `.env` (copiar el de `VERSION-3\codigo` y cambiar `DATABASE_URL` a la base propia) y migrar.

Ojo con la caché del navegador: `?v=` de los CSS/JS no cambia al editar; tras un cambio hay que forzar la recarga de las hojas (o reiniciar el servidor si cambió código Python).

## 4. Cómo se construyó y cómo se sigue

- Diseño: skill **Hallmark v2.0.0** (`~/.claude/skills/hallmark`), marca leída del proyecto (negro `#0A0A0A`, lima `#A8FF1A`, hueso `#F4F4F0`, Archivo Black + Inter): `static/css/tokens.css`, `base.css`, `portada.css` (con el sello Hallmark en la primera línea), `templates/inicio.html`.
- Textos: cadena de agentes **narrativa → SEO → cumplimiento → constructor**. Regla de Claudio: los textos públicos los escriben los agentes y los monta el constructor; yo (la sesión) coordino y verifico. Cualquier frase nueva pasa por cumplimiento (`financial-services:trust-compliance-director`).
- Prohibido en el sitio: «te pedimos / necesitamos / danos tu clave», «Mandatario Digital», «24 h hábiles», cifras sin respaldo, «carta del SII» (es «correo o aviso del SII»), la palabra «firmar» en la portada (regla de la petición).
- Textos en dos versiones según `sii_conectable` (hoy falsa en producción: «en preparación»; verdadera en local).
- Pruebas: batería completa `pytest -q -p no:cacheprovider tests/` desde la copia con el Python del `.venv` de `VERSION-3\codigo`: **3.466 verdes**, 71 omitidas, 6 xfail; 1 fallo de rendimiento (`test_sobre.py::test_p7_2000_filas…`) que depende de la carga de la máquina. Ninguna prueba se borró; las que fijaban textos viejos llevan el comentario «decisión del dueño 03-12-2026» o «textos aprobados por el dueño el 03-12-2026».

## 5. Qué falta (en orden)

1. **Juntar la rama en `main`** (commit `84cf8af`, hecho el 05-12-2026 con el OK de Claudio) con el escritor único, y congelar huellas (`PUBLICAR-CODIGO-UNIDO.md`).
2. **Pendientes solo de Claudio** (ver `DECISIONES-PORTADA-2026-12-03.md`, sección final): textos legales con «Mandatario» (`app/consentimientos.py:28`, `privacidad.html:17`, `terminos.html:36`, `firma.html:96`), mensaje `app/rutas/miva.py:557`, política de privacidad (Ley 21.719), uso de la clave del SII de un tercero, criterio de admisión y plazo de respuesta, garantía del levantamiento, respaldo de cifras/prensa, tasa de la calculadora (vence 31-12-2026), imagen para compartir `static/img/compartir.jpg` y su `og:image:alt` en `base.html:18` (aún dicen «Tu IVA listo el día 28»).
3. **Diseño, si se sigue puliendo:** rediseñar el menú superior (dos filas, compartido por todo el sitio), acortar la portada (fotos de referencia y preguntas a páginas propias), páginas interiores con el mismo sistema (`REPLANTEO-SITIO-2026-12-03.md` trae el mapa de 19 URL con títulos y metas).
4. **Publicar:** lo hace la sesión «Kickoffiva.cl nueva versión» con la clave `PROXY_SECRETO` en Cloudflare, solo con la orden de Claudio. Nunca `kickoffiva-prod` ni `wrangler deploy` desde aquí.

## 6. Cómo trabaja Claudio

Español de Chile, tuteando, corto, con hora real en los hitos. Dicta por voz. No quiere documentos para leer: quiere ver la página funcionando en el panel. Exige agentes especialistas (no herramientas operadas por la sesión) para todo texto o decisión de marketing, y que nada prometa lo que no existe hoy.
