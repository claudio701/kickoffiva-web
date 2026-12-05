import { z } from "zod";
import { and, eq } from "drizzle-orm";
import { solicitudesGestion } from "@db/schema";
import { createRouter, authedQuery, errorUsuario } from "./middleware";
import { getDb } from "./queries/connection";
import { crearTransaccion, generarBuyOrder, webpayAmbiente } from "./webpay";
import { registrarPago, ultimoPagoSolicitud } from "./queries/pagos";

export const pagosRouter = createRouter({
  /** Ambiente Webpay activo (para mostrar sello de pruebas mientras no haya producción) */
  ambiente: authedQuery.query(() => ({ ambiente: webpayAmbiente() })),

  /**
   * Inicia el pago con tarjeta de una solicitud cotizada.
   * El monto se toma SIEMPRE de la cotización guardada — nunca del cliente.
   * Devuelve { url, token } para redirigir a Webpay con un formulario POST.
   */
  iniciar: authedQuery
    .input(z.object({ solicitudId: z.number().int().positive() }))
    .mutation(async ({ ctx, input }) => {
      const db = getDb();
      const sol = await db.query.solicitudesGestion.findFirst({
        where: and(
          eq(solicitudesGestion.id, input.solicitudId),
          eq(solicitudesGestion.userId, ctx.user.id),
        ),
      });
      if (!sol) throw errorUsuario("Solicitud no encontrada");
      if (sol.pagadaAt) throw errorUsuario("Esta solicitud ya está pagada");
      if (sol.valorCotizado == null || sol.valorCotizado <= 0) {
        throw errorUsuario("Aún no tiene valor cotizado — te avisaremos cuando esté lista");
      }

      // Si ya hay un pago autorizado, no crear otro
      const previo = await ultimoPagoSolicitud(sol.id);
      if (previo?.status === "autorizada") throw errorUsuario("Esta solicitud ya está pagada");

      const baseUrl = process.env.PUBLIC_URL ?? new URL(ctx.req.url).origin;
      const buyOrder = generarBuyOrder(sol.id);
      const { token, url } = await crearTransaccion({
        buyOrder,
        sessionId: `u${ctx.user.id}`,
        monto: sol.valorCotizado,
        returnUrl: `${baseUrl}/api/webpay/retorno`,
      });
      await registrarPago({
        solicitudId: sol.id,
        userId: ctx.user.id,
        buyOrder,
        token,
        monto: sol.valorCotizado,
      });
      return { url, token };
    }),

  /** Estado del último pago de una solicitud del cliente */
  estado: authedQuery
    .input(z.object({ solicitudId: z.number().int().positive() }))
    .query(async ({ ctx, input }) => {
      const pago = await ultimoPagoSolicitud(input.solicitudId);
      if (!pago || pago.userId !== ctx.user.id) return null;
      return {
        status: pago.status,
        monto: pago.monto,
        authorizationCode: pago.authorizationCode,
        cardLast4: pago.cardLast4,
        createdAt: pago.createdAt,
      };
    }),
});
