import { ErrorMessages } from "@contracts/constants";
import { initTRPC, TRPCError } from "@trpc/server";
import type { MiddlewareHandler } from "hono";
import superjson from "superjson";
import { ZodError } from "zod";
import type { TrpcContext } from "./context";
import { env } from "./lib/env";

const MSG_INTERNO = "Error interno. Intenta de nuevo.";

const t = initTRPC.context<TrpcContext>().create({
  transformer: superjson,
  errorFormatter({ shape, error }) {
    // Zod: primer mensaje legible, sin volcar el árbol de issues
    if (error.cause instanceof ZodError) {
      return {
        ...shape,
        message: error.cause.issues[0]?.message ?? "Datos inválidos",
        data: { ...shape.data, stack: undefined },
      };
    }
    // 500: nunca exponer SQL ni detalles internos al cliente
    if (error.code === "INTERNAL_SERVER_ERROR") {
      console.error("[trpc] 500:", error.cause ?? error); // solo en logs del servidor
      return {
        ...shape,
        message: MSG_INTERNO,
        data: { ...shape.data, stack: undefined },
      };
    }
    return shape;
  },
});

/** Error de negocio con mensaje visible para el cliente (400). */
export function errorUsuario(message: string): TRPCError {
  return new TRPCError({ code: "BAD_REQUEST", message });
}

export const createRouter = t.router;
export const publicQuery = t.procedure;

const requireAuth = t.middleware(async (opts) => {
  const { ctx, next } = opts;

  if (!ctx.user) {
    throw new TRPCError({
      code: "UNAUTHORIZED",
      message: ErrorMessages.unauthenticated,
    });
  }

  return next({ ctx: { ...ctx, user: ctx.user } });
});

function requireRole(role: string) {
  return t.middleware(async (opts) => {
    const { ctx, next } = opts;

    if (!ctx.user || ctx.user.role !== role) {
      throw new TRPCError({
        code: "FORBIDDEN",
        message: ErrorMessages.insufficientRole,
      });
    }

    return next({ ctx: { ...ctx, user: ctx.user } });
  });
}

export const authedQuery = t.procedure.use(requireAuth);
export const adminQuery = authedQuery.use(requireRole("admin"));

/* ------------------------------------------------------------------ */
/* Guard anti-CSRF por origen (middleware Hono)                        */
/* ------------------------------------------------------------------ */

/** Host de una URL, o null si está malformada. */
function hostDe(url: string): string | null {
  try {
    return new URL(url).host;
  } catch {
    return null;
  }
}

/**
 * Para métodos que mutan (distintos de GET/HEAD) exige que el header Origin
 * —o Referer si no hay Origin— apunte al mismo host del request o al de
 * PUBLIC_URL. Si no viene ninguno de los dos (clientes no-navegador), solo
 * pasa cuando sec-fetch-site es same-origin, same-site o none. En cualquier
 * otro caso responde 403 JSON. No se auto-registra: boot.ts lo monta.
 */
export function originGuard(): MiddlewareHandler {
  return async (c, next) => {
    const method = c.req.method.toUpperCase();
    if (method === "GET" || method === "HEAD") {
      return next();
    }

    const requestHost = hostDe(c.req.url);
    const publicHost = env.publicUrl ? hostDe(env.publicUrl) : null;

    const fuente = c.req.header("origin") ?? c.req.header("referer");
    if (fuente) {
      const host = hostDe(fuente);
      if (host && (host === requestHost || (publicHost !== null && host === publicHost))) {
        return next();
      }
      return c.json({ error: "Origen de la solicitud no permitido" }, 403);
    }

    const fetchSite = c.req.header("sec-fetch-site");
    if (fetchSite === "same-origin" || fetchSite === "same-site" || fetchSite === "none") {
      return next();
    }
    return c.json({ error: "Origen de la solicitud no permitido" }, 403);
  };
}
