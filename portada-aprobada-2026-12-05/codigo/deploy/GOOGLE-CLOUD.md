# KickoffIVA en Google Cloud · cambio al «cifrado total» en producción

Guía para Claudio, paso a paso, en su PC con Windows (PowerShell). Versión del 21-11-2026, segunda revisión: ya trae
las órdenes del traspaso del paquete P7 con su salida real. Queda un marcador `«INTEGRADOR: …»` (paso 3.2: cómo llega
el código final al PC); sin eso, no se empieza.

Reemplaza la guía del traslado del 11-11 (balanceador, Cloud Armor, instancia `kickoffiva-db`), que nunca se montó así:
producción se armó con la variante económica (`deploy/gcp-economico/`) y Cloudflare delante. Lo que de esa guía sigue
sirviendo para el futuro está en el anexo B.

## Cómo leer esta guía

- **Nada se publica sin tu «sí».** Cada paso que cambia algo en producción empieza con la pregunta que te tiene que
  hacer quien te acompañe, o que te haces tú. Sin un «sí» claro, no se sigue.
- **Cada paso trae su vuelta atrás escrita antes de hacerlo.** Léela antes de ejecutar el paso.
- **Tú escribes tus credenciales.** Ningún paso te pide una contraseña para pegarla en un chat o en un archivo. Los
  inicios de sesión de Google y de Cloudflare los haces tú en el navegador que se abre.
