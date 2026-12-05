import {
  mysqlTable,
  mysqlEnum,
  varchar,
  text,
  mediumtext,
  timestamp,
  bigint,
  int,
  boolean,
  uniqueIndex,
  index,
} from "drizzle-orm/mysql-core";

export const users = mysqlTable("users", {
  id: bigint("id", { mode: "number", unsigned: true }).autoincrement().primaryKey(),
  unionId: varchar("unionId", { length: 255 }).notNull().unique(),
  name: varchar("name", { length: 255 }),
  email: varchar("email", { length: 320 }),
  avatar: text("avatar"),
  role: mysqlEnum("role", ["user", "admin"]).default("user").notNull(),
  createdAt: timestamp("createdAt").defaultNow().notNull(),
  updatedAt: timestamp("updatedAt")
    .defaultNow()
    .notNull()
    .$onUpdate(() => new Date()),
  lastSignInAt: timestamp("lastSignInAt").defaultNow().notNull(),
});

export type User = typeof users.$inferSelect;
export type InsertUser = typeof users.$inferInsert;

/**
 * KickoffIVA — cierre mensual de IVA por cliente.
 * Montos en CLP, sin decimales. period: "YYYY-MM".
 *
 * Ciclo (status):
 * - "en_curso":   mes abierto; la estimación se publica el día 28 (closeDate),
 *                 semanas antes de la propuesta del SII (día ~5 siguiente).
 * - "cerrado":    mes terminado, cifras definitivas listas para declarar.
 * - "pagada":     F29 declarado y pagado, con folio.
 * - "vencida":    pasó el plazo (día 12/20 del mes siguiente) sin pago.
 *
 * ivaDeterminado = max(débito − crédito, 0).
 * remanenteMes   = max(crédito − débito, 0) — remanente de crédito fiscal
 *                  que arrastra al mes siguiente (art. 23 y ss., DL 825).
 */
export const ivaCloses = mysqlTable(
  "iva_closes",
  {
    id: bigint("id", { mode: "number", unsigned: true }).autoincrement().primaryKey(),
    userId: bigint("userId", { mode: "number", unsigned: true }).notNull(),
    period: varchar("period", { length: 7 }).notNull(),
    ventasNetas: int("ventasNetas").notNull().default(0),
    comprasNetas: int("comprasNetas").notNull().default(0),
    debitoFiscal: int("debitoFiscal").notNull().default(0),
    creditoFiscal: int("creditoFiscal").notNull().default(0),
    ivaDeterminado: int("ivaDeterminado").notNull().default(0),
    remanenteMes: int("remanenteMes").notNull().default(0),
    ppm: int("ppm").notNull().default(0),
    retenciones: int("retenciones").notNull().default(0),
    totalF29: int("totalF29").notNull().default(0),
    status: mysqlEnum("status", ["en_curso", "cerrado", "pagada", "vencida"])
      .notNull()
      .default("en_curso"),
    closeDate: timestamp("closeDate").notNull(),
    dueDate: timestamp("dueDate").notNull(),
    paidAt: timestamp("paidAt"),
    folio: varchar("folio", { length: 40 }),
    isDemo: boolean("isDemo").notNull().default(false),
    createdAt: timestamp("createdAt").defaultNow().notNull(),
    updatedAt: timestamp("updatedAt")
      .defaultNow()
      .notNull()
      .$onUpdate(() => new Date()),
  },
  (table) => ({
    userPeriodIdx: uniqueIndex("iva_user_period_idx").on(table.userId, table.period),
    userIdx: index("iva_user_idx").on(table.userId),
  }),
);

export type IvaClose = typeof ivaCloses.$inferSelect;
export type InsertIvaClose = typeof ivaCloses.$inferInsert;

/**
 * Orden tributario mensual: checklist del cierre, por cliente y período.
 */
