# 11 — Base de datos y respaldo del código (solo lectura, 11-nov-2026)

Rutas relativas a `...\marketing\kickoffiva\`. No se abrió `.env` ni se conectó a ninguna base.

## Lo que hay hoy

**1. Dónde se guarda cada cosa**
- **Firmas:** tabla `firmas` en **PostgreSQL de Google (Cloud SQL)** — `kickoffiva-gcp\app\modelos.py:33-51`, conexión en `app\db.py:29-55`. Existe una **segunda base** de firmas en Cloudflare (D1 «kickoffiva», SQLite) del sitio puente — `deploy\cloudflare-estatico\worker\esquema.sql:4-18`, `wrangler.jsonc:23-25`.
- **Usuarios de Mi IVA:** tabla `usuarios`, misma base — `modelos.py:124-139`.
- **Datos del SII:** clave SII cifrada con llave aparte (`modelos.py:181-185`, `app\claves_sii.py:4`), facturas del registro de compras y ventas (`modelos.py:189-209`).
- Sistema antiguo (MySQL en Railway): **no confirmado** (`TRASPASO-2026-11-08.md:19`).

**2. Contador:** sí lee la base real. Cuenta solo firmas confirmadas por correo — `app\rutas\firmas.py:74-82`; la página lo refresca en `static\js\sitio.js:41`.

**3. Lo que está bien hecho:** RUT repetido bloqueado con índice único (`modelos.py:40`, `migrations\versions\0001_tablas_iniciales.py:87`); datos validados (`firmas.py:89-102`); nombre, RUT y correo cifrados (`firmas.py:146`, `app\cifrado.py:78-81`); sin consultas vulnerables a inyección; sin claves reales en el código (solo de prueba: `tests\test_produccion.py:16` y la llave pública de pruebas de Transbank en `codigo-drive\listo-para-subir\app-web\api\webpay.ts:19`).

**5. Dónde está publicado:** Cloudflare recibe `www.kickoffiva.cl` (Worker `kickoffiva-nuevo`, `wrangler.jsonc:13`) y lo pasa entero a **Google Cloud Run** (`wrangler.jsonc:29`, `worker\index.js:254-276`, `Dockerfile:1`). Que eso esté en vivo hoy: **no confirmado**.

## (a) Los 5 riesgos, por impacto, con su arreglo

1. **No hay control de versiones y hay al menos 6 copias del código.** Ninguna carpeta tiene `.git`. Copias: `kickoffiva-gcp\`, `kickoffiva-gcp\deploy\cloudflare-estatico\dist\` (su `sitio.js` y `landing.css` ya son distintos a los de `static\`), `firmas-api\` y `_respaldo-2026-10-29\firmas-api\` (distintos entre sí), `worker-kickoffiva\`, `codigo-drive\`, y `Downloads\KickoffIVA_listo_para_subir\`. Un cambio en la copia equivocada se pierde o pisa lo publicado.
   **Arreglo:** crear un repositorio Git privado con `kickoffiva-gcp\` como única fuente y marcar las demás carpetas como «archivo, no tocar».

2. **Las llaves que abren los datos cifrados están copiadas en un archivo del PC** (`wrangler.jsonc:6` lo dice), sin respaldo conocido. PC perdido: datos ilegibles; PC robado: datos expuestos.
   **Arreglo:** guardar las llaves en un gestor de contraseñas (o Secret Manager) y borrar la copia local.

3. **Dos bases de firmas que no se entienden entre sí.** La huella del RUT se calcula distinto en cada una (`worker\index.js:72` vs `app\cifrado.py:104`) y no existe comando para traspasar (`app\admin.py:319-331`). Si la de Cloudflare tiene firmas, no aparecen en el contador y alguien podría firmar dos veces. Cuántas tiene: **no confirmado**.
   **Arreglo:** contar las firmas de D1; si hay, traspasarlas antes de cerrar esa base y dejar una sola.

4. **Respaldos automáticos: escritos, pero no confirmados.** El respaldo diario está en el guion (`deploy\gcp-economico\paso3-sql.ps1:14-15`); la copia nocturna imborrable es un paso posterior (`deploy\GOOGLE-CLOUD.md:630-660`). No hay evidencia de que se ejecutaron ni de una restauración de prueba.
   **Arreglo:** pedir la lista de respaldos y hacer una restauración de prueba (`GOOGLE-CLOUD.md:718-734`).

5. **Si la base falla, la página muestra 0 firmas sin avisar** (`app\rutas\paginas.py:63-68`), y el freno contra robots vive en la memoria de cada servidor (`app\seguridad.py:135-136`; el freno global depende de Cloud Armor, **no confirmado**).
   **Arreglo:** ante un error, ocultar el número en vez de mostrar 0, activar una alerta y confirmar Cloud Armor.

## (b) Qué NO tocar
- La tabla `firmas`, su índice único y la confirmación por correo.
- El cifrado y las llaves: cambiarlas sin plan deja los datos ilegibles.
- La ruta de Cloudflare `www.kickoffiva.cl/*`: es la puerta de entrada.

## (c) Dudas para el dueño
1. ¿El sitio puente de Cloudflare alcanzó a recibir firmas antes de pasar a Google?
2. ¿Quién tiene acceso a Google Cloud para confirmar respaldos y Cloud Armor?
3. ¿Dónde quiere el repositorio privado y quién lo administra?
