# Seguridad de los datos de KickoffIVA

Versión del 21-11-2026, con el «cifrado total». Ningún sistema es invulnerable. El objetivo es otro: que robar los
datos exija romper varias capas independientes a la vez, que cada intento quede registrado y que un error o un ataque
no se pueda borrar.

Fuentes: diseño del cifrado total (`DISENO-CIFRADO-TOTAL.md`, secciones b, d, e, h) con las correcciones de la
revisión independiente (`CORRECCIONES-AL-DISENO.md`), los informes de implementación P0, P1 y P7, el código integrado
(`app/`, `migrations/`; `base-3`, commit `6c2348a`) y la lectura de la consola de producción del 21-11. Lo que no lleva
marca está **LEÍDO** ahí; **EJECUTADO** = probado con ese código en un PostgreSQL 16 local con cuentas como las de
producción (registros de la entrega de la guía de despliegue); lo que no se pudo ver dice **NO COMPROBADO**.
Procedimientos de despliegue: `deploy/GOOGLE-CLOUD.md`.

## 1. Qué va cifrado

**Regla:** todo dato personal, tributario, contable, laboral, de contacto, texto libre o traído del SII va dentro de
un **sobre** sellado. En la duda, se cifra (diseño b). En la base no queda ningún nombre, RUT, correo, teléfono,
monto, folio, fecha de negocio, período, glosa, texto del chat ni dato del SII legible.

Cómo es un sobre (`app/cifrado.py`; `INFORME-P0.md` §2):

| Pieza | Qué es | Para qué |
|---|---|---|
| Algoritmo | AES-256-GCM de la biblioteca `cryptography`, nonce al azar de 96 bits por cifrado | confidencialidad e integridad: un carácter cambiado y no abre |
| Formato | `v2.<8 hex: id de la llave>.<base64url(nonce + cifrado + etiqueta)>` | el id de llave permite rotar sin perder datos |
| Dato autenticado | `kiva2 ␟ tabla ␟ columna ␟ dueño ␟ sello` (dueño = `e<empresa>`, `u<cuenta>` o `-`; sello = 22 caracteres al azar, único por tabla) | un sobre copiado a otra columna, tabla, empresa, cuenta o fila **no abre** |
| Llave por dueño | HKDF-SHA256 de la llave de datos con `kiva2|<id de llave>|<dueño>` | cada empresa o cuenta cifra con su propia llave derivada; el límite de cifrados por llave deja de ser un problema (corrección P0.3) |
| Relleno | el contenido se completa hasta un múltiplo de 256 bytes (1.024 si pasa de 2.048) y nunca a menos de 512 (corrección 3 de la revisión criptográfica, en el árbol del integrador desde `7b5d476`; en PostgreSQL una restricción exige ese largo mínimo) | el largo del sobre no delata cuántos dígitos tiene un monto ni el tamaño de una línea del libro (corrección P0.2) |
| Un sobre por fila | todos los campos sensibles de la fila van juntos | un documento se abre una vez; las líneas de un asiento van dentro del sobre del asiento y la partida doble queda sellada |
| Control de versión | cada fila con sobre lleva `version`; dos escrituras cruzadas sobre el mismo sobre: la segunda falla (409) y no pisa | nadie borra en silencio lo que escribió otro |

Qué hay dentro del sobre de cada tabla (`INFORME-P1.md` §3):

| Tabla | Dueño | Dentro del sobre | Huellas (para buscar sin descifrar) |
|---|---|---|---|
| `usuarios` | — | nombre, correo, teléfono, **contraseña** (PBKDF2), **rol**, correo y teléfono verificados | `email_hash`, `telefono_hash` |
| `empresas` | cuenta | nombre, RUT, giro, domicilio, tasa de PPM | `rut_hash` |
| `sincronizaciones_sii` | empresa | documentos cargados, huellas de los libros, alertas y situación del SII (F29, declaraciones, avisos), mandato verificado | — |
| `documentos` | empresa | período, libro, tipo, folio, fecha, RUT y razón social de la contraparte, montos, cuenta | `particion_hash` (empresa, período, libro) |
| `asientos` | empresa | fecha, período, glosa, origen, estado y **todas sus líneas** (cuenta, debe, haber) | `periodo_hash`, `grupo_hash` |
| `cuentas` | empresa | nombre de la cuenta (el código y el tipo son el plan público) | — |
| `remu_empresas`, `trabajadores`, `remuneraciones_mes` | empresa | datos del empleador, ficha completa del trabajador, mes y liquidación | `rut_hash`, `periodo_hash` |
| `diagnosticos_prescripcion`, `causas_prescripcion` | cuenta | deudas, categoría, totales, pauta, historial, observaciones, respuestas, plazos | — |
| `firmas`, `contactos`, `conversaciones`, `feedback_chat` | — | nombre, RUT, correo, región, referencias, mensajes del chat, motivo del voto | `rut_hash`, `ip_hash`, `token_hash`, `usuario_hash` |
| `llaves_testigo` | — | un texto fijo de prueba (ver 3.3) | `huella` |

