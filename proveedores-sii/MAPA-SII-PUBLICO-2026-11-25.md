# El SII por dentro: mapa de www.sii.cl

**Fecha:** 25-11-2026. **Método:** navegación de solo lectura por www.sii.cl. Las secciones 1 a 3 se hicieron sin iniciar sesión. La sección 4 se hizo con una sesión que inició el dueño: Claude no ingresó ninguna clave, no cambió nada y este documento guarda solo la estructura de las pantallas, sin datos de la empresa.

## 1. Lo que importa para KickoffIVA

| Tema | Lo que muestra el SII | Qué significa para KickoffIVA |
| --- | --- | --- |
| Mandatario Digital | Es un servicio oficial, en el primer grupo del menú: "Clave tributaria, mandatario digital y representantes electrónicos". Tiene "Ingresar a representar" y "Administración y gestión de mandatos". | Es el canal formal para actuar por un cliente sin conocer su clave. Hoy la decisión es usar la clave del cliente con verificación por SMS; conviene tenerlo presente como alternativa. |
| Tipos de mandato | Dos: **General** (todos los trámites digitales disponibles al crear el mandato, y puede designar mandatarios específicos) y **Específico** (solo los trámites asignados). El mandatario debe aceptar la designación para que quede activo. | Un mandato específico calza con "solo leer compras, ventas y el F29". |
| Vigencia del mandato | Máximo 12 meses por defecto. Se puede fijar otra fecha al designar. Los que vencen en seis meses o menos se pueden renovar por períodos iguales. Si vence, el mandatario ya no puede actuar. | Si algún día se usa, la base tiene que guardar la fecha de vencimiento de cada mandato y avisar antes. |
| Quién puede designar | Personas naturales (con Clave Única o Clave Tributaria), personas jurídicas y entidades sin personalidad jurídica (con Clave Tributaria, vigencia acreditada y representantes legales informados en el SII). | Las pymes que son sociedades necesitan tener sus representantes al día en el SII. |
| Accesos automatizados | Nota técnica del SII, "Recomendaciones de uso, Integración de Proveedores de Software": sus herramientas de monitoreo (WAAP, reCaptcha y otras) tratan los accesos automatizados como posible riesgo y aplican medidas automáticas. Pide cerrar la sesión web. Los servicios de negocio tienen una tasa de **1 transacción por segundo**; pasarla puede causar errores o bloqueo de la dirección IP. Hay un **límite de sesiones simultáneas por cada RUT autenticado**, que es dinámico. | Es el techo real de velocidad. Leer a diario a decenas de miles de empresas exige repartir las lecturas en el día, usar varias direcciones IP y no abrir varias sesiones a la vez con el mismo RUT. |
| Giros | "Consultar y pagar giros" está en Impuestos mensuales, y "Pago de Giros" en Infracciones. | Existen en el portal, pero ningún proveedor de datos los entrega (ver `PROVEEDORES-SII-2026-11-22.md`). Hay que pedírselos al cliente. |
| F29 | "Consulta Integral F29", "Consultar estado de declaración" y "Verificar declaración por terceros". | La consulta integral es la que usa API Gateway para saber si un período está declarado y con qué observaciones. |
| Recursos | "Presentación de reposición administrativa voluntaria (RAV) y Recurso Jerárquico" y "Presentación de revisión de actuación fiscalizadora (RAF)", en Peticiones administrativas. | Son los trámites que usa el equipo en los servicios de rebaja de multa y levantamiento de anotación. |

## 2. El mapa completo de "Servicios online"

Son 19 grupos. En negrita, los que toca KickoffIVA.

