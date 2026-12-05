# Equipo de marketing KickoffIVA (03-12-2026)

Inventario de todo lo que tenemos para rehacer el marketing de www.kickoffiva.cl: agentes, equipo creativo, herramientas, qué es gratis, qué activos ya existen y el plan de trabajo propuesto. Hecho por Claude el 03-12-2026 a las 02:10, revisando el sitio en vivo, el código de `VERSION-3\codigo`, los conectores de esta cuenta y los agentes instalados.

## 1. Lo que encontré antes de armar el equipo

**El sitio en vivo (www.kickoffiva.cl) hoy:**
- Muestra todavía la versión antigua (diseño negro y lima, titular «Tu IVA listo el día 28»).
- Lo que más daña la confianza: la conexión con el SII dice «En preparación» 6 veces; el precio del hero («desde $129.000») choca con «desde $500.000» de la anotación; «Como se vio en Diario Financiero y El Mercurio» no tiene enlace; no hay ningún testimonio real; no hay correo de contacto ni redes en el pie.
- El RUT publicado (78.443.573-9) es inválido; el correcto (78.433.573-9) ya está en la versión 3.

**Diseños que ya existen (no partimos de cero):**

| Diseño | Dónde | Estado |
|---|---|---|
| Versión 3 (Hallmark, negro + lima `#A8FF1A`) | `templates/inicio.html` + `static/css/portada.css` | Aprobada el 26-11, en el sitio de prueba |
| Versión 4 (azul noche + lima, Space Grotesk) | `templates/portada-v4.html` | Aprobada sin publicar; es la portada de pruebas.kickoffiva.cl desde hoy |
| Propuesta Hallmark de hoy (Split Studio, Archivo Black + Inter, firma: el calendario del 28) | `templates/portada-propuesta.html` + 3 CSS, **sin commit**, rama `portada/version-nueva` | Terminada por otra sesión a la 01:34 de hoy, con revisión de hero y revisión final |

**Activos reales que el equipo puede usar:**
- Equipo con nombre (6 personas, `app/equipo.py`), precios cerrados, garantía de 10 días, 5 casos pro bono al mes.
- Kidzalito: 13 videos, 13 clips verticales para redes, curso de 2 niveles, fichas, juego, guía de estilo.
- Kiko: asistente por WhatsApp y chat del sitio (`kiko/`).
- Calculadora de atraso y diagnóstico gratis (funcionan, `static/js/sitio.js`).
- Infraestructura: Cloudflare Workers, Google Cloud (`kickoffiva-v3`), Resend (correo), WhatsApp +56 9 9001 4371.

**Lo que NO tenemos y nadie debe inventar:** testimonios con nombre, logos de prensa con enlace, fotos del equipo, casos de éxito autorizados, cifras de clientes verificables. Cuando falte, se deja el espacio marcado y se te pide a ti.

## 2. El equipo

Todos los agentes de esta sección vienen incluidos en Claude: **no cuestan aparte**. Son 33 agentes de marketing, 42 skills de marketing y el equipo creativo. El coordinador soy yo (esta sesión): reparto, reviso y junto; ningún agente publica nada.

### 2.1 Dirección y estrategia

| Rol | Agente | Para KickoffIVA |
|---|---|---|
| Director de marketing | esta sesión | Brief único, orden de trabajo, control de calidad, una sola voz |
| Narrativa y posicionamiento | `product-marketing:product-narrative-lead` | El mensaje central: «tu IVA el 28 y un equipo que te acompaña», promesa, pruebas, objeciones |
| Lanzamiento | `product-marketing:launch-strategist` | Plan de salida del sitio nuevo: semanas, canales, responsables |
| Competencia | `product-marketing:competitive-intel-lead` | Qué dicen y cobran Nubox, Bsale, contadores online, DEDECON; dónde ganamos |
| Red team de negocio | skill `red-team-negocios` | Ataca el plan antes de que lo ataque el mercado |
| Comunicación de confianza (finanzas) | `financial-services:trust-communications-lead` y `trust-compliance-director` | Cómo hablar de la clave del SII, del Mandatario y de los precios sin prometer resultados; revisión de cada texto |

