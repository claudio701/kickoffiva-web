-- KickoffIVA · consultas de control del cifrado total (SOLO LECTURA). 21-11-2026.
-- Se corren con la cuenta migradora (dueña de las tablas) en una sesión de solo lectura, con correr_sql.py
-- (deploy/GOOGLE-CLOUD.md, sección 3.5). Devuelven nombres de tablas y columnas y cantidades: nunca el contenido de
-- una fila. Sirven para la base en la 0014 (entre el corte y la contracción) y en la 0015 (estado final).
-- Cada consulta trae, en su comentario, el resultado correcto. Un «;» separa cada consulta: no lo borres.
--
-- K1. Versión del esquema. Correcto: una fila. 0007 = antes del corte (producción hoy, probablemente);
--     0014 = después del corte; 0015 = después de la contracción (estado final; también la versión 3).
SELECT version_num FROM alembic_version;
-- K2. Columnas que sobran o faltan respecto del esquema final (0015), y cuántos valores tiene cada una que sobra.
--     Correcto en la 0015: «(sin filas)». En la 0014 salen como SOBRA las columnas antiguas, las de resguardo (*_v1)
--     y la tabla lineas_asiento: es normal hasta la contracción. Después de «cifrado-total limpiar», la última columna
--     (valores) debe ser 0 en TODAS: la 0015 se niega a correr si alguna tiene valor. Antes de «limpiar» es normal ver
--     valores: es lo antiguo, que manda hasta limpiar. Un null de JSON cuenta como valor (la 0015 exige NULL de SQL).
--     Un FALTA es un esquema distinto del de este código: detente. Esquema final: 22 tablas y 168 columnas.
WITH esperado(tabla, columna) AS (VALUES
 ('asientos','id'),('asientos','empresa_id'),('asientos','documento_id'),('asientos','creado'),('asientos','sello'),('asientos','version'),('asientos','datos_cifrados'),('asientos','periodo_hash'),('asientos','grupo_hash'),
 ('auditoria','id'),('auditoria','evento'),('auditoria','actor'),('auditoria','detalle'),('auditoria','creado'),
 ('causas_prescripcion','id'),('causas_prescripcion','diagnostico_id'),('causas_prescripcion','usuario_id'),('causas_prescripcion','estado'),('causas_prescripcion','datos_cifrados'),('causas_prescripcion','creada'),('causas_prescripcion','actualizada'),('causas_prescripcion','sello'),('causas_prescripcion','version'),
 ('codigos_acceso','id'),('codigos_acceso','telefono_hash'),('codigos_acceso','codigo_hash'),('codigos_acceso','registro_hash'),('codigos_acceso','intentos'),('codigos_acceso','usado'),('codigos_acceso','ip_hash'),('codigos_acceso','vence'),('codigos_acceso','creado'),
 ('consentimientos','id'),('consentimientos','titular_hash'),('consentimientos','tipo'),('consentimientos','otorgado'),('consentimientos','version_texto'),('consentimientos','texto_hash'),('consentimientos','origen'),('consentimientos','ip_hash'),('consentimientos','creado'),
 ('contactos','id'),('contactos','tipo'),('contactos','canal'),('contactos','datos_cifrados'),('contactos','estado'),('contactos','creado'),('contactos','sello'),('contactos','version'),
 ('conversaciones','id'),('conversaciones','canal'),('conversaciones','usuario_hash'),('conversaciones','historial_cifrado'),('conversaciones','version'),('conversaciones','actualizada'),('conversaciones','sello'),
 ('cuentas','id'),('cuentas','empresa_id'),('cuentas','codigo'),('cuentas','tipo'),('cuentas','sello'),('cuentas','version'),('cuentas','nombre_cifrado'),
 ('diagnosticos_prescripcion','id'),('diagnosticos_prescripcion','usuario_id'),('diagnosticos_prescripcion','datos_cifrados'),('diagnosticos_prescripcion','creado'),('diagnosticos_prescripcion','sello'),('diagnosticos_prescripcion','version'),
 ('documentos','id'),('documentos','empresa_id'),('documentos','origen'),('documentos','sello'),('documentos','version'),('documentos','datos_cifrados'),('documentos','particion_hash'),
 ('empresas','id'),('empresas','usuario_id'),('empresas','rut_hash'),('empresas','datos_cifrados'),('empresas','sii_rut_cifrado'),('empresas','sii_clave_cifrada'),('empresas','sii_actualizada'),('empresas','creada'),('empresas','sello'),('empresas','version'),
 ('feedback_chat','id'),('feedback_chat','util'),('feedback_chat','respuesta_id'),('feedback_chat','creado'),('feedback_chat','sello'),('feedback_chat','version'),('feedback_chat','motivo_cifrado'),
 ('firmas','id'),('firmas','rut_hash'),('firmas','datos_cifrados'),('firmas','version_peticion'),('firmas','token_hash'),('firmas','ip_hash'),('firmas','creada'),('firmas','confirmada'),('firmas','confirmada_dia'),('firmas','sello'),('firmas','version'),
 ('llaves_testigo','id'),('llaves_testigo','sello'),('llaves_testigo','sobre'),('llaves_testigo','huella'),('llaves_testigo','creada'),
 ('mensajes_procesados','id_hash'),('mensajes_procesados','creado'),
 ('parametros_mensuales','periodo'),('parametros_mensuales','datos'),('parametros_mensuales','fuente'),('parametros_mensuales','actualizado'),
 ('remu_empresas','empresa_id'),('remu_empresas','sello'),('remu_empresas','version'),('remu_empresas','datos_cifrados'),
 ('remuneraciones_mes','id'),('remuneraciones_mes','empresa_id'),('remuneraciones_mes','trabajador_id'),('remuneraciones_mes','datos_cifrados'),('remuneraciones_mes','actualizado'),('remuneraciones_mes','sello'),('remuneraciones_mes','version'),('remuneraciones_mes','periodo_hash'),
 ('sesiones','token_hash'),('sesiones','usuario_id'),('sesiones','creada'),('sesiones','vence'),
 ('sincronizaciones_sii','id'),('sincronizaciones_sii','empresa_id'),('sincronizaciones_sii','mandatario_avisado'),('sincronizaciones_sii','via'),('sincronizaciones_sii','estado'),('sincronizaciones_sii','ultimo_intento'),('sincronizaciones_sii','ultima_ok'),('sincronizaciones_sii','intentos_fallidos'),('sincronizaciones_sii','solicitada'),('sincronizaciones_sii','en_curso_desde'),('sincronizaciones_sii','creada'),('sincronizaciones_sii','actualizada'),('sincronizaciones_sii','mandatario_verificado'),('sincronizaciones_sii','sello'),('sincronizaciones_sii','version'),('sincronizaciones_sii','datos_cifrados'),('sincronizaciones_sii','mensaje_codigo'),('sincronizaciones_sii','en_curso_por'),('sincronizaciones_sii','job_lanzado'),
 ('trabajadores','id'),('trabajadores','empresa_id'),('trabajadores','rut_hash'),('trabajadores','datos_cifrados'),('trabajadores','activo'),('trabajadores','creado'),('trabajadores','sello'),('trabajadores','version'),
 ('usuarios','id'),('usuarios','email_hash'),('usuarios','datos_cifrados'),('usuarios','empresa_activa_id'),('usuarios','intentos_fallidos'),('usuarios','bloqueado_hasta'),('usuarios','creado'),('usuarios','telefono_hash'),('usuarios','sello'),('usuarios','version')),
