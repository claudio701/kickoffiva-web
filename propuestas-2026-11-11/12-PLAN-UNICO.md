# Plan único — una sola página para kickoffiva.cl (11 nov 2026)

Resume las 11 propuestas de esta carpeta. Nada de esto está aplicado todavía.

## Antes de tocar nada (bloquea todo lo demás)
1. **Definir cuál versión manda.** Lo publicado en kickoffiva.cl dice "con los pantalones abajo" y tiene 5 accesos rápidos. La carpeta `kickoffiva-gcp` dice "Tu IVA listo el día 28" y tiene 3. No son el mismo código.
2. **Un solo lugar para el código.** No hay control de versiones y hay al menos 6 copias que ya difieren entre sí. Crear un repositorio privado con `kickoffiva-gcp` como única fuente y dejar las demás como archivo.
3. **Respaldar las llaves de cifrado.** Están en un archivo del computador, sin respaldo conocido. Si se pierden, los datos cifrados no se recuperan.

## La página (sobre la base publicada, mismos colores, todo derecho)
Orden de secciones:
1. Titular: "Tu IVA listo el día 28. Y nunca más solo frente al SII." + un solo botón principal.
2. Campaña: "Juntemos 50.000 firmas: nunca más solo frente al SII". Con el contador en cero, mostrar "0 de 50.000 · Sé la primera persona en firmar" (sin "Hoy +0").
3. Accesos rápidos (sin repetir destinos: hoy tres llevan al mismo registro).
4. Diagnóstico gratis.
5. Calculadora de multas.
6. Cómo funciona.
7. Precios, con la garantía adentro.
8. Tu clave del SII.
9. Quiénes están detrás (Kidzalito una sola vez).
10. Historias reales de pymes de regiones — oculta hasta tener videos o fotos con autorización firmada.
11. Preguntas frecuentes y cierre.

Arreglos de usabilidad (detalle con archivo y línea en `10-usabilidad.md`):
- Encabezado del celular en una fila de 64 px.
- Titular más chico en celular para que el botón suba unos 200 px.
- Quitar todas las rotaciones (2 elementos, 1 animación, giro del avatar).
- Avatar de Kidzalito sin flotar sobre el texto en celular.
- Borde de foco visible sobre fondos verdes; botones de al menos 44 px.

## Textos que hay que respaldar o cambiar antes de publicar
| Texto actual | Problema | Qué hacer |
|---|---|---|
| "+8 años · +5.000 empresas asesoradas" | Sin respaldo en los archivos | Acreditar o sacar |
| "Como se vio en Diario Financiero / El Mercurio" | Sin enlaces a las notas | Sacar hasta tener los enlaces |
| "Ahora el pueblo tendrá voz. Y será escuchado" | Promete un resultado | "Juntemos las 50.000 firmas" |
| "Llevaremos la voz al SII, Hacienda y Congreso" | Sin destinatario ni fecha | Definir a quién y cuándo, o suavizar |
| "Cada mes tomamos 5 casos gratis" | Compromiso sin respaldo visible | Confirmar que se cumple y con qué criterio |
| Kidzalito "cofundador de 7 años" | Imagen de un menor | Autorización escrita del apoderado, o dejarlo como personaje |
| Clave del SII: "se cifra en el navegador" vs "AES-256 y la recibe un proveedor" | Las dos páginas se contradicen | Mirar el código y dejar una sola versión cierta |
| 1.207.333 empresas (página de firma) | Difiere del SII 2025: 1.287.363 mipymes | Usar una fuente y citarla |
| Cita del art. 19 N° 2 de la Constitución | Posible error de transcripción | Verificar con abogado |

## Base de datos
- Bien: firmas, usuarios y datos del SII en PostgreSQL de Google; índice único por RUT; datos personales cifrados; sin secretos reales en el código; contador lee la base real.
- Riesgos: (1) sin control de versiones y 6 copias; (2) llaves de cifrado sin respaldo; (3) dos bases de firmas (Google y Cloudflare) que calculan la huella del RUT distinto, sin traspaso; (4) respaldos automáticos escritos pero no confirmados ni probados; (5) si la base falla, el contador muestra 0 sin avisar.
- Despliegue según los archivos: Cloudflare recibe www.kickoffiva.cl y lo reenvía a Google Cloud Run. No confirmado en vivo.

## Marketing (después de la página)
- Medición: registrar 9 acciones y el origen de cada firma. Hoy solo se registra la visita.
- Seguimiento: 5 correos en 30 días; casilla de consentimiento propia, sin premarcar. Para WhatsApp hay que pedir teléfono.
- Redes: 3 videos verticales por semana + 1 largo de YouTube, unas 3 horas semanales, reutilizando la carpeta `redes`.
- Videos: los 5 primeros con celular; autorización de imagen firmada.
- Regiones: partir por Maule y Biobío (180.119 mipymes), luego Valparaíso y O'Higgins, luego Metropolitana, Los Lagos y La Araucanía.
- Meta a 90 días: 1.000 firmas confirmadas. El 10% (≈128.700) es una meta de años, no de 90 días.
- Vacío repetido en tres propuestas: no existe un plan mensual barato para la micro, que no puede pagar $500.000 al mes.

## Agregado por el dueño (11 nov, después de las propuestas)
- **Servicios que faltan en la página:** litigación, recursos humanos, Previred (cotizaciones) y levantamiento de deuda de Tesorería. Falta definir alcance y precio de cada uno antes de publicarlos.
- **Kidzalito es un asesor agente (personaje), y le falta movimiento.** Se mantiene animado. Se quita solo lo inclinado del diseño (stickers y textos rotados), no la animación del personaje. En celular no debe tapar el texto.
- **Base de datos:** el dueño considera mala una versión anterior. Lo revisado aquí fue solo lectura del código de `kickoffiva-gcp`; no se ha probado contra la base real.

## Decisiones del dueño
1. ¿Cuál versión manda: la publicada o la de la carpeta?
2. ¿Kidzalito es un niño real o un personaje? ¿Una sola vez en portada y sin flotar en celular?
3. ¿Hay respaldo para "+5.000 empresas" y la prensa?
4. ¿A quién se entrega la petición y cuándo?
5. ¿Plan mensual de entrada, y a qué precio?
6. ¿Pedir teléfono en la firma?
7. ¿Partir por Maule y Biobío?
8. ¿Quién tiene acceso a Google Cloud para confirmar los respaldos?
