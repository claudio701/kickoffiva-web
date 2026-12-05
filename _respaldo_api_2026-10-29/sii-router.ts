import { z } from "zod";
import { rutValido } from "@contracts/rut";
import { createRouter, authedQuery } from "./middleware";
import {
  deleteSiiCertificate,
  deleteSiiCredential,
  getSiiCertificateStatus,
  getSiiCredentialStatus,
  saveSiiCertificate,
  saveSiiCredential,
} from "./queries/sii-credentials";

/** Máx. de base64 aceptado para el .pfx (~300 KB de archivo real; un certificado típico pesa < 20 KB). */
const MAX_CERT_BASE64 = 500_000;

export const siiRouter = createRouter({
  /** ¿El cliente ya tiene credencial SII guardada? (sin exponer la clave) */
  estado: authedQuery.query(({ ctx }) => getSiiCredentialStatus(ctx.user.id)),

  guardar: authedQuery
    .input(
      z.object({
        rut: z.string().refine(rutValido, "RUT inválido: revisa el dígito verificador"),
        clave: z
          .string()
          .min(6, "La clave tributaria tiene al menos 6 caracteres")
          .max(64),
      }),
    )
    .mutation(async ({ ctx, input }) => {
      await saveSiiCredential(ctx.user.id, input.rut, input.clave);
      return getSiiCredentialStatus(ctx.user.id);
    }),

  eliminar: authedQuery.mutation(async ({ ctx }) => {
    await deleteSiiCredential(ctx.user.id);
    return { ok: true };
  }),

  /** ¿El cliente ya tiene certificado digital guardado? (sin exponer el archivo) */
  estadoCertificado: authedQuery.query(({ ctx }) =>
    getSiiCertificateStatus(ctx.user.id),
  ),

  /**
   * Sube el certificado digital (.pfx/.p12) en base64. Se cifra con
   * AES-256-GCM antes de guardarse. La clave del certificado no se recibe
   * ni se almacena: se pedirá solo al momento de conectar con el SII.
   */
  subirCertificado: authedQuery
    .input(
      z.object({
        rut: z.string().refine(rutValido, "RUT inválido: revisa el dígito verificador"),
        nombre: z.string().min(1).max(200),
        contenido: z
          .string()
          .min(16, "Archivo vacío o corrupto")
          .max(MAX_CERT_BASE64, "El certificado excede el tamaño máximo (~300 KB)"),
      }),
    )
    .mutation(async ({ ctx, input }) => {
      await saveSiiCertificate(ctx.user.id, input.rut, input.nombre, input.contenido);
      return getSiiCertificateStatus(ctx.user.id);
    }),

  eliminarCertificado: authedQuery.mutation(async ({ ctx }) => {
    await deleteSiiCertificate(ctx.user.id);
    return { ok: true };
  }),
});