real AS (SELECT table_name AS tabla, column_name AS columna FROM information_schema.columns WHERE table_schema = 'public' AND table_name <> 'alembic_version'),
sobra AS MATERIALIZED (SELECT r.tabla, r.columna, query_to_xml(format('SELECT count(*) FILTER (WHERE %1$I IS NOT NULL) AS n FROM public.%2$I', r.columna, r.tabla), false, true, '') AS x
 FROM real r WHERE NOT EXISTS (SELECT 1 FROM esperado e WHERE e.tabla = r.tabla AND e.columna = r.columna))
SELECT 'SOBRA ' || tabla || '.' || columna AS diferencia, (xpath('/row/n/text()', x))[1]::text AS valores FROM sobra
UNION ALL SELECT 'FALTA ' || e.tabla || '.' || e.columna, '' FROM esperado e WHERE NOT EXISTS (SELECT 1 FROM real r WHERE r.tabla = e.tabla AND r.columna = e.columna)
ORDER BY 1;
-- K3. Filas exactas de cada tabla. Informativo: anotar y comparar antes y después del corte (las mismas cantidades,
--     salvo sesiones = 0 después de «cifrado-total ejecutar», que las borra a propósito, y llaves_testigo = 1).
SELECT c.relname AS tabla, (xpath('/row/n/text()', query_to_xml(format('SELECT count(*) AS n FROM public.%I', c.relname), false, true, '')))[1]::text::bigint AS filas FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r' ORDER BY 1;
-- K4. Formato de cada columna cifrada, de huella y de sello (las descubre por su nombre, sin lista a mano).
--     Correcto (después de «limpiar» o en la 0015): fuera_de_formato = 0 y repetidos = 0 en TODAS las filas;
--     llaves = 1 en las de sobre con valor (2 solo durante una rotación de la llave de datos);
--     llaves_testigo.sobre con con_valor = 1. Cada unidad de fuera_de_formato es un valor legible o con otro formato.
--     En la 0014, documentos.contraparte_cifrada y usuarios.password_hash son columnas antiguas: van en K2, no aquí.
WITH col AS (
 SELECT c.table_name AS tabla, c.column_name AS columna,
  CASE
   WHEN (c.table_name, c.column_name) IN (('documentos', 'contraparte_cifrada'), ('usuarios', 'password_hash')) OR c.column_name ~ '_v1$' THEN NULL
   WHEN (c.table_name, c.column_name) = ('empresas', 'sii_clave_cifrada') THEN '2 clave SII: rsa1 (navegador) o kms1'
   WHEN (c.table_name, c.column_name) = ('empresas', 'sii_rut_cifrado') THEN '3 RUT SII: kms1'
   WHEN c.column_name ~ '_(cifrado|cifrada|cifrados)$' OR (c.table_name, c.column_name) = ('llaves_testigo', 'sobre') THEN '1 sobre v2'
   WHEN c.column_name ~ '_hash$' OR (c.table_name, c.column_name) = ('llaves_testigo', 'huella') THEN '4 huella de 64 hex'
   WHEN c.column_name = 'sello' THEN '5 sello de 22'
  END AS formato
 FROM information_schema.columns c WHERE c.table_schema = 'public'),
