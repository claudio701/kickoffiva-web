# DEPLOY.md — Runbook de salida a producción de KickoffIVA

Guía "lista para subir" para dejar KickoffIVA operativo en
**https://kickoffiva.cl** (webapp Node 20 + TiDB) y publicar la app Android
(`cl.kickoff.iva`) en Google Play. Ejecuta los pasos **en orden**.

---

## (a) DNS — nic.cl + Cloudflare

1. En **nic.cl** (registrante de `kickoffiva.cl`): configurar los nameservers
   que Cloudflare asigne al agregar el dominio a tu cuenta
   (`xxx.ns.cloudflare.com`, `yyy.ns.cloudflare.com`). La propagación en nic.cl
   puede tardar hasta 24 h.
2. En **Cloudflare → DNS → Records**, crear:
   - `CNAME  kickoffiva.cl  →  ge3vdzevze6eq.kimi.pro` (o el target que indique
     la plataforma), **proxy activado** (nube naranja).
   - `CNAME  www  →  kickoffiva.cl` (proxy activado), para que
     `www.kickoffiva.cl` también resuelva (la app Android lo acepta en sus
     App Links).
   - Cloudflare aplanar el CNAME del apex automáticamente (CNAME flattening).
3. En **Cloudflare → SSL/TLS**: modo **Full** (estricto si el origen tiene
   certificado válido). Activar "Always Use HTTPS".

---

## (b) Plataforma Kimi — dominio custom y OAuth

1. En el panel de la plataforma Kimi: agregar el dominio custom
   `kickoffiva.cl` al proyecto y esperar la verificación (requiere el CNAME
   del paso anterior ya propagado).
2. **Autorizar el redirect OAuth** de producción:
   ```
   https://kickoffiva.cl/api/oauth/callback
   ```
   Sin este redirect autorizado, el login con Kimi fallará tras el cambio de
   dominio.
3. Confirmar que `APP_ID` y `APP_SECRET` del servidor corresponden a la app
   Kimi de producción (y sus pares `VITE_APP_ID` / `VITE_KIMI_AUTH_URL` en el
   build del front).

---

## (c) Variables de entorno

Copiar `app-web/.env.example` como referencia y configurar en el orquestador
(variables de entorno del PaaS/contenedor; **nunca** un `.env` dentro de la
imagen — el `.dockerignore` lo excluye a propósito):

```bash
PUBLIC_URL=https://kickoffiva.cl
APP_ID=...
APP_SECRET=<nuevo, ver paso (d)>
ENCRYPTION_KEY=<nueva: openssl rand -base64 32>
DATABASE_URL=mysql://<usuario>:<password>@<host>.tidbcloud.com:4000/<base>?ssl=...
KIMI_AUTH_URL=...
KIMI_OPEN_URL=...
VITE_APP_ID=...
VITE_KIMI_AUTH_URL=...
OWNER_UNION_ID=...
PORT=3000
TBK_AMBIENTE=integration   # hasta completar el paso (f)
TBK_COMMERCE_CODE=597055555532
TBK_API_KEY=579B532A7440BB0C9079DED94D31EA1615BACEB56610332264630D42D0A36B1C
SMTP_HOST=... ; SMTP_PORT=587 ; SMTP_USER=... ; SMTP_PASS=... ; SMTP_FROM=...
WHATSAPP_TOKEN=... ; WHATSAPP_PHONE_ID=... ; WHATSAPP_TEMPLATE=...
```

---

## (d) ROTACIÓN DE SECRETOS (obligatoria antes del lanzamiento)

> El `.env` viejo circuló en un respaldo: **todos** los secretos deben
> considerarse comprometidos. El orden importa — si rotas `APP_SECRET` antes
> de re-cifrar, las credenciales SII/documentos quedan ilegibles.

1. **Configurar `ENCRYPTION_KEY` nueva** (independiente de `APP_SECRET`) y
   re-cifrar los datos sensibles a v2:
   ```bash
   cd app-web
   ENCRYPTION_KEY=<nueva> APP_SECRET=<actual> npx tsx api/scripts/reencrypt.ts
   ```
   El script re-cifra credenciales SII (`sii_credentials`), certificados
   (`sii_certificates`) y documentos al formato v2 derivado de
   `ENCRYPTION_KEY`. (Si `ENCRYPTION_KEY` no está definida, el cifrado cae a
   `APP_SECRET` — exactamente lo que queremos dejar atrás.)
2. **Luego** rotar `APP_SECRET` (firma JWT de sesiones) y la **contraseña de
   `DATABASE_URL`** en el panel de TiDB Cloud; actualizar ambas variables en
   el orquestador.
   ⚠️ Rotar `APP_SECRET` **invalida todas las sesiones activas**: los usuarios
   deberán volver a iniciar sesión. Avísalo si ya hay usuarios.
3. **Redeploy** de la webapp con las variables nuevas y verificar login +
   descifrado de credenciales SII de un usuario de prueba.
4. Rotar también los tokens secundarios si aparecían en el respaldo:
   `TBK_API_KEY`, `SMTP_PASS`, `WHATSAPP_TOKEN`.

---

## (e) Migraciones de base de datos

Hay una tabla nueva (`cron_ejecuciones`, dedup persistente del cron). Antes
del primer deploy con este código:

```bash
cd app-web
npm run db:generate   # genera la migración SQL desde db/schema.ts
npm run db:migrate    # aplica contra TiDB (usa DATABASE_URL)
```

> Las relaciones de `db/relations.ts` son solo a nivel de query (Drizzle
> relations): **no** crean foreign keys físicas ni modifican el DDL.

