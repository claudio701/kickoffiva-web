import { z } from "zod";
import { createRouter, authedQuery, adminQuery, errorUsuario } from "./middleware";
import { getNotifPref, saveNotifPref } from "./queries/notificaciones";
import { notificar, plantillas } from "./notify";

/** Celular chileno normalizado a "569XXXXXXXX" (acepta 912345678, 9 1234 5678, +56912345678). Mismo criterio que Notificaciones.tsx. */
const wspSchema = z
  .preprocess((v) => {
    if (typeof v !== "string") return v;
    const d = v.replace(/\D/g, "");
    return /^9\d{8}$/.test(d) ? `56${d}` : d;
  }, z.string().regex(/^569\d{8}$/, "Celular chileno: 9 1234 5678 o +56912345678"))
  .nullable()
  .optional();

export const notifRouter = createRouter({
  /** Preferencia actual del cliente (canal + destinos, sin secretos) */
  mia: authedQuery.query(({ ctx }) => getNotifPref(ctx.user.id)),

  /** Guarda canal y destinos. WhatsApp o mail, indistintamente (o ambos). */
  guardar: authedQuery
    .input(
      z.object({
        canal: z.enum(["whatsapp", "mail", "ambos"]),
        whatsapp: wspSchema,
        email: z.string().email("Correo inválido").max(320).nullable().optional(),
        activa: z.boolean().default(true),
      }),
    )
    .mutation(async ({ ctx, input }) => {
      // El número solo se guarda si el canal elegido usa WhatsApp
      const whatsapp = input.canal === "mail" ? null : (input.whatsapp ?? null);
      const email = input.email ?? null;
      if ((input.canal === "whatsapp" && !whatsapp) || (input.canal === "mail" && !email)) {
        throw errorUsuario("Falta el destino del canal elegido");
      }
      if (input.canal === "ambos" && (!whatsapp || !email)) {
        throw errorUsuario("Para 'ambos' necesitas número y correo");
      }
      return saveNotifPref(ctx.user.id, input.canal, whatsapp, email, input.activa);
    }),

  /** Estado de configuración de los canales en el servidor (sin exponer claves) */
  estadoCanales: authedQuery.query(() => ({
    whatsapp: !!(process.env.WHATSAPP_TOKEN && process.env.WHATSAPP_PHONE_ID),
    mail: !!(process.env.SMTP_HOST && process.env.SMTP_USER && process.env.SMTP_PASS),
  })),

  /** Admin: enviar un aviso de prueba a un cliente */
  probar: adminQuery
    .input(z.object({ userId: z.number().int().positive() }))
    .mutation(async ({ input }) => {
      const pref = await getNotifPref(input.userId);
      if (!pref || !pref.activa) throw errorUsuario("El cliente no tiene notificaciones activas");
      const resultados = await notificar({
        canal: pref.canal,
        whatsapp: pref.whatsapp,
        email: pref.email,
        mensaje: "KickoffIVA: prueba de notificación ✅ Si recibiste esto, tus avisos del SII llegarán por aquí.",
        asunto: "KickoffIVA — prueba de notificación",
      });
      return resultados;
    }),

  /** Admin: avisar a un cliente que su cotización está lista */
  avisarCotizacion: adminQuery
    .input(z.object({ userId: z.number().int().positive(), gestion: z.string().max(160), valor: z.number().int() }))
    .mutation(async ({ input }) => {
      const pref = await getNotifPref(input.userId);
      if (!pref || !pref.activa) return [{ ok: false, canal: "ninguno" as const, detalle: "Sin notificaciones activas" }];
      const valor = `$${input.valor.toLocaleString("es-CL")}`;
      return notificar({
        canal: pref.canal,
        whatsapp: pref.whatsapp,
        email: pref.email,
        mensaje: plantillas.cotizacionLista(input.gestion, valor),
        asunto: `KickoffIVA — cotización lista: ${input.gestion}`,
      });
    }),
});
