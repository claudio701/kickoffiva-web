Revisión estática, sin modificar archivos ni abrir los archivos o directorios excluidos. Hallazgos ordenados por severidad:

1. **Crítica — Escalada a abogado mediante un correo sin verificar.**  
   **Archivo:** `app/rutas/abogado.py:35`, `app/rutas/miva.py:143` y `:279`.  
   **Problema:** el rol depende del correo declarado durante el registro, sin comprobar su titularidad.  
   **Escenario:** si un correo autorizado todavía no tiene cuenta, un atacante lo registra con su contraseña —o con su propio teléfono— y accede a las causas, datos personales y acciones de abogado.  
   **Corrección:** asignar el rol explícitamente mediante administración o invitaciones verificadas; no conceder privilegios por un correo autodeclarado.

2. **Crítica — El mandatario compartido permite consultar empresas ajenas.**  
   **Archivo:** `app/rutas/miva.py:106`, `:495`; `app/miva/sincronizar_sii.py:95`.  
   **Problema:** cualquier cuenta puede registrar un RUT válido y afirmar que otorgó mandato. El Job utiliza después las credenciales generales de Kickoff. No existe una autorización entre ese RUT y la cuenta solicitante.  
   **Escenario:** un atacante registra el RUT público de un cliente que ya autorizó al mandatario. Cuando el conector admite esa vía, descarga sus compras, ventas y situación tributaria en la cuenta del atacante.  
   **Corrección:** verificar y registrar la relación cuenta–empresa antes de permitir consultas con el mandatario. La autorización del SII al profesional no acredita la autorización del usuario de la aplicación.

3. **Alta — La migración 0010 puede borrar datos relacionados en SQLite.**  
   **Archivo:** `migrations/versions/0010_acceso_telefono.py:18`; `app/db.py:68`; `migrations/env.py:13`.  
   **Problema:** modificar la nulabilidad mediante `batch_alter_table` recrea `usuarios`. Con las claves foráneas activadas, eliminar la tabla original ejecuta los `ON DELETE CASCADE`.  
   **Escenario:** migrar una base SQLite existente puede borrar sesiones, empresas y diagnósticos dependientes; volver a insertar los usuarios no recupera sus hijos. Otras dependencias pueden hacer fallar la migración.  
   **Corrección:** preparar una migración SQLite que gestione las FK fuera de la transacción y preserve las dependencias; comprobar integridad y cantidades antes y después sobre una copia representativa.

4. **Alta — Un teléfono no verificado se convierte en credencial de acceso.**  
   **Archivo:** `app/rutas/miva.py:41`, `:147` y `:186`.  
   **Problema:** `_vincular_celular` habilita el login por teléfono a partir del número escrito en el registro o guardado antiguamente, sin OTP previo.  
   **Escenario:** un cliente escribe por error el teléfono de otra persona. Esa persona solicita un código para su propio número y entra en la cuenta del cliente. También permite reservar teléfonos ajenos antes de que sus titulares se registren.  
   **Corrección:** mantener separados el teléfono de contacto y el teléfono verificado; vincular la credencial únicamente tras verificar un código desde la sesión correspondiente.

5. **Alta — Los códigos y sus límites no son atómicos.**  
   **Archivo:** `app/miva/acceso_celular.py:90`, `:116` y `:138`.  
   **Problema:** envío, contador de intentos, consumo del código y canje del pase usan lectura seguida de escritura sin bloqueo ni actualización condicional.  
   **Escenario:** solicitudes simultáneas leen el mismo contador y superan los cinco intentos; dos verificaciones del mismo código pueden producir sesiones o pases distintos. En paralelo también se puede superar el límite de envíos.  
   **Corrección:** serializar las operaciones por teléfono mediante una fila bloqueable; consumir códigos y pases con actualizaciones condicionales atómicas y verificar las filas afectadas.

6. **Alta — La sincronización puede sustituir un libro completo por datos parciales.**  
   **Archivo:** `app/miva/conector_sii.py:153`, `:165` y `:190`; `app/miva/carga.py:34`.  
   **Problema:** un HTTP 404 o una respuesta con estructura inesperada se interpreta como una lista vacía. Si otros tipos de documentos sí responden, se genera un CSV parcial que reemplaza todo el libro.  
   **Escenario:** falla únicamente la consulta de notas de crédito; las facturas se descargan correctamente y se eliminan las notas previamente cargadas, alterando IVA y contabilidad.  
   **Corrección:** distinguir explícitamente “sin documentos” de error de contrato o consulta fallida. Validar todas las respuestas y la completitud antes de reemplazar el libro.

7. **Alta — El bloqueo SII vence sin renovar ni identificar al propietario.**  
   **Archivo:** `app/miva/sincronizar_sii.py:42`, `:124` y `:241`.  
   **Problema:** después de treinta minutos otro Job puede tomar la empresa aunque el primero siga trabajando. Ambos pueden escribir, y cualquiera libera el bloqueo del otro.  
   **Escenario:** una descarga inicial lenta supera treinta minutos; el siguiente Job empieza a reemplazar los mismos documentos mientras el anterior continúa.  
   **Corrección:** usar un identificador de ejecución, renovar la concesión y exigir ese identificador para escribir resultados y liberar el bloqueo.