### 2.2 Contenido y SEO

| Rol | Agente / skill |
|---|---|
| Estratega de contenidos | `content-marketing:content-strategist` (calendario editorial, viaje del cliente) |
| Redactor largo / SEO | `content-marketing:blog-writer` + skills `seo-writing`, `generate-blog` |
| Voz del fundador | `content-marketing:thought-leader` (columnas de Claudio, LinkedIn) |
| Casos y guías | skills `case-studies`, `storytelling`, `whitepapers`, `webinars` |
| SEO técnico | skill `seo-performance-web` (local) |

### 2.3 Redes sociales

| Rol | Agente / skill |
|---|---|
| Director de redes | `social-media-marketing:social-strategy-director` |
| Optimización de campañas | `social-media-marketing:campaign-optimization-manager` |
| Comunidad y escucha | `social-media-marketing:community-insights-lead` |
| Calendario | skills `build-social-calendar`, `plan-channel-roadmap`, `social-calendar-system` |

### 2.4 Correo y automatización

| Rol | Agente / skill |
|---|---|
| Estratega de correo | `email-marketing:email-strategist` |
| Automatización | `email-marketing:automation-specialist` + `marketing-automation:journey-architect` |
| Entregabilidad | `email-marketing:deliverability-analyst` (DMARC/DKIM de kickoff.cl, que hoy está mal) |
| Operación | `marketing-automation:nurture-operator`, `data-orchestrator` |
| Skills | `design-campaign`, `build-automation`, `drip-campaigns`, `segmentation`, `ab-testing`, `orchestrate-journey` |

### 2.5 Video

| Rol | Agente / skill |
|---|---|
| Estratega de video | `video-marketing:video-strategist` |
| Director creativo | `video-marketing:video-creative-director` (guiones de 30 s para Reels/TikTok con Kidzalito y con el equipo) |
| Posproducción | `video-marketing:video-post-production-lead` |
| Skills | `scriptwriting`, `design-video-campaign`, `plan-production`, `report-performance` |

### 2.6 Clientes, eventos y alianzas

| Rol | Agente |
|---|---|
| Ciclo de vida del cliente | `customer-marketing:lifecycle-strategist`, `adoption-program-manager`, `advocacy-lead` (programa de testimonios reales con autorización) |
| Eventos / charlas | `event-marketing:event-strategist`, `event-producer`, `field-program-manager` (charlas gratis para pymes, webinars) |
| Alianzas | `partner-co-marketing-orchestration:partner-marketer`, `co-marketing-asset-manager`, `co-marketing-analytics-lead` (gremios, bancos, Previred) |

### 2.7 Analítica

| Rol | Agente / herramienta |
|---|---|
| Inteligencia de marketing | `marketing-analytics:marketing-intelligence-lead` |
| Atribución | `marketing-analytics:attribution-architect` |
| Rendimiento por canal | `marketing-analytics:channel-performance-analyst` |
| Herramienta | conector **Amplitude** (conectado; plan gratis hasta 50.000 usuarios al mes) |

### 2.8 Equipo creativo

| Rol | Skill / herramienta | Costo |
|---|---|---|
| **Diseño web** | **Hallmark v2.0.0** (local, 50 temas, 21 estructuras, revisor automático `sloplint`). Node 26 instalado: funciona completo. Sin `TOGETHER_API_KEY`: no genera bocetos con IA; todo lo demás sí | Gratis |
| Dirección de arte estática | `anthropic-skills:canvas-design` (afiches, PNG/PDF), `algorithmic-art`, `theme-factory` | Gratis |
| Sistema de diseño y crítica | `design:design-system`, `design:design-critique`, `design:ux-copy`, `design:accessibility-review`, `design:design-handoff` | Gratis |
| Anti-genérico | `stop-slop`, `stop-slop-2`, `diseno-pro-max`, `web-profesional-us` | Gratis |
| Gráficos de datos | `dataviz`, `visualize` | Gratis |
| Documentos | `pptx`, `docx`, `xlsx`, `pdf`, Claude Docs, Artifacts | Gratis |
| **Canva** | conector conectado: diseños, plantillas, redimensionar, quitar fondo, generar imagen | La cuenta ya la tienes; generar imágenes gasta créditos de Canva |
| **Adobe Express** | conector conectado: diseños, fuentes, quitar fondo, video rápido, PDF | Plan gratis existe; lo generativo usa créditos mensuales |
| **Figma** | conector conectado (MCP oficial) | Plan gratis (Starter) |
| Mapa del sitio | Octopus.do (conectado) | Plan gratis |