patron(formato, re) AS (VALUES
 ('1 sobre v2', '^v2\.[0-9a-f]{8}\.[A-Za-z0-9_-]{38,}$'),
 ('2 clave SII: rsa1 (navegador) o kms1', '^(rsa1\.[0-9A-Za-z]+\.([A-Za-z0-9+/]{128}){4}|kms1\.[A-Za-z0-9+/]{38,}={0,2})$'),
 ('3 RUT SII: kms1', '^kms1\.[A-Za-z0-9+/]{38,}={0,2}$'),
 ('4 huella de 64 hex', '^[0-9a-f]{64}$'),
 ('5 sello de 22', '^[A-Za-z0-9_-]{22}$')),
r AS MATERIALIZED (
 SELECT col.formato, col.tabla, col.columna, query_to_xml(format(
  'SELECT count(*) FILTER (WHERE length(%1$I::text) > 0) AS con_valor, '
  || 'count(*) FILTER (WHERE length(%1$I::text) > 0 AND %1$I::text !~ %2$L) AS fuera, '
  || 'count(%1$I) - count(DISTINCT %1$I) AS repetidos, '
  || 'count(DISTINCT split_part(%1$I::text, ''.'', 2)) FILTER (WHERE %1$I::text ~ ''^v2[.]'') AS llaves FROM public.%3$I',
  col.columna, p.re, col.tabla), false, true, '') AS x
 FROM col JOIN patron p ON p.formato = col.formato
 JOIN pg_class k ON k.relname = col.tabla AND k.relkind = 'r' AND k.relnamespace = 'public'::regnamespace)
