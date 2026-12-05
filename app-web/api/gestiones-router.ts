import { z } from "zod";
import { createRouter, authedQuery } from "./middleware";
import {
  crearSolicitud,
  getCatalogo,
  getMisSolicitudes,
  tipoAdjuntoPermitido,
} from "./queries/gestiones";

export const gestionesRouter = createRouter({
  /** Catálogo de gestiones con precio fijo y plazo. */
  catalogo: authedQuery.query(() => getCatalogo()),

  /** Solicitudes del cliente autenticado, con la gestión asociada. */
  mias: authedQuery.query(({ ctx }) => getMisSolicitudes(ctx.user.id)),

  /**
   * Solicita una gestión del catálogo (opcionalmente sobre una anotación, con antecedentes adjuntos).
   * crearSolicitud rechaza: anotación demo o con gestión abierta, más de 10 solicitudes/día, adjuntos fuera de lista blanca.
   */
  solicitar: authedQuery
    .input(
      z.object({
        slug: z.string().min(1),
        detalle: z.string().max(2000).optional(),
        anotacionId: z.number().int().positive().optional(),
        docs: z
          .array(
            z
              .object({
                nombre: z.string().min(1).max(200),
                tipo: z.string().max(100),
                tamano: z.number().int().min(0),
                contenido: z.string().max(2_100_000),
              })
              // Lista blanca: pdf, jpg, jpeg, png (extensión + MIME)
              .refine((d) => tipoAdjuntoPermitido(d.nombre, d.tipo) !== null, {
                message: "Solo se aceptan archivos PDF, JPG o PNG",
              }),
          )
          .max(3)
          .optional(),
      }),
    )
    .mutation(({ ctx, input }) =>
      crearSolicitud(
        ctx.user.id,
        input.slug,
        input.detalle ?? null,
        input.anotacionId ?? null,
        input.docs ?? [],
      ),
    ),
});
