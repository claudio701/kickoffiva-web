/* KickoffIVA en Cloudflare. Tres modos (ver «entrada», al final):
   - Puerta: con ORIGEN_GCP, todo el sitio lo atiende el sistema completo en Google Cloud (Cloud Run).
   - Vista previa: lo que empieza con /2 sale de las páginas estáticas de dist/2.
   - Puente: sin ORIGEN_GCP, páginas estáticas de dist/ y solicitudes de revisión gratis sobre la base D1
     (mismas reglas que app/rutas/revision.py).

   La petición «No más abusos» es voluntaria (reabierta el 24-11-2026; estuvo cerrada desde el 21-11). Las firmas
   las recibe y las confirma solo la aplicación (app/rutas/firmas.py):
   - Puerta y vista previa: POST /api/firmas y POST /api/firmas/confirmar pasan a Google Cloud como todo lo demás.
   - Puente (sin ORIGEN_GCP): este Worker no tiene cómo recibir ni confirmar firmas (no las guarda, no las cuenta
     y no envía correos de la campaña). Lo dice tal cual, con un 503 y un aviso (AVISO_FIRMAS); las páginas
     /firma y /firma/confirmar de la copia estática traen ese mismo aviso arriba (lo pone armar.py). Nunca
     responde que la petición está cerrada. Las firmas anteriores al 21-11 siguen en la tabla `firmas` de D1,
     cifradas.

   Seguridad:
   - Datos personales cifrados con AES-256-GCM (llave LLAVE_DATOS, secreto del Worker) con contexto (AAD).
   - RUT, correo e IP se guardan solo como HMAC-SHA256 (llave LLAVE_INDICE).
   - Control de origen en cada escritura; límite por IP; consentimientos que no se pueden modificar ni borrar.
   Todo lo demás (páginas, archivos) lo sirven los «assets» del Worker. */
import TEXTOS from "./textos.json";

const ORIGENES = new Set(["https://www.kickoffiva.cl", "https://kickoffiva.cl"]);
const MAX_REVISION_IP_HORA = 8;
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;
const AVISO_MIVA = "Por ahora esto no está disponible. Escríbenos por WhatsApp al +56 9 9001 4371.";
// Remitente de los avisos (decisión del dueño, 21-11-2026). Igual que app/config.py (_remitente_avisos): la
// variable REMITENTE manda, salvo que todavía nombre la petición; ningún correo sale ya con ese nombre.
const REMITENTE_AVISOS = "KickoffIVA <avisos@kickoffiva.cl>";
const remitenteDe = env => {
  const r = String(env.REMITENTE || "").trim();
  return r && !/abusos/i.test(r) ? r : REMITENTE_AVISOS;
};
// Lo que lee quien intenta firmar o confirmar en el sitio puente (sin el servidor de Google Cloud)
const AVISO_FIRMAS = "Por ahora esta página no puede recibir ni confirmar firmas. Intenta de nuevo más tarde o " +
  "escríbenos por WhatsApp al +56 9 9001 4371.";

// ---------- utilidades ----------
const enc = new TextEncoder();
const b64 = buf => btoa(String.fromCharCode(...new Uint8Array(buf)));
const deB64 = s => Uint8Array.from(atob(s), c => c.charCodeAt(0));
const hex = buf => [...new Uint8Array(buf)].map(b => b.toString(16).padStart(2, "0")).join("");
const json = (cuerpo, status = 200, extra = {}) => new Response(JSON.stringify(cuerpo), {
  status, headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store", ...extra },
});
const error = (mensaje, status) => json({ error: mensaje }, status);
const ahoraIso = () => new Date().toISOString();
const limpio = t => String(t || "").replace(/\s+/g, " ").trim();

function rutNormalizado(t) {
  const s = String(t || "").replace(/[^0-9kK]/g, "").toUpperCase();
  if (s.length < 2 || s.length > 9) return null;
  const cuerpo = s.slice(0, -1), dv = s.slice(-1);
  if (!/^\d+$/.test(cuerpo) || +cuerpo < 1000000) return null;
  let suma = 0, m = 2;
  for (let i = cuerpo.length - 1; i >= 0; i--) { suma += +cuerpo[i] * m; m = m === 7 ? 2 : m + 1; }
  const r = 11 - (suma % 11), esperado = r === 11 ? "0" : r === 10 ? "K" : String(r);
  return dv === esperado ? `${+cuerpo}-${dv}` : null;
}

