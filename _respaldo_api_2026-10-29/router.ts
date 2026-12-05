import { adminRouter } from "./admin-router";
import { authRouter } from "./auth-router";
import { gestionesRouter } from "./gestiones-router";
import { ivaRouter } from "./iva-router";
import { notifRouter } from "./notif-router";
import { pagosRouter } from "./pagos-router";
import { siiRouter } from "./sii-router";
import { createRouter, publicQuery } from "./middleware";

export const appRouter = createRouter({
  ping: publicQuery.query(() => ({ ok: true, ts: Date.now() })),
  auth: authRouter,
  iva: ivaRouter,
  notif: notifRouter,
  pagos: pagosRouter,
  sii: siiRouter,
  gestiones: gestionesRouter,
  admin: adminRouter,
});

export type AppRouter = typeof appRouter;
