import { z } from "zod";
import { createRouter, adminQuery } from "./middleware";
import { getNotifPref } from "./queries/notificaciones";
import { notificar, plantillas } from "./notify";
import {
  adminActualizarAnotacion,
  adminActualizarPrecio,
  adminActualizarSolicitud,
  adminCatalogo,
  adminCotizarSolicitud,
  adminCrearAnotacion,
  adminDocDescarga,
  adminGuardarCierre,
  adminListaAnotaciones,
  adminListaCierres,
  adminMarcarPagada,
  adminResumen,
} from "./queries/admin";
import { decryptSecret } from "./crypto";

/** Router del panel de operación Kickoff — solo rol admin. */
export const adminRouter = createRouter({
  /** Bandeja: todas las solicitudes con cliente y gestión + contadores. */
  resumen: adminQuery.query(() => adminResumen()),

  cambiarEstadoSolicitud: adminQuery
    .input(
      z.object({
        id: z.number().int().positive(),
        status: z.enum(["solicitada", "en_curso", "resuelta", "sin_efecto"]),
      }),
    )
    .mutation(({ input }) => adminActualizarSolicitud(input.id, input.status)),

  /** Cotiza el valor exacto de una solicitud y adjunta el link de pago con tarjeta. Avisa al cliente por su canal. */
  cotizar: adminQuery
    .input(
      z.object({
        id: z.number().int().positive(),
        valorCotizado: z.number().int().min(0),
        // Solo https: el link se pinta como href en la vista del cliente
        pagoUrl: z.string().url().max(500).startsWith("https://").optional(),
      }),
    )
    .mutation(async ({ input }) => {
      await adminCotizarSolicitud(input.id, input.valorCotizado, input.pagoUrl ?? null);
      // Aviso por WhatsApp/mail según preferencia del cliente (nunca bloquea la cotización)
      try {
        const resumen = await adminResumen();
        const sol = resumen.solicitudes.find((s) => s.id === input.id);
        if (sol?.cliente && sol.gestion) {
          const pref = await getNotifPref(sol.cliente.id);
          if (pref?.activa) {
            await notificar({
              canal: pref.canal,
              whatsapp: pref.whatsapp,
              email: pref.email,
              mensaje: plantillas.cotizacionLista(
                sol.gestion.titulo,
                `$${input.valorCotizado.toLocaleString("es-CL")}`,
              ),
              asunto: `KickoffIVA — cotización lista: ${sol.gestion.titulo}`,
            });
          }
        }
      } catch (e) {
        console.log("[notif] aviso cotización no enviado:", (e as Error).message);
      }
      return { ok: true };
    }),

  /** Confirma el pago con tarjeta: la gestión entra en curso. */
  marcarPagada: adminQuery
    .input(z.object({ id: z.number().int().positive() }))
    .mutation(({ input }) => adminMarcarPagada(input.id)),

  /** Descarga un antecedente subido por el cliente (base64). */
  docDescarga: adminQuery
    .input(z.object({ docId: z.number().int().positive() }))
    .query(async ({ input }) => {
      const doc = await adminDocDescarga(input.docId);
      if (!doc) return doc;
      // Los docs nuevos se guardan cifrados ("v1."/"v2."); los antiguos
      // quedaron en base64 plano y se devuelven tal cual (legado).
      if (doc.contenido.startsWith("v1.") || doc.contenido.startsWith("v2.")) {
        return { ...doc, contenido: decryptSecret(doc.contenido) };
      }
      return doc;
    }),

  /** Cierres recientes de un cliente (para cargar/ver cifras reales). */
  cierresCliente: adminQuery
    .input(z.object({ userId: z.number().int().positive() }))
    .query(({ input }) => adminListaCierres(input.userId)),

  /** Carga o corrige el cierre de un período (calcula IVA automáticamente). */
  guardarCierre: adminQuery
    .input(
      z.object({
        userId: z.number().int().positive(),
        period: z.string().regex(/^\d{4}-\d{2}$/, "Período debe ser YYYY-MM"),
        ventasNetas: z.number().int().min(0),
        comprasNetas: z.number().int().min(0),
        ppm: z.number().int().min(0),
        retenciones: z.number().int().min(0),
        status: z.enum(["en_curso", "cerrado", "pagada", "vencida"]),
        folio: z.string().max(40).optional(),
      }),
    )
    .mutation(({ input }) =>
      adminGuardarCierre(input.userId, input.period, {
        ventasNetas: input.ventasNetas,
        comprasNetas: input.comprasNetas,
        ppm: input.ppm,
        retenciones: input.retenciones,
        status: input.status,
        folio: input.folio ?? null,
      }),
    ),

  anotacionesCliente: adminQuery
    .input(z.object({ userId: z.number().int().positive() }))
    .query(({ input }) => adminListaAnotaciones(input.userId)),

  crearAnotacion: adminQuery
    .input(
      z.object({
        userId: z.number().int().positive(),
        titulo: z.string().min(3).max(200),
        origen: z.string().max(60).default("SII"),
        monto: z.number().int().min(0).default(0),
        fechaOrigen: z.string().regex(/^\d{4}-\d{2}-\d{2}$/),
      }),
    )
    .mutation(({ input }) =>
      adminCrearAnotacion({
        userId: input.userId,
        titulo: input.titulo,
        origen: input.origen,
        monto: input.monto,
        fechaOrigen: new Date(`${input.fechaOrigen}T12:00:00`),
        status: "vigente",
      }),
    ),

  cambiarEstadoAnotacion: adminQuery
    .input(
      z.object({
        id: z.number().int().positive(),
        status: z.enum(["vigente", "en_tramite", "levantada"]),
      }),
    )
    .mutation(({ input }) => adminActualizarAnotacion(input.id, input.status)),

  catalogo: adminQuery.query(() => adminCatalogo()),

  actualizarPrecio: adminQuery
    .input(z.object({ gestionId: z.number().int().positive(), precio: z.number().int().min(0) }))
    .mutation(({ input }) => adminActualizarPrecio(input.gestionId, input.precio)),
});
