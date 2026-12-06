# Conexión automática con el SII (Mi IVA)

Fecha: 08-11-2026; actualizado el 21-11-2026 con el cifrado total (sección «Cifrado total: qué guarda el trabajo y con qué llaves»), el 25-11-2026 (conector del proveedor y paso del código antes de guardar la clave) y el 28-11-2026 (receta de los Jobs con el ritmo y el freno repartidos, más de 1.000 documentos y un solo Job inmediato a la vez). Estado: **código y pruebas listos; sin desplegar**. Falta elegir el proveedor de la descarga y validarlo con un caso real autorizado (ver «Pendiente»).

## Qué ve la persona

En Mi IVA hay un solo botón grande: **«Conectar con el SII»**. Al apretarlo se muestran las dos vías:

1. **Autoriza a Kickoff en sii.cl (recomendado).** La persona nombra a nuestro profesional como su **Mandatario Digital**. Su clave nunca sale de sus manos. Después aprieta «Ya lo autoricé».
2. **Guarda tu clave del SII aquí.** La clave queda cifrada. La web puede guardarla, pero no leerla.

Una vez conectada, la pantalla dice **«Tus datos se actualizan solos todos los días.»**, con la hora de la última actualización y el botón «Actualizar ahora». Si algo falla, aparece un aviso con un único botón para arreglarlo: «Escribir mi clave de nuevo» o «Ver cómo autorizar». **La persona no sube ni descarga nada** (pedido de Claudio, 08-11-2026). Los libros se arman solos con lo que trae el Job. La subida manual (`POST /api/rcv`) está **apagada por omisión** (`CARGAS_CLIENTE` sin el grupo `rcv`: responde 403 con su mensaje) y no tiene botón en la pantalla; se enciende solo en un ambiente de soporte o de pruebas. Los libros en CSV se pueden bajar desde un enlace pequeño, por si el contador los pide.

## La vía elegida y su respaldo

### 1. Mandatario Digital (recomendada)

**Respaldo legal**
- **Código Tributario, art. 9 inc. 3** (texto de la Ley 21.713, D.O. 24-10-2024, verificado en la biblioteca local `biblioteca/codigos/ctrib.json`, versión BCN 2024-10-24): *«los contribuyentes podrán conferir mandato a una o más personas naturales para realizar trámites de carácter tributario en su nombre en el sitio web del Servicio. Éstas deberán autenticarse con su propio rol único tributario y clave tributaria.»*
  - El mandato es de una **persona natural**: Tomás, de Kickoff, y no la empresa.
