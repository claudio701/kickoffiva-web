# KickoffIVA: ampliación de pruebas del 18-11-2026

Esta tanda responde a la instrucción de ejecutar las pruebas correspondientes antes del lanzamiento. El resultado operativo y la matriz final se consolidan en [el informe de lanzamiento](../../INFORME-LANZAMIENTO-2026-11-18.md). La batería general y la auditoría adversarial son complementarias: una batería general verde no invalida los 18 fallos de la auditoría adicional.

## Cierre de ejecución

| Batería | Resultado final | Salida |
|---|---|---:|
| General SQLite | 810 aprobadas, 7 omitidas; 104,53 s | 0 |
| General PostgreSQL / pg8000 | 812 aprobadas, 5 omitidas; 117,77 s | 0 |
| General PostgreSQL / psycopg | 812 aprobadas, 5 omitidas; 115,17 s | 0 |
| Fixture SII tras corregir limpieza | 123 aprobadas; 4,31 s | 0 |
| Auditoría adicional explícita | 18 fallidas, 4 aprobadas; 15,12 s | 1 |

Ambos ejecutores PostgreSQL confirmaron conservación de usuario, empresa, sesión y documento al migrar 0009 → 0013, y terminaron con `POSTGRES_TEMPORAL_DETENIDO`. No hay `xfail` en las ejecuciones finales. Los resultados repetidos con motores distintos no son casos únicos adicionales.

## Cambios de aplicación comprobados

1. **Emisión de códigos de acceso:** `app/miva/acceso_celular.py` serializa el conteo y la creación por destinatario mediante bloqueo transaccional PostgreSQL; en SQLite reserva la escritura antes del conteo. El reloj se consulta después de adquirir el bloqueo. Las pruebas usan conexiones y procesos independientes, tanto para correo como para teléfono, y comprueban los topes horario y por minuto, liberación del bloqueo y errores de envío. No se envían mensajes reales.
2. **Completitud del libro SII:** `app/miva/conector_sii.py` rechaza HTTP inesperado, JSON malformado, filas incompletas, tipos inconsistentes y diferencias entre cantidad resumida y detalle. Un fallo no se trata como ausencia. Las pruebas comprueban que documentos, asientos, líneas y huellas existentes permanecen intactos. `data: []` es la ausencia válida en el contrato simulado; falta validar el contrato del proveedor real.
3. **Respaldo de Kidzalito:** `kiko/respaldo.py` corrige reconocimiento del F29, deuda de consumo, alcance de garantía, proyección referencial de IVA, plazos urgentes, identidad automática y acusaciones. Se retiraron siete `xfail` conservando o reforzando sus expectativas y se añadieron 88 regresiones. No se modificó su apariencia en esta tanda. Las 16 marcas de revisión jurídica siguen pendientes.

Originales conservados en `../../_respaldo-2026-11-18-rigor-adicional/`, subcarpetas `otp`, `sii`, `kiko` y `runner`.

## Entornos y alcance

- SQLite temporal, claves sintéticas y proveedores simulados, sin cargar `.env`.
- PostgreSQL 16.16 local real: clúster independiente por ejecución, migración 0009 → 0013, datos previos cifrados de prueba y cuenta de aplicación sin privilegios de administración. Se ejecuta toda la batería con `pg8000` y con `psycopg`.
- Las operaciones administrativas de carga de indicadores usan una sesión administrativa separada. No se concedieron permisos adicionales al rol de la aplicación.
- Algunas pruebas son deliberadamente específicas de SQLite; el proceso HTTP independiente también usa su propio SQLite. «Batería con PostgreSQL» describe el motor principal del ejecutor, no que cada caso use exclusivamente PostgreSQL.
- `tests/test_humo_http_proceso.py` inicia Uvicorn en loopback y verifica salud, páginas, activos, registro, cookie de sesión, ingreso y salida. El proceso se termina al concluir. No es una prueba visual de navegador ni una prueba Cloud Run.
- La auditoría adicional usa otro entorno efímero y datos sintéticos. Sus intercalaciones SII son deterministas; no equivalen a carga real distribuida.

## Errores de pruebas encontrados y corregidos

La ampliación a PostgreSQL descubrió supuestos del entorno de pruebas; se conservaron los logs fallidos y se corrigieron sus causas antes de repetir:

