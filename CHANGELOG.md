# CHANGELOG — Corrección total KickoffIVA (17-sep-2026)

Todos los hallazgos de la auditoría (`Auditoria_KickoffIVA.md`) corregidos. Verificado: `npm run check` 0 errores, `npm run build` OK, smoke test del servidor OK.

## Seguridad (agente A)
- **crypto.ts v2**: llave dedicada `ENCRYPTION_KEY` + sal aleatoria por registro (antes: APP_SECRET con sal estática). `decryptSecret` sigue leyendo el formato v1 → datos existentes no se pierden.
- **Script `npm run reencrypt`**: migra credenciales SII, certificados y documentos a v2. Ejecutar tras configurar `ENCRYPTION_KEY`, ANTES de rotar `APP_SECRET`.
- **Sesión 1 año → 30 días** (JWT y cookie).
- **OAuth con state firmado HMAC + nonce de un solo uso** (cookie 10 min): cierra el open-redirect/CSRF de login. El login ahora inicia en `/api/oauth/login`.
- **`originGuard`** en `/api/trpc/*`: mutaciones sin Origin/Referer válido reciben 403 (anti-CSRF).
- **`Errors` ahora son `Error` reales** (antes objetos planos lanzados con throw).
- **Documentos tributarios cifrados en reposo** (`solicitud_docs`): se cifran al subir, se descifran al descargar; compatibles con base64 legado.
- **`.env` fuera del paquete y del Docker**: `.dockerignore` actualizado + `.env.example` documentado. Recordatorio: `.env` viejo comprometido → rotar secretos (orden en DEPLOY.md).

## Backend operativo (agente B)
- **Cron en hora Chile** (`America/Santiago` vía Intl): recordatorios día 28 y 10-12 ya no dependen de la TZ del servidor.
- **Dedup persistente del cron** (tabla nueva `cron_ejecuciones`): un reinicio ya no reenvía avisos.
- **Webpay**: verificación de monto en el commit (monto ≠ cotización → pago rechazado + alerta), `consultarEstado(token)` nuevo, timeout 10 s + reintento en llamadas a Transbank.
- **Reconciliación automática**: pagos `creada` >30 min se consultan y cierran/abortan solos cada hora.
- **SMTP casero → nodemailer**; **WhatsApp por plantilla** (`WHATSAPP_TEMPLATE`, es_CL) con fallback a texto.
- **Rate limiting** (10/min OAuth, 120/min tRPC) y **bodyLimit 50 MB → 10 MB**.

## Frontend (agente C)
- Bug React `useMemo` con side-effects → `useEffect` (Cierre.tsx).
- **Disclaimer "prevalece la constancia del SII"** junto a las cifras calculadas (app y calculadora).
- **Botón "Compártelo"** real en la calculadora del dolor (navigator.share + portapapeles + toast).
- **Garantía anti-multa alineada al contrato** (Cláusula Sexta: 10 días hábiles o devolución 50% del fee). OJO: el copy ya NO dice "la pagamos nosotros" — decisión legal; si el negocio prefiere la promesa fuerte, hay que subir el contrato al nivel de la web, no al revés.
- **Páginas /terminos y /privacidad** nuevas (Ley 19.628 y 21.719), linkeadas en footer. Completar placeholders [RAZÓN SOCIAL] antes de publicar.
- Login con copy neutro "Accede a tu cuenta de KickoffIVA".
- Código muerto eliminado (AuthLayout×2); precio del plan .md unificado ("desde $500.000").

## Android + infra (agente D)
- **Dominio final `https://kickoffiva.cl/`** en los 3 puntos (Manifest ×2 + MainActivity); App Links para kickoffiva.cl y www.
- **Tema AppCompat corregido** (crash potencial de primer arranque eliminado).
- **`allowBackup="false"`**; `.gitignore` Android; `local.properties` fuera del repo.
- **Firma release** por `KICKOFF_KEYSTORE`/`KICKOFF_STORE_PASSWORD`/`KICKOFF_KEY_ALIAS`/`KICKOFF_KEY_PASSWORD`.
- **Keystore de producción generado**: `entrega-android/kickoffiva-release.keystore` + credenciales en `entrega-android/CREDENCIALES_KEYSTORE.txt` (custodiar, NO subir a repos).
- **assetlinks.json** con la huella SHA-256 real del keystore.
- **relations.ts** completo (relaciones Drizzle a nivel query, sin FKs físicas).
- **DEPLOY.md**: runbook completo de salida a producción (DNS, OAuth, secretos, migraciones, Webpay, notificaciones, Play Console).

## Pendiente fuera del código (manual, en DEPLOY.md)
1. Rotar `APP_SECRET` y password de TiDB (orden correcto documentado).
2. DNS Cloudflare + dominio custom + redirect OAuth en la plataforma.
3. Certificación Webpay producción; credenciales SMTP/WhatsApp.
4. Compilar AAB Android (`gradle bundleRelease`) en máquina con Android SDK.
5. Revisión de abogado del contrato + completar placeholders legales.