1. **Clave tributaria, mandatario digital y representantes electrónicos**: Clave tributaria · Mandatario Digital · Representantes electrónicos.
2. RUT, Inicio de Actividades e Inscripción en Registros: inscripción y RUT · e-RUT · inicio de actividades · inscripción en registros.
3. Actualización de información: datos de identificación · activos del empresario individual · domicilio · giro o actividad · sucursales · correo y teléfono · reorganizaciones · asociaciones culturales · certificados.
4. **Peticiones administrativas y otras solicitudes**: peticiones · consultas de interpretación · **RAV y Recurso Jerárquico** · regímenes tributarios · aviso de venta de vehículos · liquidación concursal · extinción de representación o mandato · consultas del art. 26 bis · contabilidad computacional · pérdida de cédula · certificados para el extranjero · **RAF**.
5. Autorización de documentos tributarios: solicitar autorización · consultar certificados emitidos.
6. **Factura electrónica**: conozca la factura electrónica · sistema gratuito del SII · sistema de mercado · **Registro de Compras y Ventas** · registro de guía de despacho · consultas de DTE · **verificación de actividad para emitir facturas** · **registro de aceptación o reclamo de un DTE** · consulta de contribuyentes · publicación de facturas · **folios electrónicos y timbraje**.
7. Boleta de ventas y servicios electrónica: sistema del SII · boleta de mercado · validez y contenido de una boleta · modelo de emisión · nota de crédito electrónica.
8. Boletas de honorarios electrónicas: emisor · boleta de terceros · cotizaciones previsionales · directores de S.A.
9. Libros contables electrónicos: inscripción · envío de documentos.
10. **Impuestos mensuales**: **Declaración mensual (F29)** · F50 · **Registro de compras y ventas** · asistente para cálculos · **Consulta y seguimiento (F29 y F50)** · **Consultar y pagar giros** · **Solicitud de devoluciones** · timbres y estampillas · otras aplicaciones y nóminas · reembolso del remanente de crédito fiscal IVA.
11. Declaraciones juradas: de IVA · de Renta · de timbres · de bienes raíces · inversiones en el extranjero · extraordinaria de bienes y rentas.
12. Declaración de renta: F22 · pago diferido · rectificar · consulta y seguimiento · información para empresas · asistentes · escritorio contable · otros.
13. **Infracciones, pago de giros y condonaciones**: Infracciones (consultar estado de denuncia) · **Pago de Giros**.
14. Término de giro: declarar · consultar · certificados antiguos · cese o continuidad.
15. **Situación tributaria**: consultar timbraje · **consultar y revisar situación tributaria** (de terceros, de proveedores) · **carpeta tributaria electrónica** · nóminas.
16. Herencias y Donaciones.
17. Avalúos y contribuciones de bienes raíces.
18. Tasación fiscal de vehículos.
19. Impuesto a aviones, helicópteros, yates y vehículos de alto valor.

## 3. Direcciones revisadas

- Mapa de servicios: https://www.sii.cl/servicios_online/
- Mandatario Digital: https://www.sii.cl/servicios_online/1943-4661.html
- Preguntas frecuentes del Mandatario Digital: https://www.sii.cl/preguntas_frecuentes/clave_secr_repr_electr/arbol_faqs_clave_repr_electronicos_2538.htm (respuestas 001.100.8812, 8814 y 8819, actualizadas el 30-04-2025)
- Consulta y seguimiento del F29: https://www.sii.cl/servicios_online/1042-3266.html
- Situación tributaria: https://www.sii.cl/servicios_online/1047-1690.html
- Infracciones: https://www.sii.cl/servicios_online/1045-3212.html
- Nota técnica sobre accesos automatizados: https://www.sii.cl/sobre_el_sii/1941-4655.htm

## 4. Lo que se ve con sesión iniciada

Revisado el 25-11-2026 con una sesión que inició el dueño. Fue solo lectura: no se declaró, aceptó, reclamó ni cambió nada. Aquí va la estructura (secciones, pestañas y columnas), sin el nombre, el RUT ni las cifras de la empresa.

### Mi SII

- **Cabecera:** nombre o razón social, RUT, correo para notificaciones, correo, teléfono móvil, domicilio, comuna y régimen tributario. Muestra la fecha y hora de la última visita.
- **Menú:** Inicio · Mis alertas · Datos tributarios · Mis solicitudes · SII te informa · Trámites en línea.
- **Accesos directos:** Alertas (con su cantidad), Registro de Compras y Ventas, Declarar IVA (F29), Emitir factura electrónica, Expediente electrónico, Bienes raíces.
- **Alertas**, en cinco pestañas:
  - Reporte de transferencias bancarias.
  - Mensajes informativos.
  - Notificaciones.
  - **Anotaciones vigentes**, en una tabla con estas columnas: Anotación (código) · Cantidad · Fecha de activación · Descripción y efectos · Acción requerida. Se pueden imprimir. Ejemplos de códigos: 4111 (incumplimientos o inconsistencias, pide presentarse) y 4310 (no presentó la declaración de IVA, F29).
  - Revisiones a distancia.
