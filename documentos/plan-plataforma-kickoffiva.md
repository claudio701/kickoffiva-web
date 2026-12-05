# KickoffIVA — Plan de Plataforma

**"Tu IVA el día 28. No el día 5 del SII."**

Documento maestro: qué es la plataforma, qué debe tener para que la pyme se identifique, el árbol de usabilidad completo y el modelo de negocio. Septiembre 2026.

---

## 1. El mercado y el dolor (por qué existe)

En Chile hay **~1,4 millones de empresas registradas ante el SII**, y las Mipymes son cerca del 79% del total pero facturan apenas el 12,8% de las ventas (Operación Renta, SII). El corazón del mercado: **~660.000 Mipymes**, de las cuales 2 de cada 3 son micro — empresas de 1 a 10 trabajadores, sin departamento contable propio.

Su realidad tributaria mensual:

- El **F29** se declara hasta el día 12 (presencial) o 20 (electrónico) del mes siguiente.
- La **propuesta del SII llega el día ~5** del mes siguiente — el empresario recién ahí sabe cuánto debe, con 7-15 días para juntar la plata.
- Si se atrasa: multa de **10% del impuesto adeudado, +2% por cada mes de atraso (tope 30%)**; si lo detecta el SII en fiscalización, la multa parte en 20% y llega a **60%** (art. 97 N° 11, Código Tributario). Más reajuste IPC e interés penal diario.
- Las omisiones dejan **anotaciones** que bloquean certificados, devoluciones y trámites; con 6+ períodos sin declarar, el SII puede iniciar acciones por cese de actividades; la deuda pasa a **cobranza de Tesorería**.

**El dolor no es pagar impuestos: es la incertidumbre.** El dueño de pyme no sabe cuánto debe hasta que es casi tarde, y cada error se transforma en una multa que no entiende, en un idioma que no habla.

### La promesa

> **"El día 28 sabes cuánto vas a pagar. Y cuando el SII te pega igual, lo resolvemos rápido y a precio justo."**

Dos pilares: **anticipación** (resultado IVA al cierre del mes, 3 semanas antes del pago) y **protección** (gestiones contra multas, anotaciones y vulneraciones, a precio fijo conocido).

---

## 2. Para que la gente se identifique: "esto es para mí"

Una plataforma se siente propia cuando habla el idioma del usuario, resuelve SU problema primero y no le pide comportarse como contador. KickoffIVA debe tener:

### 2.1 Identificación por lenguaje

| Ellos dicen (SII/contadores) | La plataforma dice |
|---|---|
| "Débito fiscal del período" | "IVA de tus ventas" |
| "Crédito fiscal por compras" | "IVA que recuperas de tus compras" |
| "Remanente de crédito fiscal" | "IVA a tu favor que arrastra al próximo mes" |
| "Pago provisional mensual (PPM)" | "Adelanto del impuesto anual" |
| "Multa art. 97 N° 11 CT" | "Multa por atraso: 10% + 2% por mes" |
| "Inconcurrente a operación IVA" | "Bloqueado ante el SII: no puedes hacer trámites" |

Regla: **cada término técnico aparece una sola vez, entre paréntesis y en letra chica**, después de su traducción al español de la pyme.

### 2.2 Identificación por prioridad

La primera pantalla responde la única pregunta que importa: **"¿cuánto tengo que pagar y cuándo?"** — en número grande, sin menús de por medio. Todo lo demás (historial, checklist, gestiones) está disponible, pero nunca estorba a esa respuesta.

### 2.3 Identificación por calendario

La plataforma vive en el calendario real del usuario:

```
Día 28  →  "Ya está tu IVA del mes"        (alivio: sé cuánto)
Día ~5  →  "El SII publicó su propuesta"    (contraste, no sorpresa)
Día 10  →  "Te quedan 10 días para pagar"   (recordatorio)
Día 20  →  "Hoy vence"                      (última llamada)
```

Nadie más le habla al pyme chileno en estas fechas. El SII le habla el día 5; los contadores tradicionales, cuando alcanzan. KickoffIVA le habla el **28**.

