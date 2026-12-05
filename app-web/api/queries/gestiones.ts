import { TRPCError } from "@trpc/server";
import { and, count, desc, eq, gte, inArray } from "drizzle-orm";
import {
  anotaciones,
  gestionesCatalogo,
  solicitudDocs,
  solicitudesGestion,
  type InsertGestionCatalogo,
} from "@db/schema";
import { getDb } from "./connection";
import { encryptSecret } from "../crypto";

/** Error de negocio visible para el cliente (el formateador oculta los 500). */
const errorNegocio = (message: string) => new TRPCError({ code: "BAD_REQUEST", message });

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

/** Tope diario de solicitudes por cliente. */
export const MAX_SOLICITUDES_DIA = 10;

/** Adjuntos permitidos: extensión → MIME aceptados. */
const ADJUNTOS_OK: Record<string, string[]> = {
  pdf: ["application/pdf"],
  jpg: ["image/jpeg"],
  jpeg: ["image/jpeg"],
  png: ["image/png"],
};

/** Valida extensión y MIME del adjunto; devuelve el MIME normalizado o null. */
export function tipoAdjuntoPermitido(nombre: string, tipo: string): string | null {
  const ext = nombre.toLowerCase().split(".").pop() ?? "";
  const mimes = ADJUNTOS_OK[ext];
  if (!mimes) return null;
  const t = tipo.toLowerCase().trim();
  // Algunos navegadores mandan tipo vacío: se acepta con el MIME de la extensión
  if (t === "" || t === "application/octet-stream") return mimes[0];
  return mimes.includes(t) ? t : null;
}

/** Solicitudes del cliente creadas en las últimas 24 h. */
export async function contarSolicitudesHoy(userId: number): Promise<number> {
  const desde = new Date(Date.now() - 24 * 60 * 60 * 1000);
  const [fila] = await getDb()
    .select({ n: count() })
    .from(solicitudesGestion)
    .where(and(eq(solicitudesGestion.userId, userId), gte(solicitudesGestion.createdAt, desde)));
  return fila?.n ?? 0;
}

/** Solicitud abierta (solicitada / en curso) del cliente sobre una anotación. */
export async function solicitudAbiertaPorAnotacion(userId: number, anotacionId: number) {
  return getDb().query.solicitudesGestion.findFirst({
    where: and(
      eq(solicitudesGestion.userId, userId),
      eq(solicitudesGestion.anotacionId, anotacionId),
      inArray(solicitudesGestion.status, ["solicitada", "en_curso"]),
    ),
  });
}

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
  if (!gestion) throw errorNegocio("Gestión no disponible");

  if (docs.length > 3) throw errorNegocio("Máximo 3 archivos por solicitud");
  const tipos: string[] = [];
  for (const d of docs) {
    if (d.contenido.length > MAX_DOC_BASE64) {
      throw errorNegocio(`"${d.nombre}" supera el máximo de 1,5 MB`);
    }
    const tipo = tipoAdjuntoPermitido(d.nombre, d.tipo);
    if (!tipo) throw errorNegocio(`"${d.nombre}": solo se aceptan PDF, JPG o PNG`);
    tipos.push(tipo);
  }

  if ((await contarSolicitudesHoy(userId)) >= MAX_SOLICITUDES_DIA) {
    throw new TRPCError({
      code: "TOO_MANY_REQUESTS",
      message: `Llegaste al máximo de ${MAX_SOLICITUDES_DIA} solicitudes por día. Intenta mañana o escríbenos.`,
    });
  }

  // Si viene de una anotación, validar que sea del propio cliente, real y sin gestión abierta
  if (anotacionId) {
    const anot = await db.query.anotaciones.findFirst({
      where: and(eq(anotaciones.id, anotacionId), eq(anotaciones.userId, userId)),
    });
    if (!anot) throw errorNegocio("Anotación no encontrada");
    if (anot.isDemo) throw errorNegocio("Es una anotación de demostración: no se puede gestionar");
    if (await solicitudAbiertaPorAnotacion(userId, anotacionId)) {
      throw new TRPCError({
        code: "CONFLICT",
        message: "Ya tienes una gestión abierta para esta anotación",
      });
    }
  }

  const [{ id }] = await db
    .insert(solicitudesGestion)
    .values({ userId, gestionId: gestion.id, anotacionId, detalle })
    .$returningId();

  if (docs.length > 0) {
    // Los antecedentes tributarios se cifran en reposo (AES-256-GCM, v2);
    // se descifran solo al descargarlos desde el panel admin.
    await db.insert(solicitudDocs).values(
      docs.map((d, i) => ({
        solicitudId: id,
        nombre: d.nombre.slice(0, 200),
        tipo: tipos[i],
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
