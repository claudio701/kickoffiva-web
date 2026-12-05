import { and, desc, eq, lt } from "drizzle-orm";
import { pagosWebpay, solicitudesGestion } from "@db/schema";
import { getDb } from "./connection";

/** Registra una transacción recién creada en Webpay. */
export async function registrarPago(opts: {
  solicitudId: number;
  userId: number;
  buyOrder: string;
  token: string;
  monto: number;
}) {
  await getDb().insert(pagosWebpay).values(opts);
}

export async function pagoPorToken(token: string) {
  return (
    (await getDb().query.pagosWebpay.findFirst({ where: eq(pagosWebpay.token, token) })) ?? null
  );
}

/** Último pago de una solicitud (para saber si ya está cubierta). */
export async function ultimoPagoSolicitud(solicitudId: number) {
  return (
    (await getDb().query.pagosWebpay.findFirst({
      where: eq(pagosWebpay.solicitudId, solicitudId),
      orderBy: [desc(pagosWebpay.createdAt)],
    })) ?? null
  );
}

/**
 * Marca la transacción según el resultado del commit. Si fue autorizada,
 * la solicitud queda pagada y pasa a en_curso automáticamente.
 *
 * Verificación de seguridad: el monto reportado por Transbank debe ser
 * exactamente el monto registrado al crear la transacción; si difiere,
 * el pago se marca rechazado y la solicitud NO queda pagada.
 */
export async function cerrarPago(
  token: string,
  resultado: {
    aprobada: boolean;
    monto: number;
    authorizationCode: string | null;
    cardLast4: string | null;
    paymentType: string | null;
    transactionDate: string | null;
  },
) {
  const db = getDb();
  const pago = await pagoPorToken(token);
  // Solo se cierra una transacción abierta: evita reprocesar o pisar un pago ya cerrado
  if (!pago || pago.status !== "creada") return null;

  // Nunca confiar en el monto del commit sin cruzarlo con el registrado
  const montoOk = resultado.monto === pago.monto;
  const aprobada = resultado.aprobada && montoOk;
  if (resultado.aprobada && !montoOk) {
    console.log(
      `[seguridad] monto no coincide: pago ${pago.id} esperado ${pago.monto}, Transbank reportó ${resultado.monto}`,
    );
  }

  await db
    .update(pagosWebpay)
    .set({
      status: aprobada ? "autorizada" : "rechazada",
      authorizationCode: resultado.authorizationCode,
      cardLast4: resultado.cardLast4,
      paymentType: resultado.paymentType,
      transactionDate: resultado.transactionDate ? new Date(resultado.transactionDate) : null,
    })
    .where(and(eq(pagosWebpay.id, pago.id), eq(pagosWebpay.status, "creada")));

  if (aprobada) {
    await db
      .update(solicitudesGestion)
      .set({ pagadaAt: new Date(), status: "en_curso" })
      .where(
        and(eq(solicitudesGestion.id, pago.solicitudId), eq(solicitudesGestion.userId, pago.userId)),
      );
  }
  // Devuelve el pago con el status efectivo (autorizada solo si el monto cuadró)
  return { ...pago, status: aprobada ? ("autorizada" as const) : ("rechazada" as const) };
}

/** Pagos en "creada" con más de `minutos` minutos (para reconciliación del cron). */
export async function pagosCreadaAntiguos(minutos: number) {
  const limite = new Date(Date.now() - minutos * 60_000);
  return getDb().query.pagosWebpay.findMany({
    where: and(eq(pagosWebpay.status, "creada"), lt(pagosWebpay.createdAt, limite)),
  });
}

export async function marcarAbortada(token: string) {
  await getDb()
    .update(pagosWebpay)
    .set({ status: "abortada" })
    .where(and(eq(pagosWebpay.token, token), eq(pagosWebpay.status, "creada")));
}
