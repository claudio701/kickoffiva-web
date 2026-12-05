import { and, desc, eq } from "drizzle-orm";
import {
  anotaciones,
  gestionesCatalogo,
  solicitudDocs,
  solicitudesGestion,
  type InsertGestionCatalogo,
} from "@db/schema";
import { getDb } from "./connection";
import { encryptSecret } from "../crypto";

/**
 * Catálogo base: los dolores injustos más comunes que Kickoff resuelve.
 * Precio fijo total (IVA incluido), plazo en días hábiles.
 */
const CATALOGO_BASE: InsertGestionCatalogo[] = [
  {
    slug: "levantamiento-anotacion",
    titulo: "Levantamiento de anotación en el SII",
    dolor: "Una anotación te bloquea certificados, devoluciones y hasta iniciar actividades.",
    incluye:
      "Revisión de la anotación y sus antecedentes · regularización de la obligación pendiente · presentación del levantamiento ante el SII · seguimiento hasta que quede sin efecto. Subes la información de tu empresa y cotizamos el valor exacto antes de partir. Garantía Kickoff: la resolvemos en 10 días hábiles — como en el 99% de los casos — o te devolvemos el 50% del fee.",
    precio: 500_000,
    precioDesde: true,
    plazoDias: 10,
  },
  {
    slug: "rebaja-multa",
    titulo: "Rebaja de multa injusta o desproporcionada",
    dolor: "Una multa fuera de plazo que no refleja tu situación real ni tu historial de cumplimiento.",
    incluye:
      "Análisis de procedencia y proporcionalidad · solicitud de rebaja o condonación ante el Director Regional del SII (art. 106 del Código Tributario, según tu historial de cumplimiento) · gestión hasta resolución.",
    precio: 189_000,
    plazoDias: 8,
  },
  {
    slug: "regularizacion-f29",
    titulo: "Regularización de declaraciones F29 atrasadas",
    dolor: "Períodos sin declarar acumulando multas, intereses y anotaciones.",
    incluye:
      "Diagnóstico de períodos pendientes · preparación y presentación de los F29 atrasados · cálculo de multas e intereses mínimos · plan de cierre.",
    precio: 129_000,
    plazoDias: 5,
  },
  {
    slug: "convenio-pago",
    titulo: "Convenio de pago con Tesorería",
    dolor: "Deuda tributaria que te ahoga y no puedes pagar de una vez.",
    incluye:
      "Cálculo de la deuda real (capital, intereses, multas) · negociación del convenio con Tesorería General · cuotas a tu medida · acompañamiento hasta el finiquito.",
    precio: 249_000,
    plazoDias: 10,
  },
  {
    slug: "plan-todo-evento",
    titulo: "Plan a Todo Evento — contabilidad y defensa total",
    dolor: "Miedo permanente: cualquier irregularidad, fiscalización o juicio del SII te puede pillar solo y sin defensa.",
    incluye:
      "Suscripción mensual para empresas con ventas hasta 1.000 UF y hasta 5 empleados · contabilidad completa y F29 en fecha · remuneraciones de hasta 5 trabajadores · defensa cubierta ante cualquier irregularidad, juicio o fiscalización: reclamos SII y Tribunales Tributarios.",
    precio: 500_000, // mensual
    plazoDias: 30,   // servicio continuo, renovación mensual
  },
];

async function seedCatalogo() {
  const db = getDb();
  for (const g of CATALOGO_BASE) {
    await db
      .insert(gestionesCatalogo)
      .values(g)
      .onDuplicateKeyUpdate({
        set: {
          titulo: g.titulo,
          dolor: g.dolor,
          incluye: g.incluye,
          precio: g.precio,
          precioDesde: g.precioDesde ?? false,
          plazoDias: g.plazoDias,
        },
      });
  }
}

export async function getCatalogo() {
  await seedCatalogo();
  return getDb().query.gestionesCatalogo.findMany({
    where: eq(gestionesCatalogo.activa, true),
  });
}

export async function getMisSolicitudes(userId: number) {
  const db = getDb();
  const solicitudes = await db.query.solicitudesGestion.findMany({
    where: eq(solicitudesGestion.userId, userId),
    orderBy: [desc(solicitudesGestion.createdAt)],
  });
  const catalogo = await db.query.gestionesCatalogo.findMany();
  return solicitudes.map((s) => ({
    ...s,
    gestion: catalogo.find((g) => g.id === s.gestionId) ?? null,
  }));
}

export interface DocAdjunto {
  nombre: string;
  tipo: string;
  tamano: number;
  contenido: string; // base64 (sin prefijo data:)
}

/** Máx. ~1,5 MB por archivo (base64 crece ~4/3). */
const MAX_DOC_BASE64 = 2_100_000;

export async function crearSolicitud(
  userId: number,
  gestionSlug: string,
  detalle: string | null,
  anotacionId: number | null,
  docs: DocAdjunto[] = [],
) {
  const db = getDb();
  const gestion = await db.query.gestionesCatalogo.findFirst({
    where: and(eq(gestionesCatalogo.slug, gestionSlug), eq(gestionesCatalogo.activa, true)),
  });
  if (!gestion) throw new Error("Gestión no disponible");

  if (docs.length > 3) throw new Error("Máximo 3 archivos por solicitud");
  for (const d of docs) {
    if (d.contenido.length > MAX_DOC_BASE64) {
      throw new Error(`"${d.nombre}" supera el máximo de 1,5 MB`);
    }
  }

  // Si viene de una anotación, validar que sea del propio cliente
  if (anotacionId) {
    const anot = await db.query.anotaciones.findFirst({
      where: and(eq(anotaciones.id, anotacionId), eq(anotaciones.userId, userId)),
    });
    if (!anot) throw new Error("Anotación no encontrada");
  }

  const [{ id }] = await db
    .insert(solicitudesGestion)
    .values({ userId, gestionId: gestion.id, anotacionId, detalle })
    .$returningId();

  if (docs.length > 0) {
    // Los antecedentes tributarios se cifran en reposo (AES-256-GCM, v2);
    // se descifran solo al descargarlos desde el panel admin.
    await db.insert(solicitudDocs).values(
      docs.map((d) => ({
        solicitudId: id,
        nombre: d.nombre.slice(0, 200),
        tipo: d.tipo.slice(0, 100) || "application/octet-stream",
        tamano: d.tamano,
        contenido: encryptSecret(d.contenido),
      })),
    );
  }

  // La anotación asociada pasa a "en_tramite"
  if (anotacionId) {
    await db
      .update(anotaciones)
      .set({ status: "en_tramite" })
      .where(eq(anotaciones.id, anotacionId));
  }

  return db.query.solicitudesGestion.findFirst({
    where: eq(solicitudesGestion.id, id),
  });
}
