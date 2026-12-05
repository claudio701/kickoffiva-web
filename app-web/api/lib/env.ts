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
  // Firma de los JWT de sesión. Distinta de APP_SECRET, que también es el
  // client_secret que se envía a Kimi. Obligatoria en producción.
  sessionSecret: required("SESSION_SECRET"),
  // Llave dedicada para cifrado en reposo (ver api/crypto.ts). Obligatoria en producción.
  encryptionKey: required("ENCRYPTION_KEY"),
  // Opcional: URL pública de la app; origen adicional aceptado por originGuard.
  publicUrl: process.env.PUBLIC_URL ?? "",
};

if (env.isProduction) {
  if (env.sessionSecret === env.appSecret || env.encryptionKey === env.appSecret) {
    throw new Error("SESSION_SECRET y ENCRYPTION_KEY deben ser distintas de APP_SECRET");
  }
  if (env.sessionSecret.length < 32) {
    throw new Error("SESSION_SECRET debe tener al menos 32 caracteres");
  }
}
