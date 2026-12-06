# Pruebas de registro de KickoffIVA · 18-11-2026

## Cierre de correcciones y pruebas

Los tres hallazgos descritos más abajo quedaron corregidos en el código local y comprobados. No se desplegaron estos cambios ni se modificó la base publicada.

| Validación posterior a las correcciones | Resultado |
|---|---|
| Suite completa sobre SQLite temporal | **572 aprobadas, 7 omitidas, 7 fallos esperados** en 26,36 s. Dos omisiones corresponden a PostgreSQL, ejecutado por separado. Las otras omisiones y fallos esperados son evaluaciones previas de Kidzalito |
| PostgreSQL 16.16 real, temporal, controlador `pg8000` usado por la aplicación en Cloud SQL | **135 aprobadas** en 10,99 s |
| PostgreSQL 16.16 real, temporal, controlador `psycopg` | **135 aprobadas** en 10,70 s. Es la misma selección repetida con otro controlador, no 135 casos nuevos |
| Migración PostgreSQL `0009` → `0013`, ambos controladores | Conservó exactamente los valores anteriores de usuario, empresa, sesión y documento |
| Altas HTTP simultáneas | 12 cuentas distintas en tandas de tres, empresas y sesiones aisladas. Tres solicitudes al mismo correo normalizado devuelven una `201` y dos `409`, tanto con registro clásico como mezclando canales OTP |
| Permisos PostgreSQL | Aplicación ejecutada con rol propio sin superusuario ni creación de objetos. Confirmados permisos de auditoría/consentimientos, triggers y límite de consulta. Un intento de DDL se rechazó con SQLSTATE `42501` |

### Cambios guardados

- `app/rutas/miva.py`: reconoce exclusivamente la violación de unicidad del correo y devuelve `409` después del rollback. Conserva el pase OTP cuando el registro falla y propaga errores de integridad distintos. Rechaza teléfonos compuestos por letras, signos o caracteres mezclados inválidos con `422`; permite el campo vacío y los formatos chilenos válidos.
- `migrations/env.py`: la reconstrucción de tablas SQLite ocurre en una transacción explícita. Comprueba las referencias antes y después, revierte datos/esquema/versión ante fallos y restablece las claves foráneas. PostgreSQL conserva su ruta de migración anterior.
- `tests/test_registro_errores.py`: 59 regresiones nuevas de validación, concurrencia HTTP, canje OTP e integridad.
- `tests/test_migraciones_conservacion.py`: seis regresiones con datos relacionados, contabilidad, índices, restricciones, fallos tempranos y tardíos, y reintento posterior.
- `tests/test_postgresql_rigor.py` y `tests/ejecutar_postgresql.py`: dos casos adicionales y ejecutor reutilizable de PostgreSQL aislado con rol restringido. Inicializa un clúster temporal, escucha solo en `127.0.0.1`, usa contraseña aleatoria, migra y lo detiene al terminar.
- Originales de los dos archivos de aplicación/migración respaldados en `../_respaldo-2026-11-18-correcciones-registro/` desde la raíz del proyecto.

### Repetir las comprobaciones

```powershell
$env:PYTHON_DOTENV_DISABLED='1'
$env:KIKO_EVAL_REAL='0'
.venv\Scripts\python.exe -B -u -m pytest -q -p no:cacheprovider -ra
.venv\Scripts\python.exe -B -u tests/ejecutar_postgresql.py --bin <carpeta-bin-de-PostgreSQL> --driver pg8000
.venv\Scripts\python.exe -B -u tests/ejecutar_postgresql.py --bin <carpeta-bin-de-PostgreSQL> --driver psycopg
```