export const tareasOrden = mysqlTable(
  "tareas_orden",
  {
    id: bigint("id", { mode: "number", unsigned: true }).autoincrement().primaryKey(),
    userId: bigint("userId", { mode: "number", unsigned: true }).notNull(),
    period: varchar("period", { length: 7 }).notNull(),
    clave: varchar("clave", { length: 30 }).notNull(),
    titulo: varchar("titulo", { length: 160 }).notNull(),
    done: boolean("done").notNull().default(false),
    doneAt: timestamp("doneAt"),
    createdAt: timestamp("createdAt").defaultNow().notNull(),
  },
  (table) => ({
    userPeriodClaveIdx: uniqueIndex("orden_user_period_clave_idx").on(
      table.userId,
      table.period,
      table.clave,
    ),
    userIdx: index("orden_user_idx").on(table.userId),
  }),
);

export type TareaOrden = typeof tareasOrden.$inferSelect;
export type InsertTareaOrden = typeof tareasOrden.$inferInsert;

/**
 * Anotaciones y multas del cliente en el SII y su levantamiento.
 * - "vigente":     anotación activa.
 * - "en_tramite":  Kickoff gestionando el levantamiento.
 * - "levantada":   resuelta (con fecha).
 */
export const anotaciones = mysqlTable(
  "anotaciones",
  {
    id: bigint("id", { mode: "number", unsigned: true }).autoincrement().primaryKey(),
    userId: bigint("userId", { mode: "number", unsigned: true }).notNull(),
    titulo: varchar("titulo", { length: 200 }).notNull(),
    origen: varchar("origen", { length: 60 }).notNull().default("SII"),
    monto: int("monto").notNull().default(0),
    fechaOrigen: timestamp("fechaOrigen").notNull(),
    status: mysqlEnum("status", ["vigente", "en_tramite", "levantada"])
      .notNull()
      .default("vigente"),
    levantadaAt: timestamp("levantadaAt"),
    isDemo: boolean("isDemo").notNull().default(false),
    createdAt: timestamp("createdAt").defaultNow().notNull(),
  },
  (table) => ({
    userIdx: index("anot_user_idx").on(table.userId),
  }),
);

export type Anotacion = typeof anotaciones.$inferSelect;
export type InsertAnotacion = typeof anotaciones.$inferInsert;

/**
 * Catálogo de gestiones contra dolores injustos del SII.
 * Precio fijo en CLP, plazo hábil estimado. "precio justo": el cliente
 * conoce el costo total antes de solicitar, sin sorpresas ni horas cobradas.
 */
export const gestionesCatalogo = mysqlTable("gestiones_catalogo", {
  id: bigint("id", { mode: "number", unsigned: true }).autoincrement().primaryKey(),
  slug: varchar("slug", { length: 40 }).notNull().unique(),
  titulo: varchar("titulo", { length: 160 }).notNull(),
  dolor: varchar("dolor", { length: 240 }).notNull(),
  incluye: text("incluye").notNull(),
  precio: int("precio").notNull(),
  /** true = precio base "desde"; el valor final se cotiza con los antecedentes del cliente. */
  precioDesde: boolean("precioDesde").notNull().default(false),
  plazoDias: int("plazoDias").notNull(),
  activa: boolean("activa").notNull().default(true),
  createdAt: timestamp("createdAt").defaultNow().notNull(),
});

export type GestionCatalogo = typeof gestionesCatalogo.$inferSelect;
export type InsertGestionCatalogo = typeof gestionesCatalogo.$inferInsert;

/**
 * Solicitud de gestión hecha por un cliente, con seguimiento.
 * - "solicitada":   recién pedida; Kickoff la toma en 24 h hábiles.
 * - "en_curso":     en gestión ante el organismo (SII / TTA / Previred).
 * - "resuelta":     terminada con éxito (fecha).
 * - "sin_efecto":   no procedió o desistida (fecha y nota interna).
 */
