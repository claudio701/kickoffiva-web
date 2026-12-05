# Migración de las cuentas antiguas de Mi IVA

Preparado el 09-11-2026. **No se ha ejecutado contra ninguna base real.** Nada de esto se conecta solo a Railway ni a Cloud SQL.

## 1. Qué se encontró

Hay **dos** sistemas antiguos, y no está confirmado cuál tiene las cuentas que hay que migrar:

| | A. Mi IVA publicado (api.kickoffiva.cl) | B. Código del Drive (Kimi) |
|---|---|---|
| Dónde está el código | **No se encontró.** Solo el contrato, sacado del JavaScript publicado: `docs/API-MI-IVA-EN-VIVO.md` | `marketing/kickoffiva/codigo-drive/listo-para-subir/app-web` (las 3 copias tienen el mismo `db/schema.ts`) |
| Hosting | Cloudflare Pages Functions (TRASPASO-2026-11-08) | Docker; `DEPLOY.md` dice TiDB Cloud. `app.kickoffiva.cl` apunta por CNAME a `oim3am74.up.railway.app` |
| Base | Neon/PostgreSQL según la política de privacidad; MySQL en Railway según el correo del 22-09 | MySQL (Drizzle), **12 tablas**: users, iva_closes, tareas_orden, anotaciones, gestiones_catalogo, solicitudes_gestion, solicitud_docs, sii_certificates, pagos_webpay, notif_prefs, sii_credentials, cron_ejecuciones |
| Inicio de sesión | correo + contraseña (se cree PBKDF2) | OAuth de Kimi (`unionId`): **no hay contraseñas** |
| Empresas / RCV | `/api/empresas`, `/api/libros/{tipo}`: sí | no hay tabla de empresas ni líneas del RCV (solo `iva_closes`, totales mensuales) |
| Consentimientos | no se sabe; la casilla de Términos la agregó el Worker de arreglos hace poco | no hay tabla |
| Clave del SII | «cifrada» según el contrato; formato desconocido | `sii_credentials.claveCifrada`, AES-256-GCM con llave scrypt de `ENCRYPTION_KEY` (`api/crypto.ts`) |

`migrar.py` acepta los dos casos: reconoce el esquema del Drive (B) y, para el sistema publicado (A), un esquema
«canónico» con alias de columnas (snake_case o camelCase). Cuando aparezca la base de A, revisar en el ensayo que se
reconozcan sus columnas; si los nombres son otros, se agregan en `_normalizar_canonico`.

## 2. Equivalencias

| Antiguo | Nuevo (`app/modelos.py`) | Regla |
|---|---|---|
| correo | `Usuario.email_hash` (HMAC «email») + sobre de la cuenta | minúsculas y sin espacios, igual que el registro. Correo inválido, repetido o ausente: conflicto, no se migra |
| nombre, teléfono | sobre de la cuenta (`Usuario.sellar`, formato v2 atado a su fila) | sin nombre se migra con nombre vacío y se cuenta |
| teléfono | `Usuario.telefono_hash` | **solo con `--vincular-celular`** (ver decisión 3) |
| fecha de alta | `Usuario.creado` | sin zona horaria se asume UTC |
| hash PBKDF2-SHA256 | `Usuario.password_hash` | se convierte sin pérdida al formato `pbkdf2_sha256$iter$sal$hash` de `app/miva/cuentas.py`, que lee las iteraciones del propio texto: la persona entra con su contraseña de siempre. No hizo falta tocar `cuentas.py` |
| bcrypt, argon2, scrypt, desconocido, sin contraseña (Kimi) | `password_hash = "!"` | la persona entra con código por WhatsApp (si tiene celular vinculado) o restablece la contraseña |
| empresa (nombre, RUT, giro, régimen, comuna, tasa PPM) | `Empresa` (`rut_hash` HMAC «rut_empresa», sobre de la empresa con `Empresa.sellar`; la tasa PPM es un campo de ese sobre) | RUT inválido, sin nombre o repetido: conflicto. Máximo 20 por cuenta. La primera queda activa |
| líneas del RCV | `Documento`, vía `app.miva.carga.cargar` (rehace asientos) | `origen = "migrado"` (procedencia admitida junto a `sii` y `rcv_csv`: es una carga hecha por Kickoff, no por el cliente). Período, libro, folio y tipo obligatorios |
| `iva_closes`, anotaciones, gestiones, pagos, certificados (B) | — | no tienen destino; se informan en `no_migrables` |
| consentimiento | `Consentimiento` | solo los que existen, con su **fecha original**; `origen = "migracion"`, `version_texto = "ant:<versión>"` (o `ant:desconocida`), `texto_hash` = SHA-256 del texto si viene, si no `texto_desconocido`. Sin fecha: conflicto. **Nunca se crea uno que no exista** |
| clave del SII cifrada | `Empresa.sii_clave_cifrada` / `sii_rut_cifrado` vía `app.claves_sii.cifrar` | **solo con `--migrar-claves-sii`** y la llave antigua (ver decisión 4). Si no, la persona la vuelve a ingresar |
| rol admin (B) | — | se omite salvo `--incluir-admins` |

