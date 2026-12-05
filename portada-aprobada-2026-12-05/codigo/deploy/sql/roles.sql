-- Ejecutar UNA vez como usuario "postgres" en Cloud SQL Studio, conectado a la base kickoffiva,
-- DESPUÉS de crear los usuarios IAM (deploy/GOOGLE-CLOUD.md, paso 3) y ANTES de correr las migraciones (paso 7).
-- Reemplazar kickoffiva-prod por el ID real del proyecto (en Cloud Shell lo hace el sed del paso 0).
-- Se puede ejecutar de nuevo sin daño.

-- 1. Esquema: nadie crea objetos salvo el migrador, que es dueño de las tablas (las crea él con Alembic).
--    El migrador recibe CREATE con opción de traspaso para que las migraciones puedan dar a la app
--    USAGE sobre el esquema y permisos tabla por tabla.
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO "kickoffiva-migrador@kickoffiva-prod.iam" WITH GRANT OPTION;
GRANT USAGE ON SCHEMA public TO "kickoffiva-app@kickoffiva-prod.iam";

-- 2. La app: sin DDL y sin ver tablas que una migración no le haya dado explícitamente. Los permisos de cada
--    tabla los dan las migraciones (0002: firmas, contactos, conversaciones, auditoría y consentimientos;
--    0003: usuarios, sesiones, empresas, documentos; 0004: contabilidad; 0005: trabajadores, remuneraciones_mes,
--    remu_empresas y solo lectura de parametros_mensuales; 0006: diagnosticos_prescripcion; 0007:
--    causas_prescripcion; 0008: sincronizaciones_sii; 0010: codigos_acceso; 0012: feedback_chat; 0014:
--    llaves_testigo, solo SELECT, INSERT y UPDATE; 0016, base de datos 2.0: rcv_documentos_estado, rcv_resumenes,
--    f29_declaraciones, giros_sii, anotaciones_sii, cumplimiento_sii, contribuyentes_sii y
--    empresas_autorizadas_sii, SELECT, INSERT, UPDATE y DELETE para la app y para SII_DB_ROL). Aquí no se agrega
--    ningún permiso por tabla: así una tabla nueva queda cerrada hasta que su migración la abra.
--    Auditoría y consentimientos: solo INSERT y SELECT, más un trigger que rechaza UPDATE y DELETE y, desde la
--    0014, otro que rechaza TRUNCATE.
--
--    Con esos permisos, y sin ninguno más, corre el traspaso de los datos existentes al formato de sobres
--    («python -m app.admin cifrado-total ejecutar | verificar | limpiar | revertir», trabajo kickoffiva-cifrar):
--    usa la cuenta de la app porque es la única que tiene las llaves. El migrador no participa.
--
--    Lo que la cuenta de la app NO puede, a propósito, por no ser dueña de las tablas:
--    - ANALYZE y VACUUM: en PostgreSQL 16 solo los ejecuta el dueño de la tabla (a los demás les responde con un
--      aviso y se salta la tabla, sin error). Por eso rehacer las estadísticas y reescribir las tablas después del
--      traspaso lo hace el migrador: «python -m app.admin compactar [--solo-analizar]».
--    - Borrar la fila de llaves_testigo: si se revierte el traspaso y se quiere volver a la migración 0013, la
--      borra el migrador (DELETE FROM llaves_testigo) antes del «downgrade».
--    La cuenta del trabajo del SII (si existe, variable SII_DB_ROL) recibe sus permisos en la 0008, en la 0014 y en
--    la 0016 (las 8 tablas de la base de datos 2.0).

-- 3. Límites para que una consulta abusiva no tumbe la base. La app los aplica también al conectarse
--    (app/db.py, parametros_inicio). En PostgreSQL 16 Cloud SQL puede rechazar ALTER ROLE sobre usuarios IAM
--    ("permission denied to alter role"): si pasa, seguir; los límites igual quedan puestos por la app.
--    El traspaso trabaja por lotes de 500 filas y cabe en estos límites; sus dos consultas de sumas por empresa
--    («verificar») recorren documentos y lineas_asiento completas: si la base es grande, el trabajo
--    kickoffiva-cifrar puede subir su propio límite con la variable DB_TIMEOUT_CONSULTA_MS (lo que la app manda al
--    conectarse vale sobre lo fijado aquí para el rol).
ALTER ROLE "kickoffiva-app@kickoffiva-prod.iam" SET statement_timeout = '15s';
ALTER ROLE "kickoffiva-app@kickoffiva-prod.iam" SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE "kickoffiva-app@kickoffiva-prod.iam" SET lock_timeout = '5s';
ALTER ROLE "kickoffiva-app@kickoffiva-prod.iam" CONNECTION LIMIT 120;  -- 10 instancias x 2 procesos x 5 conexiones = 100, con margen

-- 4. pgAudit: registra en Cloud Logging cambios de esquema y de permisos (requiere la marca cloudsql.enable_pgaudit).
CREATE EXTENSION IF NOT EXISTS pgaudit;
ALTER ROLE "kickoffiva-migrador@kickoffiva-prod.iam" SET pgaudit.log = 'ddl, role';

-- 5. Comprobación: debe mostrar USAGE para la app y USAGE+CREATE (con *) para el migrador.
SELECT r.rolname,
       has_schema_privilege(r.rolname, 'public', 'USAGE')  AS usage,
       has_schema_privilege(r.rolname, 'public', 'CREATE') AS create
FROM pg_roles r WHERE r.rolname LIKE 'kickoffiva-%';

-- 6. Después de esto, cambiar la clave de "postgres" por una larga y aleatoria, guardarla en Secret Manager
--    (secreto POSTGRES_BREAKGLASS) y no usarla salvo emergencia. Cada acceso queda en los logs.

-- Para deshacer (solo si se va a borrar la base):
--   REVOKE ALL ON SCHEMA public FROM "kickoffiva-app@kickoffiva-prod.iam", "kickoffiva-migrador@kickoffiva-prod.iam";
--   ALTER ROLE "kickoffiva-app@kickoffiva-prod.iam" RESET ALL;