export const solicitudesGestion = mysqlTable(
  "solicitudes_gestion",
  {
    id: bigint("id", { mode: "number", unsigned: true }).autoincrement().primaryKey(),
    userId: bigint("userId", { mode: "number", unsigned: true }).notNull(),
    gestionId: bigint("gestionId", { mode: "number", unsigned: true }).notNull(),
    anotacionId: bigint("anotacionId", { mode: "number", unsigned: true }),
    detalle: text("detalle"),
    status: mysqlEnum("status", ["solicitada", "en_curso", "resuelta", "sin_efecto"])
      .notNull()
      .default("solicitada"),
    resueltaAt: timestamp("resueltaAt"),
    /** Valor exacto cotizado por Kickoff tras revisar los antecedentes (null = aún no cotizada). */
    valorCotizado: int("valorCotizado"),
    /** Link de pago con tarjeta generado por Kickoff (Webpay/botón Transbank). */
    pagoUrl: varchar("pagoUrl", { length: 500 }),
    pagadaAt: timestamp("pagadaAt"),
    createdAt: timestamp("createdAt").defaultNow().notNull(),
    updatedAt: timestamp("updatedAt")
      .defaultNow()
      .notNull()
      .$onUpdate(() => new Date()),
  },
  (table) => ({
    userIdx: index("sol_user_idx").on(table.userId),
    gestionIdx: index("sol_gestion_idx").on(table.gestionId),
  }),
);

export type SolicitudGestion = typeof solicitudesGestion.$inferSelect;
export type InsertSolicitudGestion = typeof solicitudesGestion.$inferInsert;

/**
 * Antecedentes de la empresa que el cliente sube al solicitar una gestión
 * (escritura, carpeta tributaria, notificación del SII, etc.). Contenido en
 * base64 para servirlo de vuelta sin storage externo; máx. ~1,5 MB por archivo.
 */
export const solicitudDocs = mysqlTable(
  "solicitud_docs",
  {
    id: bigint("id", { mode: "number", unsigned: true }).autoincrement().primaryKey(),
    solicitudId: bigint("solicitudId", { mode: "number", unsigned: true }).notNull(),
    nombre: varchar("nombre", { length: 200 }).notNull(),
    tipo: varchar("tipo", { length: 100 }).notNull(),
    tamano: int("tamano").notNull(),
    contenido: mediumtext("contenido").notNull(),
    createdAt: timestamp("createdAt").defaultNow().notNull(),
  },
  (table) => ({
    solicitudIdx: index("sol_doc_solicitud_idx").on(table.solicitudId),
  }),
);

export type SolicitudDoc = typeof solicitudDocs.$inferSelect;

/**
 * Certificado digital SII del cliente (.pfx/.p12), uno por usuario.
 * contenido: archivo cifrado con AES-256-GCM (ver api/crypto.ts), en base64.
 * Vía oficial recomendada por el SII. La clave del certificado NUNCA se
 * almacena: se solicita solo en el momento de conectar y vive en memoria.
 */
export const siiCertificates = mysqlTable(
  "sii_certificates",
  {
    id: bigint("id", { mode: "number", unsigned: true }).autoincrement().primaryKey(),
    userId: bigint("userId", { mode: "number", unsigned: true })
      .notNull()
      .unique(),
    rut: varchar("rut", { length: 20 }).notNull(),
    nombre: varchar("nombre", { length: 200 }).notNull(),
    contenido: mediumtext("contenido").notNull(),
    createdAt: timestamp("createdAt").defaultNow().notNull(),
    updatedAt: timestamp("updatedAt")
      .defaultNow()
      .notNull()
      .$onUpdate(() => new Date()),
  },
  (table) => ({
    userIdx: uniqueIndex("sii_cert_user_idx").on(table.userId),
  }),
);

export type SiiCertificate = typeof siiCertificates.$inferSelect;
export type InsertSiiCertificate = typeof siiCertificates.$inferInsert;

/**
 * Transacciones Webpay Plus (tarjeta de crédito/débito, Transbank).
 * buyOrder: "KIVA-<solicitudId>-<ts>". status: creada → autorizada | rechazada | abortada.
 * El monto sale de la cotización; nunca del cliente (evita manipulación).
 */
