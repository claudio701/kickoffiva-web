# Auditoría adicional de lanzamiento — 18 de noviembre de 2026

**Resultado final: 22 casos ejecutados; 18 fallan y 4 pasan.** Los 18 fallos confirman **7 defectos distintos**. No hubo errores de preparación o colección, advertencias, casos omitidos ni `xfail`. Código de salida: **1**. Las aserciones exigen la propiedad segura: esta suite debe permanecer roja mientras los defectos existan.

La corrida final comenzó a las **04:48:07 UTC / 01:48:07 de Santiago**, con Python 3.13.15 y pytest 9.2.0; pytest informó 15,12 segundos. Fuente ejecutable: `tests/auditoria_lanzamiento_18.py`. Evidencia íntegra: `docs/QA-2026-11-18-auditoria-adicional.log`.

Se corrigió el docstring a `r"""..."""`. La verificación AST con `SyntaxWarning` tratado como error pasó; la ejecución final tampoco produjo advertencias. Solo se escribieron la suite, este informe y el log autorizados. No se modificaron la aplicación ni pruebas existentes.

## Ejecución reproducible

Desde `C:/Users/claud/Documents/agente-litigante-cl/marketing/kickoffiva/kickoffiva-gcp`, en PowerShell:

```powershell
& .\.venv\Scripts\python.exe -B tests/auditoria_lanzamiento_18.py --show-capture=no 2>&1 |
    Tee-Object -FilePath docs/QA-2026-11-18-auditoria-adicional.log
$LASTEXITCODE
```

El archivo queda fuera del descubrimiento predeterminado `test_*`. Usar su lanzador: prepara el entorno antes de que pytest cargue `tests/conftest.py`, reutiliza su SQLite efímero y desactiva `.env`, bytecode y caché de pytest. Alembic usa un segundo SQLite temporal. No ejecutar contra una base real.

HTTP externo está bloqueado; SII, envío de códigos, chat y lanzamiento de Jobs se simulan. Los sockets solo admiten loopback para el funcionamiento interno de asyncio en Windows. Todos los datos son sintéticos y los correos usan `example.invalid`.

## Defectos confirmados

| Hallazgo | Fallos | Caso y evidencia observada |
|---|---:|---|
| **4. Teléfono de contacto** | 2 | `test_contacto_telefonico_no_da_acceso_a_cuenta_ajena`: registro clásico y login heredado habilitan el contacto sin verificar. El OTP del número abre la cuenta previamente creada. Se prueba con acceso celular habilitado. |
| **7. Propietario del bloqueo SII** | 2 | `test_propietario_obsoleto_no_escribe_tras_perder_lease` y `test_propietario_obsoleto_no_libera_lease_nuevo`: tras reasignar el bloqueo vencido, la ejecución antigua escribe dos documentos y borra el bloqueo nuevo. |
| **8. Solicitud/configuración nueva** | 2 | `test_solicitud_y_estado_nuevos_sobreviven_al_job_antiguo`: guardar una clave durante la descarga crea una solicitud nueva; el resultado antiguo, exitoso o `clave_invalida`, elimina esa solicitud y reemplaza su estado. |
| **9. Duplicación de Jobs** | 2 | `test_solicitudes_repetidas_lanzan_un_solo_job`: ocho POST a cada endpoint, sincronizar y mandatario, generan ocho llamadas al lanzador simulado por endpoint. Se esperaba una ejecución pendiente. |
| **13. Feedback en claro** | 1 | `test_feedback_no_persiste_antecedentes_en_claro`: después de una conversación sintética, SQL directo recupera íntegro el marcador privado del motivo, sin descifrar. |
| **14. Voto sin respuesta** | 1 | `test_voto_requiere_una_respuesta_real`: tres sesiones inventadas, sin conversación, generan tres votos persistidos y respuestas HTTP 200. |
| **15. Fórmulas CSV** | 8 | `test_csv_rechaza_o_neutraliza_formulas_en_columnas_textuales`: folio y RUT admiten y exportan sin neutralizar cuatro entradas: `=1+1`, `+1+1`, `-1+1` y `@SUM(1)`. Son ocho combinaciones del mismo defecto. |

Prioridad de lanzamiento: acceso por teléfono (#4), propiedad del bloqueo y conservación de solicitudes SII (#7–8).

## Controles aprobados y falsos positivos descartados

- **Código anterior (#10):** tras consumir B, A devuelve 401; no se confirmó reactivación del código antiguo.
- **Pase de registro (#11):** un correo duplicado devuelve 409; corregirlo permite crear la cuenta con el mismo pase.
- **Razón social:** su fórmula sí sale precedida de apóstrofo. El defecto CSV confirmado corresponde a folio y RUT.
- **Downgrade 0010 (#12):** se rechaza la reversión con correo nulo, conservando todas las filas, tablas, índices y revisión, incluidos empresa, sesión y código. Las FK siguen activas y válidas. Este control verde acredita ausencia de destrucción; **no acredita un rollback operativo**. No se eliminan usuarios ni se inventan correos.

Los fallos rojos provienen de las aserciones de seguridad, no de preparación, red, sintaxis ni colección. La advertencia inicial del docstring quedó corregida y no integra el resultado final.

## Límites y cambios concurrentes

El log incluye SHA-256 antes y después de las fuentes vigiladas: `FUENTES_CAMBIADAS_DURANTE_EJECUCION=[]`. La evidencia corresponde a esa corrida local, sin apoyarse en un diff anterior.

Las intercalaciones SII son deterministas, con reloj simulado: no prueban concurrencia real en PostgreSQL ni múltiples instancias. No se llamó a SII, Cloud Run o mensajería, no se verificó producción y no se abrió Excel; la interpretación de las fórmulas depende de la planilla. Los resultados de integración general SQLite/pg8000 de otros agentes no se incluyen en estos totales.

El template `templates/mi-iva.html:15` mantiene la promesa definitiva del día 28. Queda pendiente fuera de estos 22 casos. La corrección concurrente de `kiko/respaldo.py` pertenece al agente Kiko y no se declara revisada ni cerrada aquí. No se amplió esta tanda a otros hallazgos.
