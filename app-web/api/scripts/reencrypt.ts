/**
 * Migración de cifrado en reposo hacia el formato v2 (sal aleatoria por
 * registro, derivada de ENCRYPTION_KEY; ver api/crypto.ts).
 *
 * Recorre sii_credentials, sii_certificates y solicitud_docs: descifra cada
 * secreto con decryptSecret y lo re-cifra con encryptSecret, actualizando
 * todas las filas con la llave vigente (también las v2, por si se cifraron
 * con APP_SECRET antes de existir ENCRYPTION_KEY).
 * En solicitud_docs hay filas legado en base64 plano (sin prefijo v1./v2.):
 * esas se cifran directamente sin descifrar.
 *
 * NUNCA se loguean valores, solo ids y contadores.
 *
 * Uso: npx tsx api/scripts/reencrypt.ts
 */
import { eq } from "drizzle-orm";
import { siiCertificates, siiCredentials, solicitudDocs } from "@db/schema";
import { decryptSecret, encryptSecret } from "../crypto";
import { getDb } from "../queries/connection";

type Fila = { id: number; payload: string };

function esCifrado(payload: string): boolean {
  return payload.startsWith("v1.") || payload.startsWith("v2.");
}

async function migrarTabla(
  nombre: string,
  filas: Fila[],
  actualizar: (id: number, payload: string) => Promise<void>,
) {
  let migradas = 0;
  let yaV2 = 0;
  let errores = 0;

  for (const fila of filas) {
    try {
      // Las v2 también se re-cifran: pudieron crearse con APP_SECRET antes de
      // configurar ENCRYPTION_KEY (decryptSecret las lee con el respaldo).
      if (fila.payload.startsWith("v2.")) yaV2++;
      // Legado cifrado (v1) se descifra; legado en claro (docs antiguos) se
      // toma tal cual. El resultado siempre se guarda en formato v2.
      const plano = esCifrado(fila.payload) ? decryptSecret(fila.payload) : fila.payload;
      const nuevo = encryptSecret(plano);
      if (nuevo !== fila.payload && nuevo.startsWith("v2.")) {
        await actualizar(fila.id, nuevo);
        migradas++;
        console.log(`[reencrypt] ${nombre} id=${fila.id} migrada a v2`);
      }
    } catch (e) {
      errores++;
      console.error(`[reencrypt] ${nombre} id=${fila.id} ERROR: ${(e as Error).message}`);
    }
  }

  console.log(
    `[reencrypt] ${nombre}: ${migradas} re-cifradas (${yaV2} venían en v2), ${errores} con error (total ${filas.length})`,
  );
}

async function main() {
  const db = getDb();

  await migrarTabla(
    "sii_credentials",
    await db
      .select({ id: siiCredentials.id, payload: siiCredentials.claveCifrada })
      .from(siiCredentials),
    async (id, payload) => {
      await db.update(siiCredentials).set({ claveCifrada: payload }).where(eq(siiCredentials.id, id));
    },
  );

  await migrarTabla(
    "sii_certificates",
    await db
      .select({ id: siiCertificates.id, payload: siiCertificates.contenido })
      .from(siiCertificates),
    async (id, payload) => {
      await db.update(siiCertificates).set({ contenido: payload }).where(eq(siiCertificates.id, id));
    },
  );

  await migrarTabla(
    "solicitud_docs",
    await db.select({ id: solicitudDocs.id, payload: solicitudDocs.contenido }).from(solicitudDocs),
    async (id, payload) => {
      await db.update(solicitudDocs).set({ contenido: payload }).where(eq(solicitudDocs.id, id));
    },
  );
}

main()
  .then(() => {
    console.log("[reencrypt] migración terminada");
    process.exit(0);
  })
  .catch((e) => {
    console.error(`[reencrypt] falló la migración: ${(e as Error).message}`);
    process.exit(1);
  });
