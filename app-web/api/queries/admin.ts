import { TRPCError } from "@trpc/server";
import { desc, eq, ne } from "drizzle-orm";
import {
  anotaciones,
  gestionesCatalogo,
  ivaCloses,
  solicitudDocs,
  solicitudesGestion,
  users,
  type InsertAnotacion,
} from "@db/schema";
import { getDb } from "./connection";

/* ---------- panel: resumen ---------- */

export async function adminResumen() {
  const db = getDb();
  const solicitudes = await db.query.solicitudesGestion.findMany({
    orderBy: [desc(solicitudesGestion.createdAt)],
  });
  const catalogo = await db.query.gestionesCatalogo.findMany();
  const clientes = await db.query.users.findMany({ orderBy: [desc(users.createdAt)] });

  const docs = await db.query.solicitudDocs.findMany({
    columns: { id: true, solicitudId: true, nombre: true, tipo: true, tamano: true },
  });

  return {
    solicitudes: solicitudes.map((s) => ({
      ...s,
      gestion: catalogo.find((g) => g.id === s.gestionId) ?? null,
      cliente: clientes.find((u) => u.id === s.userId) ?? null,
      docs: docs.filter((d) => d.solicitudId === s.id),
    })),
    clientes,
    pendientes: solicitudes.filter((s) => s.status === "solicitada").length,
  };
}

/** Descarga de un antecedente (base64) para revisión del equipo. */
export async function adminDocDescarga(docId: number) {
  return getDb().query.solicitudDocs.findFirst({ where: eq(solicitudDocs.id, docId) });
}

/** Cotiza el valor exacto y adjunta el link de pago con tarjeta. */
export async function adminCotizarSolicitud(
  id: number,
  valorCotizado: number,
  pagoUrl: string | null,
) {
  await getDb()
    .update(solicitudesGestion)
    .set({ valorCotizado, pagoUrl })
    .where(eq(solicitudesGestion.id, id));
}

/** Confirma el pago con tarjeta: la gestión entra en curso. */
export async function adminMarcarPagada(id: number) {
  await getDb()
    .update(solicitudesGestion)
    .set({ pagadaAt: new Date(), status: "en_curso" })
    .where(eq(solicitudesGestion.id, id));
}

/* ---------- solicitudes ---------- */

export async function adminActualizarSolicitud(
  id: number,
  status: "solicitada" | "en_curso" | "resuelta" | "sin_efecto",
) {
  const db = getDb();
  const sol = await db.query.solicitudesGestion.findFirst({
    where: eq(solicitudesGestion.id, id),
  });
  if (!sol) throw new TRPCError({ code: "NOT_FOUND", message: "Solicitud no encontrada" });

  await db
    .update(solicitudesGestion)
    .set({
      status,
      resueltaAt: status === "resuelta" || status === "sin_efecto" ? new Date() : null,
    })
    .where(eq(solicitudesGestion.id, id));

  // Si se resuelve un levantamiento, la anotación asociada queda levantada
  if (status === "resuelta" && sol.anotacionId) {
    await db
      .update(anotaciones)
      .set({ status: "levantada", levantadaAt: new Date() })
      .where(eq(anotaciones.id, sol.anotacionId));
  }
  // Si se desiste, la anotación vuelve a vigente
  if (status === "sin_efecto" && sol.anotacionId) {
    await db
      .update(anotaciones)
      .set({ status: "vigente" })
      .where(eq(anotaciones.id, sol.anotacionId));
  }
}

/* ---------- cierres: carga de cifras reales ---------- */

export async function adminListaCierres(userId: number) {
  return getDb().query.ivaCloses.findMany({
    where: eq(ivaCloses.userId, userId),
    orderBy: [desc(ivaCloses.period)],
    limit: 6,
  });
}

export async function adminGuardarCierre(
  userId: number,
  period: string,
  cifras: {
    ventasNetas: number;
    comprasNetas: number;
    ppm: number;
    retenciones: number;
    status: "en_curso" | "cerrado" | "pagada" | "vencida";
    folio: string | null;
  },
) {
  const db = getDb();
  const debitoFiscal = Math.round(cifras.ventasNetas * 0.19);
  const creditoFiscal = Math.round(cifras.comprasNetas * 0.19);
  const ivaDeterminado = Math.max(debitoFiscal - creditoFiscal, 0);
  const remanenteMes = Math.max(creditoFiscal - debitoFiscal, 0);
  const totalF29 = ivaDeterminado + cifras.ppm + cifras.retenciones;

  const [y, m] = period.split("-").map(Number);
  const closeDate = new Date(Date.UTC(y, m - 1, 28, 12));
  const dueDate = new Date(Date.UTC(y, m, 20, 12));

  await db
    .insert(ivaCloses)
    .values({
      userId,
      period,
      ventasNetas: cifras.ventasNetas,
      comprasNetas: cifras.comprasNetas,
      debitoFiscal,
      creditoFiscal,
      ivaDeterminado,
      remanenteMes,
      ppm: cifras.ppm,
      retenciones: cifras.retenciones,
      totalF29,
      status: cifras.status,
      folio: cifras.folio,
      closeDate,
      dueDate,
      paidAt: cifras.status === "pagada" ? new Date() : null,
      isDemo: false, // cifra real cargada por el equipo
    })
    .onDuplicateKeyUpdate({
      set: {
        ventasNetas: cifras.ventasNetas,
        comprasNetas: cifras.comprasNetas,
        debitoFiscal,
        creditoFiscal,
        ivaDeterminado,
        remanenteMes,
        ppm: cifras.ppm,
        retenciones: cifras.retenciones,
        totalF29,
        status: cifras.status,
        folio: cifras.folio,
        isDemo: false,
      },
    });
}

/* ---------- anotaciones ---------- */

export async function adminListaAnotaciones(userId: number) {
  return getDb().query.anotaciones.findMany({
    where: eq(anotaciones.userId, userId),
    orderBy: [desc(anotaciones.fechaOrigen)],
  });
}

export async function adminCrearAnotacion(
  data: Omit<InsertAnotacion, "id" | "createdAt" | "isDemo">,
) {
  await getDb().insert(anotaciones).values({ ...data, isDemo: false });
}

export async function adminActualizarAnotacion(
  id: number,
  status: "vigente" | "en_tramite" | "levantada",
) {
  await getDb()
    .update(anotaciones)
    .set({ status, levantadaAt: status === "levantada" ? new Date() : null })
    .where(eq(anotaciones.id, id));
}

/* ---------- catálogo ---------- */

export async function adminActualizarPrecio(gestionId: number, precio: number) {
  await getDb()
    .update(gestionesCatalogo)
    .set({ precio })
    .where(eq(gestionesCatalogo.id, gestionId));
}

export async function adminCatalogo() {
  return getDb().query.gestionesCatalogo.findMany({
    where: ne(gestionesCatalogo.id, -1),
  });
}