**Huellas.** HMAC-SHA256 con la llave de huellas (`LLAVE_HMAC`), nunca SHA-256 solo sobre un dato adivinable. Las de
período y partición incluyen el número de empresa: la igualdad solo se ve dentro de una misma empresa. Las de sesión
pasan a HMAC con llave (paquete P2, `cuentas.huella_sesion`). Queda con SHA-256 sin llave solo lo que resume un
texto público: el texto de cada consentimiento (diseño d.5). El token de confirmación de una firma de la petición
(voluntaria desde el 24-11-2026) ya no va así: se guarda como huella con llave (`firmas.huella_token`), igual que la
IP de quien firma, que lleva un contexto propio de la tabla (`ip.firmas`).

**Clave del SII.** Va aparte, con su propia llave (sección 3). La web solo puede cifrarla, nunca descifrarla.

**Lo que no puede entrar.** En PostgreSQL, 40 restricciones de formato impiden guardar texto legible en una columna de
sobre, de huella o de sello (EJECUTADO sobre el esquema final, con datos traspasados y sobre una base vacía;
`deploy/gcp-economico/consultas-cifrado-total.sql`, consulta K5). El programa tampoco puede: la columna del sobre solo
acepta un sobre `v2` y ningún campo cifrado se puede usar en una consulta SQL (falla con error).

## 2. Qué queda en claro y por qué

Queda en claro solo lo técnico: números internos, vínculos entre tablas, marcas de tiempo técnicas, contadores,
estados de máquina sin contenido y catálogos públicos. Son 92 columnas de 171 antes del cambio (lista una por una en
el diseño, sección b). En el esquema final, por tabla:

| Tabla | Columnas en claro | Por qué |
|---|---|---|
| `usuarios` | `id`, `empresa_activa_id`, `intentos_fallidos`, `bloqueado_hasta`, `creado` | número interno, vínculo, freno contra fuerza bruta |
| `sesiones` | `usuario_id`, `creada`, `vence` | vínculo y vencimiento |
| `codigos_acceso` | `id`, `intentos`, `usado`, `vence`, `creado` | freno y vencimiento del código |
| `empresas` | `id`, `usuario_id`, `sii_actualizada`, `creada` | vínculo; cuándo se guardó la clave del SII (no la clave) |
| `sincronizaciones_sii` | `id`, `empresa_id`, `via`, `estado`, `mensaje_codigo`, `mandatario_avisado`, `mandatario_verificado`, `ultimo_intento`, `ultima_ok`, `intentos_fallidos`, `solicitada`, `en_curso_desde`, `en_curso_por`, `job_lanzado`, `creada`, `actualizada` | cola y bloqueo del trabajo del SII: se filtran en SQL. El mensaje es un código de catálogo, no texto |
| `documentos` | `id`, `empresa_id`, `origen` | `origen` (`sii`, `rcv_csv`, `migrado`) permite comprobar por SQL que nadie sube libros a mano |
| `cuentas` | `id`, `empresa_id`, `codigo`, `tipo` | el mismo plan público de 32 cuentas para todas las empresas |
| `asientos` | `id`, `empresa_id`, `documento_id`, `creado` | vínculos |
| `trabajadores`, `remuneraciones_mes`, `remu_empresas` | `id`, `empresa_id`, `trabajador_id`, `activo`, `creado`, `actualizado` | vínculos; vigente o de baja |
| `parametros_mensuales` | todas | indicadores previsionales públicos (UF, UTM, topes) |
| `diagnosticos_prescripcion`, `causas_prescripcion` | `id`, `usuario_id`, `diagnostico_id`, `estado`, `creado`, `creada`, `actualizada` | bandeja del abogado: se filtra por estado en SQL |
| `firmas` | `id`, `version_peticion`, `creada`, `confirmada`, `confirmada_dia` | cuándo se hizo y se confirmó cada firma, sin saber de quién (el número de firmas no se publica) |
| `consentimientos` | `id`, `tipo`, `otorgado`, `version_texto`, `origen`, `creado` | prueba legal (Ley 21.719); la tabla solo admite agregar |
| `contactos`, `conversaciones` | `id`, `tipo`, `canal`, `estado`, `creado`, `actualizada` | estados de máquina y canal (web o WhatsApp) |
| `mensajes_procesados`, `feedback_chat` | `creado`, `id`, `util`, `respuesta_id` | voto anónimo sí/no |
| `auditoria` | `id`, `evento`, `actor`, `detalle`, `creado` | se revisa por SQL y solo admite agregar. `detalle` solo acepta una lista cerrada de claves con números internos, conteos y códigos (`seguridad.detalle_auditoria`): nunca período, categoría, causal, cantidad de documentos ni vía |

