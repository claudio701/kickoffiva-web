# PASO A PASO — Subir KickoffIVA + Landing a kickoffiva.cl

**Tiempo estimado:** 60–90 minutos · **Dificultad:** media (seguir en orden, sin saltarse pasos)
**Qué contiene este zip:** app completa corregida + landing de captación ya integrada (`app-web/public/multa-f29/index.html`) + Android + documentos + runbooks.

> 📌 La guía técnica detallada de cada paso está en **DEPLOY.md** (mismo zip). Este documento es la ruta ejecutiva: qué hacer, en qué orden y cómo verificar. Las secciones (a)–(j) citadas son las de DEPLOY.md.

---

## ANTES DE EMPEZAR — ten a mano

1. ✅ Este zip descomprimido en tu computador
2. ✅ El archivo `.env` CONFIDENCIAL real (el que resguardaste fuera del respaldo)
3. ✅ Acceso a tu cuenta de **nic.cl** (donde compraste kickoffiva.cl)
4. ✅ Acceso a la plataforma donde corre la app hoy (panel Kimi)
5. ✅ Tus claves de **Transbank Webpay** (producción) y **Meta WhatsApp**

---

## PASO 1 — DNS (15 min + propagación) · DEPLOY.md sección (a)

1. Entra a **nic.cl** → tu dominio kickoffiva.cl → delega los nameservers a **Cloudflare** (crear cuenta gratis, agregar sitio, copiar los 2 NS que te da Cloudflare y pegarlos en nic.cl).
2. En Cloudflare: crea el registro que apunte kickoffiva.cl (y www) a la plataforma, según indique el panel de dominio custom (sección b).
3. SSL/TLS en Cloudflare: modo **Full (strict)**.
4. ⏳ Espera propagación (minutos a horas). Verifica: `nslookup kickoffiva.cl` debe responder con los NS de Cloudflare.

## PASO 2 — Dominio custom en la plataforma · sección (b)

1. En el panel de la plataforma: agrega **kickoffiva.cl** como dominio personalizado de la app.
2. **Actualiza el redirect de OAuth**: la URL de retorno debe quedar `https://kickoffiva.cl/api/oauth/callback` (si queda la URL antigua `*.kimi.pro`, el login fallará).
3. Sube el código de este zip como nueva versión de la app (mismo mecanismo con que subiste la versión actual).

## PASO 3 — Variables de entorno + rotación de secretos · secciones (c) y (d) ⚠️ OBLIGATORIO

1. Configura las variables según `.env.example` con tus valores reales del `.env` resguardado.
2. **Genera `ENCRYPTION_KEY` nuevo**: `openssl rand -hex 32`
3. Rota en este orden exacto: `ENCRYPTION_KEY` → correr re-cifrado → `APP_SECRET` nuevo → password de la base de datos. *(Si saltas este paso, los secretos que estuvieron expuestos en el respaldo antiguo siguen válidos — es el hallazgo más grave de la auditoría.)*

## PASO 4 — Base de datos · sección (e)

1. Aplica SOLO la tabla nueva en TiDB (la base ya existe):

```sql
CREATE TABLE IF NOT EXISTS cron_ejecuciones (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  clave VARCHAR(120) NOT NULL,
  ejecutadoAt TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY cron_clave_idx (clave)
);
```

2. Corre el re-cifrado de documentos con el `ENCRYPTION_KEY` nuevo: `npm run reencrypt`

## PASO 5 — Webpay producción · sección (f)

Cambia las credenciales de ambiente de integración a **producción** (código de comercio + API key de Transbank producción). Sin esto, los cobros NO son reales.

## PASO 6 — Notificaciones · sección (g)

Configura `SMTP_*` (correo) y las variables de WhatsApp (`WHATSAPP_TEMPLATE` incluida) según sección (g).

## PASO 7 — Verificación final ✅ (no te saltes ninguna)

Abre en tu navegador y confirma **todas**:

| URL | Debe mostrar |
|---|---|
| `https://kickoffiva.cl` | La app (login) cargando con HTTPS válido |
| `https://kickoffiva.cl/multa-f29/` | **La landing nueva**: calculadora de multa funcionando |
| `https://kickoffiva.cl/multa-f29/` → calcular → botón verde | Abre WhatsApp a **+56 9 9920 0084** con mensaje pre-escrito |
| Login con tu cuenta | Entra sin errores (OAuth con dominio nuevo) |
| `https://kickoffiva.cl/api/health` (o ping) | Respuesta 200 |

## PASO 8 — Android (cuando quieras, no bloquea) · sección (h)

El APK/AAB ya apunta a kickoffiva.cl y la huella SHA-256 ya está en `assetlinks.json`. El keystore está en la carpeta `entrega-android` (fuera de este zip, guárdalo como oro — sin él no puedes actualizar la app en Play Store).

---

## Problemas comunes

| Síntoma | Causa probable | Solución |
|---|---|---|
| Login falla tras el cambio de dominio | Redirect OAuth antiguo | Paso 2.2 — actualizar callback |
| `/multa-f29/` da 404 | La build no incluyó `public/` | Verificar que `app-web/public/multa-f29/index.html` exista antes de build |
| Cobros no descuentan | Webpay sigue en integración | Paso 5 |
| No llegan correos/WhatsApp | Variables SMTP/WhatsApp vacías | Paso 6 |
| Error al descifrar documentos | ENCRYPTION_KEY rotado sin re-cifrar | Paso 4.2 (`npm run reencrypt`) |

---

**Checklist final:** DNS ✅ → dominio custom ✅ → secretos rotados ✅ → cron_ejecuciones ✅ → Webpay prod ✅ → notificaciones ✅ → verificación de las 5 URLs ✅