Los binarios portables usados se descargaron desde la distribución de EDB enlazada por [PostgreSQL](https://www.postgresql.org/download/windows/), versión 16.16. Se corrigió un problema del ejecutor de pruebas con pipes heredados por `pg_ctl` en Windows y otro del propio test de permisos, que intentaba confirmar una transacción abortada después del rechazo esperado. Las ejecuciones finales de ambos controladores terminaron correctamente y detuvieron sus servidores.

La revisión automática de seguridad rechazó el comando que retiraba los binarios descargados, con el mensaje `blocked by policy` y sin una razón más específica. Se conservaron en `C:\Users\claud\AppData\Local\Temp\kickoffiva-qa-pg16-e5yc1ria`, junto con el localizador `docs/.qa-pg-runtime.json`. Este rechazo no afectó las pruebas ni la detención de los servidores.

### Pendiente en Google Cloud

La consulta de solo lectura de Cloud Run por `gcloud` falló al renovar las credenciales: `Reauthentication failed`. Las credenciales de aplicación predeterminadas también devolvieron `RefreshError`. Esto no determina el estado de la sesión del navegador.

Quedan pendientes la prueba con Cloud SQL/IAM en un entorno de prueba de Google Cloud, el desenvolvimiento real mediante Cloud KMS, el correo hacia una casilla controlada y el despliegue de una revisión de prueba. Las pruebas actuales usan llaves locales o KMS simulado y proveedores de mensajes simulados. No se enviaron correos ni WhatsApp. Los resultados de PostgreSQL local no acreditan los permisos ni la conectividad de Cloud SQL.

## Registro de la revisión inicial

Tres agentes revisaron el registro con contraseña, los códigos de acceso y la persistencia cifrada. La suite completa se ejecutó con una base SQLite temporal, datos ficticios, proveedores simulados y las evaluaciones del modelo real desactivadas.

## Resultados

| Prueba | Resultado |
|---|---|
| Suite de la aplicación | 507 aprobadas, 5 omitidas y 7 fallos esperados de evaluaciones de Kidzalito |
| Contraseña | Alta, empresa, aceptación de términos, inicio y cierre de sesión. El duplicado secuencial devuelve `409` incluso con variaciones de mayúsculas y espacios |
| Correo y celular | Alta e ingreso simulados. Se rechazaron códigos incorrectos, vencidos o reutilizados, y se aplicaron límites de intentos y reenvíos |
| Vinculación de una cuenta existente | La primera verificación por correo conservó la cuenta, invalidó la contraseña anterior y revocó las sesiones previas. El acceso posterior por correo conservó las sesiones de la cuenta ya verificada |
| Cifrado y aislamiento | Datos personales cifrados con AES-GCM, índices HMAC y contraseña con PBKDF2-SHA256 y sal. Se recuperaron los datos autorizados y se rechazaron un cifrado alterado, un contexto incorrecto y el acceso a la empresa de otra cuenta |
| KMS simulado | Se desenvolvieron las llaves de datos e índices con un cliente simulado y se recuperó una fila cifrada |
| Altas simultáneas con correos distintos | 12 de 12 altas correctas en cuatro tandas de tres. Cada alta conservó su propia empresa y sesión |
| Base nueva creada por Alembic | Esquema `0013` y alta con empresa, cookie y recuperación de sesión correctas |
| Formularios publicados | En KickoffIVA 1 y `/2` se abrió «Crear cuenta». Ambas páginas mostraron el registro con correo y contraseña. Esta comprobación fue de lectura |

## Hallazgos de las pruebas dirigidas

1. **Duplicado concurrente.** Tres peticiones sincronizadas con el mismo correo normalizado guardaron una sola cuenta, empresa, sesión y aceptación. Una petición devolvió `201`. Las otras dos lanzaron una excepción de integridad sin manejar. El resultado esperado es `409` para ambas. El control de unicidad preservó los datos, pero el flujo no informó el error como un duplicado.
2. **Teléfono opcional inválido.** Un valor que solo contenía letras se descartó y el registro devolvió `201`. Una entrada numérica inválida sí devolvió `422`. Hay que distinguir campo vacío de campo ingresado e inválido.
3. **Pérdida de filas al actualizar SQLite existente.** En una base ficticia con una cuenta, empresa, sesión y documento, la actualización Alembic `0009` → `0013` dejó solo la cuenta. La base existente de Google Cloud usa PostgreSQL. Este resultado corresponde a SQLite.

## Cobertura conservada y validación pendiente

- `tests/test_registro_clasico_rigor.py`, `tests/test_registro_codigo_rigor.py` y `tests/test_registro_cifrado_rigor.py` guardan 20 casos adicionales.
- La suite completa se ejecutó con `.venv\Scripts\python.exe -B -u -m pytest -q -p no:cacheprovider -ra`, con `PYTHON_DOTENV_DISABLED=1` y `KIKO_EVAL_REAL=0`.
- Al cierre inicial quedaban pendientes las correcciones y la repetición en Google Cloud. El estado actualizado está en «Cierre de correcciones y pruebas» al comienzo de este informe.
