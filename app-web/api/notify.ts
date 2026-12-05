/**
 * Notificaciones KickoffIVA — WhatsApp o correo, indistintamente.
 *
 * Canales (se configuran por variables de entorno; si falta uno, se usa el otro):
 * - WhatsApp: Meta WhatsApp Cloud API (WHATSAPP_TOKEN + WHATSAPP_PHONE_ID).
 *   Sin plantilla aprobada solo llega si el cliente escribió en las últimas 24 h
 *   (ventana de servicio); con plantilla aprobada llega siempre.
 * - Correo: SMTP (SMTP_HOST/PORT/USER/PASS/FROM) — Gmail con contraseña de
 *   aplicación, Brevo, SendGrid SMTP, etc.
 *
 * Nunca lanza: devuelve { ok, canal, detalle } y registra en log. Una
 * notificación fallida no puede botar una operación de la app.
 */

import nodemailer from "nodemailer";

export type CanalNotif = "whatsapp" | "mail" | "ambos";

export interface ResultadoEnvio {
  ok: boolean;
  canal: "whatsapp" | "mail" | "ninguno";
  detalle: string;
}

/* ---------------- WhatsApp: Meta Cloud API ---------------- */

async function enviarWhatsApp(numero: string, mensaje: string): Promise<ResultadoEnvio> {
  const token = process.env.WHATSAPP_TOKEN;
  const phoneId = process.env.WHATSAPP_PHONE_ID;
  if (!token || !phoneId) {
    return { ok: false, canal: "whatsapp", detalle: "WhatsApp no configurado (faltan WHATSAPP_TOKEN / WHATSAPP_PHONE_ID)" };
  }
  // Normaliza: "+56 9 1234 5678" → "56912345678"
  const to = numero.replace(/\D/g, "");
  // Con plantilla aprobada (WHATSAPP_TEMPLATE) el mensaje llega siempre;
  // sin ella, Meta solo acepta texto libre dentro de la ventana de 24 h.
  const plantilla = process.env.WHATSAPP_TEMPLATE;
  const cuerpo = plantilla
    ? {
        messaging_product: "whatsapp",
        to,
        type: "template",
        template: {
          name: plantilla,
          language: { code: "es_CL" },
          components: [{ type: "body", parameters: [{ type: "text", text: mensaje }] }],
        },
      }
    : {
        messaging_product: "whatsapp",
        to,
        type: "text",
        text: { preview_url: false, body: mensaje },
      };
  if (!plantilla) {
    console.log("[notif] ADVERTENCIA: sin WHATSAPP_TEMPLATE el texto libre solo llega dentro de la ventana de 24 h; fuera de ella Meta lo rechaza");
  }
  try {
    const res = await fetch(`https://graph.facebook.com/v21.0/${phoneId}/messages`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify(cuerpo),
    });
    const data = (await res.json()) as { messages?: unknown[]; error?: { message?: string } };
    if (!res.ok) {
      return { ok: false, canal: "whatsapp", detalle: `Meta API ${res.status}: ${data.error?.message ?? "error"}` };
    }
    return { ok: true, canal: "whatsapp", detalle: `Enviado a ${to}` };
  } catch (e) {
    return { ok: false, canal: "whatsapp", detalle: `Red: ${(e as Error).message}` };
  }
}

/* ---------------- Correo: SMTP vía nodemailer ---------------- */

async function enviarCorreo(para: string, asunto: string, cuerpo: string): Promise<ResultadoEnvio> {
  const host = process.env.SMTP_HOST;
  const port = Number(process.env.SMTP_PORT ?? 587);
  const user = process.env.SMTP_USER;
  const pass = process.env.SMTP_PASS;
  const from = process.env.SMTP_FROM ?? user;
  if (!host || !user || !pass || !from) {
    return { ok: false, canal: "mail", detalle: "Correo no configurado (faltan SMTP_HOST/USER/PASS/FROM)" };
  }
  try {
    // secure solo en 465 (SSL directo); en 587 nodemailer negocia STARTTLS
    const transport = nodemailer.createTransport({
      host,
      port,
      secure: port === 465,
      auth: { user, pass },
      connectionTimeout: 15_000,
    });
    await transport.sendMail({
      from: `KickoffIVA <${from}>`,
      to: para,
      subject: asunto,
      text: cuerpo,
    });
    return { ok: true, canal: "mail", detalle: `Enviado a ${para}` };
  } catch (e) {
    return { ok: false, canal: "mail", detalle: `SMTP: ${(e as Error).message}` };
  }
}

/* ---------------- Orquestador: canal elegido con fallback ---------------- */

export async function notificar(opts: {
  canal: CanalNotif;
  whatsapp?: string | null;
  email?: string | null;
  mensaje: string;
  asunto?: string;
}): Promise<ResultadoEnvio[]> {
  const { canal, whatsapp, email, mensaje, asunto = "KickoffIVA" } = opts;
  const resultados: ResultadoEnvio[] = [];
  const quiereWsp = (canal === "whatsapp" || canal === "ambos") && !!whatsapp;
  const quiereMail = (canal === "mail" || canal === "ambos") && !!email;

  if (quiereWsp) resultados.push(await enviarWhatsApp(whatsapp!, mensaje));
  if (quiereMail) resultados.push(await enviarCorreo(email!, asunto, mensaje));

  // Fallback indistinto: si el canal elegido falló o no hay destino, probar el otro
  const algoOk = resultados.some((r) => r.ok);
  if (!algoOk && whatsapp && !quiereWsp) resultados.push(await enviarWhatsApp(whatsapp, mensaje));
  if (!resultados.some((r) => r.ok) && email && !quiereMail) resultados.push(await enviarCorreo(email, asunto, mensaje));

  if (resultados.length === 0) {
    resultados.push({ ok: false, canal: "ninguno", detalle: "Sin destino configurado" });
  }
  for (const r of resultados) {
    console.log(`[notif] ${r.ok ? "OK" : "FAIL"} ${r.canal}: ${r.detalle}`);
  }
  return resultados;
}

/* ---------------- Mensajes de plantilla ---------------- */

export const plantillas = {
  cierreListo: (periodo: string, iva: string) =>
    `KickoffIVA: tu IVA de ${periodo} ya está calculado — ${iva} a pagar. Tienes hasta el día 12/20 para declarar. Revísalo en tu cierre.`,
  venceF29: (periodo: string, dias: number) =>
    `KickoffIVA: ojo — tu F29 de ${periodo} vence en ${dias} día${dias === 1 ? "" : "s"}. Declara y paga para evitar la multa automática (10% + 2% mensual).`,
  cotizacionLista: (gestion: string, valor: string) =>
    `KickoffIVA: tu cotización de "${gestion}" está lista — ${valor}. Entra a la app para pagar con tarjeta y partir.`,
};