- **Circular SII N° 37 del 30-04-2025** (https://www.sii.cl/normativa_legislacion/circulares/2025/circu37.pdf): instruye sobre este inciso.
  - N° 2.2: el mandatario debe aceptar el mandato autenticándose con su propio RUT y clave.
  - Remite a la Res. Ex. SII N° 2 de 2024.
- **Res. Ex. SII N° 2 del 04-01-2024** (https://www.sii.cl/normativa_legislacion/resoluciones/2024/reso2.pdf) crea la **Plataforma de Mandatarios Digitales**:
  - Hay mandatario **General** (todos los trámites de la institución disponibles en la plataforma) y **Específico**.
  - En una persona jurídica, el mandato lo confirman los representantes legales según su forma de actuación, y también el contribuyente.
  - El mandatario lo acepta, y el mandato queda «AUTORIZADO».
  - Vigencia: **máximo 12 meses**, renovable desde el 6.º mes. Se puede revocar o renunciar.

**Respaldo técnico**
- El Job entra con el RUT y la clave de Tomás (`SII_MANDATARIO_RUT` y el secreto `SII_MANDATARIO_CLAVE`, que en producción lee por su versión fija `SII_MANDATARIO_SECRET_VERSION`). Esos datos están en Secret Manager y **solo los recibe el Job**.
  - La app se niega a arrancar si esa clave aparece en el servicio web (`app/config.py`).
- Si el SII no reconoce el mandato, la empresa queda en «sin_permiso» con el aviso *«Aún no vemos tu autorización en el SII…»*.
  - Si además hay una clave guardada, se usa esa como respaldo.

**Otra vía con clave propia, ya documentada por el SII:** el contador puede ser **usuario autorizado** de la empresa en Factura Electrónica (opción «Mantención de usuarios»). La guía oficial del SII dice que en el RCV *«se listarán todas las empresas de las que usted es usuario autorizado»* (https://www.sii.cl/ayudas/boleta_electronica/visualizar_los_comprobantes_de_pago_electronico_en_el_rcv.pdf). Sirve si el RCV no estuviera integrado a la plataforma de mandatarios. Ver «Pendiente».

### 2. Clave del contribuyente, guardada cifrada (respaldo)

**Kickoff nunca ve la clave.** Se cifra en el navegador de la persona, antes de salir.

Antes de escribir la clave, la persona confirma un código de 6 números que le llega al celular de su cuenta:
`POST /api/sii/verificacion-sms` y después `/api/sii/verificacion-sms/confirmar` (`app/miva/verificacion_sms.py`). El
paso queda atado a esa sesión por 10 minutos (`verificacion_sms.VIGENCIA_PASO`) y sin él `PUT /api/empresa/sii`
responde 403 (`app/rutas/miva.py`, `guardar_clave`). El canal es `SMS_CANAL`. En producción vale «ninguno» por
omisión (decisión del 22-11-2026): la tarjeta muestra «En preparación» y no se guarda ninguna clave hasta que se
encienda un canal (y exista `KMS_LLAVE_SII_RSA`, punto 6).

1. El navegador pide `GET /api/sii/llave-publica`: la llave **pública** de la llave KMS asimétrica `claves-sii-rsa` (RSA-OAEP 3072 con SHA-256, en HSM).
2. Con WebCrypto cifra `{"v":1, "empresa":id, "rut":…, "clave":…}` y manda solo el sobre (`PUT /api/empresa/sii` con `{version, cifrado}`), y solo con el paso del código vigente. En el mismo momento borra la clave de la pantalla.
3. La web guarda el sobre tal cual (`rsa1.<versión>.<cifrado>`). No tiene la llave privada ni permiso para usarla: solo `cloudkms.publicKeyViewer`. Tampoco ve el RUT, porque va dentro del sobre.
4. Solo el Job (`kickoffiva-sii`, `cryptoKeyDecrypter` sobre `claves-sii-rsa`) abre el sobre dentro de KMS. Además revisa que la empresa de adentro coincida, así que un sobre copiado a otra empresa no sirve.
5. En producción la web **rechaza la clave en claro** (`SII_CLAVE_EN_CLARO=0` por defecto). La app no arranca si la llave privada local `LLAVE_SII_RSA` aparece en producción.
6. Mientras no exista `KMS_LLAVE_SII_RSA`, la llave pública responde 503 y el paso del código queda «En preparación» aunque haya canal (`verificacion_sms.estado` responde `disponible: false` y `pedir` no envía nada).

Probado en el navegador de punta a punta: el servidor solo recibió el sobre, la base guardó `rsa1.…` sin RUT ni clave, y el proceso del Job lo abrió.

Lo anterior (clave cifrada en el servidor con la llave simétrica `claves-sii`) sigue funcionando para las claves ya guardadas.

- La clave abierta vive solo en la memoria del Job:
  - nunca se imprime, porque `Credencial` oculta la clave y el RUT de quien entra en su `repr` y en su `str`;
  - no se registra en la auditoría ni en el registro del Job, y no viaja dentro de ninguna excepción;
  - viaja solo por HTTPS, en el cuerpo de la solicitud y nunca en la URL.
- Si el SII la rechaza, la empresa queda en «clave_invalida» y **no se reintenta** hasta que la persona escriba una nueva. Así se evita que el SII bloquee la clave por intentos.
- Así lo hace el mercado: Cenit (cenit.ai) pide que la persona *«deberá autenticarse con las credenciales de la autoridad tributaria»* (términos publicados el 05-11-2026, https://cenit.ai/terms). Lo mismo exigen las API del RCV: ApiGateway pide «RUT y clave» del contribuyente (https://www.apigateway.cl/products/sii/rcv).
- Advertencia del SII: pide no entregar la clave a terceros, porque da acceso a toda la información tributaria. Por eso el Mandatario Digital va primero.

### 3. Cómo se baja el RCV: por API, sin scraping propio

- **El SII no publica una API del RCV.** El portal usa servicios internos (`consdcvinternetui`: `getDetalleCompra` / `getDetalleVenta`), y las fuentes se contradicen sobre si exigen reCAPTCHA v3:
  - https://github.com/devlas-cl/dte-sii dice que sí;
  - https://github.com/WelcomeBackLoyalty/sii-service/pull/5 (04-11-2026) dice que hoy acepta un token fijo.
- **No los usamos ni eludimos el reCAPTCHA.** Los términos de sii.cl (https://www.sii.cl/sobre_el_sii/terminos_sitio_web.html, cláusula 4) prohíben *«mecanismos automáticos que puedan obstaculizar las funcionalidades de la plataforma»*. También exigen autorización expresa para capturar contenido.
- Por eso el Job baja el RCV **a través de la API de un proveedor** (`SII_CONECTOR=api`, `ConectorApi`). El contrato verificado en la página pública de ApiGateway.cl es:
  - `POST https://app.apigateway.cl/api/v2/sii/rcv/compras/detalle/{rut}/{AAAAMM}/{tipo DTE}/REGISTRO`;
  - `Authorization: Token …`;
  - cuerpo `{"auth":{"pass":{"rut","clave"}}}`;
  - respuesta `data[]` con `detTipoDoc, detRutDoc, detDvDoc, detRznSoc, detNroDoc, detFchDoc, detMntExe, detMntNeto, detMntIVA, detMntTotal`.
- La URL es configurable (`SII_API_URL`), porque la ruta de **ventas** y los **códigos de error** no están publicados. (Relectura del 24-11-2026: su documentación sí los trae; ver «Conector por API: variables y lo que publica el proveedor» más abajo.)
- La respuesta JSON se convierte al CSV de «Descargar detalles» y pasa por **el mismo lector** del RCV (`app/miva/rcv.py`).
- Sin conector (`SII_CONECTOR=ninguno`, el valor por omisión) la empresa queda «pendiente» con el mensaje `sin_conector` («estamos activando la lectura automática… no tienes que hacer nada»). No hay subida de archivos como alternativa.

## Verificado con un caso real autorizado (08-11-2026)

Claudio entró con su propia clave en el navegador integrado, a su empresa TENDENCIAS SPA. Yo solo miré y no envié ni cambié nada en el SII.

**Pantalla y servicios que usa el SII**
- La pantalla es `https://www4.sii.cl/consdcvinternetui/`.
- Al consultar, el navegador llama a estos servicios internos, todos `POST` en `/consdcvinternetui/services/data/`:
  - `settingsService/consultarParametros`;
  - `facadeService/getDatosInicio`;
  - `facadeService/getDcvEmpresasAutorizadas` (la lista de empresas en el campo RUT);
  - `facadeService/getResumen`;
  - `facadeService/getDetalleCompra`.
- Son internos. Los anoto solo como referencia: no los usamos (ver el punto 3 de «La vía elegida»).

**El detalle por documento**
- La respuesta es `{"data":[…], "respEstado":{"codRespuesta":0}}`. Los campos son los mismos que publica ApiGateway (`detRutDoc`, `detDvDoc`, `detRznSoc`, `detNroDoc`, `detFchDoc` en dd/mm/aaaa, `detMntExe`, `detMntNeto`, `detMntIVA`, `detMntTotal`), más:
  - `detMntIVAActFijo`, `detIVAUsoComun`, `detMntIVANoRec` y `detMntSinCredito`;
  - `detFecRecepcion`, `detEventoReceptor` («A» = no reclamado en plazo) y `detPcarga` (período de carga).
- **`detTipoDoc` viene en null**: el tipo de documento es el que se consulta. Corregido en `ConectorApi` y con su prueba.
- Un documento se registra en el período en que vence el plazo de acuse, no por su fecha de emisión. En el caso real, octubre trae facturas fechadas en septiembre. Por eso el sistema usa el período que entrega el SII y no la fecha del documento.

**Pestañas de compras**
- **Registro**: lo que vale para el IVA. Es lo que bajamos.
- **Pendientes**: documentos sin acuse ni reclamo. Si nadie hace nada, entran al Registro a los 8 días.
- **No incluir**: compras ajenas al giro.
- **Reclamados**: no dan crédito.
- **Documentos observados**: facturas de proveedores con problemas ante el SII; el SII recomienda no usarlas.
- **Descargas diferidas**: archivos grandes que se piden y se bajan después (consulta asíncrona).
- Además, el resumen muestra el **factor de proporcionalidad** (1,0000 en este caso) y la columna IVA uso común.

**Ventas (12 meses revisados, nov-2025 a nov-2026)**
- El resumen de ventas usa la columna «Monto IVA», no «IVA Recuperable». El parser ya la reconoce.
- Las notas de crédito salen en el resumen con montos positivos y hay que restarlas. En el caso real eran electrónicas (61); el parser resta además las de papel (60) y las de exportación (106 y 112): `rcv.TIPOS_RESTA`.
- En la empresa revisada hubo meses con 34 notas de crédito: si no se restaran, el débito saldría muy inflado.
- **Boletas y comprobantes de pago electrónico (39, 41, 48)** aparecen en ventas solo como **totales del mes**, no documento por documento. En el caso real salen como «Total Oper. del mes Boleta Electr. (39) RESUMEN», a veces con cantidad 0.
- Historial revisado desde 2018: tipos vistos 33, 34, 39, 41 y 61. Hay meses con solo notas de crédito en ventas, que dejan el débito negativo; el cierre lo pasa como crédito arrastrable. Ver «Pendiente».

**Hecho a partir de este hallazgo (08-11-2026)**
- **El conector parte por el resumen** (`SII_API_URL_RESUMEN`).
  - Baja el detalle solo de los tipos que lo tienen (`rsmnLink`).
  - Los que vienen solo como total (boletas y similares) entran como **una línea «TOTAL MES» por tipo**: el débito del mes queda completo y el libro de ventas muestra «Boletas electrónicas del mes».
- **IVA de uso común**: el crédito suma `detIVAUsoComun × dcvFctProp` (el factor de proporcionalidad del resumen).
  - Si el factor no viene o no se entiende, el uso común **no se suma**: mejor un crédito de menos que uno de más.
- **Avisos en Mi IVA**, guardados en el campo `alertas` del sobre cifrado del estado (`sincronizaciones_sii.datos_cifrados`):
  - compras **pendientes** de acuse, que entran solas al registro a los 8 días;
  - facturas **observadas**, de proveedores con problemas, que pueden objetar el F29.
  - Se guardan solo conteos y montos, sin RUT ni nombres, y van cifrados.
  - Si esa consulta falla, la sincronización igual vale.

**reCAPTCHA (visto en el código de la página, `app.full.min.js`)**
- Cada consulta de detalle y cada descarga pide antes un token: `recaptchaService.pedirToken(ACCION_…)`.
  - Las acciones son `ACCION_DETALLE_CMPR`, `ACCION_DETALLE_VTA`, `ACCION_DESCARGA_DETALLE_{CMPR,VTA}_{SYNC,ASYNC}` y `ACCION_DESCARGA_BOL_ASYNC`.
- **Hoy `pedirToken` devuelve un valor fijo**: el reCAPTCHA está instalado, pero apagado.
- Si el SII responde `codRespuesta` 98, la página manda a una pantalla de reCAPTCHA. El SII puede encenderlo sin aviso, y eso confirma que no conviene depender del portal: **no lo eludimos**.
- En el navegador integrado, «Descargar Detalles» no llegó a hacer la llamada, así que el CSV real no se pudo ver. Las columnas del detalle sí se vieron en pantalla y calzan con las del parser.

**Pendiente de este hallazgo**
- Confirmar con el proveedor sus rutas de **resumen** (con `{estado}`: REGISTRO o PENDIENTE) y de **observados**, y que devuelven los mismos campos del SII.
- Confirmar si `detMntIVA` incluye el IVA de activo fijo. En el caso real ese campo venía siempre en 0.
- Confirmar cómo trata el F29 un mes con más notas de crédito que facturas de venta (débito negativo).
- Ver el CSV real de «Descargar detalles» para confirmar sus columnas. Claudio dio permiso para descargarlo.

## Conector por API: variables y lo que publica el proveedor (24-11-2026)

El conector (`ConectorApi`, `app/miva/conector_sii.py`) se escribió leyendo la documentación pública de API Gateway. **Nada de esto se ha probado contra el proveedor.** El 24-11-2026 se releyó esa documentación y el conector se ajustó con una regla: aceptar la forma documentada sin dejar de aceptar la que ya entendía. Cada ajuste tiene su prueba en `tests/test_conector_api_documentado.py`, con respuestas inventadas que tienen la forma documentada (sin red).

**Variables del Job (todas opcionales salvo las dos primeras)**

| Variable | Para qué sirve | Si no se define |
|---|---|---|
| `SII_API_URL` | Detalle del RCV. Lleva las llaves `{libro}`, `{rut}`, `{periodo}`, `{tipo}` y `{estado}`, que llena el programa. Con API Gateway debe terminar en `?formato=json&tipo=rcv` | El conector no parte |
| `SII_API_TOKEN` | Token de la conexión del proveedor (secreto) | El conector no parte |
| `SII_API_URL_RESUMEN` | Resumen por tipo de documento (boletas como total, pendientes, factor de proporcionalidad si llega) | Se piden los tipos de documento uno por uno, sin boletas |
| `SII_API_VENTAS_SIN_ESTADO` | Las direcciones de ventas no llevan estado: al pedir ventas se quita `/{estado}` (o un `/REGISTRO` escrito al final) | Vale 1. Solo con `0` se vuelve a pedir ventas con estado |
| `SII_API_EXIGIR_PROXY` | Con `1`, cada respuesta debe traer la cabecera `X-Source-Proxy: 1` (la consulta pasó por el proxy propio) | Vale 0: la cabecera no se mira |
| `SII_RITMO_POR_MINUTO` | Tope de consultas por minuto de este proceso al proveedor, de 1 a 60. El proveedor admite 60 por conexión y los dos Jobs pueden correr a la vez: la receta pone 30 en el diario y 20 en el de pendientes. Con otro valor el conector no parte | Vale 50 |
| `SII_FRENO_402_429` | Cuántas respuestas 402/429 seguidas acepta este proceso antes de dejar de pedir, de 1 a 8. El proveedor bloquea la conexión 24 horas a las 10: la receta pone 4 en cada Job, que suman 8. Con otro valor el conector no parte | Vale 8 |
| `SII_API_URL_F29` | Estado del F29 de cada mes (`…/sii/f29/obtener_estados`) | No se lee el F29 |
| `SII_API_URL_F29_LISTADO` (nueva) | Listado de declaraciones de un mes (`…/sii/f29/declaraciones/listado/{periodo}`): de ahí sale el folio. `{periodo}` viaja como `AAAAMM`; para mandarlo con guion se escribe `{anio}-{mes}` en su lugar. Si el registro dice «F29: el listado no trajo el folio de un mes declarado» en todos los meses, prueba el guion | El F29 queda con su estado, sin folio ni historial |
| `SII_API_URL_F29_DETALLE` | Detalle de una declaración (`…/sii/f29/detalles_declaracion/{folio}`): trae el historial | El F29 queda sin historial |
| `SII_API_URL_ALERTAS_MISII` | Alertas del contribuyente (`…/sii/misii/contribuyente/alertas`): de ahí salen las anotaciones | No se leen anotaciones |
| `SII_API_URL_CONTRIBUYENTE` | Datos del contribuyente (`…/sii/misii/contribuyente/datos`) | No se leen |
| `SII_API_URL_OBSERVADOS`, `SII_API_URL_SITUACION`, `SII_API_URL_GIROS`, `SII_API_URL_CUMPLIMIENTO`, `SII_API_URL_AUTORIZADAS` | El proveedor no publica una dirección para ellas | Se dejan vacías |

**Qué se ajustó**

- **F29.** `obtener_estados` trae `periodo`, `declarado` y `estado`, sin folio. Con `SII_API_URL_F29_LISTADO` el conector pide el listado del mes y toma el folio solo si hay una única declaración (con varias no adivina). El detalle documentado trae `estado: "Vigente"`, que no es uno de los 5 estados de la Consulta Integral: ya no reemplaza al estado del mes (queda aparte, como `estado_detalle`, y solo se usa si el del mes no se reconoce).
- **F29, cuando el listado o el detalle no sirven.** Si fallan (SII caído, 404, 402, corte por tiempo, y también un 403 o un 401 sin señal conocida), se guardan igual los estados y el registro dice cuál falló y con qué frase fija, por ejemplo «F29: falló el listado (HTTP 404); se entregan solo los estados». Si responden pero sin lo que se buscaba (el listado sin el folio de un mes declarado, con otra forma o con una declaración de otro RUT; el detalle con otra forma), queda un aviso de frase fija; el del listado sin folio sugiere probar `{anio}-{mes}`. En todos esos casos el folio y el historial que ya estaban guardados no se borran. Una clave rechazada sí corta la lectura. Con un 402/429 (o el freno) en el listado o el detalle, los estados se guardan igual y, además, las demás lecturas extra de esa empresa no se piden (`ProveedorSinCupoParcial`; ver «401, 402 y 429» más abajo).
- **Anotaciones.** Los campos documentados son `codigo`, `cantidad`, `fecha_activacion`, `descripcion` y `accion`. El nombre de la anotación queda con su código (por ejemplo «50»); el texto legible va en la descripción.
- **Datos del contribuyente.** Vienen en `data.datos` (contribuyente, direcciones, atributos) y `data.actividades_economicas`, con nombres como `razonSocial`, `fechaInicioActividades`, `fechaConstitucion`, `categoriaTributaria`, `afectoIva`. La dirección se arma con calle, número, bloque, departamento, villa o población, comuna y ciudad.
- **De quién son los datos de MiSII y del F29.** `obtener_estados`, las alertas y los datos del contribuyente no llevan el RUT de la empresa: son de quien entra. Por eso:
  - Con el Mandatario Digital no se pide ninguno de los tres.
  - Si se entra con un RUT distinto al de la empresa (una persona autorizada con su propia clave), no se piden el F29 (`obtener_estados`), las anotaciones ni los datos del contribuyente, venga la forma que venga: el conector responde None y no se toca lo guardado (`_entra_la_empresa`, en `f29()`, `anotaciones()` y `contribuyente()`).
  - Los datos del contribuyente se descartan si traen un `rut` que no es el de la empresa o que no se entiende (con el dígito aparte, pegado o sin él).
  - Una declaración del listado del F29 con un `rut` que no es el de la empresa no se toma.
- **`rsmnLink` en el resumen.** El ejemplo público del resumen de ventas no lo trae (el de compras sí). Si ninguna fila lo trae, las boletas y los comprobantes de pago van como total del mes y los demás tipos se piden con su detalle, con un aviso en el registro. Si unas filas lo traen y otras no, o trae algo que no es verdadero o falso, el resumen se rechaza como antes. Si la suposición no calza, la cantidad del detalle no coincide y el libro se rechaza completo.
- **Factor de proporcionalidad.** El ejemplo público del resumen no lo trae. El conector lo busca en la raíz y dentro de `data`. Si no llega, el IVA de uso común no se suma al crédito y queda un aviso en el registro.
- **Ventas sin estado.** Pasó a ser lo que rige por omisión (antes había que encenderlo).
- **`formato` y `tipo`.** Viajan solo si están escritos en `SII_API_URL`; el programa no los agrega. Sin `tipo=rcv` puede llegar la forma «rcv_csv» (otros nombres, todo como texto, todos los tipos del mes en cada respuesta). El conector la entiende para armar el libro del Registro, deja un aviso y no pasa ese detalle a la base 2.0, porque trae menos campos y dejaría en blanco los ya guardados. Las vistas Pendientes, No incluir y Reclamados necesitan `tipo=rcv`.
- **401, 402 y 429.** El 401 no es solo «clave mala»: también es token inválido, conexión inactiva o sesión del SII caída. Solo un texto que habla de la clave («#612», «contraseña», «clave», «credenciales») deja la empresa en `clave_invalida`; se mira antes que las señales de sesión o de conexión, para que una clave mala nunca se reintente cada 15 minutos. La única excepción es el texto del token «Las credenciales de autenticación no se proveyeron». Los otros 401 (token o conexión del proveedor, sesión del SII caída) quedan como `error` con `sii_caido` («El SII no respondió…»). Si la persona tiene un pedido pendiente (`solicitada` puesta), sigue en la cola de 15 minutos; si no, la retoma la pasada diaria, y así lo dice el registro. El 402 es créditos insuficientes o IP en uso por otra conexión; el 429, demasiadas consultas. Un 402 o un 429, o el freno propio tras `SII_FRENO_402_429` seguidos (8 por omisión y 4 en cada Job de la receta, porque el proveedor bloquea 24 horas a los 10 y los dos Jobs pueden correr a la vez), deja la empresa en `error`/`sii_caido` y fuera de la cola de 15 minutos, en espera hasta la pasada diaria. La marca que dura es el evento `sii_sincronizacion_espera`. Si la persona pide algo durante la corrida o aprieta «Actualizar ahora» después, vuelve a la cola. Si el 402/429 llega en una lectura extra (base 2.0, incluido el listado o el detalle del F29, avisos, situación), las extra que faltan de esa empresa no se piden y el resultado sigue «ok». El motivo queda en el registro como frase fija (por ejemplo «Proveedor del SII: HTTP 402: créditos insuficientes»); el texto del proveedor no se copia, porque trae el saldo y la IP.
- **Sesión del SII caída.** Con la señal documentada en un 401, la consulta se repite una sola vez con `auth_cache=0`, que fuerza un ingreso nuevo al SII. Una sola consulta a la vez fuerza el ingreso de cada persona; si otra ya lo forzó y sirvió, se repite una vez sin el parámetro. Si no sirvió, con esa persona no se fuerza otro en lo que queda del proceso, y la consulta sale como «HTTP 401: sesión del SII caída» (`_reparar_sesion`).
- **Proxy.** Con `SII_API_EXIGIR_PROXY=1` la cabecera se revisa después del código HTTP: un 400, 404 o 409 conserva su diagnóstico. El proveedor exige un proxy propio con IP pública y fija; Squid en el puerto 3128 es el ejemplo de su tutorial, no una exigencia. Según su ayuda, sin proxy las consultas tienden a demorar y fallar: aquí se vería como un corte a los 90 segundos o un `HTTP 400`.

**Sigue sin confirmar (se resuelve con una respuesta real del proveedor)**

- Los nombres de campo salen de ejemplos de la documentación, no de una respuesta real.
- Si el listado del F29 quiere el período con guion (su ejemplo es `2025-01`; el conector manda `202501`), cómo se distingue la declaración vigente cuando hay varias en el mes y qué `rut` trae el listado (se supone que el del contribuyente).
- Si el resumen de ventas trae `rsmnLink`. Si no lo trae, rige la suposición de arriba (boletas y comprobantes como total).
- Si el proveedor entrega el factor de proporcionalidad, y dónde.
- Que `iva`, `neto`, `total` y los demás nombres de «rcv_csv» equivalgan a los `det*` (se dedujo de dos ejemplos del mismo recurso).
- Que `auth_cache=0` repare de verdad la sesión caída (no probado con el proveedor).
- La consulta asíncrona para más de 1.000 documentos: método, si la referencia va en la dirección o en el cuerpo, si cobra cada consulta de estado y cuánto dura una solicitud.
- Si el bloqueo a las 10 respuestas 402/429 cuenta por conexión o por token, y si se reinicia con el tiempo.
- El régimen tributario, la fecha «desde» de cada dirección y qué hacer con los atributos terminados o eliminados.

## Cómo funciona por dentro

| Pieza | Archivo |
|---|---|
| Estado por empresa. En claro: fechas, contadores, estado de máquina y la clave del mensaje (`mensaje_codigo`). Dentro del sobre cifrado: documentos de la última carga, huellas de los archivos, avisos, situación y la marca «mandato verificado» | `app/miva/modelo_sii.py`, migraciones `0008_sincronizacion_sii`, `0014` y `0015` |
| Carga común (manual y automática); conserva la cuenta de gasto elegida | `app/miva/carga.py` |
| Conectores: `api`, `simulado`, `ninguno` | `app/miva/conector_sii.py` |
| Proceso: elige la vía, descifra, baja, carga y rehace la contabilidad | `app/miva/sincronizar_sii.py` |
| API web: `GET /api/sii/estado`, `POST`/`DELETE /api/sii/mandatario`, `POST /api/sii/sincronizar` (202, deja en cola) | `app/rutas/miva.py` |
| Pantalla | `templates/mi-iva.html`, `static/js/mi-iva.js`, `static/css/landing.css` (al final) |
| Lanzamiento inmediato del Job desde la web, sin argumentos propios y uno a la vez para todas las empresas: no lanza si otro se lanzó hace menos de 5 minutos ni mientras haya una ejecución en curso | `app/miva/disparar.py` |
| Pruebas con SII simulado | `tests/test_sincronizacion_sii.py`, `tests/test_sii_completitud.py`, `tests/test_defectos_18_cierre.py`, `tests/test_seguridad_mandato_evidencia.py`, `tests/test_integracion_disparar.py`, `tests/test_seguridad_job_sin_overrides.py` |

**Qué baja y cuándo**
- La primera vez baja **12 meses**, para que el remanente de IVA salga bien.
- Después, cada día baja **el mes actual y el anterior**.
- Si el archivo bajado es idéntico al de la última vez (SHA-256), no se toca nada. La huella de cada libro se guarda en el sobre del estado **en la misma transacción que su carga**: lo que dice el sobre es siempre lo que está cargado.
- Un período que llega vacío **no borra** lo ya cargado.
- Si llega el libro equivocado (se pidió ventas y llegaron compras), se rechaza.
- El cierre de IVA se calcula al vuelo desde los documentos, así que queda al día apenas termina la carga.

**Más de 1.000 documentos de un tipo en un mes** (decisión D4 del 28-11-2026)
- El detalle del proveedor entrega hasta 1.000 documentos por consulta (`ConectorApi.MAX_DOCUMENTOS_SINCRONO`). Sobre eso hace falta su consulta asíncrona, cuyo contrato no está confirmado (ver «Sigue sin confirmar»).
- Cuando el resumen dice que un tipo trae más de 1.000, el conector lanza `RcvSobreLimite`. El flujo asíncrono (`FlujoAsincronoRCV`) está escrito pero apagado: `obtener()` no le entrega un adaptador hasta la prueba real. Si algún día queda «pendiente» después de sus pausas, lanza `RcvAsincronoPendiente`, que también es un `RcvSobreLimite`.
- La sincronización lo captura aparte (lote 1A.4), porque reintentar no sirve: la empresa queda en «error» con el mensaje `interno` («Tuvimos un problema al traer tus datos. Ya estamos revisando.»), sale de la cola de 15 minutos (`solicitada` vacía), el resultado queda como `sii_sincronizacion_espera` y el registro deja un WARNING con la frase fija «RCV sobre 1.000 documentos: falta la consulta asíncrona» (ver las alertas del despliegue).
- No hay texto propio para la persona. Si Claudio aprueba uno, va con una clave nueva en `MENSAJES`.

**Trabajo en paralelo**
- Dentro de cada tarea, `SII_PARALELO` hilos (4 por defecto). Comparten un solo conector, con su ritmo y su freno.
- Con `--tasks=N`, cada tarea toma las empresas con `id mod N = índice`. Cada tarea es un proceso con su propio ritmo y su propio freno, así que la receta usa `--tasks=1`.
- Un bloqueo por empresa evita que dos procesos tomen la misma: `en_curso_desde` (marca de tiempo, vence a los 30 min y se renueva después de cada descarga) más `en_curso_por` (identificador al azar de la ejecución dueña). Cargar un libro, guardar el resultado, renovar y soltar exigen los dos valores. Soltar es un `UPDATE` directo de esas dos columnas, sin pasar por el sobre.

## Pendiente de validar con un caso real autorizado

Usar **una empresa propia de Kickoff**, con autorización escrita de su representante. Nunca claves de clientes en pruebas.

1. **¿El RCV está integrado a la Plataforma de Mandatarios Digitales?** La Res. 2/2024 dice que cada trámite debe integrarse a la plataforma, y no encontré la lista publicada de trámites integrados. Probar:
   - dar a Tomás un mandato General del SII sobre la empresa de prueba;
   - ver si el RCV le lista esa empresa.
   - Si no la lista, usar la vía «usuario autorizado» de Factura Electrónica.
2. **¿El proveedor de API acepta credenciales de un mandatario?** ApiGateway solo habla de la clave del contribuyente: *«no es posible consultar el RCV de un tercero sin ellas»*. Si no lo acepta, la vía 1 necesita otro proveedor o un acuerdo con el SII.
3. **Contrato con el proveedor:**
   - ruta de ventas, códigos de error (clave mala o sin permiso) y límites;
   - **contrato de encargado de tratamiento y de confidencialidad** con el proveedor (Ley 19.628 / Ley 21.719), porque recibe claves y datos tributarios. Mientras no esté firmado, ni la pantalla ni la FAQ afirman que exista un contrato de confidencialidad;
   - dónde guarda o registra las claves.
4. **Formato de `detFchDoc` y montos negativos** en notas de crédito, contra un período real.
5. **Tomás:**
   - cargar su RUT (`SII_MANDATARIO_RUT`) y su clave en Secret Manager;
   - confirmar con él que acepta los mandatos;
   - recordar que cada mandato vence a los 12 meses como máximo y hay que renovarlo.
6. **Términos y Privacidad de KickoffIVA:** agregar el mandato, la custodia cifrada de la clave y el proveedor.
7. **«Kickoff nunca ve la clave» (pedido de Claudio, 08-11-2026): hecho.** La clave se cifra en el navegador (ver vía 2). Falta crear en Google Cloud la llave `claves-sii-rsa` (paso 2 del despliegue).
   - No se pudo verificar cómo lo hace Cenit: su sitio no lo explica.
   - Ojo: con la vía de la clave, el **proveedor de la API** sí recibe la clave abierta, porque así entra al SII. Eso hay que cubrirlo en su contrato (punto 3). Con el Mandatario Digital, nadie recibe la clave del cliente.

### Preguntas para Nolbert (lunes 9-11, 16:00)

- ¿Cómo baja hoy el RCV el sistema publicado (api.kickoffiva.cl)? ¿Con scraping propio, con una API de terceros (¿cuál?) o con certificado digital?
- Si es un proveedor: ¿con qué contrato, qué token y qué endpoint de ventas? ¿Qué devuelve cuando la clave está mala?
- ¿Las claves que hoy están en Neon están cifradas? ¿Cómo se migran sin pedirlas de nuevo?
- ¿Probó entrar al RCV como mandatario o como usuario autorizado de otra empresa?

## Pasos para desplegar el Job en Google Cloud (no ejecutados)

Requisitos:
- haber resuelto «Pendiente»;
- tener la imagen nueva construida, con esta versión;
- variables de Cloud Shell: `PROYECTO=kickoffiva-prod`, `REGION=southamerica-west1`, `IMAGEN`.

```bash
# 1. Cuenta de servicio propia del Job
gcloud iam service-accounts create kickoffiva-sii --display-name="KickoffIVA - sincroniza con el SII"
SA_SII=kickoffiva-sii@$PROYECTO.iam.gserviceaccount.com

# 2. Llave asimétrica para la clave cifrada en el navegador (RSA-OAEP 3072 SHA-256, HSM)
gcloud kms keys create claves-sii-rsa --keyring=kickoffiva --location=$REGION --purpose=asymmetric-encryption \
  --default-algorithm=rsa-decrypt-oaep-3072-sha256 --protection-level=hsm
#    La web solo puede LEER la llave pública; abrir sobres lo puede solo el Job
gcloud kms keys add-iam-policy-binding claves-sii-rsa --keyring=kickoffiva --location=$REGION \
  --member=serviceAccount:kickoffiva-app@$PROYECTO.iam.gserviceaccount.com --role=roles/cloudkms.publicKeyViewer
gcloud kms keys add-iam-policy-binding claves-sii-rsa --keyring=kickoffiva --location=$REGION \
  --member=serviceAccount:$SA_SII --role=roles/cloudkms.cryptoKeyDecrypter
#    Servicio web y Jobs: KMS_LLAVE_SII_RSA=projects/$PROYECTO/locations/$REGION/keyRings/kickoffiva/cryptoKeys/claves-sii-rsa
#    (y KMS_LLAVE_SII_RSA_VERSION=1). Agregarlo a deploy/env-produccion.yaml.

#    Única cuenta que puede DESCIFRAR claves-sii (claves antiguas). Además usa la llave KMS «datos»: con ella abre
#    LLAVE_DATOS y LLAVE_HMAC, porque lee el RUT de la empresa y escribe documentos, asientos y su estado en sobres cifrados
gcloud kms keys add-iam-policy-binding claves-sii --keyring=kickoffiva --location=$REGION \
  --member=serviceAccount:$SA_SII --role=roles/cloudkms.cryptoKeyDecrypter
#    Solo descifrar: la llave «datos» únicamente abre LLAVE_DATOS y LLAVE_HMAC (app/cifrado.py no le pide cifrar)
gcloud kms keys add-iam-policy-binding datos --keyring=kickoffiva --location=$REGION \
  --member=serviceAccount:$SA_SII --role=roles/cloudkms.cryptoKeyDecrypter
gcloud projects add-iam-policy-binding $PROYECTO --member=serviceAccount:$SA_SII --role=roles/cloudsql.client
gcloud projects add-iam-policy-binding $PROYECTO --member=serviceAccount:$SA_SII --role=roles/cloudsql.instanceUser

# 3. Usuario IAM en Cloud SQL y permisos por tabla (las migraciones 0008, 0014 y 0016 los dan si viene SII_DB_ROL;
#    la 0014 agrega la lectura de llaves_testigo, que el trabajo necesita para su autoprueba, y la 0016 las 8 tablas
#    de la base de datos 2.0). Si la cuenta se crea después de esas migraciones, sus permisos se dan aparte.
gcloud sql users create $SA_SII --instance=kickoffiva-sql --type=cloud_iam_service_account
#    Correr el job de migraciones con SII_DB_ROL=kickoffiva-sii@$PROYECTO.iam (además de APP_DB_ROL).

# 4. Secretos. SOLO este Job lee el secreto SII_MANDATARIO_CLAVE y recibe SII_API_TOKEN. Además el trabajo recibe
#    `LLAVE_DATOS` y `LLAVE_HMAC` (las mismas de la web, envueltas por la llave KMS «datos»): sin ellas no arranca.
#    La clave del mandatario NO se monta como variable: el Job la lee por SII_MANDATARIO_SECRET_VERSION (paso 5;
#    docs/REPASO-FIX26-H12.md). Si además se monta SII_MANDATARIO_CLAVE, en producción la vía del mandatario se cierra.
printf '%s' "CLAVE_DE_TOMAS" | gcloud secrets create SII_MANDATARIO_CLAVE --data-file=-
printf '%s' "TOKEN_DEL_PROVEEDOR" | gcloud secrets create SII_API_TOKEN --data-file=-
for S in SII_MANDATARIO_CLAVE SII_API_TOKEN LLAVE_DATOS LLAVE_HMAC; do
  gcloud secrets add-iam-policy-binding $S --member=serviceAccount:$SA_SII --role=roles/secretmanager.secretAccessor; done
#    Cada secreto va FIJADO A UNA VERSIÓN, nunca a la última. Ver qué versión está en uso:
#    gcloud secrets versions list LLAVE_DATOS   (y lo mismo con los otros tres)
#    LLAVE_DATOS y LLAVE_HMAC: el MISMO número que usa la web ($SECRETOS_WEB en deploy/GOOGLE-CLOUD.md, sección 2.4).
#    Los ":1" de abajo suponen que cada secreto está en su versión 1: cámbialos por el número que muestre la lista.

# 5. Los Jobs: un archivo de variables para cada uno = env-produccion.yaml con CLOUD_SQL_USUARIO de esta cuenta, más
#    las del SII. Va todo en el archivo porque gcloud no acepta --env-vars-file y --update-env-vars en la misma orden.
sed "s/^CLOUD_SQL_USUARIO:.*/CLOUD_SQL_USUARIO: kickoffiva-sii@$PROYECTO.iam/" deploy/env-produccion.yaml > /tmp/env-sii.yaml
cat >> /tmp/env-sii.yaml <<'FIN'
SII_CONECTOR: api
SII_API_URL: "https://…/{libro}/detalle/{rut}/{periodo}/{tipo}/{estado}?formato=json&tipo=rcv"
SII_API_URL_RESUMEN: "https://…/{libro}/resumen/{rut}/{periodo}/{estado}?formato=json"
SII_API_EXIGIR_PROXY: "1"
SII_MANDATARIO_RUT: RUT_DE_TOMAS
SII_PARALELO: "4"
FIN
#    La versión fija del secreto de la clave del mandatario (la misma regla del paso 4: el número, nunca latest)
echo "SII_MANDATARIO_SECRET_VERSION: projects/$PROYECTO/secrets/SII_MANDATARIO_CLAVE/versions/1" >> /tmp/env-sii.yaml
#    El ritmo y el freno de 402/429 son de cada proceso, y el Job diario y el de pendientes pueden correr a la vez.
#    Se reparten para que juntos queden bajo los límites del proveedor: 30 + 20 = 50 consultas por minuto (admite 60)
#    y 4 + 4 = 8 respuestas 402/429 seguidas (bloquea 24 horas a las 10). Por eso cada Job corre con --tasks=1.
cp /tmp/env-sii.yaml /tmp/env-sii-diario.yaml
cat >> /tmp/env-sii-diario.yaml <<'FIN'
SII_RITMO_POR_MINUTO: "30"
SII_FRENO_402_429: "4"
FIN
cp /tmp/env-sii.yaml /tmp/env-sii-pendientes.yaml
cat >> /tmp/env-sii-pendientes.yaml <<'FIN'
SII_RITMO_POR_MINUTO: "20"
SII_FRENO_402_429: "4"
FIN
grep -E '^(CLOUD_SQL_USUARIO|SII_)' /tmp/env-sii-diario.yaml /tmp/env-sii-pendientes.yaml
#    debe mostrar, en cada archivo, la cuenta kickoffiva-sii y las nueve del SII (ritmo 30 y 20; freno 4 y 4; la versión
#    del secreto del mandatario)
gcloud run jobs create kickoffiva-sync-sii --image=$IMAGEN --region=$REGION --service-account=$SA_SII \
  --command=python --args=-m,app.miva.sincronizar_sii,diario \
  --tasks=1 --max-retries=1 --task-timeout=3600 --cpu=1 --memory=1Gi \
  --network=default --subnet=default --vpc-egress=private-ranges-only \
  --env-vars-file=/tmp/env-sii-diario.yaml \
  --set-secrets=LLAVE_DATOS=LLAVE_DATOS:1,LLAVE_HMAC=LLAVE_HMAC:1,SII_API_TOKEN=SII_API_TOKEN:1
#    Pendientes también con 3600 s: con 20 consultas por minuto, la primera carga de unas pocas empresas recién
#    conectadas ya pasa de 15 minutos. Ojo: si una ejecución de pendientes pasa de 15 minutos, la siguiente del
#    Scheduler corre a la vez y suma sus propias 20 consultas por minuto y su freno. La web no lanza mientras haya
#    una ejecución en curso (paso 7).
gcloud run jobs create kickoffiva-sync-sii-pendientes --image=$IMAGEN --region=$REGION --service-account=$SA_SII \
  --command=python --args=-m,app.miva.sincronizar_sii,pendientes \
  --tasks=1 --max-retries=1 --task-timeout=3600 --cpu=1 --memory=1Gi \
  --network=default --subnet=default --vpc-egress=private-ranges-only \
  --env-vars-file=/tmp/env-sii-pendientes.yaml \
  --set-secrets=LLAVE_DATOS=LLAVE_DATOS:1,LLAVE_HMAC=LLAVE_HMAC:1,SII_API_TOKEN=SII_API_TOKEN:1
rm /tmp/env-sii.yaml /tmp/env-sii-diario.yaml /tmp/env-sii-pendientes.yaml

# 6. Horarios: diario a las 06:00 (Chile) y las recién conectadas cada 15 minutos
for J in kickoffiva-sync-sii kickoffiva-sync-sii-pendientes; do
  gcloud run jobs add-iam-policy-binding $J --region=$REGION --member=serviceAccount:$SA_CRON --role=roles/run.invoker; done
gcloud scheduler jobs create http kickoffiva-sync-sii-diario --location=$REGION --schedule="0 6 * * *" \
  --time-zone=America/Santiago --http-method=POST --oauth-service-account-email=$SA_CRON \
  --uri=https://run.googleapis.com/v2/projects/$PROYECTO/locations/$REGION/jobs/kickoffiva-sync-sii:run
gcloud scheduler jobs create http kickoffiva-sync-sii-pendientes --location=$REGION --schedule="*/15 * * * *" \
  --time-zone=America/Santiago --http-method=POST --oauth-service-account-email=$SA_CRON \
  --uri=https://run.googleapis.com/v2/projects/$PROYECTO/locations/$REGION/jobs/kickoffiva-sync-sii-pendientes:run

# 7. Conexión inmediata (datos en ~2 minutos, como Cenit): la web lanza el Job de pendientes apenas la persona
#    conecta o aprieta «Actualizar ahora» (app/miva/disparar.py). Lo lanza tal como está definido, sin argumentos
#    propios: el Job toma de la cola las empresas con pedido. Solo puede lanzarlo, no descifrar ni cambiar lo que corre.
#    Uno a la vez: si hace menos de 5 minutos se lanzó uno, para cualquier empresa (`disparar.ESPERA_JOB`; cuenta
#    también la auditoría, que «Eliminar mi cuenta» no borra), o si alguna empresa tiene una ejecución en curso (un
#    Job de pendientes o la pasada diaria), el pedido queda en la cola de 15 minutos. Mientras corre la diaria no hay
#    lanzamiento inmediato.
gcloud run jobs add-iam-policy-binding kickoffiva-sync-sii-pendientes --region=$REGION \
  --member=serviceAccount:kickoffiva-app@$PROYECTO.iam.gserviceaccount.com --role=roles/run.invoker
#    Servicio web: SII_JOB_INMEDIATO=projects/$PROYECTO/locations/$REGION/jobs/kickoffiva-sync-sii-pendientes
#    (agregarlo a deploy/env-produccion.yaml). Si falla, la pasada de cada 15 minutos la toma igual.

# 8. Prueba con la empresa propia de Kickoff (id N): una sola empresa y un período
gcloud run jobs execute kickoffiva-sync-sii --region=$REGION --wait --args=-m,app.miva.sincronizar_sii,empresa,N,2026-10
```

Comprobaciones:
- `gcloud kms keys get-iam-policy claves-sii …` muestra `cryptoKeyDecrypter` **solo** para `kickoffiva-sii`.
- El servicio web no tiene `SII_MANDATARIO_CLAVE` ni `SII_API_TOKEN`.
- `gcloud run jobs describe kickoffiva-sync-sii …` muestra los cuatro secretos con un número de versión; ninguno dice `latest`. Lo mismo en `kickoffiva-sync-sii-pendientes`.
- El log del Job dice `Sincronización SII (diaria): {'ok': …}`.
- En Mi IVA aparece «Última actualización: hoy a las …».

Alertas que conviene agregar a Cloud Monitoring:
- log `CRITICAL` de `kickoffiva.sii` (el SII rechazó la clave de Tomás; falta la clave del mandatario en el Job; o una empresa tiene el mandato marcado como verificado solo en la columna en claro, sin la marca del sobre: eso es una escritura directa en la base o un traspaso incompleto, y hay que revisarlo);
- log `WARNING` de `kickoffiva.sii` con «RCV sobre 1.000 documentos» o «consulta asíncrona RCV sigue pendiente»: una empresa que hoy no se puede leer y ve el mensaje `interno` (ver «Más de 1.000 documentos de un tipo en un mes»);
- Job con error;
- más del 20 % de las empresas en «error» en una misma pasada.

Cuando haya muchas empresas, subir primero `SII_PARALELO`: los hilos de una tarea comparten el ritmo y el freno. No subir `--tasks` sin repartir antes: cada tarea es un proceso con su propio ritmo y su propio freno, así que con 2 tareas el Job diario pasaría de 30 a 60 consultas por minuto. Si hacen falta más procesos, `SII_RITMO_POR_MINUTO` y `SII_FRENO_402_429` se dividen entre todas las tareas de los dos Jobs, para que la suma siga bajo 60 y bajo 10.

## Cifrado total: qué guarda el trabajo y con qué llaves

Hecho el 21-11-2026 (paquete P3 del cifrado total). Regla del dueño: en la base no queda ningún dato tributario legible.

**Qué queda en `sincronizaciones_sii`**

| Dónde | Qué |
|---|---|
| En claro (lo que las consultas necesitan) | `empresa_id`, `estado`, `via`, `mensaje_codigo`, `mandatario_avisado`, `mandatario_verificado`, `ultimo_intento`, `ultima_ok`, `intentos_fallidos`, `solicitada`, `en_curso_desde`, `en_curso_por`, `job_lanzado`, `sello`, `version` |
| Dentro del sobre cifrado (`datos_cifrados`, atado a la empresa y a la fila) | `documentos` (cuántos trajo la última carga), `huellas` (SHA-256 del archivo de cada mes y libro, o una marca), `alertas`, `situacion` (F29, DJ y avisos del SII, con sus textos y montos), `verificado`, `lectura` (la versión de lectura de esas huellas: si cambia, los meses se releen), `sin_respuesta` (fecha de cada marca «sin respuesta»: vence a los 7 días) y `revisada` (última pasada automática buena: desde ahí cuenta una racha de fallas) |

- **El mensaje para la persona no se guarda.** La columna `mensaje_codigo` lleva una clave del catálogo `MENSAJES` (`app/miva/sincronizar_sii.py`): `pendiente`, `sin_conector`, `por_verificar`, `clave_invalida`, `sin_permiso`, `sii_caido`, `archivo_raro`, `interno`, o vacía. El texto se arma al mostrar. `_guardar` rechaza cualquier valor que no sea una de esas claves.
- **Documentos y asientos** que carga el trabajo van completos en sus propios sobres (`app/miva/carga.py`, `app/contabilidad.py`).
- **Auditoría del trabajo:** evento `sii_sincronizacion` con la empresa y el estado, nada más (ni la vía ni la cantidad de documentos). Un resultado que llegó tarde, cuando la persona ya había pedido o configurado otra cosa, queda como `sii_sincronizacion_reemplazada`. Un 402/429 del proveedor (o su freno) que dejó la empresa en espera hasta la pasada diaria queda como `sii_sincronizacion_espera`, en vez de `sii_sincronizacion`, con el mismo detalle (empresa y estado). En la fila de estado se ve igual que otro «SII no disponible», así que el último evento `sii_sincronizacion*` de la empresa es lo que dice si sigue en espera. Los lanzamientos desde la web quedan como `sii_job_lanzado` y `sii_job_no_lanzado`, solo con la empresa. El último de los dos en los últimos 5 minutos dice si hay un Job recién lanzado: la espera entre lanzamientos no se pierde al borrar una cuenta.

**«Mandato verificado» vale solo si está dentro del sobre**

- El trabajo usa la clave del Mandatario Digital con una empresa solo si la fila tiene la fecha `mandatario_verificado` **y** la marca `verificado` dentro del sobre (`sincronizar_sii.mandato_verificado`).
- La columna en claro sirve para buscar (por ejemplo, `python -m app.admin verificar-mandato`, sin número, lista los mandatos por verificar). La marca que da el permiso es la del sobre, que solo se puede escribir con las llaves de datos. Quien pueda escribir directo en la base puede poner una fecha, pero no darse permiso: en ese caso el trabajo no usa la clave del mandatario, deja la empresa «pendiente» con el mensaje `por_verificar` y escribe un registro `CRITICAL`.
- La marca la ponen dos caminos: Kickoff, a mano (`python -m app.admin verificar-mandato ID`; con `--quitar` la retira), o el propio trabajo cuando la empresa entró con su clave **y el SII le entregó al menos un documento** (hallazgo A-02 de la auditoría de seguridad: un «éxito» sin documentos no prueba nada).
- Un sobre copiado desde la fila de otra empresa no abre: el trabajo no usa ninguna credencial y deja la empresa en «error».
- **Pendiente antes de activar `SII_CONECTOR=api` (A-02):** probar con el proveedor qué responde ante un RUT de empresa sobre el que la persona no tiene permiso. Si responde «sin documentos» en vez de un error, esa respuesta no verifica nada (por lo anterior), pero hay que dejar escrito aquí lo que devuelve y, si la ofrece, usar una consulta explícita de «este usuario representa a esta empresa».

**La web y el trabajo escriben la misma fila**

- `estado_de(s, empresa_id)` lee sin bloquear. `estado_de(s, empresa_id, para_escribir=True)` lee con bloqueo de fila y vuelve a traer la fila de la base: es la forma de leer para cambiar el sobre.
- El trabajo guarda siempre con la fila bloqueada y recién leída, y solo asigna sus propios campos. Si la web cambia el sobre entretanto (la subida manual borra la huella de un libro; Kickoff verifica un mandato), no se pierde ninguno de los dos cambios.
- Si otro proceso cambió una fila entre la lectura y el guardado, SQLAlchemy lo rechaza (`StaleDataError`). El trabajo vuelve a leer y reintenta **una vez**; si vuelve a pasar, la empresa queda en «error» y la toma la pasada siguiente. En la web, el mismo rechazo es un 409.

**Llaves y arranque del trabajo**

- El trabajo recibe `LLAVE_DATOS` y `LLAVE_HMAC` (envueltas por la llave KMS `datos`), además de `SII_API_TOKEN`, y lee `SII_MANDATARIO_CLAVE` por `SII_MANDATARIO_SECRET_VERSION`. Los tres secretos montados y la versión del mandatario van **con su número de versión, nunca con `latest`** (paso 5 del despliegue). Motivo: con `latest`, subir una versión nueva de una llave cambia la llave del trabajo sin que nadie lo decida, y lo que selle con ella no lo abre la web (o al revés).
- Al rotar la llave de datos: se cambia el número en la web **y** en los dos Jobs en el mismo despliegue, con `LLAVES_DATOS_ANTERIORES` puesta en los tres mientras dure el recifrado.
- Antes de hacer nada, `python -m app.miva.sincronizar_sii …` llama a `config.validar_trabajo(con_llaves=True)` (en Cloud Run no parte sin `ENTORNO=produccion` ni sin las llaves) y a `cifrado.autoprueba(sesion)`, que comprueba contra la fila de `llaves_testigo` que las llaves cargadas son las de esta base. Si falta una llave, está mal envuelta o no es la de la base, el trabajo termina con error sin leer ni escribir nada. La cuenta del trabajo necesita `SELECT` sobre `llaves_testigo` (migración 0014 con `SII_DB_ROL`).

**Registros del trabajo (Cloud Logging)**

- Solo números internos de empresa, estados y nombres de error. Nunca un RUT, un folio, un monto, un nombre, una clave ni el mensaje de una excepción (de un error inesperado queda su clase y el camino de llamadas).
- Un archivo del SII que no se puede leer deja `RCV ilegible empresa=N: RCVInvalido`; el valor de la celda no aparece. El lector (`app/miva/rcv.py`) dice la fila del problema, no lo que traía.
- Los registradores de la biblioteca HTTP (`httpx`, `httpcore`) quedan en nivel de aviso al partir: en nivel informativo anotan la dirección de cada llamada, y la dirección del proveedor lleva el RUT de la empresa.
- El conector anota además frases fijas sobre el proveedor (por ejemplo «Proveedor del SII: HTTP 401, token o conexión del proveedor» o «RCV: el detalle llegó con la forma «rcv_csv»…»). Nunca copia el texto que mandó el proveedor.

## Entrar con el celular (código por WhatsApp)

Hecho el 08-11-2026, a pedido de Claudio, para que sea tan fácil como en Cenit. Código en `app/miva/acceso_celular.py` y rutas en `app/rutas/miva.py`; la migración 0010 agrega `usuarios.telefono_hash`, deja el correo opcional y crea la tabla `codigos_acceso`.

**Cómo funciona**
1. La persona escribe su celular y recibe por WhatsApp un **código de 6 números**.
2. Si ya tiene cuenta, entra directo. Si es nueva, recién después del código se le piden su nombre, el nombre y el RUT de su empresa, y que acepte los términos.
3. La respuesta es igual exista o no la cuenta, para que nadie pueda averiguar quién es cliente.
4. El código vence en 10 minutos y se puede usar una sola vez, con 5 intentos. Hay un máximo de 3 envíos por número cada hora (uno por minuto), más el límite por IP. Se guardan solo huellas: ni el número ni el código quedan en la tabla.
5. Las cuentas con correo también pueden entrar con su celular desde su próximo ingreso. Quien entra solo con celular no tiene contraseña, así que para borrar su cuenta escribe ELIMINAR.

**Para activarlo en producción (no hecho)**
1. En el WhatsApp Manager de Meta, crear una **plantilla de autenticación** («Authentication», con botón «Copiar código») llamada `codigo_acceso`, en español, y esperar su aprobación.
2. En el servicio web: `CODIGO_CANAL=whatsapp` (ya es el valor por defecto en producción); si la plantilla tiene otro nombre o idioma, `WHATSAPP_PLANTILLA_CODIGO` y `WHATSAPP_PLANTILLA_IDIOMA`.
3. Usa el mismo número y token de WhatsApp de Kidzalito (`WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`). Meta cobra cada conversación de autenticación; hay que confirmar la tarifa vigente para Chile.
4. Correr la migración 0010.

En desarrollo y en las pruebas el canal es «simulado»: no sale ningún WhatsApp y el código queda en el registro del servidor. La app no arranca en producción con el canal simulado.

## Entrar con el correo (código por correo)

Hecho el 17-11-2026, a pedido de Claudio: el mismo código de 6 números, pero llega por correo. No depende de Meta ni de una plantilla de WhatsApp; usa el correo que el sitio ya envía (Resend, dominio kickoffiva.cl verificado). Código en `app/miva/acceso_correo.py` (reutiliza el mecanismo de `acceso_celular.py`) y rutas `/api/auth/codigo-correo`, `/api/auth/codigo-correo/verificar` y `/api/auth/registro-correo` en `app/rutas/miva.py`. No necesita migración: usa la tabla `codigos_acceso` con la huella del correo.

**Cómo funciona**
1. La persona escribe su correo y recibe un **código de 6 números** (asunto: «123456 es tu código para entrar a KickoffIVA», remitente `REMITENTE_ACCESO`).
2. Si ya tiene cuenta, entra directo. Si es nueva, después del código se le piden su nombre, el nombre y el RUT de su empresa, su WhatsApp (opcional) y que acepte los términos. La cuenta queda sin contraseña.
3. Mismas protecciones que el celular: la respuesta es igual exista o no la cuenta; el código vence en 10 minutos, se usa una sola vez y admite 5 intentos; máximo 3 envíos por correo cada hora (uno por minuto), más el límite por IP. Se guardan solo huellas.
4. **Cuentas creadas con correo y contraseña:** la primera vez que entran con el código, el correo queda verificado, **la contraseña deja de servir** y se cierran las demás sesiones (evento `correo_verificado` en la auditoría). Motivo: al crear la cuenta con contraseña nadie comprobó que el correo fuera de esa persona; si alguien registró un correo ajeno, el dueño real del correo recupera la cuenta y el otro queda fuera. De paso sirve para quien olvidó su contraseña.
5. Una cuenta creada con el celular que anotó un correo de contacto no se abre con el código por correo (responde que entre con su celular): ese correo nunca fue verificado.
6. El WhatsApp que se anota al crear la cuenta por correo es solo dato de contacto: no habilita entrar con el celular.

**Interruptores:** `ACCESO_CELULAR` y `ACCESO_CORREO`. Mi IVA muestra primero el celular si está encendido; si no, el código por correo; si no, correo y contraseña (`Config.canal_acceso`). Los otros ingresos encendidos quedan a un enlace. En producción: celular apagado, correo encendido.

**Para activarlo en producción:** publicar esta versión en Google Cloud con `RESEND_API_KEY` (ya está en Secret Manager) y `ACCESO_CORREO=1` (valor por defecto; ver `deploy/env-produccion.yaml`). La vista previa www.kickoffiva.cl/2 sigue con correo y contraseña porque usa el servidor oficial antiguo, que no tiene estas rutas.

En desarrollo sin `RESEND_API_KEY` no sale ningún correo: el texto con el código queda en el registro del servidor.

## Tu situación con el SII (F29, declaraciones juradas y avisos)

Hecho el 08-11-2026, para ofrecer lo que Claudio vio en el «Resumen tributario» de Cenit, con nuestro propio código.

- **Qué ve la persona:** un panel debajo de la conexión con una frase grande («Estás al día con el SII» o
  «Tienes 3 cosas por corregir») y una lista corta: F29 sin declarar, F29 objetados, declaraciones juradas sin
  declarar u observadas, y los avisos que el SII le manda a la empresa (multas y giros, anotaciones, notificaciones,
  infracciones). Cada línea lleva «Lo arreglamos contigo →» a WhatsApp.
- **De dónde sale:** el Job lo pide al proveedor de API (`ConectorApi.situacion`, `SII_API_URL_SITUACION`) con la
  misma credencial del RCV. **El contrato con el proveedor no está confirmado**: se espera `data` con
  `f29: [{periodo, estado}]`, `dj: [{nombre, anio, estado}]` y `avisos: [{tipo, fecha, detalle, monto}]`.
  `normalizar_situacion` deja solo estados conocidos, texto plano y corto, y descarta el resto. Ante la duda, no se
  muestra nada. Si el proveedor no lo ofrece, la sección queda escondida.
- **Qué se guarda:** el campo `situacion` del sobre cifrado del estado: períodos, estados y avisos del SII (con su
  texto corto y su monto), sin RUT de terceros. Va cifrado porque los avisos traen textos y montos. Si una pasada
  no logra consultarlo, se conserva la última conocida.
- **Mes con botones:** el mes se elige con «◀ Octubre 2026 ▶»; hasta el día 20 se muestra el mes anterior (el que
  se paga), después el actual. Contabilidad, sueldos y Previred quedan plegados en «Más herramientas».

## Lista para lanzar (sin desplegar todavía)

| # | Qué | Quién | Se cierra cuando |
|---|---|---|---|
| 1 | Proveedor de API: contrato con cláusula de **encargado de tratamiento y de confidencialidad** (Ley 19.628 / 21.719); token en Secret Manager; rutas de detalle, resumen, observados y situación confirmadas | Claudio + Nolbert | Un período de TENDENCIAS SPA baja completo por `SII_CONECTOR=api` y calza con sii.cl |
| 2 | Google Cloud: cuenta `kickoffiva-sii`; llaves `claves-sii-rsa` y `claves-sii` con sus permisos; Jobs `kickoffiva-sync-sii` y `-pendientes` con sus cuatro secretos fijados a una versión; `SII_JOB_INMEDIATO`; Scheduler; migraciones 0008–0016 con `APP_DB_ROL` y `SII_DB_ROL` | Sesión de despliegue | `kickoffiva-verificar` en verde, `get-iam-policy` muestra `cryptoKeyDecrypter` solo para `kickoffiva-sii` y ningún Job tiene un secreto en `latest` |
| 3 | Mandatario Digital: RUT de Tomás en `SII_MANDATARIO_RUT`, su clave en Secret Manager, mandato de prueba aceptado | Tomás | El RCV lista la empresa de prueba al entrar como mandatario, o se documenta la vía «usuario autorizado» |
| 4 | WhatsApp: plantilla de autenticación `codigo_acceso` aprobada por Meta; costo por conversación confirmado | Claudio | Un código llega a un celular de Kickoff en producción |
| 5 | Textos legales: Términos y Privacidad con el mandato, la clave cifrada en el navegador, el proveedor y la entrada por celular | Abogado de Kickoff | Textos publicados y versión nueva en `app/consentimientos.py` |
| 6 | Cloudflare: volver a armar el sitio estático con `mi-iva.html`, `inicio.html`, `mi-iva.js`, `prescripcion.js`, `landing.css` | Sesión de Cloudflare | `www.kickoffiva.cl/mi-iva` muestra «Entra con tu celular» |
| 7 | `deploy/env-produccion.yaml`: `KMS_LLAVE_SII_RSA`, `SII_JOB_INMEDIATO`, `SII_MANDATARIO_RUT`, `CODIGO_CANAL=whatsapp`, `SMS_CANAL` (`whatsapp` solo después del paso 4, cuando Meta apruebe la plantilla, y con `KMS_LLAVE_SII_RSA` creada; `identity_platform` cuando se conecte) (y en el Job: `SII_CONECTOR`, `SII_API_URL*`) | Sesión de despliegue | La app arranca sin avisos de configuración y la tarjeta de la clave deja de decir «En preparación» |

Variables nuevas ya están en `.env.example`. Nada de esto se ejecuta desde esta sesión.

## Después (cuando esto esté desplegado y probado)

- **Facturación electrónica desde KickoffIVA**, conectada al SII (pedido de Claudio, 08-11-2026). Se deja para después de lanzar esta conexión. La idea es reutilizar el mismo patrón: Kickoff nunca ve claves ni certificados del cliente.
- **Lo que hace Cenit (cenit.ai) y nosotros todavía no.** Claudio contrató su plan de prueba con TENDENCIAS SPA el 08-11-2026; lo revisé solo mirando, sin copiar código.
  - **Entrada:** por teléfono, con código SMS (Firebase `signInWithPhoneNumber`), sin contraseña.
  - **Conexión:** el navegador envía la conexión a su servidor (`api.cenit.ai/.../connector/sii`), que entra al SII. En la sesión no se ve cifrado en el navegador.
  - **Velocidad:** en ~2 minutos muestra 47 meses de F29 (declarado, objetado o vencido), F22, declaraciones juradas, «inconsistencias» (en este caso 9: 1 F29 vencido, 3 objetados, 4 DJ no declaradas y 1 observada), notificaciones, clientes y proveedores.
  - **Comparación RCV–F29:** compara el RCV con el crédito del F29 (código 537). Además suma las facturas pendientes de acuse al RCV del mes: en noviembre muestra 2 documentos exentos donde el SII muestra 1 en el registro.
  - **Ideas para nosotros:** la entrada por teléfono; un «Resumen tributario» con el estado de cada F29 y de las DJ; y avisos de F29 vencidos y objetados. Todo eso exige leer más pantallas del SII que el RCV y hay que validarlo igual que este conector.

## Desarrollo local

```bash
SII_CONECTOR=simulado SII_SIMULADO_DIR=./sii-prueba python -m app.miva.sincronizar_sii pendientes
```

Los archivos se llaman `{rut}_{AAAA-MM}_{compras|ventas}.csv`, con el mismo formato del archivo que se descarga en sii.cl.