**Riesgo residual común** (diseño b con la corrección de texto 2): quien lea la base o un respaldo sin las llaves ve
cuántas filas tiene cada empresa en cada tabla, cuándo se crearon y en qué estado está cada proceso. Las huellas
muestran cuántos documentos y asientos tiene cada empresa por mes y por libro; el mes se deduce del orden de los
números internos y de las fechas técnicas. Que `asientos.documento_id` esté vacío o no deja ver si el asiento es
automático. **No ve** nombres, RUT, montos, folios, fechas de negocio, períodos, textos ni nada traído del SII.

**Estados que dan permisos** (diseño d.8 con la corrección de texto 5): el rol de abogado y la contraseña viven dentro
del sobre de la cuenta; la verificación del mandato se duplica dentro del sobre y el trabajo del SII solo confía en la
copia cifrada; la huella de la sesión lleva llave. Riesgo que queda: alguien con escritura directa en la base podría
reponer el sobre **anterior** de la misma fila sacado de un respaldo. Para el rol de abogado lo cubre una segunda
llave: el correo debe estar además en `ABOGADOS_KICKOFF` (`app/rutas/abogado.py:3, 38`).

**Estadísticas de la base.** PostgreSQL guarda en su catálogo (`pg_stats`) valores de muestra de cada columna, y los ve
cualquier cuenta que pueda leer la tabla. Después de vaciar las columnas antiguas siguen ahí (glosas, montos) hasta que
el dueño de la tabla las rehace: `limpiar` corre con la cuenta de la aplicación y no puede, por eso el corte termina con
`compactar` con la cuenta del migrador, y `verificar-base` tiene el control «estadísticas sin valores antiguos»
(`INFORME-P7.md`, punto 1; EJECUTADO: `[FALLA]` después de `limpiar`, `[OK]` después de `compactar`). Excepción: una
tabla vacía no rehace sus estadísticas, así que las de `lineas_asiento` (montos de las líneas) duran hasta la 0015, que
elimina la tabla (punto 2).

**Lo que el cambio no alcanza:** las filas antiguas de `auditoria` (el `actor` puede traer el usuario de un computador
y detalles con períodos) y de `consentimientos` (huella de IP con el contexto antiguo y un origen de hasta 12
caracteres) no se pueden corregir: esas tablas solo admiten agregar. Los respaldos anteriores al cambio guardan lo que
hoy está en claro hasta que vencen (`deploy/GOOGLE-CLOUD.md`, sección 8).

## 3. Llaves

### 3.1 Cuáles son

| Llave o secreto | Dónde vive | Protege |
|---|---|---|
| `LLAVE_DATOS` (32 bytes) | Secret Manager, **envuelta** por la llave KMS `datos` | todos los sobres |
| `LLAVE_HMAC` (32 bytes, distinta de la anterior: si son iguales no arranca) | Secret Manager, envuelta por `datos` | todas las huellas |
| KMS `datos` | Cloud KMS, rotación automática cada 90 días | abre `LLAVE_DATOS` y `LLAVE_HMAC` |
| KMS `claves-sii` | Cloud KMS; en módulo de hardware si estaba disponible al crearla, si no por software (NO COMPROBADO cuál; `deploy/gcp-economico/paso2-kms.ps1:15-19`) | clave del SII, vía antigua |
| KMS `claves-sii-rsa` | Cloud KMS, asimétrica. NO COMPROBADO que exista en producción | el navegador cifra la clave del SII con la parte pública; solo el trabajo del SII abre el sobre |
| KMS `disco-sql` | Cloud KMS, rotación cada 365 días | disco y copias de la base |
| `PROXY_SECRETO` (32 caracteres o más) | Secret Manager y el gestor de secretos del Worker de Cloudflare | que solo el Worker llegue a la web (sección 7, capa 12) |
| `RESEND_API_KEY` | Secret Manager | envío de correo |
| `SII_API_TOKEN`, `SII_MANDATARIO_CLAVE` | Secret Manager (cuando se activen los trabajos del SII) | proveedor de conexión con el SII y clave del Mandatario Digital |

Las llaves no están en la base ni en sus respaldos. Quien tenga la base y Secret Manager, pero no permiso para usar la
llave KMS `datos`, no descifra nada (diseño e.1).

