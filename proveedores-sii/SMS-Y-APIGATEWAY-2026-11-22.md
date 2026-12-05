# SMS de verificación y API Gateway (SII): investigación al 22-11-2026

## Resumen para el dueño (6 líneas)

1. **SMS principal: Google Identity Platform / Firebase Phone Auth.** Cuesta unos US$0,03 por SMS a Chile y los primeros 10 SMS de cada día son gratis. Genera y valida el código por nosotros y corre en el mismo Google Cloud que ya usamos. 1.000 verificaciones al mes salen en torno a US$21.
2. **Respaldo: código por WhatsApp con la plantilla de autenticación de Meta.** Cuesta entre US$0,020 y US$0,023 por mensaje en Chile y reutiliza el envío por WhatsApp que ya tenemos. Si se quiere un respaldo que sea SMS, la alternativa es Twilio Verify, a unos US$0,13 por verificación.
3. **Ningún proveedor permite en Chile un remitente con nombre (ej. "KICKOFF").** El SMS siempre llega desde un número. Los proveedores chilenos son más baratos (desde $6 a $9 CLP por SMS), pero ninguno publica un producto de verificación ni un acuerdo de protección de datos.
4. **API Gateway funciona, pero hay que ajustar nuestro conector.** Todas las consultas al SII son POST, no GET, y la clave tributaria del cliente va en el cuerpo de cada llamada. API Gateway dice que no la guarda en disco.
5. **Desde agosto de 2025, API Gateway exige un proxy propio.** Es un servidor con IP fija y el puerto 3128 abierto. Cloud Run no sirve para eso, así que habrá que arrendar una máquina virtual pequeña.
6. **Costos de API Gateway:** 1 crédito = $1.000 CLP neto. Cada producto (RCV, F29, etc.) cobra 10 créditos al mes de base. Cada consulta cuesta poco: $15 un detalle RCV, $300 los estados del F29. No ofrece SLA, permite 60 consultas por minuto y guarda los datos en EE.UU. (AWS Ohio).

---

## PARTE A: SMS con código de verificación (OTP) a +56 9

### A.1 Tabla comparativa (precios vistos el 22-11-2026)

