# Proveedores de datos del SII por API para KickoffIVA

**Fecha de la investigación:** 22-11-2026, para decidir el 23-11-2026.
**Método:** búsqueda web y lectura de las páginas públicas de cada proveedor (precios, documentación, términos). No se creó ninguna cuenta, no se enviaron formularios y no se contactó a nadie. Todo lo que aparece abajo sale de lo que cada proveedor publica. Cuando algo no aparece en una fuente, dice **"No consta"**.

---

## 1. Recomendación (5 líneas)

1. **Contratar primero API Gateway (apigateway.cl, de SASCO SpA).** Es el único proveedor que publica, endpoint por endpoint, casi todo lo que KickoffIVA necesita: RCV con sus 4 estados, estado del F29 por período, folio e historial, anotaciones vigentes, datos del contribuyente con sucursales, carpeta tributaria y boletas de honorarios.
2. Además, sus precios son públicos (1 crédito = $1.000 neto), se paga por uso, hay créditos de prueba gratis, no exige contrato mínimo y declara que **no guarda la clave en disco** (la usa en el momento). Opera desde 2019 y muestra clientes como BCI, SumUp y Klap.
3. Para firmar faltan tres cosas: un **DPA** (contrato de encargo de tratamiento de datos, hoy no lo ofrece por escrito), un **SLA** (hoy no tiene) y una aclaración sobre los datos alojados en **EE. UU. (AWS Ohio)**. **Ningún proveedor publica "giros" del SII** (multas e impuestos girados), así que ese dato queda pendiente con cualquiera.
4. **Plan B: Fintoc (API Fiscal).** Es una fintech conocida y su documentación es seria: facturas con los 4 estados del RCV y el F29 con folio y estado. Pero no publica precios, anotaciones ni el estado de cumplimiento del F29, así que se usaría solo como respaldo para RCV y F29.
5. **No contratar BaseAPI en la nube:** cierra el 11 de diciembre. ApiPyme sirve solo como opción barata para RCV y F29 básico: no consta su razón social, no tiene DPA y guarda la clave.

---

## 2. Tabla comparativa

Sí = el proveedor lo publica. No = el proveedor publica que no lo hace. No consta = no aparece en sus páginas públicas.