- **Mis solicitudes:** Usos y cambios de clave tributaria (con un **historial de cambios de clave** y un **historial de autenticaciones**) · Solicitudes en proceso · Historial de solicitudes.
- **Datos tributarios:**
  - Perfil general: datos del contribuyente (fecha de constitución, inicio de actividades, categoría, tipo y subtipo, segmento, régimen, glosa) · actividades económicas (Actividad · Código · Categoría tributaria · Afecta IVA · A partir de) · sucursales (Código · Tipo de dirección · Dirección) · características tributarias · apoderados de grupos empresariales.
  - Operación y cumplimiento: documentos tributarios autorizados (Tipo · Autorizado hasta el Nº · Fecha de autorización) · **estado de cumplimiento de las obligaciones tributarias** (Requisitos · Ayudas · Estado, con históricos por período) · aviso de si el pago en línea del F29 está habilitado hasta el día 20.
  - Estructura legal y societaria: representantes legales (Forma de actuación · Nombre · RUT · Fecha de inicio · Fecha de término) · socios y capital (capital enterado, por enterar, % de capital, % de utilidades, fechas) · sociedades a las que pertenece.
- **SII te informa:** oficina para trámites presenciales · cartas y correos informativos · visitas del SII a los locales · solicitudes por ley de transparencia.

### Registro de Compras y Ventas

- **Entrada:** RUT de la empresa, mes y año (desde 2017) y el botón Consultar.
- **Pestañas:** Compra · Venta · Documentos Observados · Descargas Diferidas.
- **En compras, cuatro estados:** Registro · Pendientes · No Incluir · Reclamados.
- **Resumen por tipo de documento**, con estas columnas: Tipo Documento · Total Documentos · Monto Exento · Monto Neto · IVA Recuperable · IVA Uso Común · IVA No Recuperable · Monto Total.
- **Acciones que existen y no se tocaron:** Cambiar Factor (el factor de proporcionalidad) · Descargar Resúmenes · Descargar Detalles · Agregar documento no electrónico recibido · Carga masiva de complementos.

### Consulta Integral de Fiscalización (F29)

- Una grilla por formulario con los **períodos tributarios mensuales por año** (se vieron de 2020 a 2026) y la cantidad de declaraciones de cada año. Al elegir un año se despliegan sus meses.
- Marca con asterisco los períodos con más de una declaración vigente.
- Botones: Información Disponible · Declaraciones Juradas · Buscar Formulario.
- Para períodos anteriores a enero de 2007 remite a otra consulta.

### Consulta y pago de giros

- Se busca por **año** (desde 1983), **período** (mes) o **folio**. Botones: Volver · Limpiar Formulario · Consultar. No se hizo ninguna consulta.

### Qué significa para KickoffIVA

1. **Las anotaciones se pueden mostrar tal como el SII las entrega:** código, fecha, descripción y acción requerida. Es la misma estructura que entrega API Gateway.
2. **El cliente ve en Mi SII el historial de ingresos con su clave.** Cada lectura que se haga con su clave puede quedar a la vista ahí. Hay que avisarle antes, en la pantalla donde guarda la clave.
3. **El SII ya calcula un "estado de cumplimiento" con históricos.** Mi IVA puede mostrarlo en simple; no hace falta inventar un semáforo propio desde cero.
4. **El resumen del mes ya separa el IVA** en recuperable, de uso común y no recuperable. La base tiene que guardar esas tres columnas por separado, además del factor de proporcionalidad.
5. **Compras tiene cuatro estados** y solo "Registro" cuenta para el crédito del mes. Pendientes y Reclamados cambian con los días: por eso el número del día 28 puede moverse hasta el cierre.
6. **Los giros se consultan por año, mes o folio**, uno a uno. No hay una lista única de "todo lo que debo", lo que explica por qué ningún proveedor los entrega.

## 5. Lo que falta ver

- El detalle de un documento del registro de compras y ventas (las cerca de 65 columnas que describe API Gateway).
- El desglose mes a mes de la Consulta Integral del F29 y sus observaciones.
- La plataforma de Mandatarios Digitales por dentro: qué trámites se pueden asignar en un mandato específico.