| Proveedor | Precio por SMS a Chile | ¿Producto de verificación (genera y valida el código)? | Remitente alfanumérico en Chile | Notas | Fuente |
|---|---|---|---|---|---|
| **Twilio Programmable SMS** | US$0,0797 por segmento (móvil). Los mensajes fallidos pagan US$0,001. La protección contra "SMS pumping" cuesta US$0,025 adicional. | No (para eso está Verify) | **No.** Los operadores no lo soportan; el mensaje sale desde un número largo aleatorio. Se puede usar un número largo chileno (sin marketing, sin mensajes concatenados, máximo 10 mensajes por minuto por número). | Twilio no ofrece códigos cortos en Chile. | https://www.twilio.com/en-us/sms/pricing/cl · https://www.twilio.com/en-us/guidelines/cl/sms |
| **Twilio Verify** | US$0,05 por verificación exitosa más el costo del canal. Twilio no publica la tarifa de canal para Chile en la página de Verify y remite a la tabla internacional de SMS. **Inferencia:** unos US$0,0797, es decir, ≈US$0,13 por verificación. | **Sí** (SMS, WhatsApp, voz, email). El intento de SMS se cobra aunque falle. | Igual que Twilio SMS | Es una API REST simple con SDK de Python. WhatsApp también es canal de Verify. | https://www.twilio.com/en-us/verify/pricing |
| **Amazon SNS / AWS End User Messaging SMS** | **No consta.** El precio está solo en un CSV descargable que no se pudo leer. | No (no tiene un producto de verificación equivalente) | **No.** Chile admite códigos cortos y largos, pero no Sender ID. Un número largo cuesta US$21 al mes y tarda unas 3 semanas en habilitarse. Un código corto dedicado cuesta US$253 de instalación más US$253 al mes y tarda unas 16 semanas. | AWS advierte que en cada país usa un único operador socio, lo que es un punto único de falla. | https://docs.aws.amazon.com/sms-voice/latest/userguide/phone-numbers-sms-by-country.html · https://aws.amazon.com/end-user-messaging/pricing/ |
| **Google Identity Platform / Firebase Phone Auth** | **US$0,03 por SMS enviado** a Chile (CL), según la tabla de precios. Los primeros 10 SMS de cada día no se cobran. Se paga por SMS enviado, no por verificación exitosa. Un snapshot antiguo mostraba US$0,07, así que hay que confirmar en la consola. | **Sí.** Genera, envía y valida el código. El backend en Python verifica el token con firebase-admin. | No consta (el remitente lo maneja Google) | El flujo parte en el navegador (SDK web con reCAPTCHA), no en un backend puro. El texto del SMS no se puede personalizar libremente. | https://cloud.google.com/identity-platform/pricing (precio leído vía buscador: la página no se pudo extraer directamente) |
| **Vonage Verify** | €0,052 / US$0,06084 por verificación exitosa, más las tarifas de mensajería, que se cobran aparte. La tarifa SMS para Chile: **No consta**. | **Sí** (incluye WhatsApp y Silent Auth) | No consta | — | https://www.vonage.co.uk/communications-apis/verify/pricing |
| **Infobip** | €0,07572 (≈US$0,088) por SMS: es el promedio de las redes chilenas. Página actualizada el 16-11-2026. | Tiene producto 2FA, pero su precio **no consta** (hay que pedirlo a ventas). | No consta | Ofrece precio por red dentro del portal. | https://cdn-web.infobip.com/uploads/markdown-exports/www.infobip.com/sms/pricing.md |
| **Bird (ex MessageBird)** | **No consta** (hay que contactar a ventas). | Verify no cobra una tarifa propia: solo se paga el canal (SMS, WhatsApp o email), y la validación del código es gratis. | **No.** El nombre alfanumérico se reemplaza por un número aleatorio. El número largo es bidireccional y no requiere registro. | Prohíbe el tráfico político, adulto y de alcohol. | https://bird.com/products/verify/pricing · https://bird.com/hi-in/utpad/sms/destinations/chile |
| **Plivo** (referencia de mercado) | Entel US$0,0688 · Movistar US$0,0630 · Claro US$0,0670 · "Chile-Others" US$0,0694. WOM no aparece por separado. | No | No consta | — | https://www.plivo.com/sms/pricing/cl/ |
| **SMS Barato (Mobilelink Telecomunicaciones SpA, Chile)** | "Desde $6 neto por SMS". La bolsa de 1.000 SMS sale a $9 neto por SMS ($10.710 con IVA). Datos tomados del extracto del buscador; la página no se pudo leer completa. | No consta | No consta | Tiene API REST, sin contrato ni vencimiento. | https://www.smsbarato.cl/ |
| **Worki (Global Comunicaciones SpA, Chile)** | "Desde $7 + IVA por mensaje", sin contrato ni mínimo | No (sus casos de uso publicados no incluyen OTP) | No consta | Se declara operador regulado por Subtel. Ofrece API REST/SMPP (documentación en developers.horisen.com). | https://worki.cl/mensajeria-sms/ |
| **LETEL (Chile)** | $9 CLP con IVA (hasta 100.000 al mes), bajando hasta $6 CLP. Valores referenciales de un artículo del 09-02-2026. | Menciona 2FA como caso de uso, sin un producto de verificación | No menciona alfanumérico. Ofrece número exclusivo, número corto de 4 a 6 dígitos, numeración 600 o un pool de números. | — | https://letel.cl/blog/guia-sms-masivo-chile-2026/ |
| **LabsMobile** | No consta para Chile. G2 muestra "desde US$0,01", sin fecha. El paquete mínimo es de US$10 y los créditos duran 18 meses. | Tiene un producto "SMS OTP", sin precio publicado | No consta | — | https://www.labsmobile.com/es/precios-sms · https://g2.com/products/labsmobile/pricing |
| **Altiria, Inalambrik, Celcom** | **No consta.** No se encontró una página oficial vigente con precios para Chile. (Celcom aparece sobre todo como operador malasio.) | No consta | No consta | — | — |