### 2.4 Identificación por precio

El dolor número 2 del pyme con los servicios profesionales: **no saber cuánto costará**. Por eso toda gestión tiene precio fijo visible antes de solicitar, IVA incluido, sin horas cobradas. El precio se muestra en el mismo lugar donde está el dolor: la anotación vigente tiene su botón "Levantar →" al lado.

### 2.5 Identificación por confianza

- La carpeta es **del cliente**: sus datos, su historial, exportables.
- Credencial SII **cifrada con AES-256-GCM**, enmascarada siempre; la plataforma lo dice en claro.
- Toda cifra lleva su advertencia honesta: "ante cualquier diferencia, prevalece la constancia oficial del SII".
- Los datos de demostración se marcan como tales. Nunca se presenta lo demo como real.

---

## 3. Árbol de usabilidad

### 3.1 La norma (recordada y contractual)

> **Regla de los 3 clics:** toda acción del cliente se completa en 3 pasos o menos desde la pantalla principal `/app`. Está escrita como contrato en el código (`contracts/usabilidad.ts`) y toda pantalla nueva debe cumplirla.

Estructura de la pantalla única, en **orden de urgencia** (todo por scroll, sin menús ni tabs que escondan acciones):

```
1. Resultado IVA del mes (el número grande)
2. Prográmate (las 3 fechas: 28 / ~5 / 12-20)
3. Orden tributario (checklist de 6 puntos)
4. Anotaciones y multas (con botón Levantar en la fila)
5. Resuelve lo injusto (catálogo de gestiones con precio)
6. Cierres anteriores (historial)
7. Conexión SII (credencial cifrada)
```

### 3.2 El árbol completo

```
KICKOFFIVA
│
├── PORTADA PÚBLICA  (/)
│   ├── Promesa: "Tu IVA el día 28. No el día 5 del SII."
│   ├── Pilares 01–05 (cierre, prográmate, orden, anotaciones, precio justo)
│   ├── Franja de fechas (28 / ~5 / 12-20)
│   ├── Precios de gestiones visibles sin entrar
│   └── [Entrar a mi cierre] ──→ login ──→ /app        ★ 2 pasos
│
├── MI CIERRE  (/app) — pantalla única, por scroll
│   │
│   ├── ● RESULTADO DEL MES                            ★ 0 clics (visible al entrar)
│   │   ├── IVA a pagar (número grande) + total F29
│   │   ├── Barra de avance del mes + cuenta regresiva al 28
│   │   └── Desglose rápido (ventas, débito, crédito, PPM, retenciones)
│   │
│   ├── ● PROGRÁMATE                                   ★ 0 clics
│   │   └── 28 cierre → ~5 propuesta SII → 12/20 pago (con "faltan X días")
│   │
│   ├── ● ORDEN TRIBUTARIO (6 tareas)                  ★ 1 clic por tarea
│   │   └── RCV cruzado · facturas · remuneraciones · cierre IVA · F29 · pago
│   │
│   ├── ● ANOTACIONES                                  ★ 1 clic
│   │   └── [Levantar →] en la anotación vigente ──→ nace la gestión,
│   │       la anotación pasa a "En trámite" automáticamente
│   │
│   ├── ● GESTIONES (catálogo)                         ★ 3 clics máx.
│   │   └── [Solicitar] → nota opcional → [Solicitar por $X]
│   │       ├── Levantamiento de anotación ........ desde $500.000
│   │       ├── Rebaja de multa injusta ........... $189.000
│   │       ├── Regularización F29 atrasados ...... $129.000
│   │       └── Convenio de pago Tesorería ........ $249.000
│   │   └── Seguimiento: Solicitada → En curso → Resuelta ✓ (visible en /app)
│   │
│   ├── ● CIERRES ANTERIORES                           ★ 1 clic por período
│   │
│   └── ● CONEXIÓN SII                                 ★ 1 pantalla, 2 campos, 1 botón
│       └── RUT (validado módulo 11) + clave (AES-256-GCM)
│
├── LOGIN  (/login)
│   └── Sign in with Kimi (OAuth)                      ★ 1 clic
│
└── ADMIN  (próxima versión — ver §5)
    └── Bandeja de solicitudes · carga de cifras reales · cambio de estados
```

