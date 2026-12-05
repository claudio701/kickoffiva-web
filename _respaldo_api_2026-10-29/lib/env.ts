import "dotenv/config";

function required(name: string): string {
  const value = process.env[name];
  if (!value && process.env.NODE_ENV === "production") {
    throw new Error(`Missing required environment variable: ${name}`);
  }
  return value ?? "";
}

export const env = {
  appId: required("APP_ID"),
  appSecret: required("APP_SECRET"),
  isProduction: process.env.NODE_ENV === "production",
  databaseUrl: required("DATABASE_URL"),
  kimiAuthUrl: required("KIMI_AUTH_URL"),
  kimiOpenUrl: required("KIMI_OPEN_URL"),
  ownerUnionId: process.env.OWNER_UNION_ID ?? "",
  // Opcional: llave dedicada para cifrado en reposo (ver api/crypto.ts).
  // Si falta, crypto.ts cae a APP_SECRET con una advertencia.
  encryptionKey: process.env.ENCRYPTION_KEY ?? "",
  // Opcional: URL pública de la app; origen adicional aceptado por originGuard.
  publicUrl: process.env.PUBLIC_URL ?? "",
};