class Cripto {
  constructor(env) { this.env = env; }
  async llaves() {
    if (this._ll) return this._ll;
    const datos = await crypto.subtle.importKey("raw", deB64(this.env.LLAVE_DATOS), "AES-GCM", false, ["encrypt"]);
    const indice = await crypto.subtle.importKey("raw", deB64(this.env.LLAVE_INDICE), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
    return (this._ll = { datos, indice });
  }
  async cifrar(obj, contexto) {
    const { datos } = await this.llaves();
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const ct = await crypto.subtle.encrypt({ name: "AES-GCM", iv, additionalData: enc.encode(contexto) }, datos,
      enc.encode(JSON.stringify(obj)));
    return `cf1.${b64(iv)}.${b64(ct)}`;
  }
  async indice(valor, contexto) {
    const { indice } = await this.llaves();
    return hex(await crypto.subtle.sign("HMAC", indice, enc.encode(`${contexto}:${valor}`)));
  }
}

function origenValido(req, env) {
  const permitidos = new Set(ORIGENES);
  if (env.ORIGEN_DEV) permitidos.add(env.ORIGEN_DEV);   // solo en pruebas locales (.dev.vars)
  const o = req.headers.get("Origin");
  if (o) return permitidos.has(o);
  const ref = req.headers.get("Referer") || "";
  return [...permitidos].some(x => ref.startsWith(x + "/"));
}
const ipDe = req => req.headers.get("CF-Connecting-IP") || "0.0.0.0";

async function consentimiento(env, titular, tipo, otorgado, origen, ipHash) {
  const t = TEXTOS[tipo];
  await env.DB.prepare("INSERT INTO consentimientos (titular_hash, tipo, otorgado, version_texto, texto_hash, origen, ip_hash, creado) VALUES (?,?,?,?,?,?,?,?)")
    .bind(titular, tipo, otorgado ? 1 : 0, t.version, t.hash, origen, ipHash, ahoraIso()).run();
}

async function enviarCorreo(env, para, asunto, texto) {
  if (env.CORREO_SIMULADO === "1") { console.log(`[correo simulado] para=${para} asunto=${asunto}\n${texto}`); return; }
  const r = await fetch("https://api.resend.com/emails", {
    method: "POST",
    headers: { Authorization: `Bearer ${env.RESEND_API_KEY}`, "Content-Type": "application/json" },
    body: JSON.stringify({ from: remitenteDe(env), to: [para], subject: asunto, text: texto }),
  });
  if (!r.ok) throw new Error(`Resend ${r.status}`);
}

// ---------- petición «No más abusos»: el sitio puente no recibe firmas ----------
// Solo para el modo puente (sin ORIGEN_GCP): las firmas las recibe y confirma la aplicación, y aquí no está. Se
// responde 503 (no disponible por ahora; nunca 410 ni «cerrada») sin leer el cuerpo, sin tocar la base y sin enviar
// correo. Devuelve null si la solicitud no es una firma ni una confirmación.
function firmasSinServidor(ruta, metodo) {
  if (metodo !== "POST") return null;
  if (ruta === "/api/firmas") return error(AVISO_FIRMAS, 503);   // el formulario muestra este texto bajo el botón
  if (ruta === "/api/firmas/confirmar") {
    // llega como formulario desde el botón del correo: texto simple, legible sin JavaScript
    return new Response(AVISO_FIRMAS, {
      status: 503, headers: { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store" },
    });
  }
  return null;
}

// ---------- revisión tributaria gratis ----------
async function revision(req, env) {
  if (!origenValido(req, env)) return error("Origen no permitido.", 403);
  let d; try { d = await req.json(); } catch { return error("Solicitud inválida.", 400); }
  const nombre = limpio(d.nombre), email = limpio(d.email).toLowerCase();
  const telefono = String(d.telefono || "").replace(/[^\d+]/g, "");
  if (nombre.length < 2 || /\d/.test(nombre) || nombre.length > 120) return error("Escribe tu nombre (solo letras).", 422);
  const rut = rutNormalizado(d.rut);
  if (!rut) return error("Revisa el RUT: el dígito verificador no coincide.", 422);
  if (!EMAIL_RE.test(email) || email.length > 160) return error("Revisa tu correo.", 422);
  if (telefono && !/^(\+?56)?9\d{8}$/.test(telefono)) return error("Revisa tu WhatsApp: debe ser un celular chileno (ej: +56 9 1234 5678).", 422);
  if (!d.acepta) return error("Para revisar tu situación necesitamos tu autorización (la casilla).", 422);

  const c = new Cripto(env);
  const ipHash = await c.indice(ipDe(req), "ip");
  const haceUnaHora = new Date(Date.now() - 3600e3).toISOString();
  const rec = await env.DB.prepare("SELECT COUNT(*) AS n FROM solicitudes_revision WHERE ip_hash = ? AND creada > ?").bind(ipHash, haceUnaHora).first();
  if ((rec?.n || 0) >= MAX_REVISION_IP_HORA) return error("Demasiadas solicitudes desde esta conexión. Intenta en una hora.", 429);

  const id = "REV-" + hex(crypto.getRandomValues(new Uint8Array(4)));
  const queP = String(d.que_pasa || "").slice(0, 1000).trim();
  const origen = "web";   // como app/rutas/revision.py: todo pedido que entra por esta ruta es del formulario web
  await env.DB.prepare("INSERT INTO solicitudes_revision (id, datos_cifrados, rut_hash, mandato, origen, ip_hash, creada) VALUES (?,?,?,?,?,?,?)")
    .bind(id, await c.cifrar({ nombre, rut, email, telefono, que_pasa: queP }, "revision.datos"), await c.indice(rut, "rut"),
      d.mandato ? 1 : 0, origen, ipHash, ahoraIso()).run();
  await consentimiento(env, await c.indice(email, "email"), "revision_gratis", true, origen, ipHash);

  // Aviso al equipo (la persona pidió que la contacten) y acuse a la persona
  const avisos = [];
  if (env.AVISOS_A) {
    avisos.push(enviarCorreo(env, env.AVISOS_A, `Nueva revisión gratis ${id}`,
      `Nueva solicitud de revisión tributaria gratis (${id}).\n\nNombre: ${nombre}\nRUT: ${rut}\nCorreo: ${email}\n` +
      `WhatsApp: ${telefono || "—"}\nQuiere dar Mandatario Digital: ${d.mandato ? "sí" : "no"}\nOrigen: ${origen}\n\n` +
      `Qué le pasa:\n${queP || "—"}\n\nResponder dentro de 24 horas hábiles. Si quiere dar el mandato, enviarle ` +
      `nombre y RUT del profesional a cargo (el mandato digital se da a una persona natural, art. 9 CT).`));
  }
  avisos.push(enviarCorreo(env, email, "Recibimos tu solicitud de revisión gratis",
    `Hola ${nombre.split(" ")[0]}:\n\nRecibimos tu solicitud de revisión tributaria gratis (${id}). Te escribimos dentro ` +
    `de 24 horas hábiles.\n\n` + (d.mandato
      ? "Como quieres darnos el Mandatario Digital, en ese correo te enviamos el nombre y RUT del profesional a cargo: " +
        "por ley el mandato digital del SII se da a una persona, no a una empresa (C. Tributario, art. 9).\n\n"
      : "") + `KickoffIVA · Consultora Kickoff · www.kickoffiva.cl`));
  const resultados = await Promise.allSettled(avisos);
  resultados.filter(r => r.status === "rejected").forEach(r => console.error("aviso de revisión no enviado", String(r.reason)));
  return json({ ok: true, id }, 201);
}

// ---------- entrada ----------
// Con ORIGEN_GCP definido, todo el sitio lo atiende el sistema completo en Google Cloud (Cloud Run):
// este Worker solo hace de puerta, con la protección de Cloudflare, y pasa la IP real del visitante.
async function aGoogle(req, env) {
  const url = new URL(req.url);
  const destino = new URL(url.pathname + url.search, env.ORIGEN_GCP);
  const h = new Headers(req.headers);
  h.set("X-Kio-IP", req.headers.get("CF-Connecting-IP") || "");
  h.set("X-Forwarded-Host", url.host);
  h.set("X-Forwarded-Proto", "https");
  if (env.PROXY_SECRETO) h.set("X-Kio-Proxy", env.PROXY_SECRETO);
  h.delete("host");
  const r = await fetch(destino, { method: req.method, headers: h, body: ["GET", "HEAD"].includes(req.method) ? undefined : req.body, redirect: "manual" });
  // las redirecciones de la app apuntan a su propia dirección: se devuelven con www.kickoffiva.cl
  const loc = r.headers.get("Location");
  if (loc && loc.startsWith(env.ORIGEN_GCP)) {
    const nuevo = new Response(r.body, r);
    nuevo.headers.set("Location", loc.replace(env.ORIGEN_GCP.replace(/\/$/, ""), `https://${url.host}`));
    return nuevo;
  }
  return r;
}

// ---------- vista previa de la versión nueva: www.kickoffiva.cl/2 ----------
// Páginas estáticas armadas con armar_previa.py (dist/2). No toca el sitio oficial: todo lo que no empieza con /2
// sigue igual. Las llamadas /2/api/... las atiende el mismo servidor de la página oficial, así el registro con
// correo, el ingreso y los formularios funcionan de verdad. Lo que el servidor oficial todavía no tiene
// (llega con la versión nueva) responde con un aviso en vez de fallar. Las firmas de la petición (/2/api/firmas y
// /2/api/firmas/confirmar) van también al servidor oficial; al confirmar, la redirección vuelve dentro de /2.
const AVISO_PREVIA = "Esto todavía no está disponible en la vista previa: se activa cuando la versión nueva pase " +
  "a ser la oficial.";
const SOLO_VERSION_NUEVA = /^\/api\/(sii\/|auth\/codigo|auth\/registro-(celular|correo)|abogado\/)/;
async function vistaPrevia(req, env, url) {
  const p = url.pathname;
  if (p.startsWith("/2/api/")) {
    const ruta = p.slice(2);                                                      // "/api/...", como en el sitio oficial
    if (ruta === "/api/chat/feedback") return json({ ok: true });
    if (!env.ORIGEN_GCP) {   // sin servidor oficial detrás, la vista previa tampoco puede recibir firmas: se dice igual
      const sinServidor = firmasSinServidor(ruta, req.method);
      if (sinServidor) return sinServidor;
    }
    if (SOLO_VERSION_NUEVA.test(ruta) || !env.ORIGEN_GCP) return error(AVISO_PREVIA, 503);
    const destino = new URL(url); destino.pathname = ruta;
    const r = await aGoogle(new Request(destino, req), env);
    // si el servidor redirige a una página (por ejemplo tras confirmar una firma), se sigue dentro de /2
    const loc = r.headers.get("Location");
    if (loc && loc.startsWith("/") && !loc.startsWith("/2/")) {
      const salida = new Response(r.body, r); salida.headers.set("Location", "/2" + loc); return salida;
    }
    return r;
  }
  const r = await env.ASSETS.fetch(req);
  const salida = new Response(r.body, r);
  salida.headers.set("X-Robots-Tag", "noindex, nofollow");   // que Google no muestre la vista previa
  if ((salida.headers.get("Content-Type") || "").trim() === "text/html") salida.headers.set("Content-Type", "text/html; charset=utf-8");
  return salida;
}

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    if (url.protocol === "http:") {
      url.protocol = "https:";
      return Response.redirect(url.toString(), 301);
    }
    // La petición es voluntaria y está abierta: en la vista previa y en el modo puerta, las firmas y las
    // confirmaciones pasan a la aplicación como cualquier otra solicitud
    if (url.pathname === "/2" || url.pathname.startsWith("/2/")) return vistaPrevia(req, env, url);
    if (env.ORIGEN_GCP) return aGoogle(req, env);
    const p = url.pathname, m = req.method;
    if (!p.startsWith("/api/")) return env.ASSETS.fetch(req);
    try {
      if (p === "/api/revision" && m === "POST") return await revision(req, env);
      // modo puente: aquí no hay aplicación que reciba firmas; se dice con verdad (503 y un aviso)
      const sinServidor = firmasSinServidor(p, m);
      if (sinServidor) return sinServidor;
      if (p.startsWith("/api/firmas")) return error("No encontrado.", 404);   // nada que leer: el número de firmas no se publica (en la app: 404 o 405)
      return error(AVISO_MIVA, 503);   // Mi IVA, cuentas y chat: con el servidor de Google Cloud
    } catch (e) {
      console.error("error en", p, String(e && e.stack || e));
      return error("Tuvimos un problema. Intenta de nuevo en unos minutos.", 500);
    }
  },
};