### 3.3 Estados visuales (el usuario nunca pregunta "¿y ahora qué?")

Cada cosa tiene un **timbre** de estado, en el mismo lenguaje de la carpeta física:

| Módulo | Estados |
|---|---|
| Cierre mensual | `En curso` → `Por declarar` → `Pagada ✓` / `Vencida` |
| Anotación | `Vigente` → `En trámite` → `Levantada ✓` |
| Gestión | `Solicitada` → `En curso` → `Resuelta ✓` |
| Tarea del orden | pendiente → `✓` con fecha |

---

## 4. Modelo de negocio

### 4.1 Fuentes de ingreso

| Fuente | Precio | Naturaleza |
|---|---|---|
| **Gestiones puntuales** (catálogo) | $129.000 – $500.000+ (levantamiento de anotación: desde $500.000) | Transaccional: el dolor aparece, se resuelve, se cobra |
| **Suscripción del portal** (sugerida) | $19.900 – $39.900/mes según tramo | Recurrente: cierre del 28, orden tributario, recordatorios, anotaciones monitoreadas |
| **Plan mensual Kickoff** (existente) | planes de la consultora | El portal es el vidriera: convierte clientes del portal en clientes del plan completo |

La gestión puntual es la **puerta de entrada**: el pyme llega con una multa (dolor agudo), se la resuelven rápido a precio conocido, y descubre que por una suscripción mensual el problema simplemente no vuelve.

### 4.2 Unit economics de la gestión tipo

Levantamiento de anotación desde $500.000: revisión de antecedentes (~30 min), regularización (~1 h), presentación y seguimiento (~1 h). ~2,5 h de trabajo profesional → margen sano a precio fijo, y el cliente siente que ganó: le quitaron un bloqueo por un precio que conocía desde el primer clic.

### 4.3 Embudo

```
Dolor agudo (multa/anotación/bloqueo)
   → encuentra KickoffIVA (precio visible, sin llamar a nadie)
   → solicita la gestión (3 clics)
   → resolución rápida con seguimiento visible
   → descubre el cierre del 28 (anticipación)
   → se queda: suscripción o plan mensual Kickoff completo
```

---

## 5. Roadmap

| Fase | Qué | Estado |
|---|---|---|
| **1. Hoy** | Portal: cierre 28, prográmate, orden tributario, anotaciones + levantar, catálogo de gestiones, credencial cifrada, PWA instalable | ✅ Construido |
| **2. Panel admin** | Bandeja de solicitudes entrantes, cambio de estados, carga de cifras reales del cierre del 28 por cliente | Siguiente |
| **3. Recordatorios** | Aviso automático día 28 ("tu IVA está: $X") y día 10 ("vence el 20") por correo/WhatsApp | Siguiente |
| **4. Conexión SII real** | Subida de certificado digital (.pfx) cifrado + descarga automática del RCV para el cálculo del 28 | Después |
| **5. Pagos en línea** | Cobro de gestiones y suscripción dentro de la app | Requiere pasarela externa (hoy fuera del alcance de la plataforma) |
| **6. Escala** | Operación Renta, remuneraciones, declaraciones juradas — mismo patrón: resultado anticipado + precio fijo | Futuro |

---

## 6. Principios permanentes (no negociables)

1. **Regla de los 3 clics** — contractual, en el código.
2. **El número grande primero** — el IVA del mes es lo primero que se ve.
3. **Precio fijo visible antes de pedir nada** — nunca "cotiza y te llamamos".
4. **Español de pyme** — el tecnicismo va en letra chica, una vez.
5. **La carpeta es del cliente** — sus datos, exportables, credencial cifrada.
6. **Honestidad tributaria** — siempre "prevalece la constancia del SII"; la demo se marca como demo.
