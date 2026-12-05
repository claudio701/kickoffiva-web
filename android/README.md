# KickoffIVA para Android

App nativa Android de KickoffIVA: contenedor de confianza (WebView) del sitio
publicado, con identidad de marca (negro carbón `#0C0C0A` + ácido `#D2FD78`),
ícono propio, splash, selector de archivos nativo (antecedentes y certificado
.pfx) y apertura de OAuth/Webpay en pestaña personalizada que vuelve a la app.

## Estructura

```
android/
├── settings.gradle / build.gradle        # proyecto Gradle (AGP 8.5.2, JDK 17)
└── app/
    ├── build.gradle                      # applicationId cl.kickoff.iva, minSdk 24, target 34
    └── src/main/
        ├── AndroidManifest.xml           # SITE_URL + Digital Asset Links (autoVerify)
        ├── java/cl/kickoff/iva/MainActivity.java
        └── res/                          # íconos mipmap (todas las densidades), splash, colores
```

## Compilar (con Android SDK instalado)

```bash
export ANDROID_HOME=/ruta/al/android-sdk
gradle assembleDebug      # APK de prueba en app/build/outputs/apk/debug/
gradle bundleRelease      # AAB para Google Play (firmado)
```

## Antes de publicar (checklist)

1. **Dominio final**: cambiar `kickoffiva.kickoff.cl` en
   `AndroidManifest.xml` (meta-data SITE_URL + data host) por el dominio real
   publicado de KickoffIVA.
2. **Certificado de firma**: generar keystore de producción
   (`keytool -genkey -v -keystore kickoffiva.keystore -alias kickoff -keyalg RSA -keysize 2048 -validity 10000`)
   y firmar el AAB. Guardar el keystore fuera del repositorio.
3. **Digital Asset Links**: obtener la huella SHA-256 del certificado de firma
   (`keytool -list -v -keystore kickoffiva.keystore`) y reemplazar el
   placeholder en `public/.well-known/assetlinks.json` del sitio web. Con eso,
   los links al dominio abren directo en la app.
4. **Google Play Console**: crear app, subir el AAB firmado, completar ficha
   (capturas, descripción, política de privacidad — obligatoria para apps con
   login y pagos), declaración de datos y clasificación de contenido.
5. **Webpay en producción**: la app ya deriva el pago a Webpay en pestaña
   personalizada; cuando Transbank esté en producción (TBK_AMBIENTE=production
   en el servidor), funciona igual sin cambios en la app.

## Notas

- El sitio web es la fuente única de verdad: cualquier mejora de la web llega
  a la app sin republicar (solo se republica si cambia dominio o ícono).
- minSdk 24 = cubre ~99% de los Android activos en Chile.
