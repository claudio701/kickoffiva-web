# 07 - Medición y embudo hacia el 10% (≈128.700 mipymes)

## Qué se mide hoy (revisado en `static/js/sitio.js`, `templates/inicio.html`, `base.html`)
- Google Analytics 4 solo se carga si el servidor entrega `ga4_id` Y la persona acepta cookies. Si lo rechaza (o no hay ID), no se mide nada. Si hay ID en producción: **sin respaldo**.
- Aun con GA4 activo, el código solo manda la visita a la página. **No registra ningún evento**: ni clics, ni envíos de formulario.
- No se guardan UTM (origen de la visita). Lo único que viaja es `ref` en la firma.
- El número confiable es el del servidor: `/api/firmas/total` (firmas confirmadas y "hoy"). Hoy en 0.

## 1) Cambios concretos, por impacto
1. **Capturar el origen.** En `sitio.js`, al cargar, guardar `utm_source`, `utm_medium`, `utm_campaign` y `ref` en localStorage y enviarlos junto con `datos` en el POST de `/api/firmas`. Sin esto no sabremos si funciona YouTube, TikTok o el boca a boca.
2. **Eventos en GA4** (nombre exacto, dónde se dispara):
   - `firma_iniciada`: primer foco en `#firma-form`.
   - `firma_enviada`: submit exitoso del `#firma-form`.
   - `firma_confirmada`: cuando `estado=confirmada` (ya existe en el código).
   - `diagnostico_resultado`: `render()` con algo marcado (`#resultado`).
   - `whatsapp_clic`: clic en `#calc-wa`, en el botón de WhatsApp del diagnóstico y en "Quiero el plan" (agregar `data-evento` a cada uno).
   - `caso_gratis_clic`: enlace "Postula por WhatsApp" (`.caso-gratis`).
   - `calculadora_usada`: primer cambio en `#iva`, `#meses` o `#tasa`.
   - `kidzalito_abierto`: botones `data-abrir-kidzalito`.
   - `compartir_clic`: botones de compartir tras firmar.
3. **Contar en el servidor, no solo en GA4.** Guardar `ref`/UTM junto a cada firma; así la medición no depende de que acepten cookies.
4. **Prueba antes de lanzar:** firmar de verdad con un correo propio y revisar que cada evento aparezca.

## 2) Los 6 números de cada semana
1. Firmas confirmadas (acumulado y de la semana).
2. Tasa de confirmación: confirmadas / enviadas (el correo de confirmación puede perder firmas).
3. Visitas únicas por origen (YouTube, TikTok, WhatsApp, directo).
4. Conversión visita a firma enviada.
5. Consultas por WhatsApp (clics en los botones de contacto).
6. Clientes que pagan (cualquier servicio) y su ticket promedio.

## 3) Embudo realista (todo lo marcado SUPUESTO es una hipótesis, no un dato)
| Etapa | Supuesto de paso | Para 1.000 firmas |
|---|---|---|
| Visitas únicas | - | 25.000 (SUPUESTO) |
| Firma enviada | 5% (SUPUESTO) | 1.250 |
| Firma confirmada | 80% (SUPUESTO) | 1.000 |
| Pide revisar su caso | 10% de las firmas (SUPUESTO) | 100 |
| Consulta por WhatsApp | 50% (SUPUESTO) | 50 |
| Cliente que paga | 20% (SUPUESTO) | 10 |

Dato real: ningún porcentaje tiene historial; hoy el contador está en 0. Las dos primeras semanas sirven para reemplazar estos supuestos por datos reales.

## 4) Meta razonable a 90 días
- **1.000 firmas confirmadas** (primer hito que ya usa el contador) = 0,08% de las mipymes. Es un punto de partida, no el 10%.
- Llegar al 10% (≈128.700) y a las 50.000 firmas no es alcanzable en 90 días con lo que hay; es un objetivo de varios años. Fijar metas anuales después de ver 90 días de datos reales.
- Meta secundaria (SUPUESTO): 10 clientes que pagan.

## 5) Precio y público
La micro promedio vende ~44 UF/mes; $500.000 al mes no es pagable para ella. Por eso la firma, la calculadora, el diagnóstico y Kidzalito deben ser la puerta gratuita, y el pago, solo para casos urgentes (multa, anotación). Medir por separado cuántos pagan el servicio puntual ($129.000 a $249.000) frente al Plan a Todo Evento.

## Qué NO tocar
- Validación de RUT, antispam `empresa_web` y mensajes de error del formulario.
- La regla de cookies: GA4 solo con consentimiento.
- La fórmula de la calculadora (igual a `kiko/calculos.py`).
- Los textos "Sé de los primeros en firmar" mientras el contador esté en 0.

## Dudas para el dueño
1. ¿Hay un ID de GA4 real configurado en producción?
2. ¿Aceptas guardar el origen (UTM/ref) junto a cada firma, avisándolo en la política de privacidad?
3. ¿Qué cuenta como éxito en 90 días: firmas o clientes que pagan?