**Entrega por operador (Entel, Movistar, WOM, Claro).** Ningún proveedor publica tasas de entrega por operador. Plivo publica precios para Entel, Movistar y Claro; WOM queda bajo "Others". BudgetSMS menciona cobertura de Entel, Movistar y Claro (https://www.budgetsms.net/sms-gateway-pricing/cl/chile/). Recomendación práctica: probar con un número de cada operador antes de salir a producción.

**Fijos.** En Chile no se puede enviar SMS a teléfonos fijos. Twilio responde con el error 21614 y no cobra (https://www.twilio.com/en-us/guidelines/cl/sms).

### A.2 WhatsApp (plantilla de autenticación de Meta)

- Desde el 01-07-2025, Meta cobra **por mensaje entregado**, ya no por conversación. Chile (+56) tiene tarifa propia, separada de "Rest of Latin America". Desde el 01-04-2026 se puede facturar en CLP. Fuente: https://developers.facebook.com/docs/whatsapp/pricing
- **Precio de autenticación en Chile:** la tabla oficial (CSV/PDF) no se pudo leer. Los terceros informan US$0,0230 (SleekFlow y Gallabox, sin fecha) y US$0,0200 vigente desde el 01-10-2026 (Zernio, revisado el 25-09-2026). Fuentes: https://sleekflow.io/blog/whatsapp-business-price · https://zernio.com/whatsapp-api-pricing · https://docs.gallabox.com/pricing-and-billing/whatsapp-pricing/rate-card.md. **Hay que confirmarlo en el Business Manager.**
- Chile **no** figura entre los mercados con la tarifa "authentication-international" más alta (según la misma página de Meta).
- Si se envía por Twilio Verify, se suma la tarifa de US$0,05 por verificación exitosa.

### A.3 Cumplimiento y región de datos

- **Ley 21.719:** su entrada en vigencia está fijada para el 01-12-2026. El Senado aprobó el 28-10-2026 un proyecto que la posterga al 15-10-2027, y ese proyecto sigue en trámite. Fuentes: https://www.bcn.cl/balance-legislativo/detalle/ficha_LEY_21719_2024-12-13 · https://www.garrigues.com/es_ES/noticia/chile-redefine-marco-privacidad-ciberseguridad-nuevas-reglas-cumplimiento-cambios.md
- Todos los proveedores internacionales procesan los datos fuera de Chile, lo que constituye una transferencia internacional. Con Google ya tenemos relación contractual por Cloud Run, así que el DPA de Google Cloud cubriría también Identity Platform. **Ni este DPA ni los de Twilio, AWS, Vonage, Infobip o Bird fueron revisados en esta investigación: No consta.**
- Proveedores chilenos (SMS Barato, Worki, LETEL): **No consta** que publiquen un DPA ni una política sobre Ley 19.628/21.719 en sus páginas comerciales.
- El dato que viaja es el número de celular más el código. Conviene no incluir el RUT ni el nombre en el texto del SMS.

### A.4 ¿Sirven desde Cloud Run (Python)?

Todos los proveedores internacionales tienen API REST por HTTPS saliente, así que funcionan desde Cloud Run (Twilio tiene SDK `twilio`; AWS usa `boto3`). Firebase Phone Auth es la excepción, porque requiere el SDK web en el navegador: el backend solo verifica el ID token con `firebase-admin`. Los proveedores chilenos ofrecen API REST, pero su documentación pública no se revisó: No consta.

### A.5 Recomendación y costo estimado

Supuesto: **1 SMS por verificación**. En la práctica conviene sumar un 10 a 20 % por reenvíos.

| Opción | 100 al mes | 1.000 al mes | 10.000 al mes |
|---|---|---|---|
| **Principal: Google Identity Platform (US$0,03 por SMS; 10 gratis al día ≈ 300 al mes)** | ≈US$0 a 3 | ≈US$21 | ≈US$291 |
| **Respaldo: WhatsApp autenticación directo con Meta (US$0,020 a 0,023)** | US$2,0 a 2,3 | US$20 a 23 | US$200 a 230 |
| Alternativa SMS de respaldo: Twilio Verify (US$0,05 + ≈US$0,0797, inferido) | ≈US$13 | ≈US$130 | ≈US$1.297 |
| Twilio SMS generando nosotros el código (US$0,0797) | ≈US$8 | ≈US$80 | ≈US$797 |
| Proveedor chileno ($6 a 9 CLP neto) | ≈$600 a 900 CLP | ≈$6.000 a 9.000 CLP | ≈$60.000 a 90.000 CLP |

**Por qué esta elección:**
- **Principal, Identity Platform:** es la opción más barata entre las que generan y validan el código, viene del mismo proveedor de nube (un contrato y un DPA) y trae protección anti-abuso con reCAPTCHA.
- **Respaldo, WhatsApp:** cambia de canal, lo que protege si falla la ruta SMS de un operador, y ya está integrado en el sistema.
- **Plan B:** si el flujo de Firebase en el navegador no calza con la pantalla donde el cliente guarda su clave, usar Twilio Verify. Es solo backend, maneja SMS y WhatsApp en una sola API y cuesta más.
- Los proveedores chilenos convienen por precio, pero no publican un producto de verificación, tasas de entrega ni un DPA. Usarlos exigiría construir nosotros la generación y validación del código y pedir un contrato por escrito.

---

## PARTE B: API Gateway (apigateway.cl, SASCO SpA)

Fuentes base:
- Documentación: https://www.apigateway.cl/docs (actualizada el 18-11-2026)
- Referencia de la API: https://www.apigateway.cl/docs/api
- Términos y condiciones: https://www.apigateway.cl/legal (operado por SASCO SpA)

### B.1 Autenticación de la cuenta

- Base URL: `https://app.apigateway.cl/api/v2/`
- Encabezado exacto: `Authorization: Token <token_de_conexión>`. No funcionan `Bearer`, `X-Api-Key` ni el token en la URL. Fuente: https://www.apigateway.cl/docs/solucion-de-problemas/errores-de-autenticacion-en-la-api
- Hay clientes oficiales para Python (`pip install apigatewaycl`, licencia LGPL) y PHP. Fuente: https://www.apigateway.cl/docs
- Los encabezados de respuesta útiles son `X-RateLimit-Limit/Remaining/Reset`, `Retry-After`, `X-Stats-Credits-Remaining`, `X-Auth-Expires-At`, `X-Auth-Session-Problem` y `X-Source-Proxy`. Fuente: https://www.apigateway.cl/docs/api

### B.2 Credencial del contribuyente

- **Se envía en el cuerpo JSON de cada llamada:**
  ```json
  { "auth": { "pass": { "rut": "76192083-9", "clave": "..." } } }
  ```
  Como alternativa se puede usar el certificado digital: `auth.cert.cert-data` y `auth.cert.pkey-data`. El RUT va sin puntos y con guion. Fuente: https://www.apigateway.cl/docs/api
- **Sesión en caché:** API Gateway guarda la sesión del SII (nunca la clave) solo en memoria, y la sesión expira tras 1 h 50 min sin consultas. Para forzar un nuevo login se usa el parámetro `auth_cache=0`, que conviene usar con moderación porque cada uso es un login y aumenta el riesgo de bloqueo por parte del SII. Fuentes: https://www.apigateway.cl/legal · https://www.apigateway.cl/docs/solucion-de-problemas/errores-de-autenticacion-en-la-api
- **Representar contribuyente:** `POST /api/v2/sii/misii/representados/representar/{rut}/{permisos}` deja designado un representado para las llamadas siguientes. `{permisos}` es una lista de códigos de aplicación MiSII separados por coma (ej. `MISII,RPETC`; hay unos 35 códigos). Responde `data.representado` con `rut`, `dv` y `nombre`. También existen `POST /misii/representados/listado` y `POST /misii/representantes/listado`. Fuente: https://www.apigateway.cl/docs/api
- **Usuario autorizado:** los términos recomiendan que el contribuyente autorice en el SII a un usuario específico con permisos mínimos, en vez de compartir su clave o firma. En el RCV, el `rut` de `auth.pass` puede ser la empresa o una persona autorizada. Fuentes: https://www.apigateway.cl/legal · https://www.apigateway.cl/faq/rcv/como-consulto-el-rcv
- **Usuarios autenticados (cobro):** cada conexión incluye 1 usuario autenticado gratis. Hay paquetes de 3 usuarios por 1,2 créditos, 10 por 3, 50 por 10, 100 por 20 y 500 por 70; se informa además un recargo de 0,6 créditos por usuario cuyo alcance **no consta**. La periodicidad del cobro **no consta**. Fuente: https://www.apigateway.cl/api/pricing/auth-users

### B.3 IMPORTANTE: proxy obligatorio

- Desde agosto de 2025 el proxy es un "requisito obligatorio" sin excepciones. Sin proxy, las consultas terminan en timeouts permanentes. Fuente: https://www.apigateway.cl/faq/proxy/es-obligatorio-el-proxy
- Cada cliente debe montar su propio proxy (Squid) accesible desde internet en el puerto 3128 y registrarlo en la conexión como `http://usuario:clave@IP:3128`. El proxy debe permitir los dominios `.sii.cl`, `.amazonaws.com` y `.previred.com`. El encabezado `X-Source-Proxy: 1` confirma que la consulta pasó por él. Fuente: https://www.apigateway.cl/docs/solucion-de-problemas/errores-de-proxy
- **Implicancia para nosotros (inferencia):** Cloud Run no puede recibir conexiones TCP en el 3128, así que se necesita una VM pequeña (ej. Compute Engine) con IP estática y firewall restringido a la IP de `app.apigateway.cl`.

### B.4 Endpoints (todos **POST**, con la credencial en el cuerpo)

**Ajuste necesario al ConectorApi:** hoy usa GET. Debe pasar a POST con el cuerpo `auth`. El período va en formato `AAAAMM` sin guion (`202605`); con guion responde 404.

| Función | Método y ruta | Créditos por consulta | Fuente |
|---|---|---|---|
| RCV compras, resumen | `POST /api/v2/sii/rcv/compras/resumen/{receptor}/{periodo}/{estado}` | 0,005 | docs/api · /api/pricing/endpoints |
| RCV compras, detalle | `POST /api/v2/sii/rcv/compras/detalle/{receptor}/{periodo}/{dte}/{estado}?formato=json&tipo=rcv` | 0,015 | ídem |
| RCV compras, asíncrono (más de 1.000 registros al mes) | `.../compras/async/solicitar/{receptor}/{periodo}/{dte}/{estado}` → `.../async/estado/{receptor}/{periodo}/{requestId}/{dte}/{estado}` → `.../async/detalle/{receptor}/{periodo}/{requestId}/{dte}/{estado}` | 0,03 cada paso | ídem |
| RCV ventas, resumen | `POST /api/v2/sii/rcv/ventas/resumen/{emisor}/{periodo}` (**sin estado**) | 0,005 | ídem |
| RCV ventas, detalle | `POST /api/v2/sii/rcv/ventas/detalle/{emisor}/{periodo}/{dte}`. Las boletas (39) y comprobantes (48) solo vienen con `tipo=rcv`. | 0,015 | ídem |
| RCV ventas, asíncrono | `.../ventas/async/solicitar/{receptor}/{periodo}/{dte}` → `.../async/estado/{receptor}/{periodo}/{requestId}/{dte}` → `.../async/detalle/{emisor}/{periodo}/{requestId}/{dte}` | 0,03 cada paso | ídem |
| RCV: asignar tipo de transacción / aceptar o reclamar | `POST .../compras/set_tipo_transaccion/{receptor}/{periodo}` · `POST .../compras/set_evento/{receptor}` (eventos ERM, ERG, ACD, RCD, RFP, RFT, dentro de 8 días) | 0,002 / 0,01 | ídem |
| F29, estados por período | `POST /api/v2/sii/f29/obtener_estados`. Responde `data[]` con `periodo`, `declarado` y `estado`. Demora ~20 s. | 0,3 | ídem |
| F29, detalle por folio | `POST /api/v2/sii/f29/detalles_declaracion/{folio}`. Responde `folio`, `periodo`, `fecha_hora`, `estado` e `historial[]` (`fecha`, `descripcion`). Demora ~20 s. | 0,1 | ídem |
| F29, listado | `POST /api/v2/sii/f29/declaraciones/listado/{periodo}`, con el período como AAAA o AAAAMM. Responde `periodo`, `folio`, `rut`, `fecha` y `estado`. Demora ~15 s. | 0,1 | ídem |
| F29, PDF | `POST /api/v2/sii/f29/certificado_solemne/pdf/{folio}` · `.../formulario_compacto/pdf/{folio}` | No consta | docs/api |
| F29, propuesta | **No consta** en la documentación revisada | — | — |
| Alertas MiSII (incluye anotaciones) | `POST /api/v2/sii/misii/contribuyente/alertas`. Responde `transferencias_bancarias`, `mensajes` (HTML), `notificaciones`, `anotaciones` (vigentes, con la acción requerida) y `revisiones_a_distancia`. | 0,02 | ídem |
| Datos del contribuyente | `POST /api/v2/sii/misii/contribuyente/datos`. Responde `contribuyente`, `direcciones`, `atributos`, `representantes`, `socios`, `timbrajes` y `actividades_economicas`. Una lista vacía viene como `codigoError`/`descripcionError`. | 0,02 | ídem |
| Situación tributaria pública (sin clave) | `GET /api/v2/sii/contribuyentes/situacion_tributaria/tercero/{rut}` (~20 s) | No consta | docs/api |
| Carpeta tributaria | `POST /api/v2/sii/carpeta_tributaria/regular/solicitar/{contribuyente}` (cuerpo `carpeta.correo`…), `.../pdf/{contribuyente}/{codigo}`, `.../listado/anio/{contribuyente}/{anio}`, `.../revisar`, `.../anular/{contribuyente}`. **Exige certificado digital (`auth.cert`), no clave.** | 0,01 a 0,5 | ídem |

**Campos del detalle RCV compras (`tipo=rcv`):** la respuesta llega envuelta en `data.respEstado` y `data.data[]`, más `metadata.timestamp`. Cada documento trae unos 65 campos, entre ellos `detTipoDoc`, `detRutDoc`, `detDvDoc`, `detRznSoc`, `detNroDoc`, `detFchDoc`, `detFecRecepcion`, `detFecAcuse`, `detFecReclamado`, `detMntExe`, `detMntNeto`, `detMntIVA`, `detMntIVANoRec`, `detMntTotal`, `detTipoTransaccion`, `detEventoReceptor` y `dcvEstadoContab`. Con `tipo=rcv_csv` los campos son más simples (`dte`, `rut`, `razon_social`, `folio`, `fecha`, `neto`, `iva`, `total`…), pero con `formato=json` solo funciona para el estado `REGISTRO`. **Estados:** `PENDIENTE` = sin acuse dentro de 8 días; `RECLAMADO` = reclamado antes de 8 días. Los campos del resumen incluyen `dcvCodigo`, `rsmnTotDoc`, `rsmnMntNeto`, `rsmnMntIVA`, `rsmnMntTotal` y `rsmnMntIVANoRec`, entre otros. Fuente: https://www.apigateway.cl/docs/api

### B.5 Límites, tiempos y errores

- **Límite de uso:** 60 consultas por minuto por conexión. Diez respuestas 402 o 429 consecutivas bloquean la conexión por 24 horas. Ante un 429 hay que respetar `Retry-After`. Fuentes: https://www.apigateway.cl/docs/solucion-de-problemas/bloqueos-y-limites-de-uso · https://www.apigateway.cl/legal
- **Tiempos:** una operación autenticada normal tarda entre 4 y 8 s (la primera de una serie es la más lenta). Un timeout de 30 s es insuficiente. El F29 tarda entre 15 y 20 s. Fuente: https://www.apigateway.cl/docs/solucion-de-problemas/intermitencias-del-sii
- **Consultas asíncronas:** solo existen en el RCV, y son obligatorias sobre 1.000 registros al mes.
- **Formato de error:** `{"code": 400, "detail": "..."}`. Fuentes: https://www.apigateway.cl/docs/api · https://www.apigateway.cl/faq/errores-y-codigos/tabla-de-codigos-de-respuesta

| Código | Significado |
|---|---|
| 401 | Token inválido ("Token de conexión inválido"), falta el prefijo ("Las credenciales de autenticación no se proveyeron"), conexión inactiva, o **clave SII incorrecta: código SII `#612` "Contraseña incorrecta"**. También "Se debe volver a autenticar al usuario, problema con la sesión del SII", que se resuelve con `auth_cache=0`. |
| 402 | Créditos insuficientes, o la IP está en uso por otra conexión |
| 403 | Sin acceso al recurso o producto no activo |
| 404 | Ruta incorrecta (ej. período con guion) |
| 405 / 406 | Método incorrecto / `Accept` distinto de JSON |
| **409** | **SII caído o con problemas de capacidad.** "Se recomienda esperar y reintentar". |
| 429 | Límite de uso alcanzado |
| 500 / 503 | Error interno / no se pudo iniciar la consulta (reintentar) |

- **Advertencia del SII:** el SII trata los accesos automatizados como riesgo, aplica mitigaciones automáticas y fija para sus servicios de negocio una tasa de 1 TPS que, si se excede, puede llevar a bloqueos de IP. Fuente: https://www.sii.cl/sobre_el_sii/1941-4655.htm

### B.6 Términos: clave, ubicación de datos y responsabilidad (https://www.apigateway.cl/legal)

- **Clave:** se usa en tiempo real y "no almacena estas credenciales en disco ni en base de datos". En soporte asistido solo accede a ella a solicitud expresa del usuario.
- **Ubicación:** AWS us-east-2 (Ohio, EE.UU.), declarado como transferencia internacional bajo los arts. 27 y 28 de la Ley 21.719. Invoca el DPA de AWS con Cláusulas Contractuales Tipo; **no consta un DPA propio de API Gateway con sus clientes.**
- **Retención:** los logs de consultas se guardan de forma indefinida por ahora, los respaldos 7 días y los documentos tributarios de facturación 6 años.
- **Responsabilidad:** no responde por los datos que el usuario ingrese o extraiga, ni por caídas o lentitud del SII. El usuario es el responsable de los datos obtenidos y de su relación con el SII. **No hay SLA ni porcentaje de disponibilidad.**
- No consta una cláusula que exija la autorización escrita de cada contribuyente. Igual conviene pedirla (inferencia).

### B.7 Precios

- 1 crédito = $1.000 CLP. Fuente: https://www.apigateway.cl/api/pricing/credits-to-amount/100. La página de precios indica que los montos son netos, sin IVA (https://www.apigateway.cl/pricing).
- **Base mensual por producto activo** (se descuenta el día 1 de cada mes): RCV 10 créditos, F29 10, Info. Contribuyentes 10, Carpeta Tributaria 10, F22 10. MiSII no es un producto aparte: viene incluido en cualquier producto SII. Fuente: https://www.apigateway.cl/api/pricing/products
- **Por consulta:** ver la tabla B.4. Ejemplo: un detalle RCV de compras cuesta 0,015 créditos ($15) y los estados del F29 0,3 ($300). Fuente: https://www.apigateway.cl/api/pricing/endpoints
- Hay crédito de bienvenida sin tarjeta (el monto no consta).

### B.8 Qué cambiar en el sistema

1. Cambiar el ConectorApi de GET a POST, enviar `{"auth":{"pass":{"rut","clave"}}}` en el cuerpo y agregar `?formato=json&tipo=rcv` al detalle.
2. Usar un timeout de 60 a 90 s, reintentos con espera solo ante 409/503 y respetar `Retry-After` ante 429. Controlar no superar 60 consultas por minuto y evitar 10 errores 402/429 seguidos.
3. Mapear el 401 con `#612` a "clave SII incorrecta, pídela de nuevo al cliente" y el 409 a "SII no disponible, reintentar más tarde".
4. Montar la VM con proxy Squid e IP fija antes de la primera consulta real.
5. La carpeta tributaria requiere el certificado digital del cliente, no la clave.
6. Ventas no lleva `{estado}` en la ruta. Para clientes con más de 1.000 documentos al mes hay que usar el flujo asíncrono.
