import { Hono } from "hono";
import { bodyLimit } from "hono/body-limit";
import type { HttpBindings } from "@hono/node-server";
import { fetchRequestHandler } from "@trpc/server/adapters/fetch";
import { appRouter } from "./router";
import { createContext } from "./context";
import { env } from "./lib/env";
import { createOAuthCallbackHandler, createOAuthLoginHandler } from "./kimi/auth";
import { originGuard } from "./middleware";
import { rateLimit } from "./lib/ratelimit";
import { Paths } from "@contracts/constants";

const app = new Hono<{ Bindings: HttpBindings }>();

// 10 MB: holgado para documentos base64 (~1,5 MB ×3) sin exponer el servidor
app.use(bodyLimit({ maxSize: 10 * 1024 * 1024 }));
app.use(Paths.oauthCallback, rateLimit({ windowMs: 60_000, max: 60 }));
app.use(Paths.oauthLogin, rateLimit({ windowMs: 60_000, max: 60 }));
app.get(Paths.oauthCallback, createOAuthCallbackHandler());
// Inicio de login OAuth: genera nonce + state firmado (anti-CSRF) y redirige al authorize.
app.get(Paths.oauthLogin, createOAuthLoginHandler());

/* ------------------------------------------------------------------ */
/* Retorno de Webpay Plus: Transbank redirige al tarjetahabiente aquí  */
/* con POST (formulario) tras pagar, rechazar o abortar.               */
/* ------------------------------------------------------------------ */
async function retornoWebpay(c: any) {
  const { confirmarTransaccion } = await import("./webpay");
  const { cerrarPago, marcarAbortada, pagoPorToken } = await import("./queries/pagos");
  const { getNotifPref } = await import("./queries/notificaciones");
  const { notificar } = await import("./notify");

  // Transbank envía token_ws en POST (form) o GET (query) según el flujo.
  // En aborto/timeout vienen TBK_* sin token_ws. Se lee el cuerpo una sola vez.
  let tokenWs: string | null = null;
  let tbkToken: string | null = null;
  if (c.req.method === "POST") {
    const form = await c.req.parseBody();
    tokenWs = typeof form.token_ws === "string" ? form.token_ws : null;
    tbkToken = typeof form.TBK_TOKEN === "string" ? form.TBK_TOKEN : null;
  } else {
    tokenWs = c.req.query("token_ws") ?? null;
    tbkToken = c.req.query("TBK_TOKEN") ?? null;
  }

  try {
    // Si vienen ambos (pago con timeout intermedio), manda token_ws: se hace commit
    if (tokenWs) {
      // Solo se hace commit de transacciones propias y abiertas; un retorno
      // repetido (recarga) muestra el estado ya registrado sin volver a Transbank
      const previo = await pagoPorToken(tokenWs);
      if (!previo) return c.redirect("/app?pago=invalida");
      if (previo.status !== "creada") return c.redirect(`/app?pago=${previo.status}`);
      const resultado = await confirmarTransaccion(tokenWs);
      const pago = await cerrarPago(tokenWs, resultado);
      // cerrarPago devuelve el status efectivo (autorizada solo si el monto cuadró)
      if (pago && pago.status === "autorizada") {
        // Avisa al cliente por su canal: pago confirmado, gestión en curso
        try {
          const pref = await getNotifPref(pago.userId);
          if (pref?.activa) {
            const monto = `$${resultado.monto.toLocaleString("es-CL")}`;
            await notificar({
              canal: pref.canal,
              whatsapp: pref.whatsapp,
              email: pref.email,
              mensaje: `KickoffIVA: pago recibido ✅ ${monto} — tu gestión ya está en curso. Te avisamos cada avance.`,
              asunto: "KickoffIVA — pago recibido, gestión en curso",
            });
          }
        } catch (e) {
          console.log("[notif] aviso pago no enviado:", (e as Error).message);
        }
        return c.redirect("/app?pago=autorizada");
      }
      return c.redirect("/app?pago=rechazada");
    }
    if (tbkToken) {
      await marcarAbortada(tbkToken);
      return c.redirect("/app?pago=abortada");
    }
    return c.redirect("/app?pago=invalida");
  } catch (e) {
    console.log("[webpay] retorno:", (e as Error).message);
    return c.redirect("/app?pago=error");
  }
}
app.use("/api/webpay/*", rateLimit({ windowMs: 60_000, max: 30 }));
app.post("/api/webpay/retorno", retornoWebpay);
app.get("/api/webpay/retorno", retornoWebpay);

// Anti-CSRF por origen + rate limit antes de cualquier procedimiento tRPC
app.use("/api/trpc/*", originGuard());
// Holgado: en Chile los móviles salen por CGNAT y muchos usuarios comparten IP
app.use("/api/trpc/*", rateLimit({ windowMs: 60_000, max: 600 }));
app.use("/api/trpc/*", async (c) => {
  return fetchRequestHandler({
    endpoint: "/api/trpc",
    req: c.req.raw,
    router: appRouter,
    createContext,
  });
});
app.all("/api/*", (c) => c.json({ error: "Not Found" }, 404));

export default app;

if (env.isProduction) {
  const { serve } = await import("@hono/node-server");
  const { serveStaticFiles } = await import("./lib/vite");
  serveStaticFiles(app);

  const port = parseInt(process.env.PORT || "3000");
  serve({ fetch: app.fetch, port }, () => {
    console.log(`Server running on http://localhost:${port}/`);
  });

  const { iniciarCron } = await import("./cron");
  iniciarCron();
}