8. **Media — Una ejecución antigua puede borrar solicitudes y estados nuevos.**  
   **Archivo:** `app/miva/sincronizar_sii.py:195`, `:251` y `:259`; `app/rutas/miva.py:432`.  
   **Problema:** el Job guarda resultados sin comprobar si cambiaron las credenciales o la solicitud desde que comenzó.  
   **Escenario:** el usuario guarda una clave nueva mientras corre una descarga con la anterior. El Job antiguo termina con `clave_invalida`, borra `solicitada` y deja sin procesar la clave nueva.  
   **Corrección:** versionar la configuración y cada solicitud; confirmar resultados y retirar de la cola únicamente la versión procesada.

9. **Media — “Actualizar ahora” puede lanzar Jobs sin límite.**  
   **Archivo:** `app/rutas/miva.py:487`, `:516`; `app/miva/disparar.py:45`.  
   **Problema:** estos endpoints no tienen límite ni deduplicación antes de solicitar una ejecución de Cloud Run. El bloqueo ocurre dentro del Job, después de lanzarlo.  
   **Escenario:** una cuenta autenticada repite la petición y genera ejecuciones, consumo y posible agotamiento de cuotas aunque casi todas abandonen por bloqueo.  
   **Corrección:** deduplicar y limitar por empresa/cuenta antes de lanzar; encolar una sola solicitud pendiente.

10. **Media — Códigos anteriores vuelven a ser aceptables.**  
    **Archivo:** `app/miva/acceso_celular.py:97` y `:116`.  
    **Problema:** pedir otro código no invalida los anteriores; verificar busca el último código **no usado**.  
    **Escenario:** se emiten A y B; el usuario consume B. Mientras A siga vigente, vuelve a ser seleccionable y permite otro acceso.  
    **Corrección:** invalidar los códigos anteriores al emitir uno nuevo y consumir todos los desafíos previos al verificar correctamente.

11. **Media — El pase de registro se pierde antes de completar el registro.**  
    **Archivo:** `app/rutas/miva.py:269` y `:277`; `app/miva/acceso_celular.py:137`.  
    **Problema:** el pase se consume en una transacción independiente antes de comprobar duplicados y crear la cuenta.  
    **Escenario:** el correo ya existe; el servidor devuelve 409. El usuario corrige el correo, pero su pase ya no sirve y debe repetir el OTP, sujeto al límite de envíos.  
    **Corrección:** validar, consumir el pase y crear usuario y empresa dentro de una única transacción.

12. **Media — El downgrade 0010 no admite las cuentas nuevas sin correo.**  
    **Archivo:** `migrations/versions/0010_acceso_telefono.py:49`.  
    **Problema:** elimina la identidad telefónica y restablece `email_hash NOT NULL` sin tratar los usuarios cuyo correo es nulo.  
    **Escenario:** tras registrar usuarios solo con teléfono, el rollback falla; eliminar esos usuarios manualmente para continuarlo sacrificaría sus datos relacionados.  
    **Corrección:** incorporar una comprobación previa explícita y una estrategia de reversión que conserve cuentas y datos. No borrar usuarios ni inventar correos para satisfacer la restricción.

13. **Media — El motivo del feedback puede almacenar datos personales en claro.**  
    **Archivo:** `app/rutas/kiko.py:82` y `:108`; `app/modelos.py:94`.  
    **Problema:** eliminar correos y números largos no anonimiza texto libre. Nombres, direcciones y antecedentes sensibles permanecen sin cifrar.  
    **Escenario:** “Soy Ana Pérez, vivo en Los Olmos y tengo una enfermedad…” queda almacenado y aparece en el resumen administrativo pese a la afirmación de que el feedback no guarda datos personales.  
    **Corrección:** usar motivos enumerados; si se necesita texto libre, cifrarlo, limitar su conservación y describir correctamente su tratamiento.

14. **Media — Los votos no corresponden a respuestas reales y son falsificables.**  
    **Archivo:** `app/rutas/kiko.py:103`; `static/js/kiko-widget.js:179`.  
    **Problema:** `respuesta_id` identifica el orden de los votos, no una respuesta del chat. El cliente elige libremente la sesión y puede votar sin haber conversado.  
    **Escenario:** un script cambia `sesion` en cada petición y elude el máximo de cincuenta votos; los resultados no permiten saber qué respuesta fue útil. Peticiones concurrentes pueden generar identificadores repetidos.  
    **Corrección:** emitir identificadores verificables para cada respuesta, aceptar un voto por respuesta y aplicar una restricción única y límites compartidos entre instancias.

15. **Media — Inyección de fórmulas por columnas del CSV sin proteger.**  
    **Archivo:** `app/miva/rcv.py:120`; `app/miva/cierre.py:106`.  
    **Problema:** se protege `razon_social`, pero `folio` y RUT también provienen del archivo importado y se exportan sin neutralización.  
    **Escenario:** un CSV manipulado contiene `=1+1` como folio; al descargar el libro y abrirlo en una hoja de cálculo, se interpreta como fórmula.  
    **Corrección:** validar folios y RUT según su formato y neutralizar todas las columnas textuales al exportar.

16. **Media — Se promete un importe definitivo que el cálculo no puede garantizar.**  
    **Archivo:** `templates/mi-iva.html:15`; `kiko/respaldo.py:147` y `:214`; `app/miva/cierre.py:90`.  
    **Problema:** “el 28 te decimos cuánto vas a pagar” presenta como definitivo un cálculo referencial sobre documentos disponibles. Además, el conector predeterminado no descarga datos (`app/miva/conector_sii.py:340`).  
    **Escenario:** llegan documentos después del día 28, falta información o la conexión sigue pendiente; el usuario organiza su caja con un importe incompleto.  
    **Corrección:** decir “proyección con los documentos disponibles”, mostrar fecha y cobertura de la sincronización y condicionar la promesa automática a una conexión operativa.