Idempotencia: si el `email_hash` ya existe en la base nueva, el usuario se omite completo. Se revisa al planificar y otra vez dentro de la transacción de cada usuario.

## 3. Pasos

### 3.1 Exportar desde Railway (lo hace Claudio o quien tenga la cuenta)

1. En railway.app, abrir el proyecto del servicio `oim3am74` → servicio de base de datos → **Variables**. Copiar `DATABASE_PUBLIC_URL` (o `MYSQL_PUBLIC_URL`) **solo en la terminal**, sin pegarla en ningún archivo ni chat.
2. Antes de exportar, sacar un respaldo completo y guardarlo aparte (Railway → base → Backups, o el mismo comando sin filtros).
3. Exportar solo datos, en una carpeta nueva fuera del repositorio (ej. `C:\migracion-kickoff\`):
   - **PostgreSQL** (Railway Postgres o Neon):
     ```
     pg_dump --data-only --no-owner --no-privileges --format=plain "<URL>" > export.sql
     ```
   - **MySQL** (Railway MySQL o TiDB): una tabla por archivo `.tsv`:
     ```
     for t in users notif_prefs sii_credentials iva_closes anotaciones solicitudes_gestion sii_certificates; do
       mysql --batch --default-character-set=utf8mb4 -e "SELECT * FROM $t" "<URL>" > export/$t.tsv
     done
     ```
     (en PowerShell: `foreach ($t in "users","notif_prefs",...) { mysql --batch -e "SELECT * FROM $t" ... > "export\$t.tsv" }`.
     Si la tabla `sii_certificates` pesa mucho, se puede omitir: no se migra.)
4. El export tiene datos personales y claves del SII cifradas: no subirlo al repositorio, al Drive ni a ningún chat. Borrarlo al terminar.

### 3.2 Ensayo local, sin base ni llaves

```
python deploy/migracion-antigua/migrar.py C:\migracion-kickoff\export.sql --sin-base --informe informe-ensayo.json
```

El informe trae solo conteos e ids antiguos (sin correos ni nombres). Revisar sobre todo: `password:*`, `usuarios_sin_forma_de_entrar_hasta_restablecer`, `usuarios_sin_aceptacion_de_terminos_registrada`, `clave_sii_*`, `no_migrables` y la lista de conflictos.

### 3.3 Comprobar el formato de las contraseñas (si hay)

Con una cuenta antigua cuya contraseña se conozca (una de prueba de Kickoff):

```
python deploy/migracion-antigua/migrar.py C:\migracion-kickoff\export.sql --probar-hash <id antiguo>
```

Pide la contraseña sin mostrarla y dice con qué `--sal-como` coincide. Si ninguno coincide, el sistema antiguo no usaba PBKDF2-SHA256 estándar: todas las cuentas quedarán con «!» (decisión 2).

### 3.4 Ensayo contra la base nueva (solo lectura)

Mismo comando sin `--sin-base`. Necesita la configuración de producción (Cloud SQL + llaves KMS), por lo que debe correr
como la cuenta de servicio de Cloud Run: la llave de datos solo la puede desenvolver esa cuenta. Dos formas (decisión 5):

- **Job temporal**: una imagen igual a la de producción más `COPY deploy/migracion-antigua ./deploy/migracion-antigua` (hoy `.dockerignore` excluye `deploy/`), con el export en un bucket privado con borrado automático a los 7 días, ejecutada como `gcloud run jobs execute` con la misma cuenta de servicio y variables que el servicio.
- **Desde el PC**, suplantando la cuenta de servicio (`gcloud auth application-default login --impersonate-service-account=...`) y con `CLOUD_SQL_INSTANCIA` etc. Requiere darle a Claudio `roles/iam.serviceAccountTokenCreator` sobre esa cuenta por el tiempo de la migración.

En ambos casos el ensayo solo hace `SELECT`.

### 3.5 Aplicar (solo con la aprobación escrita de Claudio)

1. Respaldo de Cloud SQL justo antes: `gcloud sql backups create --instance=<instancia>`.
2. ```
   python deploy/migracion-antigua/migrar.py <export> --aplicar [--vincular-celular] [--migrar-claves-sii] [--sal-como X] --informe informe-aplicado.json
   ```
   Con `--migrar-claves-sii`, poner antes `ANTIGUA_ENCRYPTION_KEY` (y `ANTIGUA_APP_SECRET` si hay claves `v1.`) como variables del Job desde Secret Manager, nunca en la línea de comandos.
3. Una transacción por usuario: si uno falla, queda en conflictos y los demás siguen. Se puede volver a correr sin duplicar.
4. Queda una fila en `auditoria` (`evento = migracion_antigua`) con el esquema reconocido y cuántas cuentas y empresas se escribieron. La auditoría solo admite claves de un catálogo cerrado: el resto de los conteos (documentos, consentimientos, claves) queda en el informe (`--informe`).
5. Borrar el export, el bucket y, si se usaron, los secretos antiguos de Secret Manager. Revocar la suplantación.

## 4. Lo que Claudio debe decidir

1. **Cuál es la base que se migra.** Confirmar con Nolbert si las cuentas reales están en Railway (MySQL o Postgres), Neon o TiDB, y conseguir acceso. Sin eso no hay export.
2. **Personas sin contraseña migrable** (todas las del Drive, y las de bcrypt u otro algoritmo). El sistema nuevo **no tiene hoy recuperación de contraseña por correo** (y el correo @kickoffiva.cl está bloqueado). Opciones: (a) construir «olvidé mi contraseña» con Resend antes de migrar; (b) vincular su celular (`--vincular-celular`) para que entren con código por WhatsApp; (c) no migrar esas cuentas y que se registren de nuevo (hoy el registro rechazaría su correo si ya se migró).
3. **`--vincular-celular`**: habilita entrar con código al número guardado. Solo es seguro si el sistema antiguo **verificó** ese número; si era texto libre, quien tenga ese número podría entrar a la cuenta. Recomendación: no usarlo salvo que se confirme la verificación.
4. **`--migrar-claves-sii`**: obliga a descifrar las claves antiguas en memoria con la llave antigua, lo que contradice el diseño nuevo (la web cifra y nadie de Kickoff puede leer). Recomendación: **no migrarlas**; que cada persona la ingrese de nuevo o use el Mandatario Digital. Si se migran, la llave antigua debió rotarse antes por la exposición señalada en la auditoría del Drive.
5. **Dónde corre** (Job temporal o PC con suplantación).
6. **Consentimientos faltantes**: las cuentas sin aceptación de Términos registrada (probablemente casi todas) no tienen prueba de consentimiento bajo el sistema nuevo. No se inventa: hay que pedir la aceptación en su primer ingreso (cambio de frontend pendiente) o no migrarlas. Revisión del abogado.
7. **Aviso a los titulares** (Ley 21.719): informar que sus datos se trasladaron a otro proveedor (Google Cloud) antes o al migrar.
8. **Administradores** del sistema del Drive: omitirlos (por defecto) o migrarlos como usuarios comunes.

## 5. Riesgos

- **Base equivocada o incompleta**: el código del sistema publicado no se encontró; el del Drive no es el publicado. El ensayo muestra qué esquema se reconoció (`esquema`) y cuántas filas se leyeron: revisarlo antes de aplicar.
- **Contraseñas con pocas iteraciones**: un PBKDF2 de Cloudflare suele tener 100.000 (tope de Web Crypto). Funcionan, pero son más débiles que las 600.000 nuevas (`password:conservado_iteraciones_bajas`). Mejora sugerida, fuera de este cambio: al iniciar sesión, si el hash tiene menos iteraciones, volver a calcularlo (dos líneas en `login` de `app/rutas/miva.py`).
- **Lectura de la sal**: si el sistema antiguo usaba la sal como texto y no como bytes, el hash convertido no coincide. Por eso el paso 3.3 es obligatorio antes de aplicar.
- **Datos personales en tránsito**: el export queda en claro en el disco o bucket mientras dura la migración. Carpeta cifrada, acceso solo de Claudio, borrar al terminar.
- **Celular no verificado** (decisión 3) y **claves del SII** (decisión 4).
- **Zona horaria**: fechas sin zona se toman como UTC; si la base antigua guardaba hora de Chile, las fechas de alta y de consentimiento quedan corridas 3 o 4 horas.
- **Documentos**: `carga.cargar` reemplaza el libro del período de esa empresa; como la empresa es nueva, no pisa nada.
- **No se migran**: totales mensuales de IVA (`iva_closes`), anotaciones, solicitudes de gestión y sus archivos, certificados digitales, pagos Webpay, preferencias de canal. Si alguno importa, hay que decidir dónde guardarlo.

## 6. Archivos

- `deploy/migracion-antigua/migrar.py`: el script.
- `tests/test_migracion_antigua.py`: pruebas con un export ficticio (contraseñas, empresas, RCV, consentimientos, clave del SII, idempotencia, esquema del Drive, lectores pg_dump/CSV/TSV).
