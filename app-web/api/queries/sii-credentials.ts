import { eq } from "drizzle-orm";
import { siiCertificates, siiCredentials } from "@db/schema";
import { encryptSecret } from "../crypto";
import { getDb } from "./connection";

/** Guarda (o reemplaza) la credencial SII del cliente, cifrándola antes de persistir. */
export async function saveSiiCredential(userId: number, rut: string, clave: string) {
  const db = getDb();
  const claveCifrada = encryptSecret(clave);
  await db
    .insert(siiCredentials)
    .values({ userId, rut, claveCifrada })
    .onDuplicateKeyUpdate({ set: { rut, claveCifrada } });
}

/**
 * Estado público de la credencial: RUT y fecha de actualización.
 * La clave cifrada jamás sale de esta capa.
 */
export async function getSiiCredentialStatus(userId: number) {
  const row = await getDb().query.siiCredentials.findFirst({
    where: eq(siiCredentials.userId, userId),
  });
  if (!row) return null;
  return { rut: row.rut, updatedAt: row.updatedAt };
}

export async function deleteSiiCredential(userId: number) {
  await getDb().delete(siiCredentials).where(eq(siiCredentials.userId, userId));
}

/* ------------------------------------------------------------------ */
/* Certificado digital (.pfx/.p12) — vía oficial recomendada por el SII */
/* ------------------------------------------------------------------ */

/**
 * Guarda (o reemplaza) el certificado digital del cliente.
 * El archivo llega en base64 y se cifra con AES-256-GCM antes de persistir.
 * La clave del certificado NUNCA se almacena: se pide solo al conectar.
 */
export async function saveSiiCertificate(
  userId: number,
  rut: string,
  nombre: string,
  base64: string,
) {
  const db = getDb();
  const contenido = encryptSecret(base64);
  await db
    .insert(siiCertificates)
    .values({ userId, rut, nombre, contenido })
    .onDuplicateKeyUpdate({ set: { rut, nombre, contenido } });
}

/** Estado público del certificado: RUT, nombre de archivo y fecha. El contenido jamás sale de esta capa. */
export async function getSiiCertificateStatus(userId: number) {
  const row = await getDb().query.siiCertificates.findFirst({
    where: eq(siiCertificates.userId, userId),
    columns: { rut: true, nombre: true, updatedAt: true },
  });
  return row ?? null;
}

export async function deleteSiiCertificate(userId: number) {
  await getDb().delete(siiCertificates).where(eq(siiCertificates.userId, userId));
}