### 3.2 Quién puede usar cada llave (diseño e.2)

| Llave o secreto | Web (`kickoffiva-app`) | Trabajo del SII (`kickoffiva-sii`) | Migrador (`kickoffiva-migrador`) | Trabajos con datos (`cifrar`, `verificar`, `recifrar`, prescripción diaria, exportar firmas; corren con la cuenta de la web) |
|---|---|---|---|---|
| KMS `datos` | descifrar | descifrar | **nada** | descifrar |
| `LLAVE_DATOS`, `LLAVE_HMAC` | leer | leer | **no los recibe** | leer |
| KMS `claves-sii` | **solo cifrar** | descifrar | nada | nada |
| KMS `claves-sii-rsa` | solo ver la llave pública | descifrar | nada | nada |
| `SII_API_TOKEN`, `SII_MANDATARIO_CLAVE` | no (si `SII_MANDATARIO_CLAVE` llega a la web, la web no arranca: `app/config.py:270-271`) | leer | no | no |
| `PROXY_SECRETO` | leer | no | no | no |
| `RESEND_API_KEY` | leer | no | no | prescripción diaria |
| KMS `disco-sql` | solo el agente de Cloud SQL | | | |

- El migrador cambia tablas y no lee datos: las migraciones nunca usan llaves (`INFORME-P1.md` §4). Por eso cifrar lo
  existente no es una migración sino un trabajo con la cuenta de la web. Al revés, lo que solo puede el dueño de las
  tablas lo hace el migrador, sin llaves: `compactar` (rehacer estadísticas y reescribir tablas) y, si alguna vez se
  baja a la 0013, borrar la fila testigo (`deploy/sql/roles.sql:27-32`).
- Personas: nadie con permiso permanente sobre `datos`. Acceso humano solo temporal y con vencimiento.
- Todo secreto se monta con número de versión, nunca `latest` (`deploy/GOOGLE-CLOUD.md`, 2.4).
- Lo que de verdad tiene cada cuenta hoy: NO COMPROBADO; se lee con `deploy/GOOGLE-CLOUD.md`, 3.6.

### 3.3 Fila testigo

`llaves_testigo` guarda un sobre y una huella de un texto fijo. Al arrancar, la web y cada trabajo con llaves
comprueban que el sobre abre con la llave de datos cargada y que la huella calza con la llave de huellas. Si no:
**el proceso no arranca** («la llave de datos cargada no abre el sobre testigo»). Evita el peor error posible:
arrancar con una llave equivocada y escribir datos que nadie podrá leer después. Si la tabla está vacía, avisa en el
registro y sigue. La llena `cifrado-total ejecutar`; la rehace `recifrar` al rotar la llave (`INFORME-P0.md` §2 y §6).
La cuenta de la aplicación puede leerla, agregarla y cambiarla, pero no borrarla: `cifrado-total revertir` la deja en
su tabla, y la migración que baja a la 0013 se niega mientras exista. Para volver al programa anterior basta el
esquema de la 0014; si alguna vez se quiere bajar, la borra el migrador (`INFORME-P7.md`, punto 4; EJECUTADO:
`deploy/GOOGLE-CLOUD.md`, 7.1). EJECUTADO también: con otra llave de datos la web no arranca.

## 4. Quién puede leer qué

| Quién | Qué puede ver | Qué no |
|---|---|---|
| Cada cliente | lo suyo, con su sesión (cada ruta comprueba la empresa o la cuenta: 11 intentos cruzados, 11 rechazos en la auditoría) | lo de otra empresa |
| Abogado de Kickoff (rol + correo en `ABOGADOS_KICKOFF`) | nombre, RUT y deudas de los clientes con causa de prescripción | libros, contabilidad, sueldos |
| Servicio web | todo lo cifrado con la llave de datos, mientras atiende | las claves del SII |
| Trabajo del SII | RUT de las empresas, sus libros, y las claves del SII al usarlas | (necesita la llave común para leer el RUT: separarla queda anotado para después, diseño «decisiones técnicas») |
| Migrador, quien tenga una copia de la base o de un respaldo | sobres, huellas y columnas técnicas (sección 2); después de `compactar`, estadísticas sin valores antiguos (salvo las de `lineas_asiento` hasta la 0015) | ningún dato |
| Personas con acceso al proyecto de Google Cloud | lo que les den sus permisos; con permiso sobre KMS `datos`, todo | sin ese permiso, ningún dato |
| Google (operador de la nube) | el disco cifrado con nuestra llave; las llaves viven en su KMS | — |
| Cloudflare | **todo el tráfico pasa descifrado por Cloudflare** (decisión ya tomada; diseño h) | lo guardado |
| Resend | destinatario, asunto y texto de cada correo (códigos de ingreso, avisos) | — |
| Proveedor de IA (Claude en Vertex o Anthropic) | la conversación del chat; nombres únicos de proveedores y un tramo de monto **solo si** `CLASIFICADOR_IA=1` (apagado) | RUT, montos exactos, libros |
| Proveedor de conexión con el SII | RUT de la empresa, período, la clave de quien entra y todo el libro que devuelve | — (contrato y acuerdo de tratamiento de datos antes de activarlo) |
| Registros (Cloud Logging) | números internos, nombres de error y códigos. Los errores de la base no llevan valores (`app/db.py`, protección de registros); el servidor no anota la dirección completa de cada solicitud (`Dockerfile:27-30`) | contenido del cliente |