| Problema | Corrección del entorno o prueba |
|---|---|
| Comparación de instantes con distinta zona horaria | Convertir fechas con zona a UTC; asignar UTC únicamente a fechas ingenuas de SQLite |
| Prueba de producción que asumía SQLite | Comprobar permisos y disparadores reales cuando el motor es PostgreSQL |
| Semilla migrada con texto que no era un cifrado válido | Cifrar los datos sintéticos con el cifrador de pruebas y sus contextos correctos |
| Carga administrativa de indicadores con la cuenta web restringida | Usar una sesión administrativa solo para esa operación; mantener las restricciones del rol web |
| Prueba HTTP con ruta de salida incorrecta | Probar la ruta real `/api/auth/salir` |
| Limpieza SII borraba cuentas antes de sus referencias contables | Eliminar primero los asientos de la empresa ficticia y sus líneas, después el usuario; sin alterar las aserciones ni las restricciones de la base |
| Evaluación «real» podía usar silenciosamente el respaldo local | Hacer fallar la evaluación si cae al respaldo; sin credenciales continúa omitida de forma explícita |

La primera ejecución ampliada PostgreSQL produjo cuatro fallos del entorno. Después, ambas variantes produjeron 812 aprobadas y 14 errores de limpieza de la fixture SII. La corrección de limpieza pasó sus 123 pruebas SQLite. Los logs iniciales se conservan como `QA-2026-11-18-pg-completa-inicial.log`, `QA-2026-11-18-pg8000-limpieza-inicial.log` y `QA-2026-11-18-psycopg-limpieza-inicial.log`; no representan el resultado final.

## Ejecución reproducible

Desde la raíz `marketing/kickoffiva/kickoffiva-gcp`, con PowerShell:

```powershell
$env:PYTHON_DOTENV_DISABLED='1'
$env:KIKO_EVAL_REAL='0'
$env:PYTHONIOENCODING='utf-8'
.venv\Scripts\python.exe -B -u -m pytest -q -p no:cacheprovider -ra
.venv\Scripts\python.exe -B -u tests/ejecutar_postgresql.py --bin RUTA_BINARIOS_POSTGRES --driver pg8000 --suite completa
.venv\Scripts\python.exe -B -u tests/ejecutar_postgresql.py --bin RUTA_BINARIOS_POSTGRES --driver psycopg --suite completa
.venv\Scripts\python.exe -B tests/auditoria_lanzamiento_18.py --show-capture=no
```

El último comando debe devolver salida 1 mientras existan los defectos confirmados. Está fuera del descubrimiento `test_*`; ejecutarlo explícitamente es parte de esta QA. No cambiarlo a `xfail` ni omitirlo para declarar un lanzamiento aprobado. Su lanzador aísla el entorno antes de cargar la aplicación y bloquea HTTP externo.

## Evidencia y limitaciones

- [SQLite general](QA-2026-11-18-sqlite-final.log).
- [PostgreSQL pg8000](QA-2026-11-18-pg8000-final.log) y [PostgreSQL psycopg](QA-2026-11-18-psycopg-final.log).
- [Repetición de la fixture SII](QA-2026-11-18-sii-limpieza-final.log).
- [Auditoría adicional: 7 defectos, 18 fallos](QA-2026-11-18-auditoria-adicional.md) y [log íntegro](QA-2026-11-18-auditoria-adicional.log).
- [Prueba del modelo real](QA-2026-11-18-modelo-real.log): omitida por falta de credenciales; no se acredita respuesta de un modelo real.
- [Sintaxis Python y JavaScript](QA-2026-11-18-sintaxis-final.json). `pip check` no detectó incompatibilidades de dependencias; no equivale a un análisis de vulnerabilidades de paquetes.
- [Huellas SHA-256 de 145 archivos fuente](QA-2026-11-18-fuentes.json) y [comprobación de dependencias](QA-2026-11-18-dependencias.log).
- [HTTP público de solo lectura](QA-2026-11-18-http-publico.json): redirección HTTPS, páginas disponibles y encabezados. No se crearon cuentas públicas ni se probaron envíos contra producción.

La CLI de Google Cloud requiere reautenticación. No se verificaron identidad Cloud Run, revisión efectiva, IAM, Cloud KMS, Cloud SQL remoto, recepción real de códigos, WhatsApp ni el proveedor SII. Docker no está disponible; la importación local de dependencias no acredita construir una imagen Linux. El control del navegador se detuvo porque la herramienta no pudo identificar su URL con suficiente confianza; no hubo comprobación visual posterior.

Estos límites y la auditoría roja impiden afirmar que la versión esté lista para publicar. Tampoco se deduce que los defectos locales hayan sido explotados o estén activos en la versión pública.
