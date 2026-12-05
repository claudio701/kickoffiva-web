# Registros del servidor y fuente de /2: lo que se pudo revisar desde la nube

KickoffIVA · 21-11-2026 · Todo lo de este informe se hizo en modo de solo lectura.

## Conclusión

1. **El servidor responde bien hoy.** Tres rondas de prueba, sin errores y sin cambios respecto de mis copias.
2. **Los registros internos de Google Cloud y Cloudflare no se pudieron leer desde aquí.** Esta sesión no tiene credenciales de ninguno de los dos. Se leen desde el PC con el archivo de comandos adjunto.
3. **La fuente de /2 está solo en el PC.** No está en el Drive ni en ningún respaldo al que yo llegue.
4. **Tu correo mostró cuatro cosas que conviene atender** (sección 3). La más seria: Railway detuvo todos tus servicios el 14-11 y tiene un aviso de seguridad sin leer.

## 1. Estado del servidor visto desde afuera

Tres rondas el 21-11-2026 (09:47, 09:48 y 09:50 UTC), 92 direcciones, solo lectura.

| | Página oficial | /2 |
|---|---|---|
| Direcciones probadas | 36 | 40 |
| Iguales a mi copia, byte a byte | 36 | 40 |
| Errores 5xx | 0 | 0 |
| Tiempo de respuesta mediano | 0,31 a 0,54 s | 0,26 a 0,30 s |
| Tiempo de respuesta máximo | 1,03 s (la portada) | 0,41 s |

Los tiempos se midieron desde un servidor en la nube que sale por Chicago. No representan a un visitante en Chile.

Direcciones de lectura que piden las propias páginas:

- `/api/firmas/total` (oficial): responde `{"total":0,"hoy":0}`.
- `/2/api/auth/yo`: responde 401, lo normal sin sesión iniciada. Llega a Google Cloud.
- `/2/api/sii/estado`: responde 503 con el aviso «todavía no está disponible en la vista previa». Es a propósito y lo contesta Cloudflare, no Google Cloud.

Cómo está servido cada sitio:

- **Oficial:** cada página la genera Google Cloud en cada visita. Cloudflare guarda en caché `/static/` por 24 horas y `robots.txt` por 4 horas.
- **/2:** lo sirve entero Cloudflare. Las direcciones `/2/api/...` pasan al servidor real.

## 2. Lo que dice tu correo

Se buscaron los correos automáticos de los últimos 30 días (hasta 90 donde hacía falta contexto).

| Servicio | Qué muestra |
|---|---|
| Google Cloud | El 08-11 se cumplió un prepago único de verificación (CLP 30.000) y la cuenta de facturación quedó «en regla». Sin alertas ni avisos de suspensión después. |
| Cloudflare | Un pago de US$5 falló el 22-10, con aviso de degradación para el 16-11. El 28-10 se confirmó una compra de US$5. No llegó ningún aviso de degradación después. |
| Railway | Pagos de US$20 rechazados el 04-11, 09-11 y 14-11. El 14-11 a las 02:28 UTC detuvo todos los despliegues, con el motivo «Customer cancelled subscription». El correo sigue sin leer. |
| Resend | El 08-11 el dominio envió 5 correos. La firma DKIM pasa. |
| NIC Chile | Nada en los últimos 30 días. |
| Alertas de monitoreo | Ninguna, de ningún servicio. |
| Correos del propio sitio | Ninguno llega a tu buzón. |

## 3. Hallazgos, por importancia

### 3.1 Railway detuvo todo el 14-11 y tiene un aviso de seguridad sin leer (alta)