## 5. Qué pasa si se filtra cada llave

| Si se filtra… | Qué puede hacer quien la tiene | Qué hacer |
|---|---|---|
| Una copia de la base o de un respaldo, sola (posterior a la compactación) | contar filas por empresa y mes (sección 2) | nada que descifrar; revisar cómo salió |
| Un respaldo **anterior** a la compactación | leer lo que entonces estaba en claro | por eso la lista de copias con fecha de borrado (`deploy/GOOGLE-CLOUD.md`, sección 8) |
| El valor guardado en Secret Manager de `LLAVE_DATOS` o `LLAVE_HMAC` (envuelto) | nada sin permiso de descifrar con KMS `datos` | revisar quién leyó el secreto (registros de acceso) |
| `LLAVE_DATOS` ya abierta (memoria del servidor web tomado) junto con la base | leer todos los sobres | rotar la llave de datos y correr `recifrar` (sección 6); revisar cómo se tomó el servidor |
| `LLAVE_HMAC` abierta junto con la base | recuperar por fuerza bruta todos los RUT, celulares, IP y períodos de las huellas (corrección de texto 4) | se custodia igual que la de datos; cambiarla exige recalcular las huellas (procedimiento solo ante compromiso, diseño e.3, todavía sin orden propia) |
| Un permiso de descifrar sobre KMS `datos` dado a quien no corresponde | abrir las dos llaves: lo mismo que las dos filas anteriores | quitar el permiso de inmediato; revisar en los registros qué usó |
| Permiso de descifrar sobre `claves-sii` o `claves-sii-rsa` | leer las claves del SII guardadas | quitar el permiso; avisar a las empresas que cambien su clave |
| `SII_MANDATARIO_CLAVE` | entrar al SII como el Mandatario Digital: **todas las empresas que dieron mandato** | cambiar esa clave en sii.cl de inmediato; rotar el secreto |
| `SII_API_TOKEN` | usar la cuenta del proveedor a nombre de Kickoff | revocarlo con el proveedor |
| KMS `disco-sql` | nada sin acceso físico al disco de Google. Al revés: **revocarla deja ilegibles la base y sus copias** | no destruir versiones usadas |
| `PROXY_SECRETO` | llegar directo a la web saltándose Cloudflare e inventar la IP del visitante: los frenos por IP dejan de servir (auditoría A-01) | rotarlo: primero el Worker y de inmediato Cloud Run (sitio en 403 entre medio) |
| `RESEND_API_KEY` | mandar correos a nombre de `kickoffiva.cl` (suplantación) | revocarla en Resend y crear otra |
| Contraseña de `postgres` | entrar a la base con todos los permisos: ver sobres (cifrados), borrar o cambiar filas; como dueño podría quitar los disparadores | hoy es al azar y no se guardó (`deploy/gcp-economico/paso3b-roles.ps1:46`); si alguien la fijó, cambiarla por otra al azar |
| La sesión de Google de una persona con rol de dueño | todo | verificación en dos pasos con llave física; nadie con rol permanente salvo el dueño |

## 6. Rotación