| Dato / aspecto | **API Gateway** (SASCO SpA) | **Fintoc** (API Fiscal) | **ApiPyme** | **SimpleAPI RCV** (Chilesystems) | **Gears** | **Floid** | **Boufin** | **BaseAPI nube** |
|---|---|---|---|---|---|---|---|---|
| 1. RCV detalle compras/ventas | Sí | Sí (facturas) | Sí | Sí | Sí | Sí | No consta (solo DTE) | Sí |
| 1. RCV estados (registro, pendientes, no incluir, reclamados) | Sí | Sí | No consta | Sí | No consta | No consta | No consta | No consta |
| 1. RCV resumen | Sí | No consta | No consta | Sí (ventas) | No consta | No consta | No consta | No consta |
| 1. Factor de proporcionalidad / documentos observados | No consta | No consta | No consta | No consta | No consta | No consta | No consta | No consta |
| 2. F29 estado por período (con/sin observaciones, sin declaración) | Sí | Parcial ("status", p. ej. Vigente) | No consta | No | No consta | No consta | No consta | No consta |
| 2. F29 folio e historial | Sí | Folio sí, historial no consta | No consta | No | No consta | No consta | No consta | Folio sí |
| 2. Remanente de crédito fiscal del último F29 (en datos) | No consta (solo PDF del formulario) | No consta | No consta | No | No consta | No consta | No consta | Probable ("~250 códigos"), no verificado |
| 3. Giros del SII (multas, impuestos girados) | No consta | No consta | No consta | No | No consta | No consta | No consta | No consta (tenía deudas TGR) |
| 4. Anotaciones vigentes | **Sí** | No consta | No consta | No | No consta | No consta | No consta | No consta |
| 5. Datos del contribuyente (actividades, sucursales, representantes) | Sí | Parcial (actividades, direcciones) | No consta | No | Sí | Parcial | Sí (en la carpeta) | Sí |
| 5. Carpeta tributaria | Sí | No consta | No consta | No | No consta | No consta | Sí | Sí |
| 5. Situación tributaria de terceros | Sí | No consta | No consta | No | No consta | No consta | No consta | Sí |
| 6. Boletas de honorarios | Sí | Sí | Sí (plan Business) | Otro producto | Sí | Sí | No consta | Sí |
| 6. DTE emitidos/recibidos | Sí (portal MIPYME) | Sí | No consta | No | XML de compras | Sí | Sí | Sí |
| 7. Tesorería (deuda, convenios) | No | No consta | No consta | No | "Comprobantes TGR" | No consta | No consta | Sí (pero cierra) |
| Credencial | Clave SII o certificado digital; endpoint para "representar" contribuyentes; recomienda usuario autorizado | Credenciales SII del usuario vía "Link" (detalle no público) | RUT + clave SII guardada | Clave SII de usuario autorizado o certificado | Clave SII enviada en cada consulta | RUT + clave tributaria | Clave SII o Clave Única con consentimiento | RUT + clave SII |
| Mandatario Digital | No consta con ese nombre (ver ficha) | No consta | No consta | No consta | No consta | No consta | No consta | No consta |
| ¿Guarda la clave? | No en disco ni base de datos (sesión en memoria unos 110 min) | No consta | Sí, cifrada (Fernet) | No | No | Sí, "por un plazo acotado", cifrada | No consta | No consta |
| Integración | REST; RCV masivo asíncrono en 3 pasos | REST; refresco periódico | REST + webhooks; extracción cada 2 h | REST + SDK .NET | REST con firma HMAC | REST | REST | REST |
| Precio publicado | Sí (créditos; ver ficha) | No | Sí (UF/mes) | Sí (UF/año) | No (solo cuotas) | No | No | 1 UF/mes self-hosted |
| Ambiente de pruebas | Créditos de bienvenida (no hay sandbox) | No consta en la doc. fiscal | Prueba 30 días | Plan gratuito + ambiente de certificación | No consta | No consta | No consta | Prueba 30 días (Node) |
| ISO 27001 | No consta | No consta | No consta | No consta | No consta | **Sí** | **Sí** (27001:2022) | No consta |
| Ley 21.719 / DPA | Cita la Ley 21.719; sin DPA propio | No consta | No consta | No consta | No consta | Cita la Ley 19.628; sin DPA | Cita la Ley 19.628; sin DPA | No consta |
| SLA | No | No consta | No (solo Enterprise, a cotizar) | No consta | No consta | No | No | No consta |

---

## 3. Ficha por proveedor

### 3.1 API Gateway (apigateway.cl), recomendado

