/**
 * Webpay Plus (Transbank) — API REST oficial v1.2.
 *
 * Ambientes:
 * - Integración (pruebas, por defecto): webpay3gint.transbank.cl con el código
 *   de comercio 597055555532 y la llave pública de integración de Transbank.
 * - Producción: webpay3g.transbank.cl con TBK_COMMERCE_CODE + TBK_API_KEY
 *   propios (Transbank los entrega tras la validación del comercio).
 *
 * Config por entorno:
 *   TBK_AMBIENTE=integration|production  (default: integration)
 *   TBK_COMMERCE_CODE / TBK_API_KEY      (producción)
 *   PUBLIC_URL                           (URL pública de la app para el retorno)
 */

const INTEGRATION_HOST = "https://webpay3gint.transbank.cl";
const PRODUCTION_HOST = "https://webpay3g.transbank.cl";
const INTEGRATION_COMMERCE = "597055555532";
const INTEGRATION_SECRET = "579B532A7440BB0C9079DED94D31EA1615BACEB56610332264630D42D0A36B1C";

// En producción no se permite caer a integración: con la tarjeta de prueba
// pública de Transbank se marcarían pagos como autorizados sin cobrar nada.
function integracionBloqueada(): boolean {
  return process.env.NODE_ENV === "production" && process.env.TBK_AMBIENTE !== "production";
}

function config() {
  if (integracionBloqueada()) {
    throw new Error("Webpay: NODE_ENV=production exige TBK_AMBIENTE=production");
  }
  const produccion = process.env.TBK_AMBIENTE === "production";
  const commerceCode = produccion
    ? process.env.TBK_COMMERCE_CODE
    : process.env.TBK_COMMERCE_CODE || INTEGRATION_COMMERCE;
  const apiKey = produccion
    ? process.env.TBK_API_KEY
    : process.env.TBK_API_KEY || INTEGRATION_SECRET;
  if (!commerceCode || !apiKey) {
    throw new Error("Webpay sin credenciales de producción (TBK_COMMERCE_CODE / TBK_API_KEY)");
  }
  return {
    host: produccion ? PRODUCTION_HOST : INTEGRATION_HOST,
    headers: {
      "Tbk-Api-Key-Id": commerceCode,
      "Tbk-Api-Key-Secret": apiKey,
      "Content-Type": "application/json",
    },
    produccion,
  };
}

export function webpayConfigurado(): boolean {
  // Fuera de producción corre en integración; en producción exige credenciales propias
  if (integracionBloqueada()) return false;
  if (process.env.TBK_AMBIENTE === "production") {
    return !!process.env.TBK_COMMERCE_CODE && !!process.env.TBK_API_KEY;
  }
  return true;
}

export function webpayAmbiente(): "integration" | "production" {
  return process.env.TBK_AMBIENTE === "production" ? "production" : "integration";
}

const BASE = "/rswebpaytransaction/api/webpay/v1.2/transactions";

/** Timeout de 10 s por llamada + 1 reintento ante fallos de red/timeout. */
const TIMEOUT_MS = 10_000;

async function fetchConReintento(url: string, init: RequestInit): Promise<Response> {
  let ultimoError: unknown;
  for (let intento = 0; intento < 2; intento++) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), TIMEOUT_MS);
    try {
      return await fetch(url, { ...init, signal: ctrl.signal });
    } catch (e) {
      ultimoError = e;
      const esTimeout = e instanceof Error && e.name === "AbortError";
      console.log(`[webpay] ${init.method} ${esTimeout ? "timeout" : "red"} (intento ${intento + 1}/2)`);
    } finally {
      clearTimeout(timer);
    }
  }
  throw ultimoError instanceof Error ? ultimoError : new Error("Webpay: error de red");
}