| Llave | Cuándo | Cómo |
|---|---|---|
| Llave de datos (`LLAVE_DATOS`) | una vez al año o ante cualquier sospecha | (1) generar una llave nueva envuelta por KMS y subirla como versión nueva del secreto; (2) publicar con `LLAVE_DATOS:<nueva>` y la anterior en `LLAVES_DATOS_ANTERIORES` (también envuelta: se monta desde la versión anterior del mismo secreto); (3) `python -m app.admin recifrar` con la cuenta de la web, por lotes, que además **vuelve a armar la fila testigo**; (4) comprobar por SQL que ningún sobre trae el id antiguo (consulta K4: `llaves = 1`); (5) quitar la anterior y desactivar esa versión del secreto. Las llaves por dueño se derivan solas de la nueva (corrección de texto 3: llave derivada por dueño y rotación anual de la madre). EJECUTADO en local: sin `recifrar`, con la llave nueva la web no arranca; después, todo abre con la nueva sola (`deploy/GOOGLE-CLOUD.md`, sección 10) |
| KMS `datos`, `claves-sii` | automática cada 90 días | KMS sigue abriendo lo envuelto con versiones anteriores mientras no se destruyan. **No destruir versiones usadas** |
| KMS `claves-sii-rsa` | manual | versión nueva y cambiar `KMS_LLAVE_SII_RSA_VERSION`; los sobres antiguos llevan su versión |
| KMS `disco-sql` | cada 365 días | rotarla no vuelve a cifrar el disco existente |
| Llave de huellas (`LLAVE_HMAC`) | **solo ante compromiso** | las huellas no llevan id de llave: cambiarla exige recalcular las que se pueden (RUT, correo, teléfono, períodos) y deja sin calzar las que no (IP, consentimientos, conversaciones, códigos). Sin orden propia todavía (diseño e.3) |
| `PROXY_SECRETO` | ante sospecha o una vez al año | Worker primero, Cloud Run de inmediato, con poco tráfico |
| `RESEND_API_KEY`, `SII_API_TOKEN` | ante sospecha o cuando lo pida el proveedor | versión nueva, publicar con el número nuevo, revocar la anterior |

## 7. Las capas, prometido frente a lo que hay

La versión anterior de este documento prometía cosas que producción no tiene (auditoría M-11). Estado al 21-11-2026:

| # | Capa | Qué evita | Estado |
|---|---|---|---|
| 1 | Base sin IP pública, solo red privada y con certificado de cliente | que alguien de internet llegue a la base | **Hecho** (consola) |
| 2 | Sin contraseñas: la app y el migrador entran con su identidad de Google | contraseñas filtradas o reutilizadas | **Hecho** |
| 3 | Cuentas separadas: la app lee y escribe datos; el migrador cambia tablas y no tiene llaves; el trabajo del SII tiene lo justo | que una falla en el sitio borre tablas o la auditoría | **Hecho** para app y migrador; la del SII no existe todavía |
| 4 | Cifrado total de aplicación (sección 1) | que una copia o un acceso directo a la base muestre datos | **Con el corte** (`deploy/GOOGLE-CLOUD.md`, partes 5 y 6). Hoy producción cifra solo nombres, RUT, correos y conversaciones; montos, folios, períodos y asientos están en claro |
| 5 | Llaves envueltas en Cloud KMS; solo las cuentas que las usan pueden desenvolverlas | que quien obtenga la base tenga cómo descifrarla | **Hecho** (NO COMPROBADO quién más tiene permisos: `deploy/GOOGLE-CLOUD.md` 3.6) |
| 6 | Disco y copias con llave propia (`disco-sql`) | depender solo del cifrado por omisión de Google | **Hecho** |
| 7 | Búsquedas por HMAC con llave | guardar identificadores en claro para buscarlos | **Hecho**; con el corte se amplía a períodos, sesiones e IP por tabla |
| 8 | Auditoría y consentimientos solo-agregar, también contra `TRUNCATE` | que se altere la prueba o se borre el rastro | Disparador por fila **hecho**; contra `TRUNCATE` **con el corte** (migración 0014) |
| 9 | Respaldo externo con retención bloqueada de 90 días | ransomware o borrado malicioso con la cuenta del dueño | **No existe** (no hay trabajo `kickoffiva-respaldar`; el depósito: NO COMPROBADO). Copias diarias de Cloud SQL: **hechas** (14 días). Conservarlas si se borra la instancia: **pendiente** (`GUIA-ENDURECER-HOY.md`, paso 1) |
| 10 | Alta disponibilidad en dos zonas y recuperación al segundo (7 días) | caída de una zona o un error reciente | Recuperación de 7 días **hecha**; **una sola zona** (decisión pendiente: cuesta cerca del doble) |
| 11 | Registro de lecturas, uso de llaves y secretos, con alertas | un acceso indebido inadvertido | **Parcial**: `pgaudit.log=ddl,role` registra cambios de esquema y permisos, no lecturas. Registros de acceso a KMS y Secret Manager y alertas: NO COMPROBADO / pendientes |
| 12 | Cloudflare delante; la web solo atiende lo que trae el secreto del Worker (`PROXY_SECRETO`) | saltarse Cloudflare entrando directo a `run.app` e inventar la IP | Cloudflare **hecho**. Secreto: **pendiente** (`GUIA-ENDURECER-HOY.md`, paso 4); con la imagen nueva la web no arranca sin él. Balanceador con Cloud Armor: **no existe** (opcional) |
| 13 | Nadie con acceso permanente; acceso humano temporal | cuentas personales comprometidas con acceso a todo | NO COMPROBADO (`deploy/GOOGLE-CLOUD.md` 3.6) |
| 14 | La app no arranca mal configurada: la web **y cada trabajo** exigen KMS, llaves, base, y la web además correo, https y el secreto del proxy; autoprueba de llaves con la fila testigo | quedar en producción con llaves locales, sin correo o con la llave equivocada | **Con el corte** (`app/config.py:234-302`; `app/main.py:57-62`) |
| 15 | Galleta de sesión `Secure`, `HttpOnly`, `SameSite=Strict`; control de origen en cada escritura; CSP con nonce; HSTS desde la app; tope de 256 KB por solicitud (6 MB solo si se encienden subidas de archivos); mantención y cargas apagadas rechazadas antes de leer el cuerpo | robo de sesión, CSRF, scripts inyectados, subidas abusivas | **Con el corte** (el tope de 256 KB y el filtro previo son nuevos). TLS de Cloudflare mínimo 1.0 y sin «Usar siempre HTTPS»: **pendiente** (`GUIA-ENDURECER-HOY.md`, paso 3) |