export const pagosWebpay = mysqlTable(
  "pagos_webpay",
  {
    id: bigint("id", { mode: "number", unsigned: true }).autoincrement().primaryKey(),
    solicitudId: bigint("solicitudId", { mode: "number", unsigned: true }).notNull(),
    userId: bigint("userId", { mode: "number", unsigned: true }).notNull(),
    buyOrder: varchar("buyOrder", { length: 26 }).notNull().unique(),
    token: varchar("token", { length: 128 }).notNull(),
    monto: int("monto").notNull(),
    status: mysqlEnum("status", ["creada", "autorizada", "rechazada", "abortada"])
      .notNull()
      .default("creada"),
    authorizationCode: varchar("authorizationCode", { length: 12 }),
    cardLast4: varchar("cardLast4", { length: 4 }),
    paymentType: varchar("paymentType", { length: 6 }),
    transactionDate: timestamp("transactionDate"),
    createdAt: timestamp("createdAt").defaultNow().notNull(),
    updatedAt: timestamp("updatedAt")
      .defaultNow()
      .notNull()
      .$onUpdate(() => new Date()),
  },
  (table) => ({
    solicitudIdx: index("webpay_solicitud_idx").on(table.solicitudId),
    tokenIdx: index("webpay_token_idx").on(table.token),
  }),
);

export type PagoWebpay = typeof pagosWebpay.$inferSelect;
export type InsertPagoWebpay = typeof pagosWebpay.$inferInsert;

/**
 * Preferencia de notificación del cliente: WhatsApp o correo, indistintamente.
 * canal: "whatsapp" | "mail" | "ambos". destino: número +569… o correo.
 */
export const notifPrefs = mysqlTable(
  "notif_prefs",
  {
    id: bigint("id", { mode: "number", unsigned: true }).autoincrement().primaryKey(),
    userId: bigint("userId", { mode: "number", unsigned: true })
      .notNull()
      .unique(),
    canal: mysqlEnum("canal", ["whatsapp", "mail", "ambos"])
      .notNull()
      .default("mail"),
    whatsapp: varchar("whatsapp", { length: 20 }),
    email: varchar("email", { length: 320 }),
    activa: boolean("activa").notNull().default(true),
    createdAt: timestamp("createdAt").defaultNow().notNull(),
    updatedAt: timestamp("updatedAt")
      .defaultNow()
      .notNull()
      .$onUpdate(() => new Date()),
  },
  (table) => ({
    userIdx: uniqueIndex("notif_user_idx").on(table.userId),
  }),
);

export type NotifPref = typeof notifPrefs.$inferSelect;
export type InsertNotifPref = typeof notifPrefs.$inferInsert;

/**
 * Credencial SII del cliente (una por usuario).
 * claveCifrada: clave tributaria cifrada con AES-256-GCM (ver api/crypto.ts).
 * Nunca se almacena ni se devuelve en texto plano; solo se descifra en
 * memoria durante una conexión activa con el SII.
 */
export const siiCredentials = mysqlTable(
  "sii_credentials",
  {
    id: bigint("id", { mode: "number", unsigned: true }).autoincrement().primaryKey(),
    userId: bigint("userId", { mode: "number", unsigned: true })
      .notNull()
      .unique(),
    rut: varchar("rut", { length: 12 }).notNull(),
    claveCifrada: text("claveCifrada").notNull(),
    createdAt: timestamp("createdAt").defaultNow().notNull(),
    updatedAt: timestamp("updatedAt")
      .defaultNow()
      .notNull()
      .$onUpdate(() => new Date()),
  },
  (table) => ({
    userIdx: uniqueIndex("sii_cred_user_idx").on(table.userId),
  }),
);

export type SiiCredential = typeof siiCredentials.$inferSelect;
export type InsertSiiCredential = typeof siiCredentials.$inferInsert;

/**
 * Registro persistente de ejecuciones del cron (deduplicación durable).
 * clave: identificador único del envío, p. ej. "recordatorio-d28-2026-09-<userId>".
 * Antes de enviar, se inserta la clave; si ya existe, no se reenvía
 * (sobrevive reinicios del proceso, a diferencia del dedup en memoria).
 */
export const cronEjecuciones = mysqlTable(
  "cron_ejecuciones",
  {
    id: bigint("id", { mode: "number", unsigned: true }).autoincrement().primaryKey(),
    clave: varchar("clave", { length: 120 }).notNull(),
    ejecutadoAt: timestamp("ejecutadoAt").defaultNow().notNull(),
  },
  (table) => ({
    claveIdx: uniqueIndex("cron_clave_idx").on(table.clave),
  }),
);

export type CronEjecucion = typeof cronEjecuciones.$inferSelect;
export type InsertCronEjecucion = typeof cronEjecuciones.$inferInsert;