### 2.9 Canales y operación (conectados hoy)

Gmail, Google Drive, Google Calendar, Notion, Slack, Make (automatizaciones, plan gratis de 1.000 operaciones al mes), Wispr Flow (notas de reuniones), Craft.

**No disponibles hasta que los autorices con `/mcp`** (no hacen falta para esto): Linear, Asana, ClickUp, Monday, Atlassian, Intercom, Hex, BigQuery, Box, DocuSign, Egnyte.

## 3. Reglas del equipo (para no cometer errores)

1. **Nada se publica** en www.kickoffiva.cl, en redes ni por correo sin tu OK escrito. Nunca `kickoffiva-prod`, nunca `wrangler deploy`.
2. **Ningún dato inventado:** ni cifras, ni testimonios, ni logos, ni fotos presentadas como reales. Lo que falte queda marcado «[falta: …]».
3. **Textos públicos y diseño** pasan por ti antes de quedar. Se te muestran en un solo documento, con lo que cambia y por qué.
4. **Un solo escritor en `main`** del código; el equipo de marketing trabaja en `marketing\kickoffiva\VERSION-3\marketing\` y en la rama `portada/version-nueva`, sin commit hasta tu OK.
5. **Español de Chile**, tuteando, corto. Cada entrega con hora real.
6. **Pocos agentes a la vez** (de a 3 o 4): con muchos en paralelo el saldo de 5 horas se agota en 1.
7. Cada pieza pasa por tres filtros antes de llegarte: `stop-slop` (texto), `red-team-negocios` (negocio) y revisión de cumplimiento financiero (promesas y clave del SII).

## 4. Plan de trabajo propuesto

| Fase | Qué sale | Quién | Tu parte |
|---|---|---|---|
| **0. Brief** (hoy) | Un brief de una página: público, promesa, pruebas, tono, objetivo único («Revisa tu caso gratis») | Dirección + narrativa + confianza financiera | Aprobar el brief |
| **1. Sitio** | Rediseño Hallmark de las 11 páginas del sitemap (portada, 4 servicios, Mi IVA, curso, revisión gratis, firma, términos, privacidad), construido sobre el código real (`templates/`), con textos revisados, SEO, metadatos, velocidad, accesibilidad, celular | Hallmark + ux-copy + seo + accesibilidad + stop-slop | Elegir entre los 3 temas que Hallmark reparta; aprobar textos |
| **2. Kit de lanzamiento** | Posicionamiento; calendario de redes de 4 semanas con piezas listas (Canva/Express); 6 correos (bienvenida, F29 atrasado, anotación, día 28, curso, pro bono); 4 guiones de video de 30 s; ficha de competencia | Producto + contenido + redes + correo + video | Aprobar piezas; fotos del equipo |
| **3. Medición** | Amplitude en el sitio, tablero semanal, metas | Analítica | Nada |
| **4. Publicar** | Checklist de salida y cambio del sitio (lo hace la sesión «Kickoffiva.cl nueva versión» con la clave en Cloudflare) | — | Poner `PROXY_SECRETO` y dar el «listo» |

Orden recomendado: 0 → 1 → 2 → 3 → 4. Las fases 1 y 2 pueden ir en paralelo si lo pides, en sesiones distintas.

## 5. Lo que te voy a pedir sí o sí (material real)

- Fotos del equipo (6), fondo neutro, misma luz.
- 2 o 3 casos reales con autorización firmada (hay plantilla en `Downloads\KickoffIVA_listo_para_subir\casos-de-exito\`).
- Enlaces reales a las apariciones en Diario Financiero y El Mercurio, o se quita la frase.
- Un correo de contacto público y las redes que existan.
- Decisión de precios de Mi IVA ($5.990 al mes o $9.990) y si va Webpay.