SELECT formato, tabla, columna, (xpath('/row/con_valor/text()', x))[1]::text::bigint AS con_valor,
 (xpath('/row/fuera/text()', x))[1]::text::bigint AS fuera_de_formato,
 CASE WHEN columna IN ('sello') OR formato LIKE '1 %' THEN (xpath('/row/repetidos/text()', x))[1]::text::bigint END AS repetidos,
 CASE WHEN formato LIKE '1 %' THEN (xpath('/row/llaves/text()', x))[1]::text::bigint END AS llaves
FROM r ORDER BY 1, 2, 3;
-- K5. Protecciones puestas en la base (solo catálogo, sin nombres de cuentas). Correcto en la 0014: 5 disparadores
--     con estado=O (auditoria_sin_truncate, auditoria_solo_agregar, consentimientos_sin_truncate,
--     consentimientos_solo_agregar, lineas_cuadradas). En la 0015: los 4 primeros (lineas_cuadradas desaparece con su
--     tabla). 0 cuentas, aparte del dueño, que modifican auditoria, consentimientos o parametros_mensuales; 1 dueño de
--     las tablas; restricciones de formato: 49 en la 0014 (10 sin validar, a propósito: admiten lo antiguo hasta
--     limpiar) y 40 en la 0015, todas validadas. Cuentas que entran: las que muestra «gcloud sql users list» (en
--     producción 3, o 4 si se creó kickoffiva-sii).
SELECT 'disparador ' || t.tgname || ' en ' || c.relname AS control, 'estado=' || t.tgenabled::text AS valor FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid WHERE NOT t.tgisinternal
UNION ALL SELECT 'cuentas, aparte del dueño, que pueden modificar o borrar ' || c.relname, (count(*) FILTER (WHERE x.privilege_type IN ('UPDATE', 'DELETE', 'TRUNCATE') AND x.grantee <> c.relowner))::text FROM pg_class c LEFT JOIN LATERAL aclexplode(c.relacl) x ON true WHERE c.relnamespace = 'public'::regnamespace AND c.relname IN ('auditoria', 'consentimientos', 'parametros_mensuales') GROUP BY c.relname
UNION ALL SELECT 'dueños distintos de las tablas', count(DISTINCT relowner)::text FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind = 'r'
UNION ALL SELECT 'restricciones de formato (ck_...)', count(*)::text FROM pg_constraint WHERE contype = 'c' AND connamespace = 'public'::regnamespace AND conname LIKE 'ck\_%'
UNION ALL SELECT 'restricciones sin validar', count(*)::text FROM pg_constraint WHERE contype = 'c' AND connamespace = 'public'::regnamespace AND NOT convalidated
UNION ALL SELECT 'cuentas que pueden entrar a la base, sin las internas de Google', count(*)::text FROM pg_roles WHERE rolcanlogin AND rolname NOT LIKE 'cloudsql%' AND rolname NOT LIKE 'pg\_%' ORDER BY 1;
-- K6. Procedencia de los documentos y estado de la conexión con el SII (solo cantidades). Regla del dueño («el cliente
--     no sube nada»): después del corte no deben aparecer documentos NUEVOS con origen rcv_csv. Los antiguos (subidos
--     antes del corte con la imagen v6) se conservan: anota la cifra antes y después; no debe subir. En la 0007 esta
--     consulta da ERROR (la tabla sincronizaciones_sii no existe todavía): es normal.
SELECT 'documentos con origen ' || origen AS que, count(*)::text AS cantidad FROM documentos GROUP BY origen
UNION ALL SELECT 'empresas con clave del SII guardada', count(*)::text FROM empresas WHERE sii_clave_cifrada IS NOT NULL
UNION ALL SELECT 'empresas cuya conexión con el SII funcionó alguna vez', count(*)::text FROM sincronizaciones_sii WHERE ultima_ok IS NOT NULL
UNION ALL SELECT 'empresas que avisaron Mandatario Digital', count(*)::text FROM sincronizaciones_sii WHERE mandatario_avisado IS NOT NULL
UNION ALL SELECT 'eventos de auditoría: cargas rechazadas', count(*)::text FROM auditoria WHERE evento = 'carga_rechazada'
ORDER BY 1;
