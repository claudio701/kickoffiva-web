/**
 * Rate limiting en memoria (ventana deslizante por IP), sin dependencias.
 *
 * Cada instancia de rateLimit() lleva su propio registro de timestamps por
 * IP. Es por proceso: si hay varias réplicas detrás de un balanceador, el
 * límite efectivo se multiplica (suficiente para frenar abuso básico).
 */
import type { MiddlewareHandler } from "hono";

const MAX_IPS = 50_000;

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
    // El primer valor de X-Forwarded-For lo controla el cliente: se usa la IP
    // que fija Cloudflare o, si no, la última entrada que agregó el proxy.
    const ip =
      c.req.header("cf-connecting-ip") ||
      c.req.header("x-real-ip") ||
      c.req.header("x-forwarded-for")?.split(",").pop()?.trim() ||
      "desconocida";
    if (!hits.has(ip) && hits.size >= MAX_IPS) hits.clear(); // tope de memoria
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