/** Crea una transacción y devuelve { token, url } para redirigir al tarjetahabiente. */
export async function crearTransaccion(opts: {
  buyOrder: string;
  sessionId: string;
  monto: number;
  returnUrl: string;
}): Promise<{ token: string; url: string }> {
  const { host, headers } = config();
  const res = await fetchConReintento(`${host}${BASE}`, {
    method: "POST",
    headers,
    body: JSON.stringify({
      buy_order: opts.buyOrder,
      session_id: opts.sessionId,
      amount: opts.monto,
      return_url: opts.returnUrl,
    }),
  });
  const texto = await res.text();
  let data: { token?: string; url?: string; error_message?: string } = {};
  try {
    data = JSON.parse(texto);
  } catch {
    throw new Error(`Webpay create ${res.status}: respuesta no-JSON (WAF/red)`);
  }
  if (!res.ok || !data.token || !data.url) {
    throw new Error(`Webpay create ${res.status}: ${data.error_message ?? "sin token"}`);
  }
  return { token: data.token, url: data.url };
}

export interface ResultadoCommit {
  aprobada: boolean;
  responseCode: number;
  buyOrder: string;
  monto: number;
  authorizationCode: string | null;
  cardLast4: string | null;
  paymentType: string | null;
  transactionDate: string | null;
  estado: string;
}

/** Confirma (commit) una transacción tras el retorno del tarjetahabiente. */
export async function confirmarTransaccion(token: string): Promise<ResultadoCommit> {
  const { host, headers } = config();
  const res = await fetchConReintento(`${host}${BASE}/${encodeURIComponent(token)}`, {
    method: "PUT",
    headers,
  });
  const texto = await res.text();
  let data: {
    response_code?: number;
    buy_order?: string;
    amount?: number;
    authorization_code?: string;
    card_detail?: { card_number?: string };
    payment_type_code?: string;
    transaction_date?: string;
    status?: string;
    error_message?: string;
  } = {};
  try {
    data = JSON.parse(texto);
  } catch {
    throw new Error(`Webpay commit ${res.status}: respuesta no-JSON (WAF/red)`);
  }
  if (!res.ok) {
    throw new Error(`Webpay commit ${res.status}: ${data.error_message ?? "error"}`);
  }
  return {
    aprobada: data.response_code === 0 && data.status === "AUTHORIZED",
    responseCode: data.response_code ?? -1,
    buyOrder: data.buy_order ?? "",
    monto: data.amount ?? 0,
    authorizationCode: data.authorization_code ?? null,
    cardLast4: data.card_detail?.card_number ?? null,
    paymentType: data.payment_type_code ?? null,
    transactionDate: data.transaction_date ?? null,
    estado: data.status ?? "UNKNOWN",
  };
}

/**
 * Consulta el estado actual de una transacción por token (GET status).
 * Mismo contrato que el commit; se usa en la reconciliación del cron para
 * cerrar pagos cuyo retorno nunca llegó (el cliente cerró el navegador).
 */
export async function consultarEstado(token: string): Promise<ResultadoCommit> {
  const { host, headers } = config();
  const res = await fetchConReintento(`${host}${BASE}/${encodeURIComponent(token)}`, {
    method: "GET",
    headers,
  });
  const texto = await res.text();
  let data: {
    response_code?: number;
    buy_order?: string;
    amount?: number;
    authorization_code?: string;
    card_detail?: { card_number?: string };
    payment_type_code?: string;
    transaction_date?: string;
    status?: string;
    error_message?: string;
  } = {};
  try {
    data = JSON.parse(texto);
  } catch {
    throw new Error(`Webpay status ${res.status}: respuesta no-JSON (WAF/red)`);
  }
  if (!res.ok) {
    throw new Error(`Webpay status ${res.status}: ${data.error_message ?? "error"}`);
  }
  return {
    aprobada: data.response_code === 0 && data.status === "AUTHORIZED",
    responseCode: data.response_code ?? -1,
    buyOrder: data.buy_order ?? "",
    monto: data.amount ?? 0,
    authorizationCode: data.authorization_code ?? null,
    cardLast4: data.card_detail?.card_number ?? null,
    paymentType: data.payment_type_code ?? null,
    transactionDate: data.transaction_date ?? null,
    estado: data.status ?? "UNKNOWN",
  };
}

/** buyOrder único, máx. 26 caracteres (requisito Webpay). */
export function generarBuyOrder(solicitudId: number): string {
  return `K${solicitudId}${Date.now().toString(36)}`.slice(0, 26);
}