## 8. Claves del SII

La clave tributaria nunca se guarda en claro. Vía recomendada: el **Mandatario Digital**, y la clave del cliente no se
pide. Vía de respaldo: el navegador cifra la clave con la llave pública `claves-sii-rsa` y la web guarda un sobre que
**no puede abrir**; solo el trabajo del SII lo abre dentro de KMS y comprueba que la empresa de adentro coincida.
La vía antigua (clave enviada sin cifrar) está apagada en producción (`SII_CLAVE_EN_CLARO=0`). Detalle:
`docs/SINCRONIZACION-SII.md`.

## 9. El cliente no sube nada

La subida del libro de compras y ventas, la del certificado de Tesorería y los asientos escritos a mano están
apagados por omisión (`CARGAS_CLIENTE`): responden 403 con un mensaje y dejan un evento de auditoría, y el filtro
previo los rechaza antes de leer el archivo. Sueldos y Prescripción siguen encendidos: el SII no tiene esos datos
(diseño g). Con `CARGAS_CLIENTE` vacía se apagan también: lo que el cliente escribe en esas dos pantallas responde 403
«Esta función está en pausa…» y lo ya guardado se sigue pudiendo ver y descargar (EJECUTADO). `documentos.origen` en
claro permite comprobar por SQL que no entra ningún libro nuevo subido a mano (consulta K6).

## 10. Lo que sigue dependiendo de las personas

- Verificación en dos pasos con llave física para cada cuenta con acceso al proyecto de Google Cloud y a Cloudflare.
- Seguir el orden de `deploy/GOOGLE-CLOUD.md` y no saltarse una comprobación.
- Borrar en su fecha cada copia con datos en claro (`deploy/GOOGLE-CLOUD.md`, sección 8).
- No compartir exportaciones (firmas, libros, liquidaciones) por correo ni WhatsApp: se usan y se borran.
- Revisar las alertas y probar una restauración de respaldo una vez al mes (`deploy/GOOGLE-CLOUD.md`, anexo B.10).
- Las otras bases con datos de clientes fuera de este servidor (sitio puente en Cloudflare D1, API antigua, MySQL en
  Railway) no tienen nada de esto: la regla «todo cifrado» no las alcanza mientras existan.

## 11. Supresiones, respaldos y restauración (lote 2C, Etapa 2)

Un respaldo guarda lo que había el día que se tomó. Si una persona borra su cuenta, una empresa o sus datos del SII y
después hay que restaurar un respaldo anterior, lo borrado vuelve. Para que no vuelva:

- **Registro de supresiones** (`app/supresiones.py`). Cada borrado pedido por la persona (cuenta, empresa, datos del
  SII) y cada `admin borrar-firma` deja, al confirmarse la transacción, una línea JSON en Cloud Logging con
  `jsonPayload.evento="supresion"`: id al azar, hora UTC, alcance, actor, números internos de cuenta y empresa y, por
  cada fila, una huella HMAC (`LLAVE_HMAC`) de tabla, número interno y sello. **Sin datos**: ni RUT, ni correo, ni
  nombre, ni las huellas de búsqueda de la base (no se cruza con una copia filtrada sin la llave). El sello de cada
  fila es al azar y no cambia: la huella dice si la fila de la base restaurada es la que se borró y no otra que tomó
  su número. «Borrar mis datos del SII» se anota con la opción que eligió la persona (B4: `datos_sii_todo` o
  `datos_sii_solo_sii`), y al rehacer se vuelve a aplicar esa misma opción.
