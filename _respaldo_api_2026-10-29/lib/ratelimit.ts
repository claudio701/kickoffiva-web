/**
 * Rate limiting en memoria (ventana deslizante por IP), sin dependencias.
 *
 * Cada instancia de rateLimit() lleva su propio registro de timestamps por
 * IP. Es por proceso: si hay varias réplicas detrás de un balanceador, el
 * límite efectivo se multiplica (suficiente para frenar abuso básico).
 */
import type { MiddlewareHandler } from "hono";

export function rateLimit(opts: { windowMs: number; max: number }): MiddlewareHandler {
  const { windowMs, max } = opts;
  const hits = new Map<string, number[]>();

  // Limpieza periódica de IPs sin actividad para no crecer sin tope
  setInterval(() => {
    const corte = Date.now() - windowMs;
    for (const [ip, ts] of hits) {
      const vivos = ts.filter((t) => t > corte);
      if (vivos.length === 0) hits.delete(ip);
      else hits.set(ip, vivos);
    }
  }, windowMs).unref();

  return async (c, next) => {
    const ip =
      c.req.header("x-forwarded-for")?.split(",")[0].trim() ||
      c.req.header("x-real-ip") ||
      "desconocida";
    const ahora = Date.now();
    const corte = ahora - windowMs;
    const ts = (hits.get(ip) ?? []).filter((t) => t > corte);
    if (ts.length >= max) {
      console.log(`[ratelimit] 429 para ${ip} (${ts.length}/${max} en ${windowMs} ms)`);
      return c.json({ error: "Demasiadas solicitudes, intenta más tarde" }, 429);
    }
    ts.push(ahora);
    hits.set(ip, ts);
    return next();
  };
}
