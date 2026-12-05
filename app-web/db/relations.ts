import { relations } from "drizzle-orm";
import {
  anotaciones,
  cronEjecuciones,
  gestionesCatalogo,
  ivaCloses,
  notifPrefs,
  pagosWebpay,
  siiCertificates,
  siiCredentials,
  solicitudDocs,
  solicitudesGestion,
  tareasOrden,
  users,
} from "./schema";

/**
 * Relaciones Drizzle de KickoffIVA.
 *
 * IMPORTANTE: estas relaciones existen SOLO a nivel de query (habilitan
 * `db.query.<tabla>.findMany({ with: ... })` del relational query API).
 * Los `fields`/`references` de `relations()` NO generan foreign keys
 * físicas ni alteran el DDL: la BD TiDB ya existe con datos y queda
 * intacta. La integridad referencial se mantiene en la capa de aplicación.
 */

export const usersRelations = relations(users, ({ one, many }) => ({
  ivaCloses: many(ivaCloses),
  tareasOrden: many(tareasOrden),
  anotaciones: many(anotaciones),
  solicitudes: many(solicitudesGestion),
  pagos: many(pagosWebpay),
  // Relaciones 1:1 inversas: la columna userId vive en la tabla hija,
  // por eso aquí se declaran sin fields/references.
  siiCredential: one(siiCredentials),
  siiCertificate: one(siiCertificates),
  notifPref: one(notifPrefs),
}));

export const ivaClosesRelations = relations(ivaCloses, ({ one }) => ({
  usuario: one(users, {
    fields: [ivaCloses.userId],
    references: [users.id],
  }),
}));

export const tareasOrdenRelations = relations(tareasOrden, ({ one }) => ({
  usuario: one(users, {
    fields: [tareasOrden.userId],
    references: [users.id],
  }),
}));

export const anotacionesRelations = relations(anotaciones, ({ one, many }) => ({
  usuario: one(users, {
    fields: [anotaciones.userId],
    references: [users.id],
  }),
  solicitudes: many(solicitudesGestion),
}));

export const gestionesCatalogoRelations = relations(
  gestionesCatalogo,
  ({ many }) => ({
    solicitudes: many(solicitudesGestion),
  }),
);

export const solicitudesGestionRelations = relations(
  solicitudesGestion,
  ({ one, many }) => ({
    usuario: one(users, {
      fields: [solicitudesGestion.userId],
      references: [users.id],
    }),
    gestion: one(gestionesCatalogo, {
      fields: [solicitudesGestion.gestionId],
      references: [gestionesCatalogo.id],
    }),
    /** Anotación asociada (opcional: una solicitud puede no venir de una anotación). */
    anotacion: one(anotaciones, {
      fields: [solicitudesGestion.anotacionId],
      references: [anotaciones.id],
    }),
    docs: many(solicitudDocs),
    pagos: many(pagosWebpay),
  }),
);

export const solicitudDocsRelations = relations(solicitudDocs, ({ one }) => ({
  solicitud: one(solicitudesGestion, {
    fields: [solicitudDocs.solicitudId],
    references: [solicitudesGestion.id],
  }),
}));

export const siiCertificatesRelations = relations(siiCertificates, ({ one }) => ({
  usuario: one(users, {
    fields: [siiCertificates.userId],
    references: [users.id],
  }),
}));

export const siiCredentialsRelations = relations(siiCredentials, ({ one }) => ({
  usuario: one(users, {
    fields: [siiCredentials.userId],
    references: [users.id],
  }),
}));

export const pagosWebpayRelations = relations(pagosWebpay, ({ one }) => ({
  solicitud: one(solicitudesGestion, {
    fields: [pagosWebpay.solicitudId],
    references: [solicitudesGestion.id],
  }),
  usuario: one(users, {
    fields: [pagosWebpay.userId],
    references: [users.id],
  }),
}));

export const notifPrefsRelations = relations(notifPrefs, ({ one }) => ({
  usuario: one(users, {
    fields: [notifPrefs.userId],
    references: [users.id],
  }),
}));

/** cron_ejecuciones no tiene relaciones (registro plano de dedup del cron). */
export const cronEjecucionesRelations = relations(cronEjecuciones, () => ({}));