- **Empresa:** SASCO SpA, RUT 76.192.083-9, Santa Cruz, Chile. Términos actualizados el 28-03-2026. Fuente: https://www.apigateway.cl/legal
- **Antigüedad y clientes:** dice ser "pionero en Chile desde 2019", con más de 7 años de API Gateway y más de 100.000 consultas diarias. Muestra logos de Gasco, Lipigas, BCI, Bicevida, Klap, SumUp, Payku, PUC, UdeC y Concha y Toro, entre otros. También construyó BHExpress, ContaFi y la biblioteca LibreDTE. Fuente: https://www.apigateway.cl/
- **Datos que entrega** (descripciones del catálogo oficial, https://www.apigateway.cl/api/pricing/endpoints y https://www.apigateway.cl/docs/api):
  - **RCV:** detalle y resumen de compras y de ventas. El detalle se pide por estado (REGISTRO, PENDIENTE, NO_INCLUIR, RECLAMADO) y trae todos los campos del SII: IVA uso común, IVA no recuperable, activo fijo, fechas de acuse y reclamo, entre otros. Para grandes volúmenes hay una descarga asíncrona en 3 pasos. También permite registrar aceptación o reclamo (escritura, que KickoffIVA no necesita).
  - **F29:** "Consulta Integral de Fiscalización". Por período indica si está declarado y su estado: sin observaciones, con observaciones, con observaciones justificadas o sin declaración. Otro endpoint entrega el detalle por folio (folio, período, fecha, estado e historial). También hay listado por período y PDF del formulario compacto y del certificado. No consta que exponga el remanente como dato separado; aparecería en el PDF.
  - **Anotaciones vigentes:** endpoint "Alertas del Contribuyente" de MiSII. Entrega código de la anotación, fecha, descripción, efectos y acción requerida. Además trae notificaciones, revisiones a distancia y abonos bancarios informados.
  - **Datos del contribuyente:** tipo, actividades, categoría, afecto a IVA, domicilio y sucursales, representantes legales, socios y documentos autorizados.
  - **Carpeta tributaria regular:** solicitar, descargar PDF, listar y revisar.
  - **Otros:** situación tributaria de terceros, F22, boletas de honorarios emitidas y recibidas, DTE del portal MIPYME, cesiones y Previred (indicadores).
  - **Giros y Tesorería:** no aparecen.
- **Credencial:** RUT y clave (`auth.pass`) o certificado digital (`auth.cert`). Algunos endpoints de F29 solo aceptan RUT y clave. Hay endpoints para "Listado de representados" y "Representar un contribuyente" con permisos de MiSII: un usuario autenticado actúa por las empresas que lo autorizaron en el SII. Es el mecanismo de representación del propio SII, pero la página **no usa el término "Mandatario Digital"**. Hay que confirmarlo con ellos. Los términos recomiendan usar un usuario autorizado con permisos mínimos.
- **Clave:** "no se guardan en disco ni en base de datos"; solo la sesión queda en memoria unos 110 minutos. En soporte asistido pueden pedir credenciales para una finalidad acordada. Fuente: https://www.apigateway.cl/legal
- **Precios** (consultados el 22-11-2026 en la calculadora oficial, https://www.apigateway.cl/pricing; datos tomados de sus archivos públicos /api/pricing/products, /api/pricing/endpoints, /api/pricing/auth-users y /api/pricing/credits-to-amount):
  - 1 crédito = **$1.000 CLP neto + IVA**. Los créditos son prepagados y no vencen.
  - **Base mensual por producto activo:** RCV 10 créditos, F29 10, Info. Contribuyentes 10, Carpeta Tributaria 10, Boletas de Honorarios 5, Portal MIPYME 5.
  - **Por consulta:** RCV detalle 0,015 ($15), RCV resumen 0,005 ($5), F29 estados 0,3 ($300), F29 detalle por folio 0,1 ($100), alertas/anotaciones MiSII 0,02 ($20), datos del contribuyente 0,02 ($20), PDF de la carpeta 0,5 ($500), situación tributaria de un tercero 0,005 ($5).
  - **Usuarios autenticados por mes** (cada RUT cuya clave se usa; se cobra titular y usuario autorizado): 1 gratis por conexión; 3 = 1,2 créditos; 10 = 3; 50 = 10; 100 = 20; 500 = 70; usuario extra 0,6.
  - **Estimación propia (no es cotización):** con RCV + F29 + Info. Contribuyentes activos (unos $30.000/mes de base), 100 empresas ($20.000/mes) y una actualización mensual completa por empresa (unas 0,5 créditos = $500), el costo es del orden de **$100.000 neto al mes para 100 empresas**. La página advierte que los precios pueden cambiar según los términos.
- **Integración:** REST con token por conexión. No constan webhooks; el RCV masivo es asíncrono por consulta repetida. Algunas respuestas tardan unos 20 segundos.
- **Pruebas:** créditos de bienvenida sin tarjeta. No hay sandbox: el documento muestra solo el servidor de producción.
- **Seguridad:** TLS, cifrado en reposo de AWS, respaldos cifrados. Datos en **AWS us-east-2 (Ohio, EE. UU.)**, o sea, con transferencia internacional. No consta ISO 27001.
- **Ley de datos:** los términos citan la Ley 21.719 y dicen que actúa como "encargado técnico" de los datos consultados. **No hay un DPA firmado**: solo remite al DPA de AWS. Fuente: https://www.apigateway.cl/legal
- **SLA:** no hay. Excluye responsabilidad por problemas del sitio del SII.
- **Salida:** se pueden exportar los datos de perfil, facturación y registros de consultas. La cuenta solo se puede borrar con saldo cero.
- **Riesgo:** su método consiste en conectarse al portal del SII con la credencial del contribuyente, y los términos no prometen nada si el SII cambia. Es el mismo riesgo que tienen todos los proveedores.

### 3.2 Fintoc, API Fiscal (plan B)

- **Qué es:** fintech chilena conocida por pagos y open banking. Tiene una "API Fiscal" para el SII (`cl_fiscal_sii`) y el SAT de México.
- **Datos:**
  - **Facturas emitidas y recibidas** con estado RCV (`registered`/REGISTRO, `pending`/PENDIENTES, `cancelled`/RECLAMADOS, `rejected`/NO INCLUIR), estado de aceptación (C, A, P, G, R), IVA uso común, IVA no recuperable, activo fijo, boletas de honorarios y otros campos. Fuente: https://docs.fintoc.com/es/api/fiscal-api/fiscal-invoices/fiscal-invoices-object.md
  - **F29 ("tax statements"):** período, folio (`document_number`), `status` (p. ej. "Vigente"), débito, crédito, retención de honorarios, impuesto único, PPM, total a pagar y datos del contribuyente (actividades, direcciones). Fuente: https://docs.fintoc.com/guides/movements/fiscal-links/tax-statements.md
  - **Tax returns** (F22). Fuente: https://docs.fintoc.com/_llms/v2026-02-01/es/api-reference.txt
  - **No constan:** anotaciones, giros, estado de cumplimiento del F29 (con/sin observaciones), remanente, carpeta y Tesorería.
- **Credencial:** el usuario conecta su cuenta del SII mediante un "Link" de Fintoc. La página de productos e instituciones fiscales exige iniciar sesión, así que el detalle de credenciales **no consta**. Mandatario: no consta.
- **Integración:** REST con `link_token`; los datos se refrescan "según el intervalo de refresco de tu plan".
- **Precio:** **no publicado**; se cotiza con ventas.
- **Sandbox, ISO, DPA, SLA, dónde guardan datos:** no constan en las páginas fiscales revisadas.

### 3.3 ApiPyme (apipyme.cl)

- **Datos:** RCV de ventas y compras con el detalle de cada documento, F29 declarado (IVA débito, crédito, ventas y compras afectas), boletas de honorarios recibidas y Previred. No constan los estados del RCV, el estado del F29, anotaciones, giros, carpeta ni Tesorería. Fuente: https://apipyme.cl/
- **Precios (+IVA)**, fuente https://apipyme.cl/planes/:
  - Prueba: $0 por 30 días, 1 empresa.
  - Starter: 0,50 UF/mes, 1 empresa, solo RCV.
  - Profesional: 0,90 UF/mes, 5 empresas, con F29.
  - Business: 1,50 UF/mes, 10 empresas, con honorarios.
  - Enterprise: a cotizar.
  - (Un buscador mostró "desde 0,9 UF" para Starter; la página de planes dice 0,50 UF.)
- **Credencial:** RUT y clave SII, **guardada cifrada** con Fernet (AES-128 + HMAC) y clave maestra fuera de la base de datos. Extrae datos cada 2 horas, de 8:00 a 20:00. Webhooks incluidos. Infraestructura AWS (región no consta).
- **Términos** (mayo 2026), fuente https://apipyme.cl/terminos/: **no consta la razón social ni el RUT**. No mencionan la Ley 19.628 ni la 21.719, no hay DPA ni SLA, y no hay reglas de borrado o portabilidad.
- **Riesgo:** no se sabe qué empresa está detrás, y guarda claves de terceros sin DPA. Solo sirve como respaldo barato.

### 3.4 SimpleAPI RCV (Chilesystems)

- **Datos:** listados del RCV de compras con estados (registro, pendientes, reclamadas, no incluir) y de ventas con resumen. No entrega XML ni PDF. **Declara que funciona con scraping del portal del SII.** F29: no.
- **Credencial:** RUT de la empresa, RUT del usuario autorizado y clave SII, o bien certificado PFX. "No almacenamos certificados, contraseñas ni resultados".
- **Precios (+IVA):**
  - Con clave SII: gratis 10 peticiones/mes; Básico 100/mes por 6 UF/año; Estándar 1.000/mes por 12 UF/año; Premium 4.000/mes por 18 UF/año.
  - Con certificado: la mitad de precio (3, 6 y 9 UF/año).
  - Hay un ambiente de certificación.
- **Empresa:** Chilesystems, Las Bellotas 199 of. 62, Providencia.
- **Fuente:** https://www.simpleapi.cl/Productos/SimpleRCV
- **Uso posible:** complemento barato solo para RCV.

### 3.5 Gears (gears.cl)

- **Datos:** F29, F22, libro de compras y ventas con XML de DTE, boletas de honorarios, datos del contribuyente (giro, actividades, direcciones, representantes) y "comprobantes TGR". No constan los estados del RCV, el estado del F29 ni las anotaciones. Fuentes: https://www.gears.cl/api-sii-f29-bh-f22/ y https://www.gears.cl/faq/
- **Credencial:** RUT y clave en cada consulta; "Tus claves no se almacenan". Autenticación HMAC-SHA256 con protección anti-repetición.
- **Precio:** cuotas de 10.000, 50.000 y 200.000 consultas al mes, **sin montos publicados**.
- **No constan:** empresa, razón social, términos legales, sandbox, SLA ni ley de datos.

### 3.6 Floid (floid.io)

- **Datos:** RCV, DTE, boletas de honorarios e información general del contribuyente. No constan F29, anotaciones, giros ni carpeta. Fuente: https://www.floid.io/servicios/api-sii
- **Credencial:** RUT y clave tributaria. Según los términos, guarda las credenciales "por un plazo acotado", cifradas. Fuente: https://www.floid.io/terminos-y-condiciones
- **Seguridad:** ISO 27001 y AES-256, según su sitio (https://www.floid.io/).
- **Clientes:** BancoEstado, Santander, BCI, Scotiabank, Banco de Chile, Toku y Experian, entre otros.
- **Empresa:** FLOID SpA, RUT 77.145.505-0, Las Condes.
- **Precio:** no publicado. Términos sin fecha, citan la Ley 19.628, sin DPA ni SLA.

### 3.7 Boufin (boufin.com)

- **Datos:** carpeta tributaria en JSON (perfil, actividades, representantes, campos F22 y F29), DTE emitidos y recibidos, declaraciones juradas y contribuciones. No constan RCV con estados, anotaciones ni giros. Fuente: https://boufin.com/datos/api-sii/
- **Credencial:** clave SII o Clave Única, con consentimiento del titular.
- **Seguridad:** ISO/IEC 27001:2022.
- **Empresa:** Synaptic Servicios Informáticos SpA. Términos de junio o agosto 2026 (la página trae ambas fechas), citan la Ley 19.628, sin DPA. Fuente: https://boufin.com/terminos/
- **Precio:** no publicado.

### 3.8 BaseAPI (baseapi.cl), descartado

- **Estado:** "BaseAPI en la nube cierra el 11 de diciembre" (el texto no indica el año; un buscador lo resume como 11-12-2026). Fuente: https://baseapi.cl/servicios
- **Qué ofrecía:** RCV, F29 (folio y unos 250 códigos), carpeta, contribuyente y TGR (deudas y convenios).
- **Alternativa que ofrece:** "BaseAPI Node", instalada en un servidor propio por 1 UF + IVA al mes por equipo, con las claves cifradas en ese equipo. Empresa: Tecnológica Chile SpA. Fuente: https://baseapi.cl/
- **Uso posible:** podría servir más adelante como alternativa de instalación propia para mantener las claves dentro de Kickoff, pero hay que revisar su licencia (no consta).

### Contexto oficial del SII

- El SII habilitó en 2026 una API oficial **solo para el Registro de Cesiones** (factoring) y la presenta como "primer paso" de un plan de APIs.
- La misma nota recuerda que la clave tributaria es personal y que, para consultar datos de otro contribuyente, este debe dar permisos "por los canales formales del Servicio". Esto refuerza que conviene usar un mandatario o usuario autorizado en vez de pedir la clave al cliente.
- No hay API oficial del RCV ni del F29.
- Fuente: https://www.sii.cl/noticias/2026/121126noti02aav.htm

---

## 4. Preguntas exactas para el proveedor antes de firmar

**Credencial y clave**
1. ¿Su endpoint "Representar un contribuyente" funciona con un **Mandatario Digital** del SII? ¿Puedo autenticarme con el RUT y clave de Kickoff (o su certificado) y consultar RCV, F29, anotaciones y datos de cada empresa que nos otorgó mandato, sin conocer la clave de la empresa? ¿Qué permisos de MiSII hay que pedir para cada dato?
2. Si uso un usuario autorizado de la empresa, ¿qué perfil mínimo necesita en el SII para RCV, F29 (Consulta Integral) y anotaciones?
3. Confirmen por escrito que **no almacenan** la clave ni el certificado: ni en disco, ni en logs, ni en respaldos, ni en herramientas de monitoreo. ¿Quién de su equipo puede ver la sesión en memoria?
4. Si el SII bloquea o pide cambiar la clave, ¿cómo nos avisan y qué código de error devuelven?

**Datos**
5. ¿Entregan **giros** del SII (multas e impuestos girados: folio, vencimiento, estado, saldo)? ¿Tienen en desarrollo la cartola o deuda de TGR?
6. ¿Pueden entregar el **remanente de crédito fiscal** (código 77 del F29) como dato estructurado y no solo en PDF?
7. ¿Entregan el **factor de proporcionalidad** y los documentos observados del RCV?
8. ¿Cuántos meses hacia atrás se pueden consultar del RCV y del F29?

**Seguridad y datos personales**
9. ¿Firmarán un **contrato de encargo de tratamiento (DPA)** conforme a la Ley 21.719 y la Ley 19.628? Debe indicar finalidad, plazo de conservación, borrado al terminar, subencargados (AWS u otros) y aviso de brechas en un plazo de horas.
10. Los datos están en AWS Ohio (EE. UU.). ¿Qué garantías dan para la transferencia internacional? ¿Pueden alojarlos en Chile o en Sudamérica (São Paulo)?
11. ¿Tienen ISO 27001, SOC 2 o una pentest reciente? ¿Pueden compartir el resumen?
12. ¿Guardan las respuestas (RCV, F29, anotaciones)? ¿Por cuánto tiempo? ¿Se pueden borrar a pedido?

**Servicio**
13. ¿Ofrecen **SLA** escrito: disponibilidad, tiempo de respuesta ante caídas y créditos por incumplimiento?
14. Cuando el SII cambia su sitio, ¿en cuánto tiempo arreglan el conector? ¿Tienen historial de incidentes?
15. ¿Hay ambiente de pruebas con datos ficticios? ¿Cuántos créditos de bienvenida dan?
16. ¿Pueden congelar el precio del crédito y de los recursos por 12 meses? ¿Hay descuento por volumen?
17. ¿El uso de su servicio respeta los términos del sitio del SII? ¿Tienen algún pronunciamiento o acuerdo con el SII?

**Salida**
18. Al terminar, ¿cómo recuperamos el saldo de créditos? ¿En qué plazo borran nuestros datos y nos dan certificado de borrado?
19. ¿Los formatos son estándar (JSON/CSV) para poder cambiar de proveedor sin perder el historial?

---

## 5. Lo que no se pudo confirmar

- **Giros del SII:** ningún proveedor los publica.
- **Tesorería:** solo BaseAPI (que cierra) publicaba deuda y convenios; Gears menciona "comprobantes TGR" sin detalle.
- **"Mandatario Digital" con ese nombre:** ningún proveedor lo nombra. API Gateway tiene "Representar un contribuyente", que parece el mecanismo adecuado, pero no está verificado.
- **Remanente del F29 y factor de proporcionalidad como dato estructurado:** no consta en ningún proveedor.
- **Precios:** Fintoc, Floid, Boufin y Gears no los publican. En API Gateway el precio por crédito ($1.000) sale de su calculadora pública y puede cambiar.
- **Detalle de credenciales de Fintoc:** la página de productos fiscales exige iniciar sesión.
- **Razón social de ApiPyme y de Gears:** no consta.
- **ISO 27001 de API Gateway:** no consta.
- **Año del cierre de BaseAPI:** el texto dice "11 de diciembre" sin año (un resumen del buscador indica 2026).
- **Fiabilidad real ante cambios del SII:** ningún proveedor publica historial de caídas.
- **Términos del SII:** no se revisó el texto actual sobre automatización. Si el uso de la clave por terceros los respeta debe evaluarlo el abogado. La nota del SII del 12-11-2026 recomienda permisos por canales formales.
- **Proveedores no verificados:** se buscaron otros (APISII.digital tenía el dominio caído; DoliFEX, OpenFactura y LibreDTE están orientados a facturación) y no se evaluaron a fondo.
