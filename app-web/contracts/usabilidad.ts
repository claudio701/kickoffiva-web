/**
 * NORMA DE USABILIDAD KICKOFFIVA — "Regla de los 3 clics"
 * ========================================================
 *
 * Toda acción del cliente debe completarse en 3 pasos o menos desde /app.
 * Esta norma es contractual: cualquier pantalla nueva debe cumplirla.
 *
 * Recorridos canónicos (no romper):
 *
 *  1. VER MI IVA DEL CIERRE — 2 pasos
 *     login → resultado en pantalla. El número grande es lo primero visible.
 *     NUNCA interponer una pantalla intermedia, menú ni wizard.
 *
 *  2. LEVANTAR UNA ANOTACIÓN — 1 clic
 *     botón "Levantar →" en la misma fila de la anotación vigente.
 *     Sin formulario previo: el detalle del caso lo toma Kickoff después.
 *
 *  3. SOLICITAR UNA GESTIÓN DEL CATÁLOGO — 3 clics máx.
 *     "Solicitar esta gestión" → nota opcional → "Solicitar por $X".
 *     El precio fijo se ve ANTES del primer clic.
 *
 *  4. MARCAR TAREA DEL ORDEN TRIBUTARIO — 1 clic (toggle en la fila).
 *
 *  5. GUARDAR CREDENCIAL SII — 1 pantalla, 2 campos (RUT + clave), 1 botón.
 *
 *  6. CONTRATAR PLAN A TODO EVENTO — 2 clics máx.
 *     "Quiero el Plan a Todo Evento" → "Contratar por $500.000/mes".
 *     El precio mensual y lo cubierto se ven ANTES del primer clic.
 *
 * Estructura de la pantalla única (/app), en orden de urgencia:
 *   resultado IVA → fechas (28 / ~5 / 12-20) → orden tributario →
 *   anotaciones → gestiones → plan a todo evento → cierres anteriores →
 *   credencial SII. Todo en scroll; prohibido esconder acciones tras menús o tabs.
 */
export const UX_RULE = {
  maxClicks: 3,
  home: "/app",
  journeys: {
    verIva: 2,
    levantarAnotacion: 1,
    solicitarGestion: 3,
    marcarTarea: 1,
    guardarCredencial: 1,
    contratarPlan: 2,
  },
} as const;
