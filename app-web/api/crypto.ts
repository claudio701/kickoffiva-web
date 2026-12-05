import { createCipheriv, createDecipheriv, randomBytes, scryptSync } from "node:crypto";
import { env } from "./lib/env";

/**
 * Cifrado simétrico AES-256-GCM para secretos en reposo (credenciales SII,
 * certificados digitales y documentos tributarios).
 *
 * - v2 (actual): la llave se deriva de ENCRYPTION_KEY con scrypt y una sal
 *   aleatoria POR REGISTRO de 16 bytes. Formato:
 *   "v2.<salt_b64>.<iv_b64>.<tag_b64>.<data_b64>".
 * - v1 (legacy): llave derivada de APP_SECRET con sal estática; formato
 *   "v1.<iv_b64>.<tag_b64>.<data_b64>". Se soporta solo para DESCIFRAR los
 *   datos existentes; todo cifrado nuevo sale siempre en v2.
 * - La clave tributaria SOLO se descifra en memoria durante una conexión
 *   activa con el SII; nunca se escribe en logs ni se devuelve al frontend.
 */

// Sal estática del formato v1: NO cambiar o las credenciales antiguas
// quedarían ilegibles.
const V1_SALT = "kickoff-sii-credentials-v1";

let warnedFallback = false;

/**
 * Secreto maestro para derivar llaves v2. Lo ideal es ENCRYPTION_KEY
 * (dedicada, rotatable); si falta, se cae a APP_SECRET con una advertencia
 * (una sola vez por proceso) para no romper despliegues sin la variable.
 */
function masterSecret(): string {
  if (env.encryptionKey) return env.encryptionKey;
  // env.ts ya exige ENCRYPTION_KEY en producción; esto es solo defensa extra
  if (env.isProduction) throw new Error("ENCRYPTION_KEY no configurada");
  if (!warnedFallback) {
    warnedFallback = true;
    console.warn(
      "[crypto] ENCRYPTION_KEY no configurada: derivando llaves desde APP_SECRET. " +
        "Configura ENCRYPTION_KEY (distinta de APP_SECRET) en producción.",
    );
  }
  return env.appSecret;
}

function deriveV2Key(salt: Buffer): Buffer {
  return scryptSync(masterSecret(), salt, 32);
}

function deriveV1Key(): Buffer {
  return scryptSync(env.appSecret, V1_SALT, 32);
}

function decryptGcm(key: Buffer, ivB64: string, tagB64: string, dataB64: string): string {
  const decipher = createDecipheriv("aes-256-gcm", key, Buffer.from(ivB64, "base64"));
  decipher.setAuthTag(Buffer.from(tagB64, "base64"));
  const plain = Buffer.concat([
    decipher.update(Buffer.from(dataB64, "base64")),
    decipher.final(),
  ]);
  return plain.toString("utf8");
}

export function encryptSecret(plain: string): string {
  const salt = randomBytes(16);
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", deriveV2Key(salt), iv);
  const data = Buffer.concat([cipher.update(plain, "utf8"), cipher.final()]);
  const tag = cipher.getAuthTag();
  return [
    "v2",
    salt.toString("base64"),
    iv.toString("base64"),
    tag.toString("base64"),
    data.toString("base64"),
  ].join(".");
}

export function decryptSecret(payload: string): string {
  const parts = payload.split(".");
  const [version] = parts;

  if (version === "v2" && parts.length === 5) {
    const [, saltB64, ivB64, tagB64, dataB64] = parts;
    if (!saltB64 || !ivB64 || !tagB64 || !dataB64) {
      throw new Error("Formato de credencial cifrada no reconocido");
    }
    const salt = Buffer.from(saltB64, "base64");
    try {
      return decryptGcm(deriveV2Key(salt), ivB64, tagB64, dataB64);
    } catch (e) {
      // Filas v2 cifradas antes de configurar ENCRYPTION_KEY usaron APP_SECRET:
      // se leen con ella para que reencrypt.ts las migre a la llave nueva.
      if (!env.encryptionKey || env.encryptionKey === env.appSecret) throw e;
      return decryptGcm(scryptSync(env.appSecret, salt, 32), ivB64, tagB64, dataB64);
    }
  }

  // Formato legacy v1: APP_SECRET + sal estática (datos anteriores a la migración)
  if (version === "v1" && parts.length === 4) {
    const [, ivB64, tagB64, dataB64] = parts;
    if (!ivB64 || !tagB64 || !dataB64) {
      throw new Error("Formato de credencial cifrada no reconocido");
    }
    return decryptGcm(deriveV1Key(), ivB64, tagB64, dataB64);
  }

  throw new Error("Formato de credencial cifrada no reconocido");
}