- **Revisión de Codex de la Etapa 2 (entradas versión 2)**: la hora de la entrada es la de la **confirmación** (no la
  de la llamada), así que una copia tomada con el borrado todavía abierto no la deja como «anterior»; la entrada
  completa (alcance, hora, dueño, objetivos) va firmada con `LLAVE_HMAC` (campo `firma`): cambiar el alcance o los
  objetivos en el archivo exportado la deja «mal formada»; `firma` solo alcanza filas de `firmas` y `contactos`.
  Quitar la clave o el mandato también se registra (`sii_clave`, `sii_mandato`), para que una copia anterior no
  devuelva una conexión retirada. Las supresiones que dejan viva la empresa (datos del SII y desconexiones) anotan su
  id en la fila de estado del SII, que viaja con la copia: si la copia ya la tiene, o se repite la orden, no se vuelve
  a aplicar sobre lo cargado o conectado después. Por eso `rehacer-supresiones` va **antes** de habilitar el trabajo
  del SII.
- **Dónde se guardan**: un depósito de registros propio (`kickoffiva-supresiones`) con retención **mayor que la copia
  más antigua que se pueda restaurar** (400 días; `deploy/GOOGLE-CLOUD.md`, 7.2 y sección 8). Está fuera de la base, que
  es justo lo que se restaura.
- **Sin acuse durable** (decisión del coordinador, revisión de Codex, menor 8): no hay tabla de pendientes ni
  reintentos. Si la línea no se pudo escribir, el borrado quedó hecho y queda un error «supresión sin entrada en el
  registro: <id>». **Reconciliación manual**: una vez al mes (con la prueba de restauración, B.10) y siempre antes de
  restaurar, buscar `severity>=ERROR` con ese texto y comparar los eventos `eliminar_cuenta` y `borrar_firma` de la
  auditoría con las entradas del depósito del mismo período; lo que falte se anota a mano en el archivo de
  `rehacer-supresiones` o se borra a mano después de restaurar.
- **Reaplicar** (`python -m app.admin rehacer-supresiones --archivo X.json --desde <hora de la copia> [--simular]`).
  Corre **con llaves** (no está en `SIN_LLAVES`: las huellas usan `LLAVE_HMAC` y borrar los datos del SII abre sobres),
  con la **cuenta de la aplicación** (`kickoffiva-app`), que ya tiene permiso de borrar en todas las tablas afectadas
  (sección 2.2 de la guía; las de la base 2.0 por la 0016 y la 0017) y de agregar a la auditoría. Ninguna cuenta nueva
  ni permiso nuevo en la base; en Google Cloud, solo lectura del depósito de Cloud Storage donde se deja el archivo
  exportado. Cada entrada en su transacción: fila ausente = ya borrada; huella distinta = no se toca y la orden termina
  con error para revisar; se puede repetir sin daño. Deja `supresion_rehecha` por entrada y `rehacer_supresiones` al
  final en la auditoría.
- **Orden al restaurar** (guía, 7.2): pausar los disparadores del SII y poner mantención; restaurar; montar
  `LLAVES_DATOS_ANTERIORES` y `recifrar` si la copia usa una llave anterior; `rehacer-supresiones`; recién entonces
  abrir el tráfico. Rehacer antes del tráfico evita que una cuenta nueva tome el número de una borrada (la huella lo
  detectaría, pero quedaría para revisar a mano).
- **Rotación y respaldos**: no desactivar ni destruir una versión de `LLAVE_DATOS` (ni de KMS `datos`) mientras exista
  un respaldo sellado con ella: restaurarlo exigiría esa llave. La fecha de vencimiento de la última copia con la llave
  anterior va en la sección 8 de la guía.
- **Respaldo externo** (`admin respaldar`): espera a que Cloud SQL termine la exportación y sale con error si falla o
  no termina en 55 minutos (antes solo la pedía y salía bien aunque fallara). Su hora (en el nombre del archivo y en la
  última línea) es el `--desde` de `rehacer-supresiones` al restaurar esa copia.
- **Actor de las órdenes**: la auditoría de las órdenes de admin y del traspaso lleva el nombre de la **ejecución** del
  trabajo de Cloud Run (`CLOUD_RUN_EXECUTION`), que en los registros de auditoría de Cloud Run (método `RunJob`) lleva a
  quien la lanzó y con qué argumentos; fuera de Google Cloud, «consola». Nunca el usuario del computador.
- **Pendiente** (no es de este lote): la política de privacidad dice «30 días» (`templates/privacidad.html`, línea 42)
  y las copias pueden durar más; ver B.9.2 de la guía (retención de 23 días o declarar el plazo). Los textos al
  público los aprueba Claudio.
