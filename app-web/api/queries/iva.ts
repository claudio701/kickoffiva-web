import { TRPCError } from "@trpc/server";
import { and, desc, eq, lt } from "drizzle-orm";
import { ivaCloses, tareasOrden, anotaciones, type InsertIvaClose } from "@db/schema";
import { getDb } from "./connection";

/* ---------- calendario ---------- */

function pad(n: number) {
  return String(n).padStart(2, "0");
}

function currentPeriod(): string {
  const now = new Date();
  return `${now.getUTCFullYear()}-${pad(now.getUTCMonth() + 1)}`;
}

function shiftPeriod(period: string, delta: number): string {
  const [y, m] = period.split("-").map(Number);
  const d = new Date(Date.UTC(y, m - 1 + delta, 1));
  return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}`;
}

/** Día 28 del propio mes: Kickoff publica el resultado IVA del cierre. */
function closeDateForPeriod(period: string): Date {
  const [y, m] = period.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, 28, 12, 0, 0));
}

/** Vencimiento general F29 electrónico: día 20 del mes siguiente. */
function dueDateForPeriod(period: string): Date {
  const [y, m] = period.split("-").map(Number);
  return new Date(Date.UTC(y, m, 20, 12, 0, 0));
}

/* ---------- checklist del orden tributario mensual ---------- */

const TAREAS_MES: { clave: string; titulo: string }[] = [
  { clave: "rcv", titulo: "Registro de Compras y Ventas cruzado con la contabilidad" },
  { clave: "facturas", titulo: "Facturas emitidas y recibidas completas en el período" },
  { clave: "remuneraciones", titulo: "Remuneraciones y cotizaciones del mes procesadas" },
  { clave: "cierre_iva", titulo: "Cierre de IVA calculado y revisado (débito − crédito)" },
  { clave: "f29", titulo: "F29 declarado ante el SII" },
  { clave: "pago", titulo: "Pago realizado y constancia guardada" },
];

async function ensureTareasMes(userId: number, period: string) {
  const db = getDb();
  for (const t of TAREAS_MES) {
    await db
      .insert(tareasOrden)
      .values({ userId, period, clave: t.clave, titulo: t.titulo })
      .onDuplicateKeyUpdate({ set: { titulo: t.titulo } });
  }
}

/* ---------- demo ---------- */

function buildDemoCloses(userId: number): InsertIvaClose[] {
  const current = currentPeriod();
  const base = [
    { ventas: 4_820_000, compras: 2_170_000, retenciones: 268_400 },
    { ventas: 5_140_000, compras: 2_047_000, retenciones: 268_400 },
    { ventas: 4_390_000, compras: 2_395_000, retenciones: 268_400 },
    { ventas: 5_610_000, compras: 2_119_000, retenciones: 286_900 },
    { ventas: 5_980_000, compras: 2_733_000, retenciones: 286_900 },
    { ventas: 6_350_000, compras: 2_482_000, retenciones: 286_900 },
    { ventas: 6_610_000, compras: 2_359_000, retenciones: 286_900 }, // mes en curso
  ];

  return base.map((b, i) => {
    const period = shiftPeriod(current, i - (base.length - 1));
    const debitoFiscal = Math.round(b.ventas * 0.19);
    const creditoFiscal = Math.round(b.compras * 0.19);
    const ivaDeterminado = Math.max(debitoFiscal - creditoFiscal, 0);
    const remanenteMes = Math.max(creditoFiscal - debitoFiscal, 0);
    const ppm = Math.round(b.ventas * 0.01);
    const totalF29 = ivaDeterminado + ppm + b.retenciones;
    const isCurrent = i === base.length - 1;
    const dueDate = dueDateForPeriod(period);

    return {
      userId,
      period,
      ventasNetas: b.ventas,
      comprasNetas: b.compras,
      debitoFiscal,
      creditoFiscal,
      ivaDeterminado,
      remanenteMes,
      ppm,
      retenciones: b.retenciones,
      totalF29,
      status: isCurrent ? "en_curso" : "pagada",
      closeDate: closeDateForPeriod(period),
      dueDate,
      paidAt: isCurrent ? null : new Date(dueDate.getTime() - 5 * 24 * 60 * 60 * 1000),
      folio: isCurrent ? null : `F29-${period.replace("-", "")}-00${i + 1}`,
      isDemo: true,
    };
  });
}

async function seedDemoAnotaciones(userId: number) {
  const db = getDb();
  const current = currentPeriod();
  await db.insert(anotaciones).values([
    {
      userId,
      titulo: "Multa por declaración F29 fuera de plazo",
      origen: "SII",
      monto: 89_400,
      fechaOrigen: new Date(`${shiftPeriod(current, -8)}-25T12:00:00Z`),
      status: "levantada",
      levantadaAt: new Date(`${shiftPeriod(current, -7)}-10T12:00:00Z`),
      isDemo: true,
    },
    {
      userId,
      titulo: "Anotación por mora en pago de cotizaciones",
      origen: "SII / Previred",
      monto: 0,
      fechaOrigen: new Date(`${shiftPeriod(current, -4)}-15T12:00:00Z`),
      status: "en_tramite",
      isDemo: true,
    },
    {
      userId,
      titulo: "Multa por no envío de libro electrónico",
      origen: "SII",
      monto: 124_300,
      fechaOrigen: new Date(`${shiftPeriod(current, -1)}-22T12:00:00Z`),
      status: "vigente",
      isDemo: true,
    },
  ]);
}

/* ---------- sincronización del ciclo ---------- */

async function syncCloses(userId: number) {
  const db = getDb();
  const current = currentPeriod();

  // Meses pasados que quedaron "en_curso" → "cerrado"
  await db
    .update(ivaCloses)
    .set({ status: "cerrado" })
    .where(
      and(
        eq(ivaCloses.userId, userId),
        eq(ivaCloses.status, "en_curso"),
        lt(ivaCloses.period, current),
      ),
    );

  // "cerrado" con fecha límite superada → "vencida"
  await db
    .update(ivaCloses)
    .set({ status: "vencida" })
    .where(
      and(
        eq(ivaCloses.userId, userId),
        eq(ivaCloses.status, "cerrado"),
        lt(ivaCloses.dueDate, new Date()),
      ),
    );

  // Crea la fila del mes en curso si no existe
  const actual = await db.query.ivaCloses.findFirst({
    where: and(eq(ivaCloses.userId, userId), eq(ivaCloses.period, current)),
  });
  if (!actual) {
    const ultima = await db.query.ivaCloses.findFirst({
      where: eq(ivaCloses.userId, userId),
      orderBy: [desc(ivaCloses.period)],
    });
    const b = ultima ?? {
      ventasNetas: 0, comprasNetas: 0, debitoFiscal: 0, creditoFiscal: 0,
      ivaDeterminado: 0, remanenteMes: 0, ppm: 0, retenciones: 0, totalF29: 0,
    };
    await db.insert(ivaCloses).values({
      userId,
      period: current,
      ventasNetas: b.ventasNetas,
      comprasNetas: b.comprasNetas,
      debitoFiscal: b.debitoFiscal,
      creditoFiscal: b.creditoFiscal,
      ivaDeterminado: b.ivaDeterminado,
      remanenteMes: b.remanenteMes,
      ppm: b.ppm,
      retenciones: b.retenciones,
      totalF29: b.totalF29,
      status: "en_curso",
      closeDate: closeDateForPeriod(current),
      dueDate: dueDateForPeriod(current),
      isDemo: ultima?.isDemo ?? false,
    });
  }

  await ensureTareasMes(userId, current);
}

/* ---------- API de consultas ---------- */

export async function getPanel(userId: number) {
  const db = getDb();

  const existing = await db.query.ivaCloses.findMany({
    where: eq(ivaCloses.userId, userId),
    orderBy: [desc(ivaCloses.period)],
  });

  if (existing.length === 0) {
    await db.insert(ivaCloses).values(buildDemoCloses(userId));
    await seedDemoAnotaciones(userId);
    await ensureTareasMes(userId, currentPeriod());
  } else {
    await syncCloses(userId);
  }

  const [closes, tareas, anots] = await Promise.all([
    db.query.ivaCloses.findMany({
      where: eq(ivaCloses.userId, userId),
      orderBy: [desc(ivaCloses.period)],
    }),
    db.query.tareasOrden.findMany({
      where: and(eq(tareasOrden.userId, userId), eq(tareasOrden.period, currentPeriod())),
    }),
    db.query.anotaciones.findMany({
      where: eq(anotaciones.userId, userId),
      orderBy: [desc(anotaciones.fechaOrigen)],
    }),
  ]);

  return { closes, tareas, anotaciones: anots };
}

export async function toggleTarea(userId: number, tareaId: number, done: boolean) {
  const db = getDb();
  const tarea = await db.query.tareasOrden.findFirst({
    where: and(eq(tareasOrden.id, tareaId), eq(tareasOrden.userId, userId)),
  });
  if (!tarea) throw new TRPCError({ code: "NOT_FOUND", message: "Tarea no encontrada" });
  await db
    .update(tareasOrden)
    .set({ done, doneAt: done ? new Date() : null })
    .where(eq(tareasOrden.id, tareaId));
}