- **Cada comando va completo.** Copia el bloque entero (incluidas las líneas que terminan en `` ` ``, que siguen en la
  línea de abajo) y pégalo en PowerShell. Debajo de cada bloque: **Debes ver** y **Si no sale**.
- Si una comprobación no calza: **detente**. No improvises para que pase.
- Etiquetas: lo que no lleva marca está **LEÍDO** en el código (`base-3`, commit `6c2348a`, con todos los paquetes del
  cifrado total) o en las lecturas de consola del 21-11 (`BASE-REAL-GOOGLE-CLOUD-2026-11-21.md`, lectura de
  Cloudflare), con su fuente. **NO COMPROBADO** = no se pudo ver (nombres de menús, precios, comportamiento real de
  Google Cloud). **EJECUTADO** = se probó con ese mismo código en un PostgreSQL 16 local, con tres cuentas que se llaman
  como las de producción y datos inventados en la forma de la 0007; cada orden se corrió como la corre Cloud Run
  (`python -m …` en un proceso aparte, con las variables de su cuenta). Única diferencia: llaves locales en vez de
  KMS. Registros en `salidas/` de la entrega (`20-ensayo-corte-completo-base3.log` y siguientes).
- Las salidas «Debes ver» de las órdenes del traspaso son las de ese ensayo. Se repitió sobre el árbol del integrador
  (commit `32edcee`, 21-11 a las 21:57): mismas líneas, salvo dos avisos que se señalan donde corresponde
  (`salidas/30-…` a `36-…log`). Si el código final cambia alguna línea, el guion `salidas/guiones/ensayo.py` la vuelve
  a sacar en un minuto.

## Índice

| Parte | Qué | Cuándo |
|---|---|---|
| 0 | Cómo está producción hoy | leer |
| 1 | Qué cambia con el cifrado total | leer |
| 2 | Cuentas, permisos, llaves, secretos, variables y trabajos (referencia) | leer |
| 3 | Preparar el PC, iniciar sesión y sacar la foto de producción | antes de todo |
| 4 | Preparativos sin corte: secreto del proxy, cuenta del SII, imagen nueva, archivos de variables y **ensayo en un clon** | días antes |
| 5 | **El corte** (mantención, migración 0014, cifrado de lo existente) | día D, ventana de 1 a 2 horas |
| 6 | Siete días después: migraciones 0015 y 0016 y compactación | día D+7 o después |
| 7 | Vuelta atrás según el paso en que falle | tenerla abierta en el día D |
| 8 | Copias con datos en claro y fecha de borrado de cada una | anotar y vigilar |
| 9 | Lo que falta en producción después del corte (limpieza, respaldo externo, trabajos del SII, prescripción, verificación del celular con Google) | después |
| 10 | Rotación de llaves | referencia |
| A | Decisiones pendientes | antes del día D |
| B | Infraestructura opcional de la guía anterior | futuro |

---

## 0. Cómo está producción hoy

Lectura de la consola del 21-11, 16:30 a 17:05, solo pantallas (`BASE-REAL-GOOGLE-CLOUD-2026-11-21.md`; lectura de
Cloudflare del mismo día).

| Pieza | Valor |
|---|---|
| Proyecto y región | `kickoffiva-prod`, `southamerica-west1` (Santiago) |
| Servicio web | Cloud Run `kickoffiva-web`, revisión `kickoffiva-web-00005-k5k` con el 100 % del tráfico, imagen `web:v6` (08-11). En el registro hay `v1` a `v8`; `v7` y `v8` sin publicar |
| Cuenta del servicio | `kickoffiva-app@kickoffiva-prod.iam.gserviceaccount.com` |
| Acceso | público (`allUsers`), entrada «todas»: la dirección `…run.app` responde directo, sin pasar por Cloudflare |
| Capacidad | 1 CPU, 1 GB, hasta 4 instancias, 40 solicitudes por instancia, 60 s |
| Variables | `ENTORNO=produccion`, `LLAVES_MODO=kms`, más `SITIO`, `ORIGENES`, `PROXIES_CONFIABLES`, `IP_CLIENTE_CABECERA`, `KMS_LLAVE`, `KMS_LLAVE_SII`, `CLOUD_SQL_*`, `REMITENTE_FIRMAS`, `KIKO_*`, `VERTEX_PROYECTO`, `ANTHROPIC_GOOGLE_CLOUD_*`, `GA4_ID` |
| Secretos | `LLAVE_DATOS` y `LLAVE_HMAC` (versión 1 fija) y `RESEND_API_KEY` (versión no leída). **No** hay `PROXY_SECRETO` |
| Base | Cloud SQL `kickoffiva-sql`, PostgreSQL 16.15, 1 CPU y 1,7 GB (`db-g1-small`, `deploy/gcp-economico/paso3-sql.ps1:12`), 10 GB SSD, **una zona**, IP privada sin IP pública, disco con llave propia `disco-sql`, copia diaria (se conservan 14), recuperación a un momento dado de 7 días, protección contra eliminación, **sin** retención de copias si se borra la instancia |
| Cuentas de la base | `kickoffiva-app@…iam`, `kickoffiva-migrador@…iam`, `postgres` |
| Versión del esquema | **probablemente 0007** (deducción: la última migración corrió el 08-11 a las 20:25, antes de que existieran la 0008 a la 0013). NO COMPROBADO: lo responde la consulta K1 (paso 3.5) |
| Trabajos | `kickoffiva-migrar` (imagen `web:v2`) y `kickoffiva-verificar`. No existen los del SII, ni limpieza, ni respaldo externo |
| Cloud Scheduler | NO COMPROBADO (no se leyó). El paso 3.4 lo lista |
| Cloudflare | El Worker `kickoffiva-nuevo` atiende `www.kickoffiva.cl` y reenvía todo a Cloud Run (`deploy/cloudflare-estatico/worker/index.js:168-186`); pone la IP real en `X-Kio-IP` y, **si tiene el secreto**, manda `X-Kio-Proxy` (`index.js:172-175`). TLS «Completo» no estricto, mínimo 1.0, sin HSTS de Cloudflare. Registro `app` colgando hacia Railway |

## 1. Qué cambia con el cifrado total

En una línea: **ningún dato del cliente queda legible en la base**. Cada fila con datos lleva un «sobre» sellado
(AES-256-GCM, formato `v2`) atado a su tabla, columna, dueño (empresa o cuenta) y a un «sello» al azar de la fila; un
sobre copiado a otra fila o a otra empresa no abre (`docs/SEGURIDAD.md`, sección 1).

Lo que eso trae para el despliegue:

| Cambio | Qué significa en esta guía | Fuente |
|---|---|---|
| Migración `0014` (expandir) | Agrega sellos, sobres, huellas, columnas de resguardo, la tabla `llaves_testigo` y disparadores contra `TRUNCATE`. Solo agrega y relaja: la imagen `v6` sigue pudiendo escribir sobre ese esquema (simulado, no probado con el código de `v6`) | `INFORME-P1.md` §4 |
| Trabajo `kickoffiva-cifrar` | Cifra lo que ya existe con la **cuenta de la aplicación** y las llaves de datos: `python -m app.admin cifrado-total ejecutar`, `verificar`, `limpiar` y, si hay que volver, `revertir`. El migrador sigue sin llaves | `INFORME-P7.md` §6; `app/admin.py`, `_cifrado_total()` y el subcomando `cifrado-total` de `main()` |
| Mantención | `MANTENIMIENTO=1`: toda ruta `/api/` y `/webhook/` responde 503 con «Estamos actualizando la seguridad de tus datos. Vuelve en unos minutos.» y `Retry-After: 600`; las páginas siguen | `app/seguridad.py:26-29, 140-143` |
| Migración `0015` (contraer) | Siete días después: elimina las columnas antiguas, `lineas_asiento` y los resguardos. **Sin vuelta al programa antiguo** después de ella, solo restaurar un respaldo | `INFORME-P1.md` §4 |
| Compactar | `python -m app.admin compactar` con la **cuenta migradora**: `VACUUM (FULL, ANALYZE)` tabla por tabla. Hace dos cosas que `limpiar` no puede: borrar del disco lo vaciado (en PostgreSQL vaciar o eliminar una columna no lo borra) y rehacer las estadísticas, que guardan valores de muestra de las columnas antiguas (glosas, montos) a la vista de cualquier cuenta que lea la tabla. En PostgreSQL 16 solo el dueño de una tabla puede hacerlo: con la cuenta de la aplicación, `compactar` se niega y no hace nada (EJECUTADO: `20-…log`, pasos 8b, 8c y 9). Con `--solo-analizar` solo rehace las estadísticas | `INFORME-P7.md`, puntos 1 a 3; `app/admin.py`, `compactar()` |
| Fila testigo | `llaves_testigo` guarda un sobre y una huella de prueba. La web y cada trabajo con llaves comprueban al arrancar que abren con las llaves cargadas; si no, **no arrancan** (EJECUTADO: `20-…log`, paso 19). La llena `cifrado-total ejecutar`. `revertir` **no la puede borrar** (la cuenta de la aplicación no tiene permiso de borrar en esa tabla) y la bajada a la 0013 se niega mientras exista: para volver a `v6` no hace falta bajar (le basta el esquema 0014); si alguna vez se quiere bajar, la borra el migrador antes (7.1) | `INFORME-P0.md` §2; `INFORME-P7.md`, punto 4; EJECUTADO `21-ensayo-vuelta-atras-base3.log` |
| Sesiones | `cifrado-total ejecutar` borra todas las sesiones cuando traspasa algo: **todos los clientes vuelven a entrar**. Repetirla por error no saca a nadie (EJECUTADO: `20-…log`, paso 6b) | `INFORME-P7.md` §4.1 |
| `kickoffiva-verificar` necesita las llaves | `verificar-base` ahora comprueba las llaves contra la fila testigo antes de revisar nada: sin `LLAVE_DATOS` y `LLAVE_HMAC` termina con «Falta una llave de cifrado» (EJECUTADO: `20-…log`, paso 3b). El trabajo de hoy no las recibe: se le agregan en 5.6 | `INFORME-P7.md` §6 |
| La web abre la base al arrancar | Si la base no responde, la web nueva no arranca | `INFORME-P0.md` §6; `app/main.py:57-62` |
| `PROXY_SECRETO` obligatorio | Con `IP_CLIENTE_CABECERA` o `PROXIES_CONFIABLES` de 2 o más (los dos están en `deploy/env-produccion.yaml`), la web nueva **no arranca** sin un `PROXY_SECRETO` de 32 caracteres o más | `app/config.py:278-283` |
| Interruptores nuevos | `CARGAS_CLIENTE`, `CLASIFICADOR_IA`, `MANTENIMIENTO` (sección 2.5) | `app/config.py:25-35, 95-100` |
| Remitente de los avisos | `KickoffIVA <avisos@kickoffiva.cl>` (decisión del dueño, 21-11), en la variable nueva `REMITENTE_AVISOS`, que reemplaza a `REMITENTE_FIRMAS` («Campaña No más abusos <firmas@…>»). El código final lee `REMITENTE_FIRMAS` solo como respaldo y nunca si nombra la petición «No más abusos». La petición sigue abierta y es voluntaria (desde el 24-11): sus correos de confirmación salen con este mismo remitente, las firmas se guardan cifradas y el número de firmas nunca se publica | `deploy/env-produccion.yaml:26-31`; `app/config.py`, `_remitente_avisos` (árbol del integrador, commit `b863c75`) |
| Secretos fijos | Todo secreto va a una versión con número, **nunca `latest`** (sección 2.4) | corrección 24 y diseño e.2 |

**Importante (EJECUTADO en local con `base-3`):** `python -m app.admin migrar` sigue subiendo hasta la última
migración, que hoy es la 0016 (`app/admin.py`, `migrar()`: `command.upgrade(cfg, "head")`). Con datos antiguos la 0015 se niega
(«La 0015 no corre: queda algo sin traspasar…»), y como Alembic corre todo en una sola transacción, **se deshace también
la 0008 a la 0014 y la base queda en 0007** (`migrations/env.py:61-68`; registro `20-…log`, paso 4). Por eso el paso 5.4
usa `python -m alembic upgrade 0014`, con el destino escrito (mismo registro, paso 5). Ojo: si `cifrado-total` responde
«necesita la migración 0014 aplicada (python -m app.admin migrar…)», **no** corras `migrar`: corre el paso 5.4.

## 2. Referencia: cuentas, permisos, llaves, secretos, variables y trabajos

### 2.1 Cuentas de servicio de Google

| Cuenta | Para qué | Permisos en Google Cloud | Usuario en la base |
|---|---|---|---|
| `kickoffiva-app` | servicio web y trabajos que leen o escriben datos (`verificar`, `cifrar`, prescripción diaria, exportar firmas, `recifrar`) y la limpieza diaria (`limpiar`, sin llaves) | `cloudsql.client` e `instanceUser` (proyecto); KMS `datos`: descifrar; KMS `claves-sii`: **solo cifrar**; lectura de los secretos `LLAVE_DATOS`, `LLAVE_HMAC`, `RESEND_API_KEY`, `PROXY_SECRETO`; Vertex AI si el chat usa IA (NO COMPROBADO en producción); solo si se enciende la verificación del celular con Google: rol propio `kickoffivaBorrarCuentaSms`, con `firebaseauth.users.delete` y nada más (9.5) | `kickoffiva-app@kickoffiva-prod.iam` |
| `kickoffiva-migrador` | migraciones, `compactar`, indicadores, respaldo externo, consultas de control y, solo si se quiere bajar a la 0013, borrar la fila testigo | `cloudsql.client` e `instanceUser`. **Ningún permiso en KMS ni en secretos.** Rol propio de exportar si existe el respaldo externo | `kickoffiva-migrador@kickoffiva-prod.iam` (dueño de las tablas) |
| `kickoffiva-sii` | trabajos del SII. **Hoy no existe** (paso 4.2 la crea sin permisos) | Cuando se activen los trabajos del SII: `cloudsql.client` e `instanceUser`; KMS `datos`, `claves-sii` y `claves-sii-rsa`: descifrar; secretos `LLAVE_DATOS`, `LLAVE_HMAC`, `SII_API_TOKEN`, `SII_MANDATARIO_CLAVE` | `kickoffiva-sii@kickoffiva-prod.iam` |
| `kickoffiva-build` | construir la imagen | escritor del registro `kickoffiva`, `logging.logWriter`, `storage.objectViewer` | ninguno |
| `kickoffiva-cron` | lanzar trabajos programados | `run.invoker` sobre cada trabajo programado. NO COMPROBADO que exista | ninguno |
| Agente de Cloud SQL (`service-<número>@gcp-sa-cloud-sql…`) | cifra el disco | KMS `disco-sql`: cifrar y descifrar | — |
| Personas | — | Claudio, dueño del proyecto. **Nadie con permiso permanente sobre la llave `datos`** (diseño e.2) | `postgres` con clave al azar no guardada (`paso3b-roles.ps1:46`) |

Fuentes: `deploy/gcp-economico/paso2-kms.ps1`, `paso4-secretos.ps1`, `paso5-imagen.ps1`; diseño e.2;
`docs/SINCRONIZACION-SII.md`, sección «Pasos para desplegar el Job en Google Cloud». Lo que de verdad tiene cada
cuenta hoy: NO COMPROBADO; el paso 3.6 lo lee.

### 2.2 Permisos de cada cuenta dentro de la base (después de la 0015)

Los da cada migración, no `roles.sql` (EJECUTADO en local con cuentas sin privilegios; esquema en `INFORME-P1.md`,
`salidas/esquema-final-0015-postgresql.txt`).

| Tabla | `kickoffiva-app` | `kickoffiva-sii` (si existe al correr la 0014) | `kickoffiva-migrador` |
|---|---|---|---|
| `usuarios`, `sesiones`, `codigos_acceso`, `empresas`, `remu_empresas`, `trabajadores`, `remuneraciones_mes`, `diagnosticos_prescripcion`, `causas_prescripcion`, `firmas`, `contactos`, `conversaciones`, `mensajes_procesados`, `feedback_chat` | leer, agregar, cambiar, borrar | `empresas`: solo leer; las demás: nada | dueño |
| `documentos`, `cuentas`, `asientos`, `sincronizaciones_sii` | leer, agregar, cambiar, borrar | leer, agregar, cambiar, borrar | dueño |
| `auditoria`, `consentimientos` | leer y agregar (un disparador rechaza cambiar, borrar y vaciar) | `auditoria`: leer y agregar | dueño; el disparador también lo frena |
| `parametros_mensuales` | solo leer | nada | dueño |
| `llaves_testigo` | leer, agregar, cambiar (**no** borrar: EJECUTADO, `21-…log`, «permission denied for table llaves_testigo») | solo leer | dueño |
| `alembic_version` | nada | nada | dueño |
| `lineas_asiento` (solo hasta la 0015) | leer, agregar, cambiar, borrar | leer, agregar, cambiar, borrar | dueño |

Ninguna cuenta de la aplicación puede crear ni cambiar tablas, ni rehacer sus estadísticas (`ANALYZE`) ni
reescribirlas (`VACUUM`): eso lo hace solo el dueño, el migrador (`deploy/sql/roles.sql:27-32`). `kickoffiva-app` tiene
además un tope de 15 s por consulta, 5 s de espera de bloqueo y 30 s de transacción inactiva (`app/config.py:110-112`);
el trabajo `kickoffiva-cifrar` sube el primero a 120 s (`DB_TIMEOUT_CONSULTA_MS=120000`, sugerencia de
`INFORME-P7.md` §6: las dos consultas de sumas de `verificar` recorren tablas completas). El migrador corre sin tope
(`DB_TIMEOUT_CONSULTA_MS=0`).

### 2.3 Llaves (Cloud KMS, llavero `kickoffiva`)

| Llave | Para qué | Web (`kickoffiva-app`) | Trabajo del SII (`kickoffiva-sii`) | Migrador | Trabajos con datos (corren con `kickoffiva-app`) |
|---|---|---|---|---|---|
| `datos` | abre `LLAVE_DATOS` y `LLAVE_HMAC` | descifrar | descifrar | **nada** | descifrar |
| `claves-sii` | clave del SII, vía antigua | solo cifrar | descifrar | nada | nada |
| `claves-sii-rsa` | sobre de la clave cifrado en el navegador. **NO COMPROBADO que exista en producción** (`KMS_LLAVE_SII_RSA` no está entre las variables) | solo ver la llave pública | descifrar | nada | nada |
| `disco-sql` | disco y copias de la base | — | — | — | solo el agente de Cloud SQL |

Matriz del diseño (e.2). Detalle de qué protege cada una y qué pasa si se filtra: `docs/SEGURIDAD.md`, secciones 3 y 5.

### 2.4 Secretos: siempre con número de versión

| Secreto (Secret Manager) | Variable | Versión | Quién lo lee |
|---|---|---|---|
| `LLAVE_DATOS` | `LLAVE_DATOS` | `1` (leída en consola) | web, `kickoffiva-cifrar`, `kickoffiva-verificar` (desde el corte), prescripción diaria, trabajos del SII |
| `LLAVE_HMAC` | `LLAVE_HMAC` | `1` | los mismos |
| `RESEND_API_KEY` | `RESEND_API_KEY` | la que use hoy la web (se anota en el paso 3.4 como `$V_RESEND`) | web, prescripción diaria |
| `PROXY_SECRETO` | `PROXY_SECRETO` | la que se crea en `GUIA-ENDURECER-HOY.md` o en el paso 4.1 (se anota como `$V_PROXY`; normalmente `1`) | **solo la web** |
| `SII_API_TOKEN`, `SII_MANDATARIO_CLAVE` | igual | se anota al crearlos | solo los trabajos del SII |

Por qué nunca `latest`: una versión nueva cambiaría la llave en la siguiente revisión sin que nadie lo decida; con
`LLAVE_DATOS` eso deja ilegible todo lo cifrado y, con la fila testigo, la web y los trabajos **dejan de arrancar**
(«la llave de datos cargada no abre el sobre testigo»: EJECUTADO, `20-…log`, paso 19); con `PROXY_SECRETO` deja la web
con un valor distinto al del Worker y el sitio en 403. `docs/SINCRONIZACION-SII.md` ya monta los cuatro secretos del
trabajo del SII con número.

Si en el futuro tienes que cambiar un secreto: agregas una versión nueva, cambias el número en esta guía y publicas a
propósito. Nunca desactives una versión que todavía use una revisión con tráfico.

### 2.5 Variables (no secretas)

Se toman de `deploy/env-produccion.yaml` del código nuevo, que ya trae las nuevas (`deploy/env-produccion.yaml:51-64`):

| Variable | Valor en producción | Qué hace |
|---|---|---|
| `CARGAS_CLIENTE` | `prescripcion,remuneraciones` | Grupos de carga manual encendidos. Quedan apagados (403 con su mensaje) subir el libro (`rcv`), subir el certificado de Tesorería (`certificado`) y los asientos a mano (`asientos`) (`app/config.py:25-40`; `app/seguridad.py:33-50`). Dejarla vacía (`""`) apaga además lo que el cliente escribe en Sueldos y en Prescripción (403 «Esta función está en pausa…»); las lecturas y descargas siguen (`app/rutas/remuneraciones.py:35`, `app/rutas/prescripcion.py:36`; EJECUTADO: `23-cargas-cliente-vacia-base3.log`) |
| `CLASIFICADOR_IA` | `0` | No se envían nombres de proveedores a la IA que ordena los gastos (`app/config.py:99-100`). Decisión pendiente (anexo A) |
| `MANTENIMIENTO` | `0`; `1` solo durante el corte | Filtro de mantención (sección 1) |
| `PROXY_SECRETO` | secreto (2.4) | El Worker lo manda en `X-Kio-Proxy`; la web rechaza con 403 lo que no lo trae, salvo `/salud` (`app/seguridad.py:152-168`) |
| `REMITENTE_AVISOS` | `KickoffIVA <avisos@kickoffiva.cl>` | Remitente de los avisos de prescripción, las cartas al acreedor y el enlace para confirmar una firma de la petición «No más abusos» (`app/correo.py`; `app/rutas/firmas.py`). Reemplaza a `REMITENTE_FIRMAS`, que hoy producción tiene con «Campaña No más abusos <firmas@kickoffiva.cl>»: en el paso 4.4 salen `nueva: REMITENTE_AVISOS` y `solo hoy: REMITENTE_FIRMAS`, a propósito. Si se publicara un código anterior al del integrador (sin `REMITENTE_AVISOS`), los avisos saldrían con el nombre antiguo |
| `DB_TIMEOUT_CONSULTA_MS` | `120000` solo en `kickoffiva-cifrar`; `0` en el migrador; sin definir (15 s) en la web | tope por consulta de la cuenta (2.2) |
| `SMS_CANAL` | `ninguno` | Verificación por SMS antes de guardar la clave del SII (`app/miva/verificacion_sms.py`). Con `ninguno` (también el valor por omisión en producción) la tarjeta de la clave muestra «En preparación» y no se guarda ninguna clave. `whatsapp` solo cuando Meta apruebe la plantilla (como `ACCESO_CELULAR`) y exista `KMS_LLAVE_SII_RSA`; sin esa llave la tarjeta sigue «En preparación». Decisión del 22-11-2026. `identity_platform` (SMS de Google) solo después de los pasos de 9.5, con las cuatro `IDENTITY_PLATFORM_*`; hoy apagado (decisión D1) |

Las tres primeras solo admiten valores exactos: un `MANTENIMIENTO=true` o un grupo mal escrito en `CARGAS_CLIENTE`
**impiden arrancar** (`app/config.py:206-216`). No existe `CIFRADO_ACEPTA_V1`: nadie la recibe, ni la web ni
`kickoffiva-cifrar` (corrección 23; `INFORME-P0.md` §2).

### 2.6 Trabajos (Cloud Run Jobs)

| Trabajo | Cuenta | Orden | Secretos | Cuándo |
|---|---|---|---|---|
| `kickoffiva-migrar` | migrador | `python -m alembic upgrade 0014` en el corte; `upgrade 0016` (la 0015 y la 0016 juntas) el día D+7. **Nunca** `python -m app.admin migrar` mientras queden datos sin traspasar (parte 1) | ninguno | pasos 5.4 y 6.4 |
| `kickoffiva-cifrar` (nuevo) | app | `python -m app.admin cifrado-total ejecutar`; `verificar`, `limpiar` y `revertir` se corren cambiando el último argumento al ejecutar (`--args`) | `LLAVE_DATOS:1`, `LLAVE_HMAC:1` | pasos 5.5 y 5.6 |
| `kickoffiva-compactar` (nuevo) | migrador | `python -m app.admin compactar`; `--solo-analizar` si la ventana no alcanza | ninguno | pasos 5.6 y 6.5 |
| `kickoffiva-verificar` | app | `python -m app.admin verificar-base` | **desde el corte** `LLAVE_DATOS:1`, `LLAVE_HMAC:1` (hoy corre sin ellas) | después de cada paso grande |
| `kickoffiva-consultas` (de un solo uso) | migrador | `correr_sql.py` con `consultas-cifrado-total.sql`, sesión de solo lectura | ninguno | pasos 3.5, 4.5, 5.x, 6.x |
| `kickoffiva-limpiar` (9.1), `kickoffiva-prescripcion` (9.4), `kickoffiva-respaldar`, `kickoffiva-parametros-remu`, `kickoffiva-sync-sii*` (9.3) | ver sección 9 | | | si existen o cuando se creen |
| `kickoffiva-rehacer-supresiones` (de un solo uso, 7.2) | app | `python -m app.admin rehacer-supresiones --archivo /supresiones/X.json --desde <hora de la copia>` | `LLAVE_DATOS:<n>`, `LLAVE_HMAC:1` (y `LLAVES_DATOS_ANTERIORES` si la copia usa una llave anterior) | solo después de restaurar una copia |

Lo que imprime cada orden y con qué termina (EJECUTADO: `20-ensayo-corte-completo-base3.log`):

| Orden | Termina bien con | Termina con error (código 1) si |
|---|---|---|
| `cifrado-total ejecutar` | `cifrado-total ejecutar: terminó bien.` | las llaves no son las de la base («La llave de datos cargada no abre ningún valor de esta base… No se cambió nada.»), o queda una fila sin convertir (línea `PROBLEMA: …` y `TERMINÓ CON ERROR.`) |
| `cifrado-total verificar` | `cifrado-total verificar: terminó bien.` | algo difiere (`PROBLEMA: …` con la tabla, el número interno y el campo, nunca el valor) |
| `cifrado-total limpiar` | `La base quedó como la exige la 0015.` y `terminó bien.` | `verificar` no pasa (no toca nada) o la base no queda como exige la 0015 |
| `cifrado-total revertir` | `terminó bien.` | queda una fila sin revertir, o la 0015 ya está aplicada («ya no corresponde… solo queda restaurar un respaldo») |
| `compactar` | `compactar: VACUUM (FULL, ANALYZE) en N de N tablas.` | la cuenta no es dueña («compactar se corre con la cuenta dueña…»), una tabla en uso (`NO SE PUDO`) o quedan estadísticas antiguas |
| `verificar-base` | todas las líneas `[OK]` o `[n/a]` | alguna línea `[FALLA]` (desde la Etapa 2 incluye «base 2.0: restricciones de formato» y «base 2.0: valores fuera de formato», las 9 tablas de la 0016 y la 0017) |
| `respaldar` | `Respaldo terminado: gs://… (hora de la copia para rehacer-supresiones: …)` | la exportación termina con error (`respaldar: la operación … terminó con error: <códigos>`), no termina en 55 min (`RESPALDO_ESPERA_S`) o no se puede consultar su estado. Antes de la Etapa 2 solo la pedía y salía bien aunque fallara |
| `rehacer-supresiones` | `rehacer-supresiones: terminó bien.` | una huella no calza (`NO COINCIDE`), falta el aplicador de un alcance o hay entradas mal formadas (`REVISAR lo de arriba.`) |

---

## 3. Preparar el PC, iniciar sesión y sacar la foto de producción

Nada de esta parte cambia producción.

### 3.1 ¿Está `gcloud`?

Abre **PowerShell** (menú Inicio → escribe «PowerShell» → Windows PowerShell) y pega:

```powershell
gcloud --version
$PSVersionTable.PSVersion.ToString()
```

**Debes ver** una línea `Google Cloud SDK 5xx.x.x` (o mayor) y la versión de PowerShell (5.1 o 7.x).

**Si no sale** («gcloud no se reconoce como nombre de un cmdlet»):

1. Instálalo desde la página oficial de Google: <https://cloud.google.com/sdk/docs/install> → pestaña **Windows** →
   descarga el instalador (`GoogleCloudSDKInstaller.exe`) y ejecútalo con las opciones por omisión. (NO COMPROBADO: el
   texto exacto de la página.)
2. Cierra PowerShell, ábrelo de nuevo y repite `gcloud --version`.
3. Si no puedes instalar programas en este PC: los pasos de **lectura** de esta guía tienen su equivalente en la
   consola web (console.cloud.google.com), pero el corte (parte 5) **no** se hace a mano en la consola: son demasiados
   pasos encadenados. En ese caso, detente y pide una versión de la guía para Cloud Shell (la terminal del navegador
   que trae `gcloud`).

**Si PowerShell bloquea `gcloud`** («la ejecución de scripts está deshabilitada»): en todos los comandos escribe
`gcloud.cmd` en vez de `gcloud`.

Comprueba también que tu `gcloud` conoce dos opciones que usa la guía:

```powershell
gcloud run jobs execute --help | Select-String -Pattern '--args' | Select-Object -First 1
gcloud sql instances patch --help | Select-String -Pattern 'retain-backups-on-delete' | Select-Object -First 1
```

**Debes ver** una línea con `--args` y otra con `retain-backups-on-delete`. **Si no sale** alguna: `gcloud components update`
(te pregunta; responde `Y`). Si no se puede actualizar, avísalo antes del día D.

### 3.2 Carpeta de trabajo y variables

```powershell
$CORTE = "$env:USERPROFILE\Documents\kickoffiva-corte"
New-Item -ItemType Directory -Force -Path $CORTE | Out-Null
@'
$P = 'kickoffiva-prod'
$R = 'southamerica-west1'
$I = 'kickoffiva-sql'
$SERV = 'kickoffiva-web'
$SA_APP = "kickoffiva-app@$P.iam.gserviceaccount.com"
$SA_MIG = "kickoffiva-migrador@$P.iam.gserviceaccount.com"
$SA_SII = "kickoffiva-sii@$P.iam.gserviceaccount.com"
$IMAGEN = "$R-docker.pkg.dev/$P/kickoffiva/web"
$RED = @('--network=default', '--subnet=default', '--vpc-egress=private-ranges-only')
function Anotar([string]$Nombre, [string]$Valor) {
  Set-Variable -Name $Nombre -Value $Valor -Scope Global
  ('$' + $Nombre + " = '" + ($Valor -replace "'", "''") + "'") | Add-Content -Encoding utf8 $VARS
}
function Revisar([string]$Que) {
  if ($LASTEXITCODE -ne 0) { Write-Host ('DETENTE: fallo en ' + $Que + ' (codigo ' + $LASTEXITCODE + '). Mira «Si no sale» del paso.') -ForegroundColor Red }
  else { Write-Host ('ok: ' + $Que) -ForegroundColor Green }
}
function Esperar([int]$Segundos) {
  for ($s = $Segundos; $s -gt 0; $s -= 10) { Write-Host "faltan $s s"; Start-Sleep -Seconds ([Math]::Min(10, $s)) }
  Write-Host 'listo'
}
function LogJob([string]$Job, [int]$Minutos = 20) {
  # Registro de la ÚLTIMA ejecución del trabajo (si no logra filtrarla, muestra todo el trabajo y lo avisa)
  Start-Sleep -Seconds 20
  $base = "resource.type=`"cloud_run_job`" AND resource.labels.job_name=`"$Job`""
  $ej = gcloud run jobs executions list --job=$Job --project=$P --region=$R --limit=1 --sort-by=~metadata.creationTimestamp --format="value(metadata.name)" 2>$null
  $l = $null
  if ($ej) { $l = gcloud logging read ($base + " AND labels.`"run.googleapis.com/execution_name`"=`"$ej`"") --project=$P --freshness="$($Minutos)m" --limit=400 --order=asc --format="value(textPayload)" | Where-Object { $_ } }
  if (-not $l) { if ($ej) { Write-Host '(sin lineas filtrando por ejecucion: muestro todo el trabajo)' }; $l = gcloud logging read $base --project=$P --freshness="$($Minutos)m" --limit=400 --order=asc --format="value(textPayload)" | Where-Object { $_ } }
  $l
}
function Escribir([string]$Ruta, [string]$Texto) { [IO.File]::WriteAllText($Ruta, $Texto, (New-Object Text.UTF8Encoding $false)) }
function CorrerSql([string]$Nombre, [string]$Instancia, [string]$Etiqueta, [string]$Archivo = '', [string]$SoloLectura = '1') {
  # Consultas con la cuenta migradora, desde una tarea de un solo uso (la base no tiene IP pública). Por omisión: las
  # consultas de control, en una sesión de SOLO LECTURA. Con otro archivo y '0' escribe (solo lo usa la sección 7.1).
  if (-not $Archivo) { $Archivo = "$FUENTE\deploy\gcp-economico\consultas-cifrado-total.sql" }
  $Nombre = $Nombre + '-' + (Get-Date -Format 'HHmmss')   # nombre único: el registro no se mezcla con corridas anteriores
  $sql = (Get-Content -Encoding utf8 $Archivo | Where-Object { $_ -notmatch '^\s*--' }) -join "`n"
  $y = "INSTANCIA: `"${P}:${R}:$Instancia`"`nUSUARIO: `"kickoffiva-migrador@$P.iam`"`nBASE: `"kickoffiva`"`nSOLO_LECTURA: `"$SoloLectura`"`n"
  $y += "SQL_B64: `"$([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($sql)))`"`n"
  $y += "CODIGO: `"$([Convert]::ToBase64String([IO.File]::ReadAllBytes("$FUENTE\deploy\gcp-economico\correr_sql.py")))`"`n"
  $f = "$CORTE\tarea-$Nombre.yaml"; Escribir $f $y
  gcloud run jobs delete $Nombre --region=$R --project=$P --quiet 2>$null | Out-Null
  gcloud run jobs create $Nombre --image="${IMAGEN}:$Etiqueta" --region=$R --project=$P --service-account=$SA_MIG @RED --max-retries=0 --task-timeout=10m --env-vars-file=$f --command=python --args="-c,exec(__import__('base64').b64decode(__import__('os').environ['CODIGO']))" | Out-Null
  Remove-Item $f -Force
  gcloud run jobs execute $Nombre --region=$R --project=$P --wait | Out-Null
  LogJob $Nombre 15 | Sort-Object
  gcloud run jobs delete $Nombre --region=$R --project=$P --quiet | Out-Null
}
'@ | Set-Content -Encoding utf8 "$CORTE\variables.ps1"
"`$VARS = '$CORTE\variables.ps1'" | Add-Content -Encoding utf8 "$CORTE\variables.ps1"
"`$CORTE = '$CORTE'" | Add-Content -Encoding utf8 "$CORTE\variables.ps1"
Invoke-Expression (Get-Content -Raw -Encoding utf8 "$CORTE\variables.ps1")
"$CORTE\variables.ps1"
```

**Debes ver** la ruta del archivo `variables.ps1`. **En cada ventana nueva de PowerShell, lo primero es:**

```powershell
Invoke-Expression (Get-Content -Raw -Encoding utf8 "$env:USERPROFILE\Documents\kickoffiva-corte\variables.ps1")
```

Anota dónde está el código nuevo en tu PC (la carpeta `kickoffiva-gcp` con el cifrado total ya integrado):

```powershell
Anotar FUENTE 'C:\Users\claud\Documents\agente-litigante-cl\marketing\kickoffiva\kickoffiva-gcp'   # CAMBIA la ruta si es otra
Test-Path "$FUENTE\app\cifrado_total.py"
Test-Path "$FUENTE\deploy\gcp-economico\consultas-cifrado-total.sql"
```

**Debes ver** `True` dos veces. **Si sale `False`**: esa carpeta no tiene el código del cifrado total. Detente.

«INTEGRADOR: indicar cómo llega el árbol integrado final al PC (carpeta o paquete, y su commit) y entregar junto con él
`HUELLAS-arbol-final.txt` (SHA-256 de cada archivo de `app\`, `kiko\`, `prompts\`, `templates\`, `static\`,
`migrations\`, `deploy\` y de `Dockerfile`, `requirements.txt`, `alembic.ini`, una línea `<huella>  <ruta con />`).»
Con ese archivo en la carpeta del corte, compara (no cambia nada):

```powershell
$ref = @{}; Get-Content -Encoding utf8 "$CORTE\HUELLAS-arbol-final.txt" | ForEach-Object { $h, $r = $_ -split '  ', 2; $ref[$r] = $h }
$dif = $ref.Keys | Sort-Object | Where-Object { -not (Test-Path (Join-Path $FUENTE $_)) -or (Get-FileHash -Algorithm SHA256 (Join-Path $FUENTE $_)).Hash.ToLower() -ne $ref[$_] }
"archivos comparados: $($ref.Count); distintos o que faltan: $(@($dif).Count)"; $dif | Select-Object -First 20
```

**Debes ver** `distintos o que faltan: 0`. **Si sale otro número**: la carpeta no es el código revisado; detente.

### 3.3 Iniciar sesión

```powershell
gcloud auth login
gcloud auth list
gcloud projects describe $P --format="value(projectId,projectNumber)"
```

Se abre el navegador: entras **tú** con tu cuenta de Google. **Debes ver** tu cuenta marcada con `*` y
`kickoffiva-prod  <número>`. Anota el número:

```powershell
Anotar NUM (gcloud projects describe $P --format="value(projectNumber)")
```

### 3.4 Foto de producción (solo lectura)

```powershell
$foto = @()
$foto += 'servicio: ' + (gcloud run services describe $SERV --project=$P --region=$R --format="value(status.latestReadyRevisionName,spec.template.spec.containers[0].image)")
$foto += 'tráfico: ' + (gcloud run services describe $SERV --project=$P --region=$R --format="value(status.traffic[].revisionName,status.traffic[].percent)")
$svc = gcloud run services describe $SERV --project=$P --region=$R --format=json | ConvertFrom-Json
$foto += 'secretos de la web: ' + (($svc.spec.template.spec.containers[0].env | Where-Object { $_.valueFrom } | ForEach-Object { $_.name + '<-' + $_.valueFrom.secretKeyRef.name + ':' + $_.valueFrom.secretKeyRef.key }) -join ', ')
$foto += 'variables de la web (solo nombres): ' + (($svc.spec.template.spec.containers[0].env | ForEach-Object { $_.name }) -join ',')
$foto += 'trabajos: ' + ((gcloud run jobs list --project=$P --region=$R --format="value(metadata.name)") -join ',')
$foto += 'instancia: ' + (gcloud sql instances describe $I --project=$P --format="value(state,settings.tier,settings.availabilityType,settings.backupConfiguration.enabled,settings.backupConfiguration.pointInTimeRecoveryEnabled)")
$foto += 'usuarios de la base: ' + ((gcloud sql users list --instance=$I --project=$P --format="value(name)") -join ',')
$foto += 'secretos: ' + ((gcloud secrets list --project=$P --format="value(name)") -join ',')
$foto | Set-Content -Encoding utf8 "$CORTE\foto-antes.txt"; $foto
gcloud scheduler jobs list --project=$P --location=$R
```

**Debes ver** (compáralo con la parte 0):

| Línea | Esperado |
|---|---|
| servicio | `kickoffiva-web-0000N-xxx` y `…/kickoffiva/web:v6` |
| tráfico | una sola revisión con `100` |
| secretos de la web | `LLAVE_DATOS<-LLAVE_DATOS:1`, `LLAVE_HMAC<-LLAVE_HMAC:1`, `RESEND_API_KEY<-RESEND_API_KEY:<algo>` y, si ya hiciste la guía de hoy, `PROXY_SECRETO<-PROXY_SECRETO:1` |
| trabajos | `kickoffiva-migrar,kickoffiva-verificar` |
| instancia | `RUNNABLE  db-g1-small  ZONAL  True  True` |
| usuarios de la base | las cuentas de la app y del migrador, y `postgres` |
| Cloud Scheduler | «Listed 0 items» o la lista de disparadores. Si dice que la API no está habilitada: no hay disparadores; **no la habilites** |

Anota los dos valores que se usan después:

```powershell
Anotar REV_V6 '<nombre de la revisión con el 100 %, de la línea «tráfico»>'
gcloud secrets versions list RESEND_API_KEY --project=$P --format="table(name.basename(),state,createTime)"
Anotar V_RESEND '<número que usa hoy la web; si la línea de secretos dice latest, el número más alto en estado enabled>'
```

**Si no sale** algo como lo esperado (otra imagen, otra instancia, otro tamaño): algo cambió desde el 21-11. Detente y
compáralo con quien te acompañe antes de seguir.

### 3.5 Versión del esquema y cantidad de filas (solo lectura)

Corre las consultas de control con la cuenta migradora, en una sesión que no puede escribir (`correr_sql.py` pone
`default_transaction_read_only = on` y, si no lo logra, no ejecuta nada). Devuelven nombres y cantidades, nunca el
contenido de una fila. Aquí se usa la imagen que ya está publicada (`v6`), porque la nueva todavía no existe:

```powershell
CorrerSql 'kickoffiva-consultas' $I 'v6' | Tee-Object "$CORTE\consultas-antes.txt"
```

**Debes ver** al comienzo `CONEXION: usuario=kickoffiva-migrador@kickoffiva-prod.iam base=kickoffiva solo_lectura=si`
y después:

| Línea | Qué anotar |
|---|---|
| `S01 FILA 001` | la versión del esquema. Se espera `0007`. Si dice otra cosa, **detente**: la guía supone 0007 |
| `S02` | en la 0007 salen muchas filas `FALTA …` (las columnas del cifrado todavía no existen) y `SOBRA …` (las antiguas, con sus valores): es normal |
| `S03` | filas por tabla. **Guárdalas**: sirven para estimar la ventana y para comparar después del corte |
| `S04` | en la 0007 las nueve columnas que ya venían cifradas muestran `fuera_de_formato` igual a `con_valor`: son del formato antiguo (`v1`) y es lo que el corte convierte. Anota las cifras |
| `S05` | 3 disparadores (`auditoria_solo_agregar`, `consentimientos_solo_agregar`, `lineas_cuadradas`), `dueños distintos de las tablas | 1` y 0 restricciones de formato. `cuentas que pueden entrar a la base` debe ser 3 (`postgres`, la app y el migrador; 4 si ya existe `kickoffiva-sii`) |
| `S06` | da `ERROR` en la 0007 (la tabla del SII no existe todavía): es normal |
| `FIN` | `FIN: 6 sentencias, 1 errores` (el de S06) |

Así salió en local sobre una base 0007 con datos inventados (EJECUTADO: `20-…log`, paso 1; ahí la cuenta que entra
suma 10 porque el PostgreSQL local tiene otras cuentas de prueba).

**Si no sale** `CONEXION` (salida vacía): espera 30 s y repite solo `LogJob 'kickoffiva-consultas' 15 | Sort-Object`.
Si dice `permission denied` o `password authentication failed`: la cuenta migradora no entra a la base; detente.

### 3.6 Quién puede abrir cada llave y leer cada secreto (solo lectura)

```powershell
foreach ($k in 'datos','claves-sii','disco-sql') { "== llave $k"; gcloud kms keys get-iam-policy $k --keyring=kickoffiva --location=$R --project=$P --flatten="bindings[].members" --format="value(bindings.role,bindings.members)" }
foreach ($s in (gcloud secrets list --project=$P --format="value(name)")) { "== secreto $s"; gcloud secrets get-iam-policy $s --project=$P --flatten="bindings[].members" --format="value(bindings.role,bindings.members)" }
gcloud projects get-iam-policy $P --flatten="bindings[].members" --filter="bindings.members:user:" --format="table(bindings.role,bindings.members)"
```

**Debes ver**: `datos` → `cryptoKeyDecrypter` solo para `kickoffiva-app`; `claves-sii` → `cryptoKeyEncrypter` solo
para `kickoffiva-app`; `disco-sql` → solo `service-…@gcp-sa-cloud-sql`; cada secreto → `secretAccessor` solo para
`kickoffiva-app`; personas: solo tú, como dueño. **Si aparece una cuenta `user:` en una llave** (por ejemplo, la tuya
de cuando se envolvieron las llaves): anótalo. Se quita con el comando del punto 3 de
`INFRAESTRUCTURA-ENDURECER.md`, con tu visto bueno; no bloquea el corte.

---

## 4. Preparativos sin corte (días antes)

Nada de esta parte cambia lo que ve un cliente. Todo se puede repetir.

### 4.1 Secreto del proxy

La imagen nueva **no arranca** sin `PROXY_SECRETO` (sección 1). Hazlo con `GUIA-ENDURECER-HOY.md`, paso 4: crea el
secreto, lo pone primero en el Worker y después en el servicio actual. Cuando esté hecho:

```powershell
gcloud secrets versions list PROXY_SECRETO --project=$P --format="table(name.basename(),state)"
Anotar V_PROXY '1'      # o el número que muestre la línea enabled
gcloud secrets get-iam-policy PROXY_SECRETO --project=$P --flatten="bindings[].members" --format="value(bindings.role,bindings.members)"
```

**Debes ver** una versión `enabled` y `roles/secretmanager.secretAccessor  serviceAccount:kickoffiva-app@…`. **Si no
existe**: no sigas al día D hasta hacer esa guía.

### 4.2 Cuenta del trabajo del SII en la base (decisión A2)

La 0014 da a la cuenta del SII sus permisos solo si esa cuenta **ya existe** en la base cuando corre, y ninguna
migración posterior los repite (`migrations/versions/0014_cifrado_total_expandir.py:207-215`). La 0016 le da además
permisos sobre sus 8 tablas nuevas (base de datos 2.0), también solo si la cuenta ya existe cuando corre
(`migrations/versions/0016_registros_sii.py:100-103`). Si la variable apunta a
una cuenta que no existe, la migración completa falla y se deshace (EJECUTADO con `base-3`:
`25-sii-db-rol-inexistente-base3.log`, la base queda en 0007 y sin la tabla del SII). Crearla ahora no le da acceso a
ninguna llave: solo puede leer sobres cifrados.

Pregunta: **«¿Creo la cuenta kickoffiva-sii, sin permisos de llaves?»** Con el «sí»:

```powershell
gcloud iam service-accounts create kickoffiva-sii --project=$P --display-name="KickoffIVA - sincroniza con el SII"
gcloud sql users create "kickoffiva-sii@$P.iam" --instance=$I --type=cloud_iam_service_account --project=$P
gcloud sql users list --instance=$I --project=$P --format="table(name,type)"
Anotar CREAR_SII 'si'
```

**Debes ver** las tres cuentas IAM más `postgres`, la nueva de tipo `CLOUD_IAM_SERVICE_ACCOUNT`.
**Vuelta atrás:** `gcloud sql users delete "kickoffiva-sii@$P.iam" --instance=$I --project=$P` y
`gcloud iam service-accounts delete $SA_SII --project=$P`. Con el «no»: `Anotar CREAR_SII 'no'` (la cuenta del SII
recibirá sus permisos más adelante con una sentencia del migrador; no es parte de esta guía).

### 4.3 La imagen nueva

Primero, que la fuente sea la que debe:

```powershell
Select-String -Path "$FUENTE\deploy\cloudbuild.yaml" -Pattern 'LLAVE_DATOS' | Select-Object -First 1
gcloud artifacts docker tags list $IMAGEN --project=$P --format="value(tag)"
```

**Debes ver** una línea de `cloudbuild.yaml` con `LLAVE_DATOS`. **Si no sale**: esa fuente trae la prueba de humo
antigua, que con el código nuevo **falla** y la construcción termina en error (EJECUTADO, `01-humo-cloudbuild-base3.log`:
la de `base-3` termina en «Falta una llave de cifrado»; la de esta entrega, en `imagen OK`). Detente hasta tener la
fuente corregida. La segunda línea lista las etiquetas que ya existen: elige una que **no** esté (`v9` si la lista
termina en `v8`). `cloudbuild.yaml` ya no tiene etiqueta por omisión: sin `_TAG` la construcción no parte (NO
COMPROBADO el mensaje exacto de Cloud Build), en vez de reescribir `v1`.

```powershell
Anotar TAG_NUEVA 'v9'        # una etiqueta que no exista
Set-Location $FUENTE
gcloud builds submit --project=$P --region=$R --config=deploy/cloudbuild.yaml --service-account="projects/$P/serviceAccounts/kickoffiva-build@$P.iam.gserviceaccount.com" --substitutions="_IMAGEN=$IMAGEN,_TAG=$TAG_NUEVA" .
Revisar 'construir la imagen'
Set-Location $CORTE
gcloud artifacts docker tags list $IMAGEN --project=$P --format="value(tag)"
```

**Debes ver** en la salida `imagen OK` y al final `STATUS: SUCCESS` (o `SUCCESS`), y la nueva etiqueta en la lista.
Tarda de 5 a 15 minutos (NO COMPROBADO). **Si no sale**: si dice que la región no admite construir, repite el
`gcloud builds submit` con `--region=us-central1` (la imagen queda igual en Santiago; `paso5-imagen.ps1:18-22`). Si
falla la prueba de humo: copia las últimas 20 líneas (sin datos) y detente. **Vuelta atrás:** no hace falta: una
imagen sin publicar no cambia nada.

### 4.4 Archivos de variables

```powershell
Copy-Item "$FUENTE\deploy\env-produccion.yaml" "$CORTE\env-produccion.yaml" -Force
$base = [IO.File]::ReadAllText("$CORTE\env-produccion.yaml")
$mig = ($base -replace '(?m)^CLOUD_SQL_USUARIO:.*$', "CLOUD_SQL_USUARIO: kickoffiva-migrador@$P.iam") + "`nAPP_DB_ROL: kickoffiva-app@$P.iam`nDB_TIMEOUT_CONSULTA_MS: `"0`"`n"
if ($CREAR_SII -eq 'si') { $mig += "SII_DB_ROL: kickoffiva-sii@$P.iam`n" }
Escribir "$CORTE\env-migrador.yaml" $mig
Escribir "$CORTE\env-mantencion.yaml" ($base -replace '(?m)^MANTENIMIENTO:.*$', 'MANTENIMIENTO: "1"')
Escribir "$CORTE\env-cifrar.yaml" ($base.TrimEnd() + "`nDB_TIMEOUT_CONSULTA_MS: `"120000`"`n")
Select-String -Path "$CORTE\env-*.yaml" -Pattern '^(MANTENIMIENTO|CLOUD_SQL_USUARIO|CLOUD_SQL_INSTANCIA|APP_DB_ROL|SII_DB_ROL|CARGAS_CLIENTE|CLASIFICADOR_IA|IP_CLIENTE_CABECERA|PROXIES_CONFIABLES|REMITENTE_AVISOS|DB_TIMEOUT_CONSULTA_MS):' | ForEach-Object { $_.Filename + '  ' + $_.Line }
Anotar SECRETOS_WEB "LLAVE_DATOS=LLAVE_DATOS:1,LLAVE_HMAC=LLAVE_HMAC:1,RESEND_API_KEY=RESEND_API_KEY:$V_RESEND,PROXY_SECRETO=PROXY_SECRETO:$V_PROXY"
Anotar SECRETOS_TRABAJO 'LLAVE_DATOS=LLAVE_DATOS:1,LLAVE_HMAC=LLAVE_HMAC:1'
$SECRETOS_WEB
```

**Debes ver**:

- `env-produccion.yaml`: `MANTENIMIENTO: "0"`, `CLOUD_SQL_USUARIO: kickoffiva-app@kickoffiva-prod.iam`,
  `CARGAS_CLIENTE: prescripcion,remuneraciones`, `CLASIFICADOR_IA: "0"`, `IP_CLIENTE_CABECERA: x-kio-ip`,
  `PROXIES_CONFIABLES: "2"`, `REMITENTE_AVISOS: KickoffIVA <avisos@kickoffiva.cl>` y la instancia
  `kickoffiva-prod:southamerica-west1:kickoffiva-sql`;
- `env-mantencion.yaml`: lo mismo con `MANTENIMIENTO: "1"`;
- `env-cifrar.yaml`: lo mismo que `env-produccion.yaml` más `DB_TIMEOUT_CONSULTA_MS: "120000"`;
- `env-migrador.yaml`: `CLOUD_SQL_USUARIO: kickoffiva-migrador@…`, `APP_DB_ROL` y, si dijiste «sí» en 4.2,
  `SII_DB_ROL`;
- `$SECRETOS_WEB` con cuatro secretos y **ningún** `latest`.

Compara también las variables de hoy con el archivo (solo nombres; no muestra valores):

```powershell
$svc = gcloud run services describe $SERV --project=$P --region=$R --format=json | ConvertFrom-Json
$hoy = @{}; $svc.spec.template.spec.containers[0].env | Where-Object { -not $_.valueFrom } | ForEach-Object { $hoy[$_.name] = [string]$_.value }
$arch = @{}; Get-Content -Encoding utf8 "$CORTE\env-produccion.yaml" | ForEach-Object { if ($_ -match '^([A-Z0-9_]+):\s*(.*)$') { $v = ($Matches[2] -replace '\s+#.*$', '').Trim().Trim('"'); $arch[$Matches[1]] = $v } }
$hoy.Keys | Sort-Object | ForEach-Object { if (-not $arch.ContainsKey($_)) { "solo hoy:     $_" } elseif ($arch[$_] -ne $hoy[$_]) { "distinto:     $_" } }
$arch.Keys | Sort-Object | ForEach-Object { if (-not $hoy.ContainsKey($_)) { "nueva:        $_" } }
```

**Debes ver** como `nueva` las que trae el código nuevo (`ACCESO_CELULAR`, `ACCESO_CORREO`, `REMITENTE_ACCESO`,
`REMITENTE_AVISOS`, `CARGAS_CLIENTE`, `CLASIFICADOR_IA`, `MANTENIMIENTO`, `SMS_CANAL`) y un solo `solo hoy: REMITENTE_FIRMAS` (a
propósito: el remitente pasa a `REMITENTE_AVISOS`, sección 2.5). **Cualquier otro `distinto` o `solo hoy`**: detente
y revísalo con quien te acompañe; publicar con `--env-vars-file` reemplaza la lista entera de variables.

### 4.5 Ensayo en un clon de la base (paso 0 del diseño)

Se clona la base de producción, se hace sobre el clon todo el traspaso y se mide cuánto demora. Producción no se toca:
el clon es otra instancia. **El clon tiene datos reales en claro**: se borra el mismo día (sección 8).

Hora estimada (NO COMPROBADO en la nube; se reemplaza por lo medido). Lo que sí se midió en local
(`INFORME-P7.md` §6, PostgreSQL 16 con pg8000 y la cuenta restringida, 15.800 filas con sobre: 200 cuentas y empresas,
2.000 documentos, 2.500 asientos con 7.000 líneas, 6.400 cuentas contables, 1.200 liquidaciones, 1.000 firmas):
`ejecutar` 8,5 a 17,6 s, `verificar` 1,4 a 3,4 s, `limpiar` 5,5 a 9,2 s, `compactar --solo-analizar` 0,4 s,
`compactar` 1,1 a 1,5 s, 0014 y 0015 bajo 1 s; con cinco veces ese volumen, `ejecutar` 68 s. En la nube cada fila de
`ejecutar` es un viaje de red hasta la base (`INFORME-P7.md` §5): cuenta con que tarde varias veces más; el ensayo lo
dice.

| Tramo | Estimado | Medido |
|---|---|---|
| Clonar la instancia (10 GB) | 15 a 30 min | |
| Ajustar el clon y crear las tareas del ensayo | 10 min | |
| Arranque de cada tarea (imagen, conexión, llaves) | 1 a 2 min cada vez | |
| Migrar 0008 → 0014 | menos de 1 min de trabajo | |
| `cifrado-total ejecutar` | ≈ 1 s por cada 1.000 filas de S03 en local, más el viaje de red por fila | |
| `cifrado-total verificar` | un quinto de `ejecutar` | |
| `cifrado-total limpiar` (repite `verificar` adentro) y `compactar` | la mitad de `ejecutar` | |
| Consultas de control | 3 min | |
| Migrar 0015 y `compactar` | menos de 2 min de trabajo | |
| `revertir` (solo si hay que ensayarlo) | dos a tres veces `ejecutar` | |
| Borrar el clon y revisar que no quedaron copias | 10 min | |
| **Total con esperas** | **2 a 3 horas** | |

Sugerencia: empezar a las 15:00 del día anterior al corte, para terminar antes de las 18:00 y tener la noche para
decidir. El ensayo cuesta lo que la instancia clonada por esas horas (centavos a pocos dólares; NO COMPROBADO el
precio de Santiago).

Pregunta: **«¿Clono la base de producción para el ensayo?»** Con el «sí»:

**4.5.1 Clonar** (el nombre lleva la fecha: un nombre borrado no se puede reusar por una semana):

```powershell
Anotar CLON ('kickoffiva-ensayo-' + (Get-Date -Format 'MMdd'))
Anotar T0 (Get-Date -Format 'HH:mm')
gcloud sql instances clone $I $CLON --project=$P
Revisar 'clonar'
gcloud sql instances describe $CLON --project=$P --format="value(state,settings.tier,ipAddresses[].type,diskEncryptionConfiguration.kmsKeyName,settings.deletionProtectionEnabled)"
gcloud sql users list --instance=$CLON --project=$P --format="table(name,type)"
"empezó $T0, terminó $(Get-Date -Format 'HH:mm')"
```

**Debes ver** `RUNNABLE  db-g1-small  PRIVATE  …/disco-sql` y las mismas cuentas que producción. **Si aparece
`PRIMARY`** (IP pública) en el clon: bórralo de inmediato (4.5.7) y detente. **Si faltan las cuentas IAM** en el clon:
créalas como en 4.2 pero con `--instance=$CLON` (NO COMPROBADO si el clon las trae).

**4.5.2 Que el clon no guarde copias** (si guarda copias, quedan datos en claro aunque se borre el clon):

```powershell
gcloud sql instances patch $CLON --project=$P --no-enable-point-in-time-recovery --quiet
gcloud sql instances patch $CLON --project=$P --no-backup --no-retain-backups-on-delete --no-deletion-protection --quiet
gcloud sql instances describe $CLON --project=$P --format="value(settings.backupConfiguration.enabled,settings.backupConfiguration.pointInTimeRecoveryEnabled,settings.deletionProtectionEnabled)"
```

**Debes ver** `False  False  False` (o vacío en lugar de `False`). NO COMPROBADO: si `patch` reinicia el clon (no
importa: no tiene tráfico).

**4.5.3 Archivos y tareas del ensayo** (apuntan al clon; un seguro impide que apunten a producción):

```powershell
Escribir "$CORTE\env-ensayo-app.yaml" (([IO.File]::ReadAllText("$CORTE\env-cifrar.yaml")) -replace "(?m)^CLOUD_SQL_INSTANCIA:.*$", "CLOUD_SQL_INSTANCIA: ${P}:${R}:$CLON")
Escribir "$CORTE\env-ensayo-migrador.yaml" (([IO.File]::ReadAllText("$CORTE\env-migrador.yaml")) -replace "(?m)^CLOUD_SQL_INSTANCIA:.*$", "CLOUD_SQL_INSTANCIA: ${P}:${R}:$CLON")
Select-String -Path "$CORTE\env-ensayo-*.yaml" -Pattern '^CLOUD_SQL_INSTANCIA:' | ForEach-Object { $_.Filename + '  ' + $_.Line }
if (Select-String -Path "$CORTE\env-ensayo-*.yaml" -Pattern ":$I\s*$") { Write-Host 'DETENTE: un archivo del ensayo apunta a producción' -ForegroundColor Red } else { 'seguro: ningún archivo del ensayo apunta a producción' }
gcloud run jobs create kickoffiva-ensayo-app --project=$P --region=$R --image="${IMAGEN}:$TAG_NUEVA" --service-account=$SA_APP @RED --max-retries=0 --task-timeout=60m --cpu=1 --memory=1Gi --env-vars-file="$CORTE\env-ensayo-app.yaml" --set-secrets=$SECRETOS_TRABAJO --command=python --args="-m,app.admin,verificar-base"
gcloud run jobs create kickoffiva-ensayo-mig --project=$P --region=$R --image="${IMAGEN}:$TAG_NUEVA" --service-account=$SA_MIG @RED --max-retries=0 --task-timeout=60m --cpu=1 --memory=1Gi --env-vars-file="$CORTE\env-ensayo-migrador.yaml" --command=python --args="-m,alembic,upgrade,0014"
```

**Debes ver** las dos líneas con `kickoffiva-ensayo-…` en la instancia y «seguro: ningún archivo del ensayo apunta a
producción». **Si sale DETENTE**: no crees las tareas; revisa `$CLON`.

**4.5.4 Arranque de la imagen nueva sobre la 0007** (comprueba que la web nueva podrá arrancar en el paso 5.3, cuando
la base todavía no tiene la tabla testigo):

```powershell
gcloud run jobs execute kickoffiva-ensayo-app --project=$P --region=$R --wait
LogJob 'kickoffiva-ensayo-app' 10
```

Aquí la ejecución **termina con error a propósito** (código 1): en la 0007 `verificar-base` no encuentra lo que trae
la 0014. **Debes ver** el aviso «Autoprueba: la tabla llaves_testigo todavía no existe…» y estas líneas (EJECUTADO:
`20-…log`, paso 3):

```
[n/a] migraciones al día: esta cuenta no lee alembic_version; el código va en 0016
[OK] sin permiso de DDL: kickoffiva-app@kickoffiva-prod.iam
[OK] auditoría no se modifica: trigger solo_agregar
[OK] auditoría no se borra: trigger solo_agregar
[OK] indicadores solo lectura:
[FALLA] triggers: auditoria_solo_agregar, consentimientos_solo_agregar, lineas_cuadradas (faltan: auditoria_sin_truncate, consentimientos_sin_truncate)
[OK] auditoría no se vacía: trigger sin_truncate
[FALLA] cifrado total: falta la migración 0014: no hay sellos ni sobres
[OK] límite por consulta: 15s
[OK] filas: firmas=…, usuarios=…, empresas=…, trabajadores=…, diagnosticos_prescripcion=…, firmas_confirmadas=…
```

Esas dos `[FALLA]` son las esperadas. **Lo que no debe salir**: `Falta una llave de cifrado`, `PermissionDenied` de KMS,
`Configuración de producción incompleta` o un error de conexión. La web nueva arranca sobre la 0007 con solo el aviso
(EJECUTADO: `20-…log`, paso 2). Anota los números de `filas=`: sirven para comparar después.

**4.5.5 El traspaso completo sobre el clon** (anota la hora antes y después de cada uno):

```powershell
"migrar 0014, empieza $(Get-Date -Format 'HH:mm:ss')"; gcloud run jobs execute kickoffiva-ensayo-mig --project=$P --region=$R --wait; Revisar 'migrar 0014 en el clon'; "termina $(Get-Date -Format 'HH:mm:ss')"
CorrerSql 'kickoffiva-ensayo-consultas' $CLON $TAG_NUEVA | Select-String -Pattern '^S01|^FIN'
foreach ($orden in 'ejecutar', 'verificar', 'limpiar') {
  "cifrado-total $orden, empieza $(Get-Date -Format 'HH:mm:ss')"
  gcloud run jobs execute kickoffiva-ensayo-app --project=$P --region=$R --args="-m,app.admin,cifrado-total,$orden" --wait
  $codigo = $LASTEXITCODE
  Revisar "cifrado-total $orden en el clon"; "termina $(Get-Date -Format 'HH:mm:ss')"
  LogJob 'kickoffiva-ensayo-app' 10 | Select-Object -Last 40
  if ($codigo -ne 0) { break }
}
```

**Debes ver**: `S01 FILA 001: 0014` y, en cada orden, una línea por tabla y el cierre `terminó bien.` (EJECUTADO:
`20-…log`, pasos 6 a 8). Forma de una salida buena:

```
cifrado-total ejecutar:
  llaves_testigo: filas=1
  usuarios: filas=3, convertidas=3 (0.01 s)
  …una línea por tabla: filas=N, convertidas=N (o «sin filas»)…
  sesiones: borradas=3
  tiempo total: 0.18 s
  Fila testigo de las llaves: creada.
  Sesiones abiertas: borradas (todas las personas vuelven a entrar).
cifrado-total ejecutar: terminó bien.

cifrado-total verificar:
  usuarios: filas=3, conformes=3 (0.00 s)
  …filas=N, conformes=N en cada tabla…
  sumas: grupos_de_documentos=6, cuentas_con_movimiento=16 (0.00 s)
  Para la 0015 falta (48): usuarios.datos_v1: 3 valores antiguos sin vaciar; … (normal: lo vacía «limpiar»)
cifrado-total verificar: terminó bien.

cifrado-total limpiar:
  usuarios: limpiadas=3 (0.01 s)
  …limpiadas=N en cada tabla…
  lineas_asiento: borradas=248
  La base quedó como la exige la 0015.
  PENDIENTE: las estadísticas de PostgreSQL todavía guardan valores de muestra de las columnas vaciadas (usuarios: 1, …). Esta cuenta no es dueña de las tablas y su ANALYZE no tiene efecto: corre «python -m app.admin compactar» (o «compactar --solo-analizar») con la cuenta del migrador.
  lineas_asiento quedó vacía y PostgreSQL no rehace las estadísticas de una tabla vacía: sus valores de muestra (montos) siguen en el catálogo hasta que la 0015 elimine la tabla.
cifrado-total limpiar: terminó bien.
```

En cada tabla, `convertidas`, `conformes` y `limpiadas` deben ser iguales a `filas` y a la cantidad de S03. Las dos
últimas notas de `limpiar` (`PENDIENTE: las estadísticas…` y la de `lineas_asiento`) son **normales**: las resuelve el
`compactar` que viene a continuación (la de `lineas_asiento`, la 0015). Una línea
`PROBLEMA: …` o el cierre `TERMINÓ CON ERROR.` es un fallo. **Si `ejecutar` o `verificar` fallan**: anota el mensaje
(solo trae tablas, números internos y nombres de campo, sin datos), corre `revertir` sobre el clon para ensayarlo
también, y **no se hace el corte** hasta entender el fallo:

```powershell
gcloud run jobs execute kickoffiva-ensayo-app --project=$P --region=$R --args="-m,app.admin,cifrado-total,revertir" --wait
LogJob 'kickoffiva-ensayo-app' 10 | Select-Object -Last 40
```

Después, la compactación (mide cuánto tarda la del corte) y las comprobaciones:

```powershell
"compactar, empieza $(Get-Date -Format 'HH:mm:ss')"; gcloud run jobs execute kickoffiva-ensayo-mig --project=$P --region=$R --args="-m,app.admin,compactar" --wait; Revisar 'compactar'; "termina $(Get-Date -Format 'HH:mm:ss')"
LogJob 'kickoffiva-ensayo-mig' 10 | Select-Object -Last 22
gcloud run jobs execute kickoffiva-ensayo-app --project=$P --region=$R --args="-m,app.admin,verificar-base" --wait; LogJob 'kickoffiva-ensayo-app' 10 | Select-Object -Last 20
CorrerSql 'kickoffiva-ensayo-consultas' $CLON $TAG_NUEVA | Tee-Object "$CORTE\consultas-ensayo-0014.txt"
```

**Debes ver** en `compactar` una línea por tabla con sus segundos y `compactar: VACUUM (FULL, ANALYZE) en 17 de 17
tablas.`, seguida del aviso «lineas_asiento está vacía y PostgreSQL no rehace las estadísticas de una tabla vacía…»
(normal: se van con la 0015). En `verificar-base`, esto (EJECUTADO: `20-…log`, paso 10):

```
[n/a] migraciones al día: esta cuenta no lee alembic_version; el código va en 0016
[OK] sin permiso de DDL: kickoffiva-app@kickoffiva-prod.iam
[OK] auditoría no se modifica: trigger solo_agregar
[OK] auditoría no se borra: trigger solo_agregar
[OK] indicadores solo lectura:
[OK] triggers: auditoria_sin_truncate, auditoria_solo_agregar, consentimientos_sin_truncate, consentimientos_solo_agregar, lineas_cuadradas
[OK] auditoría no se vacía: trigger sin_truncate
[OK] restricciones de formato: 25 de 25
[OK] valores fuera de formato: 0 en sellos, sobres y huellas nuevas de las 15 tablas
[n/a] columnas antiguas eliminadas: base entre la 0014 y la 0015: quedan 54 columnas antiguas hasta la 0015
[OK] estadísticas sin valores antiguos: sin restos
[OK] límite por consulta: 15s
[OK] filas: (los mismos números que en 4.5.4)
```

Si `estadísticas sin valores antiguos` dice `[FALLA]` con una lista de tablas: falta `compactar` (en local sale así
justo después de `limpiar`: `20-…log`, paso 8b). En las consultas: `S01` = `0014`; en `S02`, todas las filas `SOBRA …`
con **0** en la última columna; `S03` con las mismas filas por tabla que en `consultas-antes.txt`, salvo
`sesiones = 0`, `llaves_testigo = 1`, `lineas_asiento = 0` y `auditoria` con algunas filas más; `S04` con
`fuera_de_formato = 0` y `repetidos = 0` en todas y `llaves = 1`; `S05` con 5 disparadores, 49 restricciones y
`restricciones sin validar = 10` (EJECUTADO: `20-…log`, paso 11).

**4.5.6 Ensayo de la contracción** (mide el paso 6):

```powershell
"0015 y 0016, empieza $(Get-Date -Format 'HH:mm:ss')"; gcloud run jobs execute kickoffiva-ensayo-mig --project=$P --region=$R --args="-m,alembic,upgrade,0016" --wait; Revisar 'migrar 0016 en el clon'; "termina $(Get-Date -Format 'HH:mm:ss')"
"compactar, empieza $(Get-Date -Format 'HH:mm:ss')"; gcloud run jobs execute kickoffiva-ensayo-mig --project=$P --region=$R --args="-m,app.admin,compactar" --wait; Revisar 'compactar en el clon'; "termina $(Get-Date -Format 'HH:mm:ss')"
CorrerSql 'kickoffiva-ensayo-consultas' $CLON $TAG_NUEVA | Tee-Object "$CORTE\consultas-ensayo-0015.txt"
```

**Debes ver** `ok` en las dos, `compactar: VACUUM (FULL, ANALYZE) en 16 de 16 tablas.` y en las consultas `S01` =
`0016`, `S02 (sin filas)`, `S04` igual que antes, `S05` con 4 disparadores, 40 restricciones y 0 sin validar
(EJECUTADO: `20-…log`, pasos 14, 15 y 17, medido hasta la 0015). La 0016 agrega las 8 tablas de la base de datos 2.0
con sus restricciones de formato: `S05` puede mostrar más restricciones que las 40 medidas (todas validadas: 0 sin
validar); anota el número que salga en el clon y úsalo como referencia en 6.6.

**4.5.7 Borrar el clon y comprobar que no quedaron copias:**

```powershell
gcloud run jobs delete kickoffiva-ensayo-app --project=$P --region=$R --quiet
gcloud run jobs delete kickoffiva-ensayo-mig --project=$P --region=$R --quiet
gcloud sql instances delete $CLON --project=$P --quiet
Revisar 'borrar el clon'
gcloud sql instances list --project=$P --format="value(name)"
gcloud sql backups list --project=$P --format="table(id,instance,type,windowStartTime)" | Select-String -Pattern $CLON
Remove-Item "$CORTE\env-ensayo-*.yaml"
```

**Debes ver** solo `kickoffiva-sql` en la lista de instancias y **ninguna** línea con el nombre del clon en las copias.
**Si aparece una copia del clon**: bórrala con `gcloud sql backups delete <id> --project=$P` (NO COMPROBADO: cómo se
listan las copias de una instancia borrada). Anota en la sección 8 la hora en que se borró el clon.

**4.5.8 La ventana del corte**

Con los minutos medidos: **ventana = (migrar 0014 + ejecutar + verificar + limpiar + compactar) × 1,5 + 30 minutos**
(publicar, esperas, pruebas de humo, actualizar trabajos). Si la base es chica (pocos miles de filas en S03) la
ventana debería quedar bajo una hora (NO COMPROBADO). Reserva el doble en tu agenda, y anota cuánto tardó `revertir`
si lo ensayaste: es lo que tardaría volver atrás.

### 4.6 Antes del día D

- Fecha y hora del corte decididas (anexo A, decisión A1).
- Aviso a los clientes, si quieres: «El [día] entre las [hora] y las [hora] Mi IVA y el chat estarán en pausa por una
  mejora de seguridad. Después tendrás que volver a entrar con tu correo.»
- La URL del webhook de WhatsApp en Meta apunta a `www.kickoffiva.cl` (no a `run.app`). Durante la mantención Meta
  recibe 503 y reintenta por un tiempo (NO COMPROBADO cuánto): un mensaje de esa ventana puede responderse tarde.
- Esta guía, la parte 7 (vuelta atrás) y la 8 abiertas.

---

## 5. El corte (día D)

Antes de empezar, cargadas las variables (3.2) y con la sesión iniciada (3.3). Comprobación rápida:

```powershell
"$P $R $I $SERV | imagen nueva: $TAG_NUEVA | revisión v6: $REV_V6 | resend: $V_RESEND | proxy: $V_PROXY | cuenta SII: $CREAR_SII"
Test-Path "$CORTE\env-mantencion.yaml", "$CORTE\env-migrador.yaml", "$CORTE\env-produccion.yaml"
```

**Debes ver** todos los valores llenos y `True` tres veces.

Pregunta: **«¿Empiezo el corte? Mi IVA y el chat quedarán en pausa durante la ventana.»** Sin un «sí», no se sigue.

### 5.1 Pausar los disparadores y comprobar que no corre nada (corrección 21)

```powershell
$disparadores = gcloud scheduler jobs list --project=$P --location=$R --format="value(name.basename(),state)" 2>$null
$disparadores
foreach ($d in $disparadores) { $n, $estado = $d -split '\s+'; if ($estado -eq 'ENABLED') { gcloud scheduler jobs pause $n --project=$P --location=$R; Add-Content -Encoding utf8 "$CORTE\disparadores-pausados.txt" $n } }
gcloud scheduler jobs list --project=$P --location=$R --format="table(name.basename(),state)" 2>$null
gcloud run jobs executions list --project=$P --region=$R --limit=15 --format="table(metadata.name,status.startTime,status.completionTime,status.runningCount)"
```

**Debes ver** todos los disparadores en `PAUSED` (o ninguno) y, en las ejecuciones, **ninguna con `runningCount`
mayor que 0 ni sin hora de término** (NO COMPROBADO: los nombres exactos de esas columnas; si la tabla sale vacía,
revisa en la consola *Cloud Run → Trabajos → cada trabajo → Ejecuciones*). **Si algo está corriendo**: espera a que
termine y repite la última línea.
**Vuelta atrás:** `foreach ($n in Get-Content "$CORTE\disparadores-pausados.txt") { gcloud scheduler jobs resume $n --project=$P --location=$R }`.

### 5.2 Respaldo a pedido y hora exacta (f.3, paso 1)

```powershell
Anotar HORA_RESPALDO ((Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ'))
gcloud sql backups create --instance=$I --project=$P --description="antes-cifrado-total-$(Get-Date -Format 'yyyyMMdd-HHmm')"
Revisar 'respaldo a pedido'
gcloud sql backups list --instance=$I --project=$P --limit=3 --format="table(id,type,status,windowStartTime,description)"
```

**Debes ver** una copia `ON_DEMAND`, `SUCCESSFUL`, con la descripción `antes-cifrado-total-…` (normalmente la primera
de la lista; NO COMPROBADO el orden). Anota su `id`:

```powershell
Anotar ID_RESPALDO_ANTES '<id de la copia ON_DEMAND>'
```

**Si no sale `SUCCESSFUL`**: no sigas; reintenta. **Vuelta atrás:** nada (una copia no cambia la base). Esta copia
tiene datos en claro: entra en la sección 8.

### 5.3 Publicar la imagen nueva en mantención (f.3, paso 2)

```powershell
gcloud run deploy $SERV --project=$P --region=$R --image="${IMAGEN}:$TAG_NUEVA" --service-account=$SA_APP @RED `
  --env-vars-file="$CORTE\env-mantencion.yaml" --set-secrets=$SECRETOS_WEB `
  --cpu=1 --memory=1Gi --max-instances=4 --concurrency=40 --timeout=60
Revisar 'publicar la imagen nueva en mantención'
gcloud run services update-traffic $SERV --project=$P --region=$R --to-latest
gcloud run services describe $SERV --project=$P --region=$R --format="value(status.latestReadyRevisionName,status.traffic[].percent,spec.template.spec.containers[0].image)"
Anotar REV_NUEVA (gcloud run services describe $SERV --project=$P --region=$R --format="value(status.latestReadyRevisionName)")
Esperar 90
```

La espera de 90 segundos deja terminar las solicitudes que estaban en curso en la revisión anterior (corrección 22;
el tope por solicitud es 60 s).

Comprueba desde afuera:

```powershell
curl.exe -s -o NUL -w "portada: %{http_code}`n" https://www.kickoffiva.cl/
curl.exe -s https://www.kickoffiva.cl/salud; ""
curl.exe -s -i https://www.kickoffiva.cl/api/auth/yo | Select-String -Pattern '^HTTP|Retry-After|actualizando'
gcloud logging read "resource.type=`"cloud_run_revision`" AND resource.labels.revision_name=`"$REV_NUEVA`" AND severity>=WARNING" --project=$P --freshness=10m --limit=20 --format="value(severity,jsonPayload.message)"
```

**Debes ver**: la revisión nueva con `100` y la imagen `…:v9`; `portada: 200`; `{"ok":true}`; `HTTP/… 503`,
`Retry-After: 600` y el mensaje «Estamos actualizando la seguridad de tus datos…»; en el registro, a lo más el aviso
de la tabla testigo que todavía no existe.

**Si no sale**:

- La publicación falla o la revisión no queda lista: el registro dice `Configuración de producción incompleta: …` con lo
  que falta (por ejemplo `PROXY_SECRETO`). Cloud Run sigue con la revisión anterior (NO COMPROBADO); confírmalo con la
  línea `describe`. Vuelta atrás del paso 5.3 (sección 7).
- `portada` da 403 «Acceso solo por www.kickoffiva.cl.»: el Worker no manda el mismo `PROXY_SECRETO`. Vuelta atrás
  inmediata (sección 7, fila 5.3) y revisar la guía de hoy, paso 4.

**Vuelta atrás:** `gcloud run services update-traffic $SERV --project=$P --region=$R --to-revisions="$REV_V6=100"` y
reanudar disparadores (5.1). La base no se ha tocado.

### 5.4 Migración 0008 → 0014 con la cuenta migradora (f.3, paso 3)

```powershell
gcloud run jobs update kickoffiva-migrar --project=$P --region=$R --image="${IMAGEN}:$TAG_NUEVA" --env-vars-file="$CORTE\env-migrador.yaml" --command=python --args="-m,alembic,upgrade,0014" --task-timeout=30m --max-retries=0
Revisar 'actualizar la tarea de migración'
"empieza $(Get-Date -Format 'HH:mm:ss')"
gcloud run jobs execute kickoffiva-migrar --project=$P --region=$R --wait
Revisar 'migrar a 0014'
"termina $(Get-Date -Format 'HH:mm:ss')"
LogJob 'kickoffiva-migrar' 15 | Select-Object -Last 20
CorrerSql 'kickoffiva-consultas' $I $TAG_NUEVA | Select-String -Pattern '^CONEXION|^S01|^FIN'
```

**Debes ver** `ok: migrar a 0014`, un registro sin `Error` (Alembic, corrido así, no imprime nada cuando sale bien:
EJECUTADO en local) y `S01 FILA 001: 0014`.

**Si no sale**: si el registro dice `lock timeout` o `canceling statement due to lock timeout`, algo tenía una tabla
tomada: espera 2 minutos y repite solo el `execute`. Cualquier otro error: la migración corre en una sola transacción,
así que **la base queda en 0007** (EJECUTADO con `base-3`: `25-sii-db-rol-inexistente-base3.log` y `20-…log`, paso 4);
confírmalo con la consulta (`S01 … 0007`) y haz la vuelta atrás del paso 5.4.
**Vuelta atrás:** sección 7, fila 5.4.

### 5.5 Cifrar lo existente: `ejecutar` y `verificar` (f.3, paso 4)

Crea la tarea con la cuenta de la aplicación, las variables de `env-cifrar.yaml` (las de producción con 120 s por
consulta) y **sin** `CIFRADO_ACEPTA_V1` (corrección 23). El tope por ejecución es de 60 minutos; si en el ensayo
`ejecutar` tardó más de 20, súbelo al triple de lo medido (cambia `--task-timeout=60m`), porque una ejecución cortada
deja el lote en curso deshecho pero obliga a repetir.

```powershell
gcloud run jobs create kickoffiva-cifrar --project=$P --region=$R --image="${IMAGEN}:$TAG_NUEVA" --service-account=$SA_APP @RED `
  --max-retries=0 --task-timeout=60m --cpu=1 --memory=1Gi `
  --env-vars-file="$CORTE\env-cifrar.yaml" --set-secrets=$SECRETOS_TRABAJO --command=python --args="-m,app.admin,cifrado-total,ejecutar"
Revisar 'crear kickoffiva-cifrar'
"ejecutar, empieza $(Get-Date -Format 'HH:mm:ss')"
gcloud run jobs execute kickoffiva-cifrar --project=$P --region=$R --wait
Revisar 'cifrado-total ejecutar'
"termina $(Get-Date -Format 'HH:mm:ss')"
LogJob 'kickoffiva-cifrar' 30 | Select-Object -Last 40
```

**Debes ver** `ok: cifrado-total ejecutar` y, en el registro, la misma forma que en el ensayo (4.5.5): una línea por
tabla con `filas=N, convertidas=N`, `sesiones: borradas=N`, `Fila testigo de las llaves: creada.`, `Sesiones abiertas:
borradas (todas las personas vuelven a entrar).` y al final `cifrado-total ejecutar: terminó bien.` (EJECUTADO:
`20-…log`, paso 6, con `6c2348a` y con el árbol del integrador `32edcee`). Esta orden **llena la fila testigo**
(primero, antes de sellar ninguna fila) y **borra todas las sesiones**. No borra nada antiguo: lo copia a las columnas
de resguardo y escribe el sobre al lado. Si al comienzo sale el aviso «Autoprueba: la tabla llaves_testigo está
vacía…», es normal (con `6c2348a` sale; con el árbol del integrador ya no).

```powershell
"verificar, empieza $(Get-Date -Format 'HH:mm:ss')"
gcloud run jobs execute kickoffiva-cifrar --project=$P --region=$R --args="-m,app.admin,cifrado-total,verificar" --wait
Revisar 'cifrado-total verificar'
"termina $(Get-Date -Format 'HH:mm:ss')"
LogJob 'kickoffiva-cifrar' 30 | Select-Object -Last 40
```

**Debes ver** `ok: cifrado-total verificar` y una línea por tabla con `filas=N, conformes=N` (fila por fila, cada
campo del sobre igual a lo antiguo y cada huella recalculada), la línea `sumas: grupos_de_documentos=…,
cuentas_con_movimiento=…` (IVA, neto y exento por empresa, período y libro; debe y haber por cuenta), una línea
«Para la 0015 falta (…): …» (normal: lo antiguo sigue ahí hasta `limpiar`) y `cifrado-total verificar: terminó bien.`
(EJECUTADO: `20-…log`, paso 7).

**Si `ejecutar` o `verificar` fallan** (código distinto de 0, una línea `PROBLEMA: …` o `TERMINÓ CON ERROR.`): **no
devuelvas el tráfico todavía**. Si `ejecutar` dice «La llave de datos cargada no abre ningún valor de esta base… No se
cambió nada.», los secretos montados no son los de producción: revisa `$SECRETOS_TRABAJO` y vuelve a crear la tarea.
Para cualquier otro fallo, haz la vuelta atrás de la sección 7, fila 5.5: primero `revertir`, comprobar que termina
bien, y recién después la revisión `v6`.

### 5.6 Limpiar, compactar, verificar, salir de mantención y probar (f.3, paso 5)

Pregunta: **«`verificar` terminó en verde. ¿Limpio las columnas antiguas?»** (Todavía hay vuelta atrás: `revertir`
rearma lo antiguo desde los sobres hasta la 0015.)

```powershell
"limpiar, empieza $(Get-Date -Format 'HH:mm:ss')"
gcloud run jobs execute kickoffiva-cifrar --project=$P --region=$R --args="-m,app.admin,cifrado-total,limpiar" --wait
Revisar 'cifrado-total limpiar'
"termina $(Get-Date -Format 'HH:mm:ss')"
LogJob 'kickoffiva-cifrar' 30 | Select-Object -Last 40
```

**Debes ver** una línea por tabla con `limpiadas=N`, `lineas_asiento: borradas=N`, `La base quedó como la exige la
0015.`, las dos notas normales del ensayo (`PENDIENTE: las estadísticas de PostgreSQL todavía guardan valores de
muestra…` y `lineas_asiento quedó vacía…`) y `cifrado-total limpiar: terminó bien.` (EJECUTADO: `20-…log`, paso 8).
`limpiar` corre antes un `verificar` entero y no toca nada si no pasa.

Ahora **compactar** con la cuenta migradora (sin llaves). `limpiar` no puede hacerlo: con la cuenta de la aplicación
PostgreSQL no rehace las estadísticas ni reescribe tablas ajenas, y las estadísticas guardan valores de muestra de lo
que se acaba de vaciar (EJECUTADO: `20-…log`, paso 8b, `[FALLA] estadísticas sin valores antiguos`; paso 8c,
`compactar` con la cuenta de la aplicación se niega). Se hace aquí, en mantención, porque toma cada tabla en exclusiva
mientras la reescribe (`INFORME-P7.md` §6, paso 5 del orden):

```powershell
gcloud run jobs create kickoffiva-compactar --project=$P --region=$R --image="${IMAGEN}:$TAG_NUEVA" --service-account=$SA_MIG @RED `
  --max-retries=0 --task-timeout=60m --cpu=1 --memory=1Gi --env-vars-file="$CORTE\env-migrador.yaml" --command=python --args="-m,app.admin,compactar"
Revisar 'crear kickoffiva-compactar'
"compactar, empieza $(Get-Date -Format 'HH:mm:ss')"
gcloud run jobs execute kickoffiva-compactar --project=$P --region=$R --wait
Revisar 'compactar'
"termina $(Get-Date -Format 'HH:mm:ss')"
LogJob 'kickoffiva-compactar' 30 | Select-Object -Last 22
```

**Debes ver** una línea por tabla con sus segundos, `compactar: VACUUM (FULL, ANALYZE) en 17 de 17 tablas.` y el aviso
«lineas_asiento está vacía y PostgreSQL no rehace las estadísticas de una tabla vacía: sus valores de muestra siguen
en el catálogo hasta que la migración 0015 elimine la tabla.» (normal; sección 8, fila 12). EJECUTADO: `20-…log`,
paso 9. **Si una tabla dice `NO SE PUDO`** o la ventana se está alargando: repite con
`gcloud run jobs execute kickoffiva-compactar --project=$P --region=$R --args="-m,app.admin,compactar,--solo-analizar" --wait`,
que solo rehace las estadísticas en segundos (paso 9b del mismo registro); la reescritura completa queda para el
paso 6.5.

Verificación de la base con la cuenta de la aplicación, todavía en mantención. El trabajo `kickoffiva-verificar` de
hoy corre **sin llaves** y la imagen nueva las exige (sin ellas termina con «Falta una llave de cifrado»: EJECUTADO,
`20-…log`, paso 3b); por eso se le agregan aquí:

```powershell
gcloud run jobs update kickoffiva-verificar --project=$P --region=$R --image="${IMAGEN}:$TAG_NUEVA" --env-vars-file="$CORTE\env-produccion.yaml" --set-secrets=$SECRETOS_TRABAJO --command=python --args="-m,app.admin,verificar-base"
gcloud run jobs execute kickoffiva-verificar --project=$P --region=$R --wait
Revisar 'verificar-base'
LogJob 'kickoffiva-verificar' 10
CorrerSql 'kickoffiva-consultas' $I $TAG_NUEVA | Tee-Object "$CORTE\consultas-despues-del-corte.txt"
```

**Debes ver** `ok: verificar-base` y las mismas líneas que en el ensayo (4.5.5): todas `[OK]` salvo dos `[n/a]`
(«migraciones al día: esta cuenta no lee alembic_version» y «columnas antiguas eliminadas: base entre la 0014 y la
0015…»), con `triggers: auditoria_sin_truncate, auditoria_solo_agregar, consentimientos_sin_truncate,
consentimientos_solo_agregar, lineas_cuadradas` y `estadísticas sin valores antiguos: sin restos` (EJECUTADO:
`20-…log`, paso 10). En las consultas, lo mismo que en el ensayo: `S01` = `0014`; en `S02` todas las `SOBRA …` con
**0**; `S03` con las mismas filas que en `consultas-antes.txt`, salvo `sesiones = 0`, `llaves_testigo = 1` y
`lineas_asiento = 0`; `S04` con `fuera_de_formato = 0`, `repetidos = 0` y `llaves = 1`; `S05` con 5 disparadores. **Si
no**: vuelta atrás, fila 5.6.

Salir de mantención (cambia solo esa variable; crea una revisión nueva con la misma imagen):

```powershell
gcloud run services update $SERV --project=$P --region=$R --update-env-vars=MANTENIMIENTO=0
Revisar 'salir de mantención'
gcloud run services describe $SERV --project=$P --region=$R --format="value(status.latestReadyRevisionName,status.traffic[].percent)"
Anotar REV_ACTIVA (gcloud run services describe $SERV --project=$P --region=$R --format="value(status.latestReadyRevisionName)")
Escribir "$CORTE\ingreso-falso.json" '{"email":"nadie@example.invalid","password":"no-es-una-clave"}'
curl.exe -s https://www.kickoffiva.cl/salud; ""
curl.exe -s -w "`n%{http_code}`n" -X POST https://www.kickoffiva.cl/api/auth/login -H "Origin: https://www.kickoffiva.cl" -H "Content-Type: application/json" --data-binary "@$CORTE\ingreso-falso.json"
curl.exe -s -w "`n%{http_code}`n" -X POST https://www.kickoffiva.cl/api/rcv -H "Origin: https://www.kickoffiva.cl"
```

**Debes ver**: la revisión nueva con `100`; `{"ok":true}`; el ingreso falso con «Correo o contraseña incorrectos.» y
`401` (prueba que la web lee la base nueva); la subida del libro con el mensaje «En KickoffIVA no tienes que subir
archivos…» y `403` (`app/seguridad.py:33-50`).

**Pruebas de humo tuyas** (f.3, paso 5), en el navegador, en una ventana privada, con **tu** cuenta y tu empresa:

| # | Qué | Debe pasar |
|---|---|---|
| 1 | Entrar a Mi IVA con tu correo (llega un código) | entra; la sesión anterior ya no servía |
| 2 | Ver el cierre del mes | los mismos números que antes del corte |
| 3 | Contabilidad → balance | cuadrado, con los mismos saldos |
| 4 | Bajar un libro de compras o ventas | se descarga y abre |
| 5 | Chat | responde |

Si no tienes cuenta propia en producción, crea una con tu correo y una empresa tuya (datos tuyos, no de un cliente).
**Si algo no calza** en esta parte: vuelta atrás, fila «5.6 pruebas de humo».

### 5.7 Todos los trabajos a la imagen nueva (corrección 24)

Antes de reanudar los disparadores, ningún trabajo puede quedar con la imagen antigua: con el esquema nuevo
escribiría filas sin sobre. Lista y actualiza:

```powershell
gcloud run jobs list --project=$P --region=$R --format="table(metadata.name,spec.template.spec.template.spec.containers[0].image)"
```

| Trabajo | Si existe, actualizar con |
|---|---|
| `kickoffiva-migrar`, `kickoffiva-verificar`, `kickoffiva-cifrar`, `kickoffiva-compactar` | ya están en la imagen nueva (5.4 a 5.6) |
| `kickoffiva-limpiar` (cuenta app, sin llaves: `limpiar` no las pide, EJECUTADO `20-…log`, paso 12) | `gcloud run jobs update kickoffiva-limpiar --project=$P --region=$R --image="${IMAGEN}:$TAG_NUEVA" --env-vars-file="$CORTE\env-produccion.yaml" --clear-secrets` |
| `kickoffiva-respaldar`, `kickoffiva-parametros-remu` (migrador, sin llaves) | `gcloud run jobs update <nombre> --project=$P --region=$R --image="${IMAGEN}:$TAG_NUEVA"` |
| `kickoffiva-prescripcion` o cualquier trabajo que corra `app.prescripcion.tramite diario` (cuenta app, con llaves y correo; sección 9.4) | `gcloud run jobs update <nombre> --project=$P --region=$R --image="${IMAGEN}:$TAG_NUEVA" --env-vars-file="$CORTE\env-produccion.yaml" --set-secrets="$SECRETOS_TRABAJO,RESEND_API_KEY=RESEND_API_KEY:$V_RESEND"` |
| `kickoffiva-sync-sii`, `kickoffiva-sync-sii-pendientes` (cuenta SII) | imagen nueva y secretos con número, nunca `latest` (sección 9.3) |
| cualquier otro | detente y pregunta |

**Debes ver**, al repetir la lista, la imagen nueva en todos. Hoy en producción solo existen `kickoffiva-migrar` y
`kickoffiva-verificar` (parte 0), así que normalmente no hay nada más que actualizar.

### 5.8 Reanudar los disparadores

```powershell
if (Test-Path "$CORTE\disparadores-pausados.txt") { foreach ($n in Get-Content "$CORTE\disparadores-pausados.txt") { gcloud scheduler jobs resume $n --project=$P --location=$R } }
gcloud scheduler jobs list --project=$P --location=$R --format="table(name.basename(),state)" 2>$null
```

**Debes ver** en `ENABLED` los mismos que estaban así antes de 5.1.

### 5.9 Cerrar el día

```powershell
$foto = @()
$foto += 'servicio: ' + (gcloud run services describe $SERV --project=$P --region=$R --format="value(status.latestReadyRevisionName,spec.template.spec.containers[0].image)")
$foto += 'trabajos: ' + ((gcloud run jobs list --project=$P --region=$R --format="value(metadata.name)") -join ',')
$foto | Set-Content -Encoding utf8 "$CORTE\foto-despues.txt"; $foto
"corte terminado $(Get-Date -Format 'yyyy-MM-dd HH:mm')" | Add-Content -Encoding utf8 "$CORTE\bitacora.txt"
```

Anota en la sección 8 la fecha del corte (día D). Durante los siete días siguientes: mira cada día el registro de
errores (`gcloud logging read "resource.type=`"cloud_run_revision`" AND resource.labels.service_name=`"$SERV`" AND severity>=ERROR" --project=$P --freshness=24h --limit=20 --format="value(timestamp,jsonPayload.message)"`) y no
borres la revisión `$REV_V6` ni la imagen `v6`: son la vuelta atrás.

---

## 6. Siete días después: migraciones 0015 y 0016 y compactación (f.3, paso 6; f.5)

**Después de este paso no hay vuelta al programa antiguo**: solo restaurar un respaldo y perder lo escrito después.

Entre el corte (la base en 0014) y este paso, la web nueva corre **sin las 8 tablas de la base de datos 2.0** que crea
la 0016 (que depende de la 0015): en esos días «Eliminar cuenta» responde error 500 (`app/rutas/miva.py`,
`eliminar_cuenta`, borra también en esas tablas dentro de la misma transacción) y los trabajos del SII no se crean
(sección 9.3) hasta que la base esté en la 0016.

Condiciones: siete días o más desde el corte sin problemas; las consultas de 5.6 en verde; tu «sí» a la pregunta
**«¿Elimino las columnas antiguas? Después de esto solo se puede volver restaurando un respaldo.»**

La ventana es corta (el ensayo la midió en 4.5.6). Se hace en mantención, porque `compactar` toma cada tabla en
exclusiva mientras la reescribe y la web recibiría errores (decisión de esta guía; el diseño no lo pide).

### 6.1 Pausar disparadores y comprobar que no corre nada

Igual que 5.1.

### 6.2 Mantención

```powershell
gcloud run services update $SERV --project=$P --region=$R --update-env-vars=MANTENIMIENTO=1
Revisar 'entrar en mantención'
Esperar 90
curl.exe -s -i https://www.kickoffiva.cl/api/auth/yo | Select-String -Pattern '^HTTP|actualizando'
```

**Debes ver** `503` y el mensaje. **Vuelta atrás:** `--update-env-vars=MANTENIMIENTO=0`.

### 6.3 Respaldo a pedido

```powershell
gcloud sql backups create --instance=$I --project=$P --description="antes-0015-$(Get-Date -Format 'yyyyMMdd-HHmm')"
gcloud sql backups list --instance=$I --project=$P --limit=3 --format="table(id,type,status,windowStartTime,description)"
Anotar ID_RESPALDO_0015 '<id de la copia ON_DEMAND antes-0015>'
```

### 6.4 Migraciones 0015 y 0016

La 0016 solo agrega las 8 tablas de la base de datos 2.0 y les da permisos a `APP_DB_ROL` (obligatoria) y, si existe,
a `SII_DB_ROL`. Va en la misma ejecución que la 0015: Alembic corre todo en una sola transacción, así que si la 0015
se niega, se deshace todo junto y la base queda en 0014, igual que antes (`migrations/env.py:61-68`). Usa el mismo
trabajo `kickoffiva-migrar`, con el `env-migrador.yaml` de 4.4. Ojo: si `SII_DB_ROL` nombra una cuenta que no existe
en la base, el permiso falla y se deshace todo (4.2).

```powershell
gcloud run jobs update kickoffiva-migrar --project=$P --region=$R --args="-m,alembic,upgrade,0016"
gcloud run jobs execute kickoffiva-migrar --project=$P --region=$R --wait
Revisar 'migrar a 0016'
LogJob 'kickoffiva-migrar' 15 | Select-Object -Last 20
```

**Debes ver** `ok: migrar a 0016` y un registro sin `Error` (EJECUTADO hasta la 0015: `20-…log`, paso 14). **Si dice «La 0015 no
corre: queda algo sin traspasar…»** seguido de la lista de lo que falta: no cambió nada (la migración se niega antes de
tocar algo; EJECUTADO: mismo registro, paso 4). Sal de mantención (6.2, vuelta atrás) y pregunta: normalmente es
repetir `cifrado-total limpiar` (lo escrito por la web nueva entre medio ya trae sobre; lo pendiente suele ser una fila
antigua que se cambió fuera del programa).

### 6.5 Compactar

```powershell
gcloud run jobs update kickoffiva-compactar --project=$P --region=$R --args="-m,app.admin,compactar"
"compactar, empieza $(Get-Date -Format 'HH:mm:ss')"
gcloud run jobs execute kickoffiva-compactar --project=$P --region=$R --wait
Revisar 'compactar'
"termina $(Get-Date -Format 'HH:mm:ss')"
LogJob 'kickoffiva-compactar' 60 | Select-Object -Last 30
```

**Debes ver** `ok: compactar`, una línea por tabla con sus segundos y `compactar: VACUUM (FULL, ANALYZE) en 16 de 16
tablas.` (ya sin `lineas_asiento` y sin su aviso: EJECUTADO, `20-…log`, paso 15). **Si una tabla dice `NO SE PUDO`**:
no es grave (cada tabla se reescribe por separado y fuera de transacción); repite el `execute`.

### 6.6 Verificar, salir de mantención y reanudar

```powershell
gcloud run jobs execute kickoffiva-verificar --project=$P --region=$R --wait; Revisar 'verificar-base'; LogJob 'kickoffiva-verificar' 10
CorrerSql 'kickoffiva-consultas' $I $TAG_NUEVA | Tee-Object "$CORTE\consultas-0015.txt"
gcloud run services update $SERV --project=$P --region=$R --update-env-vars=MANTENIMIENTO=0
Revisar 'salir de mantención'
```

**Debes ver** en `verificar-base` (EJECUTADO: `20-…log`, paso 16):

```
[n/a] migraciones al día: esta cuenta no lee alembic_version; el código va en 0016
[OK] sin permiso de DDL: kickoffiva-app@kickoffiva-prod.iam
[OK] auditoría no se modifica: trigger solo_agregar
[OK] auditoría no se borra: trigger solo_agregar
[OK] indicadores solo lectura:
[OK] triggers: auditoria_sin_truncate, auditoria_solo_agregar, consentimientos_sin_truncate, consentimientos_solo_agregar
[OK] auditoría no se vacía: trigger sin_truncate
[OK] restricciones de formato: 34 de 34
[OK] valores fuera de formato: 0 en sellos, sobres y huellas nuevas de las 15 tablas
[OK] columnas antiguas eliminadas: ninguna queda
[OK] estadísticas sin valores antiguos: sin restos
[OK] límite por consulta: 15s
[OK] filas: …
```

(los disparadores ya **sin** `lineas_cuadradas`, corrección 26). En las consultas: `S01` = `0016`, `S02 (sin filas)`,
`S04` en cero, `S05` con 4 disparadores, las restricciones que anotaste en el ensayo (4.5.6; 40 hasta la 0015) y 0 sin
validar (paso 17). Repite la prueba del ingreso falso
de 5.6 y reanuda los disparadores (5.8). Desde ahora `cifrado-total revertir` se niega («ya no corresponde: la base
tiene aplicada la 0015…»; paso 16c).

### 6.7 El respaldo de referencia «limpio»

**Este** es el primer respaldo sin restos de datos en claro, porque se toma después de compactar (corrección 27):

```powershell
gcloud sql backups create --instance=$I --project=$P --description="limpio-despues-de-compactar-$(Get-Date -Format 'yyyyMMdd-HHmm')"
gcloud sql backups list --instance=$I --project=$P --limit=3 --format="table(id,type,status,windowStartTime,description)"
```

Anota la fecha de hoy en la sección 8 como **día C** (compactación).

Esta copia **no vence sola** (las copias a pedido no vencen: NO COMPROBADO) y guarda los datos de todas las personas
que estaban ese día, también de las que después borren su cuenta. Lleva por eso **fecha de borrado**: C + 23 días
(fila 14 de la sección 8; mismo plazo que B.9.2). Para borrarla: `gcloud sql backups delete <ID> --instance=$I
--project=$P`. Si se necesita una referencia más larga, se toma otra copia a pedido y se borra la anterior.

---

## 7. Vuelta atrás según el paso en que falle

Reglas: con la web nueva funcionando, siempre **primero mantención, después esperar 90 segundos, después tocar la
base y al final el tráfico**. Nunca se devuelve el tráfico a `v6` con la base a medio traspasar sin haber corrido
`revertir` (corrección 25).

| Falla en | Estado de la base | Qué hacer, en orden | Se pierde |
|---|---|---|---|
| 5.1 pausar | sin cambios | reanudar los disparadores pausados | nada |
| 5.2 respaldo | sin cambios | reintentar; sin respaldo no se sigue | nada |
| 5.3 publicar | sin cambios (0007) | `gcloud run services update-traffic $SERV --project=$P --region=$R --to-revisions="$REV_V6=100"`; reanudar disparadores | nada |
| 5.4 migrar 0014 | **0007**: la migración se deshace entera (una transacción; EJECUTADO: `25-…log`, `20-…log` paso 4). Confirmarlo con la consulta K1 | tráfico a `$REV_V6` (como 5.3); reanudar disparadores | nada |
| 5.5 `ejecutar` o `verificar` | 0014, a medio traspasar | (1) seguir en mantención; (2) `gcloud run jobs execute kickoffiva-cifrar --project=$P --region=$R --args="-m,app.admin,cifrado-total,revertir" --wait` y `LogJob 'kickoffiva-cifrar' 30`; (3) **solo si `revertir` terminó bien** (ver abajo qué imprime): tráfico a `$REV_V6`; (4) reanudar disparadores | nada; las sesiones ya estaban borradas: todos vuelven a entrar |
| 5.6 `limpiar`, `compactar` o las comprobaciones | 0014, columnas antiguas vacías total o parcialmente | igual que 5.5: `revertir` rellena lo antiguo desde los sobres y repone `lineas_asiento`, también sobre una base a medio convertir (corrección 15; EJECUTADO: `22-…log`, «corte a medias», y `21-…log`, después de `limpiar`), y después `$REV_V6`. `compactar` no cambia datos: no estorba a `revertir` | nada |
| 5.6 pruebas de humo, ya fuera de mantención | 0014, en uso por la web nueva | (1) `gcloud run services update $SERV --project=$P --region=$R --update-env-vars=MANTENIMIENTO=1`; (2) `Esperar 90`; (3) `revertir`; (4) si terminó bien, tráfico a `$REV_V6` | nada de lo que escribió la web nueva: `revertir` rehace lo antiguo desde el sobre también en las filas creadas o cambiadas por ella (EJECUTADO: `22-…log`, `test_revertir_despues_de_limpiar_y_con_filas_del_programa_nuevo`, en SQLite y PostgreSQL). Tres detalles no vuelven idénticos (`INFORME-P7.md` §4.8): un texto vacío en la parte cifrada de una causa vuelve como diccionario vacío cifrado (el programa antiguo lo lee igual); una frase de estado del SII fuera del catálogo queda vacía; un voto del chat sin comentario (tabla que `v6` no usa). Lo que la web nueva guardó en tablas que `v6` no conoce (estado del SII, códigos de acceso, votos) se queda ahí sin uso. Todos vuelven a entrar |
| Días 1 a 7 | 0014, en uso | igual que la fila anterior | igual que la fila anterior |
| 5.7 o 5.8 trabajos | sin efecto en la web | corregir el trabajo; no reanudar el disparador de ese trabajo hasta que pase | nada |
| 6.4 migrar 0015 y 0016 | 0014 si se negó o falló (una transacción) | salir de mantención; revisar qué falta | nada |
| 6.5 compactar | 0016 | repetir; cada tabla es aparte | nada |
| Después de la 0015 | 0016 | no hay vuelta a `v6`. Último recurso: restaurar la copia `$ID_RESPALDO_0015` (vuelve a la 0014, con la web nueva) o `$ID_RESPALDO_ANTES` (vuelve a la 0007, con `v6`) | todo lo escrito después de esa copia |

Un `revertir` bueno se ve así (EJECUTADO: `21-…log`, paso 3; aquí después de `limpiar`):

```
cifrado-total revertir:
  usuarios: filas=3, revertidas=3 (0.01 s)
  …filas=N, revertidas=N en cada tabla (o «sin_cambio» si esa fila ya estaba como antes)…
  lineas_asiento: repuestas=44
  sesiones: sin filas
  La fila testigo de las llaves quedó en su tabla (esta cuenta no puede borrarla).
  Para volver a la 0013 falta: llaves_testigo: 1 filas. (Al programa antiguo le basta el esquema de la 0014.)
cifrado-total revertir: terminó bien.
```

Las dos líneas sobre la fila testigo son normales: **para volver a `v6` no hay que bajar de la 0014**. `revertir` se
puede repetir sin daño (la segunda vez dice `sin_cambio`). Tarda dos a tres veces lo que tardó `ejecutar`
(`INFORME-P7.md` §6). Después de la 0015 se niega («ya no corresponde… solo queda restaurar un respaldo»).

NO COMPROBADO: que la imagen `v6` funcione sobre el esquema 0014. P1 lo simuló con las sentencias del programa antiguo
y P7 comprobó que `revertir` deja lo antiguo legible para ellas; no hay código de `v6` para probarlo de verdad
(`LO-QUE-FALTA.md`, A7).

### 7.2 Restaurar una copia después del corte, sin devolver lo que se borró (Etapa 2, lote 2C)

Una copia trae de vuelta las cuentas, empresas y datos del SII que las personas borraron **después** de tomarla. El
registro de supresiones (`app/supresiones.py`; `docs/SEGURIDAD.md`, sección 11) permite volver a borrarlos. Una vez,
antes del primer cliente externo, crear el depósito de registros, su receptor y el depósito donde se deja lo exportado
(NO COMPROBADO en el proyecto):

```powershell
gcloud logging buckets create kickoffiva-supresiones --project=$P --location=global --retention-days=400
gcloud logging sinks create kickoffiva-supresiones `
  "logging.googleapis.com/projects/$P/locations/global/buckets/kickoffiva-supresiones" --project=$P `
  --log-filter='jsonPayload.evento="supresion"'
gcloud storage buckets create gs://$P-supresiones --location=$R --uniform-bucket-level-access --public-access-prevention
gcloud storage buckets add-iam-policy-binding gs://$P-supresiones `
  --member="serviceAccount:kickoffiva-app@$P.iam.gserviceaccount.com" --role=roles/storage.objectViewer
```

La retención (400 días) tiene que ser **mayor que la copia más antigua que se pueda restaurar** (sección 8). El
receptor copia; las líneas siguen también en `_Default` con su plazo.

Al restaurar, **en este orden**:

1. Pausar los disparadores del SII (los `kickoffiva-sync-sii*` de Cloud Scheduler, como en 5.1) y poner la web en
   mantención (`--update-env-vars=MANTENIMIENTO=1`; `Esperar 90`).
2. Anotar la **hora de la copia** en UTC: la del nombre del archivo de `respaldar` (también la imprime su última línea),
   `windowStartTime` de `gcloud sql backups list` para una copia de Cloud SQL, o el `--point-in-time` de un clon.
3. Restaurar (7.1, «Último recurso», o un clon).
4. Si la copia está sellada con una llave anterior (rotación después de la copia): montar
   `LLAVES_DATOS_ANTERIORES=LLAVE_DATOS:<versión de la copia>` en la web y en los trabajos con llaves y correr `recifrar`
   (sección 10, paso 3).
5. Exportar las supresiones desde la hora de la copia y dejarlas en el depósito:

   ```powershell
   gcloud logging read 'jsonPayload.evento="supresion" AND timestamp>="<HORA_COPIA>"' --project=$P `
     --bucket=kickoffiva-supresiones --location=global --view=_AllLogs --format=json > "$CORTE\supresiones.json"
   gcloud storage cp "$CORTE\supresiones.json" gs://$P-supresiones/
   ```

6. Rehacer, primero simulando (trabajo de un solo uso con la cuenta de la aplicación, sus secretos y el depósito
   montado en `/supresiones`):

   ```powershell
   gcloud run jobs create kickoffiva-rehacer-supresiones --image=$IMAGEN --project=$P --region=$R `
     --service-account=kickoffiva-app@$P.iam.gserviceaccount.com --network=default --subnet=default `
     --vpc-egress=private-ranges-only --max-retries=0 --env-vars-file=<el de kickoffiva-cifrar> `
     --set-secrets="LLAVE_DATOS=LLAVE_DATOS:<n>,LLAVE_HMAC=LLAVE_HMAC:1" `
     --add-volume=name=sup,type=cloud-storage,bucket=$P-supresiones,readonly=true `
     --add-volume-mount=volume=sup,mount-path=/supresiones `
     --command=python --args="-m,app.admin,rehacer-supresiones,--archivo,/supresiones/supresiones.json,--desde,<HORA_COPIA>,--simular"
   gcloud run jobs execute kickoffiva-rehacer-supresiones --project=$P --region=$R --wait
   gcloud run jobs execute kickoffiva-rehacer-supresiones --project=$P --region=$R --wait `
     --args="-m,app.admin,rehacer-supresiones,--archivo,/supresiones/supresiones.json,--desde,<HORA_COPIA>"
   ```

   **Debes ver** `rehacer-supresiones: terminó bien.` Con `NO COINCIDE` o `SIN APLICADOR` no se tocó esa entrada:
   revisar a mano antes de seguir. Se puede repetir sin daño. Después: reconciliación manual
   (`docs/SEGURIDAD.md`, sección 11) y borrar `supresiones.json` del depósito y de `$CORTE`.
7. `verificar-base`; salir de mantención; reanudar los disparadores. **Recién aquí** se abre el tráfico: una cuenta
   creada antes de rehacer podría tomar el número de una borrada (la huella lo detecta, pero queda para revisar a mano).

### 7.1 Bajar a la 0013 (no hace falta para volver a `v6`)

Solo si alguien lo pide con un motivo, y después de un `revertir` que terminó bien. La migración se niega mientras
exista la fila testigo («No se puede volver a la 0013: llaves_testigo tiene filas…») y la cuenta de la aplicación no
puede borrarla; la borra el migrador (EJECUTADO: `21-…log`, pasos 4 a 6):

```powershell
Escribir "$CORTE\borrar-testigo.sql" "DELETE FROM llaves_testigo;`n"
CorrerSql 'kickoffiva-borrar-testigo' $I $TAG_NUEVA "$CORTE\borrar-testigo.sql" '0'
gcloud run jobs execute kickoffiva-migrar --project=$P --region=$R --args="-m,alembic,downgrade,0013" --wait
Revisar 'bajar a la 0013'
CorrerSql 'kickoffiva-consultas' $I $TAG_NUEVA | Select-String -Pattern '^S01|^FIN'
```

**Debes ver** `CONEXION: … solo_lectura=no`, `S01 (sin filas)` y `FIN: 1 sentencias, 0 errores` en el borrado;
`ok: bajar a la 0013`; y `S01 FILA 001: 0013`. Con la fila borrada, la web nueva **no** debe volver a publicarse sin
correr antes `cifrado-total ejecutar`.

**Último recurso en cualquier momento: restaurar.** Consola: *SQL → kickoffiva-sql → Copias de seguridad → la copia
`antes-cifrado-total-…` → Restablecer* (NO COMPROBADO el texto del botón), o:

```powershell
gcloud sql backups restore $ID_RESPALDO_ANTES --restore-instance=$I --project=$P
```

Restablecer **reemplaza** la base actual por la copia: se pierde todo lo escrito después de `$HORA_RESPALDO`. Después:
tráfico a `$REV_V6`. Alternativa sin perder la instancia actual: recuperación a un momento dado hacia una instancia
nueva (`gcloud sql instances clone $I <nombre-nuevo> --point-in-time="$HORA_RESPALDO" --project=$P`) y cambiar
`CLOUD_SQL_INSTANCIA`; es más lenta y exige crear las cuentas en la instancia nueva.

## 8. Copias con datos en claro y fecha de borrado de cada una

D = día del corte (5.9). C = día de la compactación (6.7). Llénala a mano y guárdala con esta guía.

| # | Copia | Dónde | Qué tiene en claro | Cómo se borra | Fecha de borrado | Responsable |
|---|---|---|---|---|---|---|
| 1 | Respaldo a pedido `antes-cifrado-total-…` (5.2) | copias de `kickoffiva-sql` | la base completa en la forma antigua | **a mano**: `gcloud sql backups delete $ID_RESPALDO_ANTES --instance=$I --project=$P`. Las copias a pedido no vencen solas (NO COMPROBADO) | C + 7 días: ____ | Claudio |
| 2 | Respaldo a pedido `antes-0015-…` (6.3) | copias de `kickoffiva-sql` | columnas antiguas vacías, pero el disco todavía guarda versiones viejas de las filas | a mano, igual que la 1 | C + 7 días: ____ | Claudio |
| 3 | Clon del ensayo `kickoffiva-ensayo-MMDD` y sus copias (4.5) | otra instancia | todo | 4.5.7 | el día del ensayo: ____ (hora: ____) | Claudio |
| 4 | Las 14 copias automáticas diarias | copias de `kickoffiva-sql` | la última con restos es la anterior a la compactación | vencen solas (se conservan 14) | C + 14 días: ____ | automático; comprobar con `gcloud sql backups list --instance=$I --project=$P` que la más antigua es posterior a C |
| 5 | 7 días de registros para recuperación a un momento dado | Cloud SQL | los cambios hasta la compactación | vencen solos | C + 7 días: ____ | automático |
| 6 | Respaldo externo en `gs://kickoffiva-prod-respaldos`, **si existe** (NO COMPROBADO; el trabajo `kickoffiva-respaldar` no existe en producción) | Cloud Storage | exportaciones SQL | con retención bloqueada no se puede borrar antes: vence a los 90 días | último archivo anterior a C + 90 días: ____ | automático |
| 7 | Registros de Cloud Logging anteriores al cambio | Cloud Logging, depósito `_Default` | la imagen `v6` no oculta los valores en los errores de la base (auditoría B-02): puede haber datos en trazas | vencen solos; 30 días por omisión (NO COMPROBADO en este proyecto: *Logging → Almacenamiento de registros*) | D + 30 días: ____ | automático; comprobar la retención |
| 8 | Error Reporting | Google Cloud | agrupa los errores anteriores | vence solo (NO COMPROBADO el plazo) | ____ | automático |
| 9 | Tabla `auditoria` (filas anteriores al corte) | la base | `actor` puede traer el usuario del computador; detalles antiguos con períodos o categorías | **no se borra**: la tabla solo admite agregar (es la prueba de lo ocurrido) | nunca | aceptado (diseño b, fila 90; corrección 27) |
| 10 | Tabla `consentimientos` (filas antiguas) | la base | huella de IP con el contexto antiguo y un origen de hasta 12 caracteres | no se borra (prueba legal) | nunca | aceptado |
| 11 | Fuera de Google Cloud: base D1 `kickoffiva` (firmas y solicitudes del sitio puente), API antigua `api.kickoffiva.cl` (Pages) y su base, MySQL de Railway | Cloudflare, Neon, Railway | datos de clientes del sistema antiguo | decisión pendiente (plan de trabajo, decisión 2) | ____ | Claudio |
| 12 | Estadísticas del planificador de `lineas_asiento` | catálogo de la base (`pg_stats`) | valores de muestra de montos de las líneas de asiento | una tabla vacía no rehace sus estadísticas, ni con `compactar`: se van con la 0015, que elimina la tabla (`INFORME-P7.md`, punto 2; aviso de `compactar` en 5.6) | día C | automático (la 0015) |
| 13 | Estadísticas de las demás tablas | `pg_stats` | valores de muestra de las columnas antiguas | `compactar` en 5.6 (si se usó `--solo-analizar`, igual se rehacen); `verificar-base` lo controla («estadísticas sin valores antiguos») | día D | Claudio (paso 5.6) |

Filas que agrega la Etapa 2 (lote 2C):

| # | Copia | Dónde | Qué tiene en claro | Cómo se borra | Fecha de borrado | Responsable |
|---|---|---|---|---|---|---|
| 14 | Respaldo a pedido `limpio-despues-de-compactar-…` (6.7) | copias de `kickoffiva-sql` | nada en claro (sobres y huellas), pero sí las cuentas que existían ese día, también las que se borren después | a mano, igual que la 1 | C + 23 días: ____ | Claudio |
| 15 | Exportaciones de `kickoffiva-respaldar` (B.9.2) | `gs://kickoffiva-prod-respaldos` | igual que la 14 | vencen solas con la retención del depósito | cada una a los 23 días (o el plazo que declare la política) | automático |
| 16 | Depósito de registros `kickoffiva-supresiones` (7.2) | Cloud Logging | nada: números internos y huellas HMAC de las supresiones | vencen solas | 400 días después de cada entrada; **nunca menos que la copia más antigua que se pueda restaurar** | automático |
| 17 | Versiones anteriores de `LLAVE_DATOS` | Secret Manager | nada (llave envuelta por KMS) | desactivar la versión (sección 10) | cuando venza el último respaldo sellado con ella (filas 4, 14 y 15): ____ | Claudio |

El respaldo **limpio** de referencia es el de 6.7, tomado después de compactar. Ningún respaldo anterior a ese sirve
como «limpio».

## 9. Lo que falta en producción después del corte

No es parte del corte. Cada uno con su visto bueno.

### 9.1 Limpieza diaria (auditoría M-12)

Borra sesiones vencidas, códigos de acceso de más de un día, conversaciones de más de 90 días, identificadores de
mensajes de más de 7 días y firmas sin confirmar de más de 30 (`app/admin.py`, `limpiar()`). No usa llaves: está entre
las órdenes sin llaves (`app/admin.py`, `SIN_LLAVES`; EJECUTADO sin `LLAVE_DATOS` ni `LLAVE_HMAC`: `20-…log`, paso 12):

```powershell
gcloud run jobs create kickoffiva-limpiar --project=$P --region=$R --image="${IMAGEN}:$TAG_NUEVA" --service-account=$SA_APP @RED --max-retries=1 --env-vars-file="$CORTE\env-produccion.yaml" --command=python --args="-m,app.admin,limpiar"
gcloud run jobs execute kickoffiva-limpiar --project=$P --region=$R --wait; LogJob 'kickoffiva-limpiar' 10
```

Debe imprimir «Borradas: N firmas sin confirmar, N conversaciones, N ids de mensajes, N sesiones vencidas, N códigos
de acceso.» El horario diario (Cloud Scheduler) está en el anexo B, 9.1.

### 9.2 Respaldo externo con retención bloqueada

Anexo B, 9.2. Ojo: la retención bloqueada **no se puede acortar** y cada exportación de antes de la compactación
queda 90 días (sección 8, fila 6). Si se crea, que sea después de la compactación.

### 9.3 Trabajos del SII

Se crean con `docs/SINCRONIZACION-SII.md`, sección «Pasos para desplegar el Job en Google Cloud» (en Cloud Shell, `bash`). Ese texto ya monta los cuatro secretos con
número (`:1`; cambia cada `:1` por el número real de `gcloud secrets versions list`) y arma un archivo de variables
propio en vez de mezclar `--env-vars-file` con `--update-env-vars`. Además: (1) la web lanza el trabajo de pendientes
solo con `roles/run.invoker`, nunca con el rol de sobrescritura (auditoría A-04; `INFRAESTRUCTURA-ENDURECER.md`,
punto 2); (2) la cuenta `kickoffiva-sii` recibe sobre la llave KMS `datos` solo `cryptoKeyDecrypter`; (3) si en 4.2 no
se creó la cuenta `kickoffiva-sii`, sus permisos en la base hay que darlos aparte, porque las migraciones solo se los
dan si la cuenta ya existe cuando corren: los de la 0014 (`migrations/versions/0014_cifrado_total_expandir.py:207-215`)
y, además, SELECT, INSERT, UPDATE y DELETE sobre las 8 tablas de la base de datos 2.0 y USAGE sobre las secuencias, que
da la 0016 (`migrations/versions/0016_registros_sii.py:96-103`). Los trabajos del SII se crean recién con la base en
la 0016 (parte 6).

### 9.4 Prescripción diaria

Ninguna guía lo definía (`INFORME-P5.md` §3). La orden es `python -m app.prescripcion.tramite diario`
(`app/prescripcion/tramite.py:21-22, 601-628`): hace los seguimientos automáticos de las causas presentadas (reclamo
Sernac si la autopista o la cobranza no responde en 15 días; rechazo por silencio de Tesorería a los 120 días) y manda
el resumen diario a los abogados. Cuenta `kickoffiva-app`; necesita las llaves (sin ellas termina con «Falta una llave
de cifrado»: EJECUTADO, `20-…log`, paso 13b), `RESEND_API_KEY` (manda correos, con el remitente `REMITENTE_AVISOS`) y
los correos de los abogados: sin `ABOGADOS_KICKOFF` ni `RESPONSABLES_<TIPO>`, las de Tesorería van a los dos correos
fijos del código (`app/prescripcion/tramite.py:73-77`). No existe hoy en producción.

Pregunta: **«¿Creo la tarea diaria de prescripción y su horario de las 08:00?»** Con el «sí»:

```powershell
gcloud run jobs create kickoffiva-prescripcion --project=$P --region=$R --image="${IMAGEN}:$TAG_NUEVA" --service-account=$SA_APP @RED `
  --max-retries=0 --task-timeout=15m --cpu=1 --memory=1Gi --env-vars-file="$CORTE\env-produccion.yaml" `
  --set-secrets="$SECRETOS_TRABAJO,RESEND_API_KEY=RESEND_API_KEY:$V_RESEND" --command=python --args="-m,app.prescripcion.tramite,diario"
gcloud run jobs execute kickoffiva-prescripcion --project=$P --region=$R --wait
Revisar 'prescripción diaria'
LogJob 'kickoffiva-prescripcion' 10 | Select-Object -Last 10
```

**Debes ver** una línea con los conteos, por ejemplo `{'abiertas': 6, 'por_revisar': 6, 'aprobadas_sin_presentar': 0,
'vencen_en_3_dias': 0, 'urgentes': 2, 'sernac_abiertos': 0, 'silencios_tgr': 0}` (EJECUTADO: `20-…log`, paso 13), sin
nombres ni RUT. **Desde el cifrado total termina con código 1 si una causa falla**: «Quedaron N causas sin seguimiento
(números internos: …). Se retoman en la próxima corrida.», y en el registro una línea «Causa N: el seguimiento falló
(<tipo de error>); las demás siguen» por cada una. Las demás causas sí se procesaron: no la vuelvas a ejecutar a mano
para «arreglarla»; mira el tipo de error y pregunta. Por eso `--max-retries=0`.

El horario (Cloud Scheduler; la cuenta `kickoffiva-cron` puede no existir, NO COMPROBADO: el paso 3.4 lista los
disparadores):

```powershell
gcloud iam service-accounts describe "kickoffiva-cron@$P.iam.gserviceaccount.com" --project=$P --format="value(email)"
gcloud run jobs add-iam-policy-binding kickoffiva-prescripcion --project=$P --region=$R --member="serviceAccount:kickoffiva-cron@$P.iam.gserviceaccount.com" --role=roles/run.invoker
gcloud scheduler jobs create http kickoffiva-prescripcion-diaria --project=$P --location=$R --schedule="0 8 * * *" --time-zone="America/Santiago" --http-method=POST --uri="https://run.googleapis.com/v2/projects/$P/locations/$R/jobs/kickoffiva-prescripcion:run" --oauth-service-account-email="kickoffiva-cron@$P.iam.gserviceaccount.com"
gcloud scheduler jobs list --project=$P --location=$R --format="table(name.basename(),schedule,state)"
```

**Debes ver** el correo de `kickoffiva-cron` en la primera línea (si dice `NOT_FOUND`, detente: hay que crear esa
cuenta antes, con su visto bueno) y `kickoffiva-prescripcion-diaria  0 8 * * *  ENABLED` al final. Si la API de Cloud
Scheduler no está activa, `gcloud` ofrece activarla: responde `y` solo si aceptas su costo (NO COMPROBADO; hay
disparadores gratis por cuenta de facturación). **Vuelta atrás:** `gcloud scheduler jobs delete kickoffiva-prescripcion-diaria --project=$P --location=$R` y
`gcloud run jobs delete kickoffiva-prescripcion --project=$P --region=$R`.

### 9.5 Verificación del celular con Google (Identity Platform): pasos antes de activar

Hoy está **apagada** (`SMS_CANAL=ninguno`) y el sitio no cambia: `/mi-iva/verificar-celular` vuelve a Mi IVA.
Decisión D1 del plan de integración del 28-11-2026: dejarla lista y apagada. El código ya está
(`app/miva/verificacion_sms.py`, `EnviadorIdentityPlatform`): la pantalla pide el SMS a Google desde el navegador y el
servidor verifica el token con `google-auth` (firma RS256, vigencia, audiencia y emisor
`https://securetoken.google.com/<proyecto>`), sin `firebase-admin`. No se enciende sin estos pasos, en orden y cada
uno con su «sí».

**Corrección del informe de Codex: el tope del servidor no frena los SMS.** Los topes de Kickoff (3 solicitudes por
hora y una por minuto para cada cuenta y número; 6 por hora por cuenta en la ruta) solo limitan cuántas veces la
pantalla recibe una solicitud de nuestro servidor. El SMS lo pide el navegador directo a Google
(`signInWithPhoneNumber` en `static/js/mi-iva-identity.js`) con la configuración pública de la página (la `apiKey` y
el dominio de autenticación). Esa configuración la ve cualquier cuenta con sesión y no es secreta: con ella se pueden
pedir SMS a Google sin pasar por nuestro servidor. Los frenos contra el gasto están en Google: pasos 2 a 6.

1. **Decisiones de Claudio.** D1: encender y aceptar el costo (según Codex, unos USD 0,03 por SMS en Chile y 10
   diarios sin cobro; NO COMPROBADO, confirmarlo en la página de precios de Identity Platform). Los 36 textos de la
   pantalla ya están aprobados (28-11-2026). Falta la Política de privacidad: `templates/privacidad.html` (sección 4,
   líneas 34-38) dice que los datos quedan cifrados en Santiago y no nombra a Google como receptor del teléfono. Hay
   que proponerle el cambio antes de encender.
2. **Proveedor «Teléfono» y solo números de Chile.** En la consola de Identity Platform: habilitar el proveedor
   «Teléfono», registrar la app web y, en la política de regiones de SMS, permitir solo Chile (+56). NO COMPROBADO:
   nombres de los menús.
3. **Dominios autorizados:** solo `kickoffiva.cl` y `www.kickoffiva.cl`, más el dominio de autenticación del proyecto
   si la consola lo exige. Quitar `localhost`, que viene por omisión.
4. **API key de la app web restringida** por referente HTTP (`https://www.kickoffiva.cl/*` y
   `https://kickoffiva.cl/*`) y por API (solo Identity Toolkit API). Es la `apiKey` que va en la página
   (`IDENTITY_PLATFORM_API_KEY`). Van los dos referentes porque el sitio se atiende con y sin www (`ORIGENES` en
   `deploy/env-produccion.yaml` y en el Worker): el dominio sin www no redirige a www. Con uno solo, quien entre por el
   otro vería «No pudimos enviarte el código».
5. **reCAPTCHA.** La pantalla ya usa el reCAPTCHA de Google. Si la cuenta tiene la defensa contra fraude por SMS de
   reCAPTCHA (reCAPTCHA Enterprise), activarla. NO COMPROBADO que esté disponible en la cuenta.
6. **Alerta de presupuesto** en Facturación, con un monto mensual bajo y aviso al correo de Claudio.
7. **Rol propio para borrar la cuenta temporal.** Al mandar el SMS, Google crea una cuenta con el número. El servidor
   la borra apenas verifica el token (`accounts:delete`, fuera de la transacción y como mejor esfuerzo, sin anotar su
   identificador). La web (`kickoffiva-app`) necesita para eso un solo permiso, `firebaseauth.users.delete`. **No** le
   des `firebaseauth.users.get` ni un rol de administrador de Identity Platform: el servidor ya no consulta si Google
   revocó la sesión. El rol va en el proyecto donde vive Identity Platform, que tiene que ser el mismo proyecto de
   `IDENTITY_PLATFORM_PROJECT_ID` (paso 8): el borrado va a `projects/<IDENTITY_PLATFORM_PROJECT_ID>`. Los comandos
   suponen que es `$P`; si Identity Platform vive en otro proyecto, usa ese proyecto en lugar de `$P` en los comandos
   y en la vuelta atrás.

   Pregunta: **«¿Creo el rol kickoffivaBorrarCuentaSms y se lo doy a kickoffiva-app?»** Con el «sí»:

   ```powershell
   gcloud iam roles create kickoffivaBorrarCuentaSms --project=$P --title="KickoffIVA: borrar la cuenta temporal del SMS" --permissions=firebaseauth.users.delete --stage=GA
   gcloud projects add-iam-policy-binding $P --member="serviceAccount:$SA_APP" --role="projects/$P/roles/kickoffivaBorrarCuentaSms" --condition=None
   gcloud iam roles describe kickoffivaBorrarCuentaSms --project=$P --format="value(includedPermissions)"
   ```

   **Debes ver** en la última línea `firebaseauth.users.delete` y nada más. **Vuelta atrás:**
   `gcloud projects remove-iam-policy-binding $P --member="serviceAccount:$SA_APP" --role="projects/$P/roles/kickoffivaBorrarCuentaSms" --condition=None`
   y `gcloud iam roles delete kickoffivaBorrarCuentaSms --project=$P`. Sin el rol la verificación funciona igual, pero
   las cuentas quedan en Google y el registro de la web muestra «Identity Platform no borró la cuenta temporal (HTTP
   403)». Una cuenta que ya no existe (un reintento con el mismo token, o dos confirmaciones a la vez) no deja ese
   aviso: Google responde 400 `USER_NOT_FOUND` y cuenta como borrada (NO COMPROBADO contra Google; es lo que documenta
   la API de Identity Toolkit).
8. **Variables de la web** en `deploy/env-produccion.yaml`. No son secretas: van en la página.
   `SMS_CANAL=identity_platform`, `IDENTITY_PLATFORM_API_KEY`, `IDENTITY_PLATFORM_AUTH_DOMAIN`,
   `IDENTITY_PLATFORM_PROJECT_ID` e `IDENTITY_PLATFORM_APP_ID`, las cuatro de la app web del paso 2.
   `IDENTITY_PLATFORM_PROJECT_ID` tiene que ser el mismo proyecto donde se dio el rol del paso 7 (`$P`); si Identity
   Platform vive en otro proyecto, el rol y el binding van en ese proyecto. Con el rol en un proyecto distinto, todo
   borrado da 403. Sin las cuatro, o con `FIREBASE_AUTH_EMULATOR_HOST` definida, la pantalla sigue cerrada y la tarjeta
   de la clave dice «En preparación». Hace falta además `KMS_LLAVE_SII_RSA` (2.3).
9. **Prueba con un número propio** antes de anunciarlo: pedir el código, confirmarlo y guardar una clave de prueba.
   Después, comprobar en la lista de usuarios de Identity Platform que la cuenta de ese número ya no está, y que el
   registro de la web no muestra «no borró la cuenta temporal».

**Vuelta atrás** en cualquier momento: `SMS_CANAL=ninguno` y publicar. La pantalla vuelve a Mi IVA y la tarjeta de la
clave dice «En preparación». Las claves ya guardadas no se tocan.

Queda para el día en que se active, no antes: quitar el dominio de autenticación de `frame-src`
(`app/seguridad.py:62-66`), alojar el SDK de Firebase en `/static` y usar un subdominio propio para la autenticación.

## 10. Rotación de llaves

Procedimiento y calendario en `docs/SEGURIDAD.md`, sección 6. Lo que toca al despliegue:

- Cambiar `LLAVE_DATOS` exige: (1) versión nueva del secreto (`<n>`), envuelta con la llave KMS `datos`; (2) publicar
  la web y actualizar cada trabajo con llaves con
  `--set-secrets="LLAVE_DATOS=LLAVE_DATOS:<n>,LLAVES_DATOS_ANTERIORES=LLAVE_DATOS:1,LLAVE_HMAC=LLAVE_HMAC:1"` (más los
  otros secretos que ya tenía cada uno). `LLAVES_DATOS_ANTERIORES` recibe el valor **envuelto** de la llave anterior,
  igual que `LLAVE_DATOS` (`app/cifrado.py:113-118`), así que se monta desde la versión anterior del mismo secreto;
  (3) correr `recifrar` con la **cuenta de la aplicación** y esos mismos secretos, en una tarea de un solo uso:
  `gcloud run jobs execute kickoffiva-cifrar --project=$P --region=$R --args="-m,app.admin,recifrar" --wait` (la tarea
  `kickoffiva-cifrar` con sus secretos ya actualizados). Debe decir «N sobres vueltos a sellar con la llave <id>. Quedan
  0 con otra llave.» y «Fila testigo de las llaves: rehecha.» (EJECUTADO: `20-…log`, paso 20). Con el árbol del
  integrador, mientras la fila testigo siga sellada con la llave anterior, la web y los trabajos anotan un error
  «Autoprueba: ninguna fila de llaves_testigo está sellada con la llave de datos activa; si no hay una rotación en
  curso, LLAVE_DATOS es la equivocada.»: durante una rotación es lo esperado y desaparece con `recifrar`; (4) recién
  entonces
  quitar `LLAVES_DATOS_ANTERIORES`; la versión 1 se **desactiva recién cuando venza el último respaldo sellado con
  ella** (sección 8, fila 17): restaurar esa copia exige esa llave (7.2, paso 4). Si se cambia la llave sin `recifrar`, la web y los
  trabajos **no arrancan** («la llave de datos cargada no abre el sobre testigo»: paso 19 del mismo registro); después
  de `recifrar`, `verificar-base` pasa solo con la llave nueva (paso 21).
- `PROXY_SECRETO`: entre cambiar el Worker y cambiar Cloud Run el sitio responde 403 (la web acepta un solo valor:
  `app/seguridad.py:152-168`). Hacerlo con poco tráfico, primero el Worker y de inmediato Cloud Run.

---

## Anexo A. Decisiones pendientes (una línea cada una, con la recomendada)

| # | Decisión | Recomiendo |
|---|---|---|
| A1 | Fecha y hora del corte | Un martes a jueves entre el 2 y el 17 del mes (lejos del 20 y el 28, fechas del IVA), a las 21:00, con el ensayo hecho el mismo día por la tarde. No de madrugada: quien ejecuta tiene que estar atento |
| A2 | ¿Crear la cuenta `kickoffiva-sii` en la base antes del corte (4.2)? | Sí: sin llaves no lee nada y evita dar permisos a mano después |
| A3 | ¿Siete días entre el corte y la 0015? | Sí, siete días, con respaldo a pedido justo antes (6.3) |
| A4 | ¿Aceptas que los respaldos anteriores guarden datos en claro hasta su vencimiento (sección 8)? | Sí, anotando las fechas; no apagar los respaldos para apurarlo |
| A5 | ¿Cuándo se borran los respaldos a pedido 1 y 2 de la sección 8? | C + 7 días |
| A6 | `CLASIFICADOR_IA` | Apagado (`0`) hasta que decidas si pueden salir nombres de proveedores |
| A7 | ¿Avisar a los clientes de la pausa? | Sí, si hay clientes activos: un correo o un aviso en la portada el día antes |
| A8 | ¿La 0015 y la compactación en mantención (parte 6)? | Sí (unos minutos) |
| A9 | ¿`compactar` completo en el corte (5.6) o solo `--solo-analizar`? | Completo, en mantención: borra del disco lo vaciado siete días antes y rehace las estadísticas; con el volumen medido tarda segundos. `--solo-analizar` si la ventana se alarga (orden de `INFORME-P7.md` §6) |
| A10 | ¿Crear la tarea diaria de prescripción (9.4) y a qué hora? | Sí, después de la 0015, a las 08:00, con `--max-retries=0` |
| A11 | ¿Encender la verificación del celular con Google (Identity Platform, 9.5)? | No por ahora (D1): queda lista y apagada. Antes de encender, los pasos de 9.5 y el cambio de la Política de privacidad |

## Anexo B. Infraestructura opcional de la guía anterior

**Esto no es parte del cifrado total y no está en producción.** Es el texto de la guía del 11-11 (para Cloud Shell,
en `bash`), conservado porque `INFRAESTRUCTURA-ENDURECER.md` lo cita. Antes de usar cualquier parte: cambiar
`$INSTANCIA` por `kickoffiva-sql`, poner las variables del paso 0 de esa guía (`PROYECTO`, `REGION`, `SA`, `SA_MIG`,
`SA_CRON`, `IMAGEN`, `LLAVERO`), usar la imagen nueva y secretos con número. NO COMPROBADO contra la versión actual de
`gcloud`.

### B.8 Balanceador con Cloud Armor (opcional; auditoría A-01 queda cerrada con `PROXY_SECRETO`)

Arquitectura: visitante → Cloudflare → balanceador de Google con certificado propio y Cloud Armor (solo acepta a
Cloudflare) → Cloud Run. Costo aproximado: regla de reenvío cerca de US$18 al mes, política de Cloud Armor US$5 más
US$1 por regla, y el tráfico (`INFRAESTRUCTURA-ENDURECER.md`, punto 16; NO COMPROBADO). Con el balanceador, `PROXY_SECRETO`
se mantiene: «solo IP de Cloudflare» no distingue tu Worker del de otro cliente de Cloudflare.

```bash
# certificado administrado por Google con autorización por DNS
gcloud certificate-manager dns-authorizations create kickoffiva-www --domain=www.kickoffiva.cl
gcloud certificate-manager dns-authorizations describe kickoffiva-www --format='value(dnsResourceRecord.type,dnsResourceRecord.name,dnsResourceRecord.data)'
# (crear en Cloudflare → DNS el CNAME que muestra, en «Solo DNS»)
gcloud certificate-manager certificates create kickoffiva-cert --domains="www.kickoffiva.cl" --dns-authorizations=kickoffiva-www
gcloud certificate-manager maps create kickoffiva-map
gcloud certificate-manager maps entries create kickoffiva-www --map=kickoffiva-map --certificates=kickoffiva-cert --hostname=www.kickoffiva.cl
# balanceador
gcloud compute network-endpoint-groups create kickoffiva-neg --region=$REGION --network-endpoint-type=serverless --cloud-run-service=kickoffiva-web
gcloud compute backend-services create kickoffiva-backend --global --load-balancing-scheme=EXTERNAL_MANAGED
gcloud compute backend-services add-backend kickoffiva-backend --global --network-endpoint-group=kickoffiva-neg --network-endpoint-group-region=$REGION
gcloud compute url-maps create kickoffiva-lb --default-service=kickoffiva-backend
gcloud compute ssl-policies create kickoffiva-tls --profile=MODERN --min-tls-version=1.2
gcloud compute target-https-proxies create kickoffiva-https --url-map=kickoffiva-lb --certificate-map=kickoffiva-map --ssl-policy=kickoffiva-tls
gcloud compute addresses create kickoffiva-ip --global
gcloud compute forwarding-rules create kickoffiva-443 --global --load-balancing-scheme=EXTERNAL_MANAGED --address=kickoffiva-ip --target-https-proxy=kickoffiva-https --ports=443
# Cloud Armor: WAF y, después del corte, solo Cloudflare con límite por IP real (cabecera CF-Connecting-IP)
gcloud compute security-policies create kickoffiva-armor
gcloud compute security-policies rules create 1000 --security-policy=kickoffiva-armor --action=deny-403 \
  --expression="evaluatePreconfiguredWaf('sqli-v33-stable', {'sensitivity': 1}) || evaluatePreconfiguredWaf('xss-v33-stable', {'sensitivity': 1})"
gcloud compute backend-services update kickoffiva-backend --global --security-policy=kickoffiva-armor
# cerrar la entrada directa a Cloud Run (solo después de probar por el balanceador)
gcloud run services update kickoffiva-web --region=$REGION --ingress=internal-and-cloud-load-balancing
```

El corte de Cloudflare hacia el balanceador, la regla «solo Cloudflare» y su vuelta atrás estaban en las secciones
8.5 y 8.6 de la guía anterior; con el Worker `kickoffiva-nuevo` delante cambian (el Worker pasa a reenviar al
balanceador en vez de a `run.app`): escribirlos de nuevo antes de usarlos.

### B.9.1 Limpieza diaria programada

```bash
gcloud run jobs add-iam-policy-binding kickoffiva-limpiar --region=$REGION --member=serviceAccount:$SA_CRON --role=roles/run.invoker
gcloud scheduler jobs create http kickoffiva-limpiar-diario --location=$REGION --schedule="0 4 * * *" \
  --time-zone=America/Santiago --http-method=POST \
  --uri=https://run.googleapis.com/v2/projects/$PROYECTO/locations/$REGION/jobs/kickoffiva-limpiar:run \
  --oauth-service-account-email=$SA_CRON
```

Indicadores previsionales: cada mes, al publicar Previred, agregar el período a
`app/remuneraciones/parametros_previred.json`, construir una imagen nueva y correr `python -m app.admin parametros-remu`
con la cuenta del migrador, sin llaves.

### B.9.2 Respaldos inmutables (retención bloqueada de 23 días)

Etapa 2 (lote 2C): **23 días**, no 90. Cada copia guarda también a quien después borró su cuenta, y la política de
privacidad promete borrar en 30 días (`templates/privacidad.html`, línea 42). Con 23 días cada copia vence dentro de
ese plazo con margen. Si se quiere más, hay que declarar el plazo en la política (texto para Claudio). Al restaurar una
de estas copias: 7.2. `respaldar` espera a que la exportación termine y sale con error si falla: el trabajo lleva
`--task-timeout=3600` (espera hasta 55 min, `RESPALDO_ESPERA_S`). NO COMPROBADO que el rol `kickoffivaExportarSql`
alcance para consultar la operación (`operations.get` de la API de Cloud SQL, que pide `cloudsql.instances.get`).
Con retención bloqueada el archivo no se puede borrar antes, pero tampoco se borra solo al vencer: agregar una regla
de ciclo de vida que borre a los 23 días (consola: *Cloud Storage → el depósito → Ciclo de vida*).

```bash
gcloud storage service-agent --project=$PROYECTO --authorize-cmek=$LLAVERO/cryptoKeys/disco-sql
gcloud storage buckets create gs://$PROYECTO-respaldos --location=$REGION --uniform-bucket-level-access \
  --public-access-prevention --default-encryption-key=$LLAVERO/cryptoKeys/disco-sql
gcloud storage buckets update gs://$PROYECTO-respaldos --retention-period=23d
gcloud storage buckets update gs://$PROYECTO-respaldos --lock-retention-period   # IRREVERSIBLE: confirmar
SA_SQL_INST=$(gcloud sql instances describe kickoffiva-sql --format='value(serviceAccountEmailAddress)')
gcloud storage buckets add-iam-policy-binding gs://$PROYECTO-respaldos --member=serviceAccount:$SA_SQL_INST --role=roles/storage.objectCreator
gcloud iam roles create kickoffivaExportarSql --project=$PROYECTO --title="Exportar Cloud SQL" --permissions=cloudsql.instances.export,cloudsql.instances.get
gcloud projects add-iam-policy-binding $PROYECTO --member=serviceAccount:$SA_MIG --role=projects/$PROYECTO/roles/kickoffivaExportarSql --condition=None
gcloud run jobs create kickoffiva-respaldar --image=$IMAGEN:vN --region=$REGION --service-account=$SA_MIG \
  --network=default --subnet=default --vpc-egress=private-ranges-only --max-retries=1 --task-timeout=3600 \
  --env-vars-file=deploy/env-produccion.yaml \
  --update-env-vars=CLOUD_SQL_USUARIO=kickoffiva-migrador@$PROYECTO.iam,RESPALDOS_BUCKET=$PROYECTO-respaldos \
  --command=python --args=-m,app.admin,respaldar
```

(`gcloud` no deja mezclar `--env-vars-file` con `--update-env-vars` en la misma orden, según
`deploy/gcp-economico/paso7-migrar.ps1:15`: en PowerShell, armar el archivo como en 4.4.) Después de la 0015 el
respaldo solo trae sobres, huellas y columnas técnicas (diseño e.4).

### B.9.3 Registro de accesos y alertas

**Obligatorio desde la Etapa 2** (antes opcional): registros de acceso a datos de KMS y Secret Manager, guardados
**1 año o más** (depósito de registros propio con `--retention-days=400`, como en 7.2; `_Default` guarda 30 días).
Sin ellos no se puede saber quién abrió la llave `datos` ni quién leyó `LLAVE_HMAC`, que son las que dan sentido a
las huellas del registro de supresiones.

Registros de acceso a datos de KMS y Secret Manager (consola: *IAM y administración → Registros de auditoría*, marcar
«Lectura de datos»); alertas por correo para: uso de `datos` o `claves-sii` por una cuenta que no sea la esperada,
acceso a Secret Manager fuera de un despliegue, cambios de IAM, exportaciones o borrados de la instancia, y errores
`severity>=ERROR` en `kickoffiva-web` (`INFRAESTRUCTURA-ENDURECER.md`, puntos 8 y 9).

### B.10 Prueba mensual de restauración

```bash
gcloud sql instances clone kickoffiva-sql kickoffiva-prueba-MMDD --point-in-time="$(date -u -d '-15 min' +%Y-%m-%dT%H:%M:%SZ)"
# correr verificar-base contra el clon (tarea aparte con CLOUD_SQL_INSTANCIA del clon, como en 4.5.3)
gcloud sql instances patch kickoffiva-prueba-MMDD --no-deletion-protection --quiet; gcloud sql instances delete kickoffiva-prueba-MMDD --quiet
```

En la prueba mensual, además: correr `rehacer-supresiones --simular` contra el clon con lo exportado desde la hora del
clon (7.2, pasos 5 y 6, con el trabajo apuntando al clon) y hacer la reconciliación manual (`docs/SEGURIDAD.md`,
sección 11). Una restauración real sigue el orden de 7.2.

Un respaldo que nunca se restauró no es un respaldo. El clon de prueba también tiene datos: se borra el mismo día.
