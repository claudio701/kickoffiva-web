/**
 * Recordatorios automáticos KickoffIVA — corre cada hora en producción.
 *
 * Calendario tributario (verificado SII):
 * - Día 28: cierre Kickoff listo → "tu IVA de <mes> ya está calculado".
 * - Día 10, 11 y 12: F29 por vencer (día 12 presencial / 20 electrónico) →
 *   "vence en N días" para que nadie se coma la multa automática del
 *   art. 97 N°11 del Código Tributario (10% + 2% mensual).
 *
 * "Qué día es" se calcula siempre en hora de Chile (America/Santiago),
 * sin importar la zona horaria del servidor.
 *
 * Cada aviso se envía una sola vez al día por cliente: la deduplicación es
 * persistente (tabla cron_ejecuciones, clave única), así sobrevive reinicios
 * del proceso. Además, cada corrida reconcilia pagos Webpay en "creada".
 */
import { and, eq, inArray } from "drizzle-orm";
import { cronEjecuciones, ivaCloses, notifPrefs } from "@db/schema";
import { getDb } from "./queries/connection";
import { notificar, plantillas } from "./notify";

/* ---------------- Fecha en hora de Chile ---------------- */

const fmtChile = new Intl.DateTimeFormat("en-CA", {
  timeZone: "America/Santiago",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

/** Partes de la fecha actual en America/Santiago. */
function hoyEnChile(): { dia: number; fecha: string; mes: string } {
  const partes = fmtChile.formatToParts(new Date());
  const get = (tipo: string) => partes.find((p) => p.type === tipo)?.value ?? "";
  const [anio, mes, dia] = [get("year"), get("month"), get("day")];
  return { dia: Number(dia), fecha: `${anio}-${mes}-${dia}`, mes: `${anio}-${mes}` };
}

/** Período (YYYY-MM) del mes anterior, en hora de Chile. */
function periodoAnteriorChile(): string {
  const { fecha } = hoyEnChile();
  const [anio, mes] = fecha.split("-").map(Number);
  const d = new Date(Date.UTC(anio, mes - 2, 1)); // mes - 2 = mes anterior (0-based)
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}`;
}

/* ---------------- Dedup persistente ---------------- */

/**
 * Registra la clave del aviso en cron_ejecuciones. Devuelve true si ya se
 * había enviado (clave duplicada → omitir envío). Si la inserción falla por
 * otra causa, se omite el envío y se reintenta en la próxima corrida.
 */
async function yaEnviado(clave: string): Promise<boolean> {
  try {
    await getDb().insert(cronEjecuciones).values({ clave });
    return false;
  } catch (e) {
    const err = e as { code?: string; errno?: number; message?: string };
    const duplicado =
      err.code === "ER_DUP_ENTRY" || err.errno === 1062 || !!err.message?.includes("Duplicate");
    if (!duplicado) console.log(`[cron] dedup: error insertando ${clave}: ${err.message ?? e}`);
    return true;
  }
}

/* ---------------- Recordatorios ---------------- */

export async function correrRecordatorios() {
  const { dia, mes: mesActual } = hoyEnChile();
  if (dia !== 28 && dia !== 10 && dia !== 11 && dia !== 12) return;

  const db = getDb();
  const prefs = await db.query.notifPrefs.findMany({ where: eq(notifPrefs.activa, true) });
  if (prefs.length === 0) return;

  const periodo = periodoAnteriorChile();
  const cierres = await db.query.ivaCloses.findMany({
    where: and(
      eq(ivaCloses.period, periodo),
      inArray(ivaCloses.userId, prefs.map((p) => p.userId)),
      inArray(ivaCloses.status, ["en_curso", "cerrado"]),
    ),
  });

  for (const pref of prefs) {
    const cierre = cierres.find((c) => c.userId === pref.userId);

    if (dia === 28) {
      // Aviso del cierre solo si hay cifras del período actual... el cierre del
      // día 28 corresponde al mes en curso; usamos período del mes actual.
      const cierreActual = await db.query.ivaCloses.findFirst({
        where: and(eq(ivaCloses.userId, pref.userId), eq(ivaCloses.period, mesActual)),
      });
      if (!cierreActual || cierreActual.isDemo) continue;
      const clave = `recordatorio-cierre-${mesActual}-${pref.userId}`;
      if (await yaEnviado(clave)) continue;
      const iva = `$${cierreActual.ivaDeterminado.toLocaleString("es-CL")}`;
      await notificar({
        canal: pref.canal,
        whatsapp: pref.whatsapp,
        email: pref.email,
        mensaje: plantillas.cierreListo(mesActual, iva),
        asunto: `KickoffIVA — tu IVA de ${mesActual} está listo`,
      });
    } else {
      // Vencimiento F29 del período anterior (días 10-12: quedan 2, 1, 0 días)
      if (!cierre || (cierre.status !== "cerrado" && cierre.status !== "en_curso")) continue;
      const restantes = 12 - dia;
      const clave = `recordatorio-f29-${periodo}-${pref.userId}`;
      if (await yaEnviado(clave)) continue;
      await notificar({
        canal: pref.canal,
        whatsapp: pref.whatsapp,
        email: pref.email,
        mensaje: plantillas.venceF29(periodo, Math.max(restantes, 0)),
        asunto: `KickoffIVA — tu F29 de ${periodo} vence ${restantes <= 0 ? "HOY" : `en ${restantes} días`}`,
      });
    }
  }
}

/* ---------------- Reconciliación de pagos Webpay ---------------- */

/**
 * Pagos en "creada" con más de 30 min: el cliente pagó (o no) pero el retorno
 * nunca llegó. Se consulta el estado real en Transbank por token y se cierra:
 * autorizada → cerrarPago (misma lógica del commit); cualquier otra → abortada.
 */
export async function reconciliarPagosWebpay() {
  const { consultarEstado } = await import("./webpay");
  const { cerrarPago, marcarAbortada, pagosCreadaAntiguos } = await import("./queries/pagos");

  const pendientes = await pagosCreadaAntiguos(30);
  for (const pago of pendientes) {
    try {
      const estado = await consultarEstado(pago.token);
      if (estado.aprobada) {
        await cerrarPago(pago.token, estado);
        console.log(`[cron] reconciliación: pago ${pago.id} autorizada (buyOrder ${pago.buyOrder})`);
      } else {
        await marcarAbortada(pago.token);
        console.log(
          `[cron] reconciliación: pago ${pago.id} abortada (estado Transbank: ${estado.estado})`,
        );
      }
    } catch (e) {
      // Error de red/Transbank: se reintenta en la próxima corrida
      console.log(`[cron] reconciliación: pago ${pago.id} sin resolver: ${(e as Error).message}`);
    }
  }
}

/** Arranca el cron (solo producción): cada hora, con corrida inicial a los 30 s. */
export function iniciarCron() {
  const HORA = 60 * 60 * 1000;
  const corrida = () => {
    correrRecordatorios().catch((e) => console.log("[cron]", (e as Error).message));
    reconciliarPagosWebpay().catch((e) => console.log("[cron] reconciliación:", (e as Error).message));
  };
  setTimeout(() => {
    corrida();
    setInterval(corrida, HORA);
  }, 30_000);
  console.log("[cron] recordatorios programados (día 28 y 10-12 de cada mes) + reconciliación de pagos");
}