---

## (f) Webpay producción (Transbank)

1. Completar la **certificación de comercio** ante Transbank (formulario de
   afiliación Webpay Plus + validación del flujo en ambiente de integración).
2. Recibidas las credenciales propias, configurar:
   ```bash
   TBK_AMBIENTE=production
   TBK_COMMERCE_CODE=<código de comercio propio>
   TBK_API_KEY=<api key propia>
   ```
3. Hacer una compra real de prueba con tarjeta y confirmar el estado
   `autorizada` en `pagos_webpay` antes de anunciar el pago con tarjeta.

---

## (g) Notificaciones (correo + WhatsApp)

1. **SMTP transaccional**: crear cuenta en Brevo o Resend, verificar el
   dominio `kickoffiva.cl` (SPF/DKIM/DMARC en Cloudflare DNS) y configurar
   `SMTP_HOST/PORT/USER/PASS/FROM`.
2. **WhatsApp (Meta Cloud API)**: crear la plantilla de mensaje en el panel de
   Meta Business, esperar su aprobación y configurar su nombre exacto en
   `WHATSAPP_TEMPLATE`, junto con `WHATSAPP_TOKEN` (token permanente) y
   `WHATSAPP_PHONE_ID`.
3. Probar ambos canales con un usuario de prueba (preferencia `ambos` en
   `notif_prefs`).

---

## (h) Android — release firmado y Google Play

El keystore de producción **no está en el repo**: vive custodiado fuera
(ver `CREDENCIALES_KEYSTORE.txt` en la entrega segura). Sus credenciales se
pasan a Gradle por `gradle.properties` local (no commiteado) o por variables
de entorno. Si faltan las cuatro propiedades, el build release compila **sin
firmar** y solo emite una advertencia.

```bash
cd android
export KICKOFF_KEYSTORE=/ruta/segura/kickoffiva-release.keystore
export KICKOFF_STORE_PASSWORD=...
export KICKOFF_KEY_ALIAS=kickoff
export KICKOFF_KEY_PASSWORD=...
gradle bundleRelease
# AAB firmado en: app/build/outputs/bundle/release/app-release.aab
```

Si el keystore aún no existe, generarlo (una sola vez, fuera del repo):

```bash
keytool -genkeypair -v \
  -keystore kickoffiva-release.keystore \
  -alias kickoff -keyalg RSA -keysize 2048 -validity 10000 \
  -dname "CN=KickoffIVA, O=KickoffIVA, C=CL"
keytool -list -v -keystore kickoffiva-release.keystore -alias kickoff \
  | grep SHA256   # huella para public/.well-known/assetlinks.json
```

Luego, en **Play Console**:

1. Crear la app `cl.kickoff.iva` y subir el AAB firmado.
2. **Activar Play App Signing** (Google guarda la llave de firma final;
   permite recuperación ante pérdida de la llave de subida).
3. **Política de privacidad obligatoria**: registrar la URL
   `https://kickoffiva.cl/privacidad` en la ficha de Play Console.
4. Completar el formulario **Data safety** (la app maneja datos financieros,
   credenciales tributarias y archivos subidos por el usuario).
5. Verificar que `https://kickoffiva.cl/.well-known/assetlinks.json` responde
   con la huella SHA-256 del certificado para que los App Links abran
   directo en la app.

---

## (i) Post-launch

1. **Monitoreo**: Sentry (backend + front) y UptimeRobot sobre
   `https://kickoffiva.cl` con alerta a correo/WhatsApp del equipo.
2. **Respaldos**: activar snapshots automáticos en TiDB Cloud y probar una
   restauración antes del primer cierre mensual real.
3. **Legal**: revisión de abogado del contrato de servicio; completar los
   placeholders `[RAZÓN SOCIAL]` en `/terminos` y `/privacidad` antes de
   recibir clientes.

---

## (j) Verificación previa al deploy

```bash
cd app-web
npm install
npm run check    # type-check completo (tsc -b)
npm run build    # build Vite + bundle del servidor (dist/boot.js)
npm start        # levanta en NODE_ENV=production, puerto PORT
```

Checklist final:

- [ ] `https://kickoffiva.cl` responde con SSL válido y login OAuth funciona.
- [ ] `https://kickoffiva.cl/.well-known/assetlinks.json` devuelve JSON válido
      con la huella SHA-256 del keystore de release.
- [ ] Secretos rotados en el orden del paso (d) y redeploy hecho.
- [ ] Migraciones aplicadas (`cron_ejecuciones` existe en TiDB).
- [ ] Correo y WhatsApp de prueba recibidos.
- [ ] AAB firmado subido a Play Console con Play App Signing activado.

---

## Nota del orquestador (integración 17-sep-2026)

- **Migraciones**: `db/migrations/0000_*.sql` es el baseline COMPLETO (incluye la nueva `cron_ejecuciones`). Como la BD de TiDB ya existe (creada con `db:push`), NO corras `db:migrate` a ciegas: crea solo la tabla nueva ejecutando manualmente el bloque `CREATE TABLE cron_ejecuciones` de ese archivo, o marca el baseline como aplicado con `drizzle-kit migrate` tras una BD fresca.
- **Login OAuth**: el botón de login ahora pasa por `/api/oauth/login` (state firmado + nonce). Tras cambiar de dominio, el redirect autorizado en la plataforma Kimi debe ser `https://kickoffiva.cl/api/oauth/callback`.
- **Verificado en integración**: `npm run check` (0 errores), `npm run build` OK, smoke test del servidor: ping 200, home 200, mutación sin Origin bloqueada 403.