- En Railway hay un proyecto llamado «kickoffiva» con una base MySQL marcada como «production». Seguía activo el 12-11.
- El 22-10 Railway avisó de una intrusión en la que pudieron obtenerse claves y credenciales guardadas ahí, y pidió cambiarlas todas. Ese correo también está sin leer.
- **¿Afecta al sitio de hoy?** Por la documentación del proyecto, el sitio actual usa una base PostgreSQL en Google Cloud, y Railway era del sistema anterior. Hoy el sitio responde desde Google Cloud. Lo que no pude confirmar desde afuera es que nada del sitio actual dependa todavía de Railway.
- **Qué hacer:** en el PC, revisar la configuración de Cloud Run (sin mostrar valores) para confirmar que no apunta a Railway. Y cambiar las claves que hayan estado en Railway, entre ellas la de Resend. Esto ya estaba pendiente desde el informe del 09-11.

### 3.2 No hay ninguna alerta configurada (media)

En 60 días no llegó ni un correo de monitoreo, de errores ni de presupuesto. Si el sitio se cae, nadie se entera.
**Qué hacer:** una alerta de disponibilidad y una de presupuesto en Google Cloud, y las notificaciones de Cloudflare, hacia un buzón que se revise.

### 3.3 El contador de firmas marca 0 (media)

`/api/firmas/total` devuelve 0 en total y 0 hoy. Desde afuera no se distingue entre «no hay firmas» y «la consulta falla y devuelve 0». Se aclara con los registros o con la base.

### 3.4 La fuente de /2 no tiene respaldo fuera del PC (alta para la continuidad)

- No hay control de versiones. La carpeta `.git` que aparece en tu Drive es un repositorio vacío, creado el 14-11, y está en la carpeta de la versión antigua.
- Una propuesta del 11-11 indica que hay claves copiadas en un archivo del PC (lo dice una línea de la configuración del Worker). No se abrió ni se copió nada.
- **Qué hacer:** respaldar la carpeta `deploy\cloudflare-estatico` fuera del PC, sin los archivos de claves. Pasar las claves a un gestor de contraseñas.

### 3.5 Detalles técnicos, para antes de que /2 pase a ser la oficial (baja)

- Cloudflare guarda por 4 horas los errores 404 de `/static/` en la oficial. Si alguien pide un archivo nuevo antes de publicarlo, el error puede seguir saliendo hasta 4 horas después.
- En /2, los archivos estáticos no se guardan en el navegador (se revalidan en cada visita). En la oficial duran 24 horas.
- La respuesta 503 de `/2/api/sii/estado` no trae las cabeceras de seguridad que sí traen las demás.

## 4. Sobre la fuente de /2

Lo que consta en documentos:

- El Worker de Cloudflare `kickoffiva-nuevo` está en el PC, en `C:\Users\claud\Documents\agente-litigante-cl\marketing\kickoffiva\kickoffiva-gcp\deploy\cloudflare-estatico`, con `wrangler.jsonc`, `worker\` y `dist\`.
- Se publica con `npx wrangler@4 deploy` desde esa carpeta. Según la guía de despliegue, ese Worker atiende todo `www.kickoffiva.cl`, no solo /2.

Lo que no consta en ningún documento al que yo llegue:

- Cómo se generaron y publicaron las páginas de /2 el 13-11.
- Si existen `TRASPASO-2026-11-13.md` y el respaldo `kickoffiva-gcp_2026-11-17.zip`: no están en el Drive.

En tu Drive hay un zip del 09-11, `kickoffiva-PC-ultima-version-2026-11-09.zip` (17,5 MB), que probablemente trae el Worker como estaba antes de /2. El conector no descarga archivos de más de 10 MB, así que no pude abrirlo.

## 5. Lo que falta y cómo se hace

Solo desde el PC, con la sesión de Claude que corre ahí:

1. Leer los registros de Google Cloud Run de los últimos 14 días: errores, respuestas 5xx, rutas con fallas y arranques.
2. Ver la versión publicada del Worker de Cloudflare y sus registros.
3. Ubicar la fuente de /2 y comprobar que genera lo que está publicado.

Los comandos exactos, todos de solo lectura, van en el archivo adjunto `comandos-registros-solo-lectura.ps1`.

Limitación de Cloudflare: sus registros en vivo solo muestran lo que pasa en el momento. Para ver 14 días hacia atrás se necesita su analítica, con un permiso de solo lectura.
