CREATE TABLE `anotaciones` (
	`id` bigint unsigned AUTO_INCREMENT NOT NULL,
	`userId` bigint unsigned NOT NULL,
	`titulo` varchar(200) NOT NULL,
	`origen` varchar(60) NOT NULL DEFAULT 'SII',
	`monto` int NOT NULL DEFAULT 0,
	`fechaOrigen` timestamp NOT NULL,
	`status` enum('vigente','en_tramite','levantada') NOT NULL DEFAULT 'vigente',
	`levantadaAt` timestamp,
	`isDemo` boolean NOT NULL DEFAULT false,
	`createdAt` timestamp NOT NULL DEFAULT (now()),
	CONSTRAINT `anotaciones_id` PRIMARY KEY(`id`)
);
--> statement-breakpoint
CREATE TABLE `cron_ejecuciones` (
	`id` bigint unsigned AUTO_INCREMENT NOT NULL,
	`clave` varchar(120) NOT NULL,
	`ejecutadoAt` timestamp NOT NULL DEFAULT (now()),
	CONSTRAINT `cron_ejecuciones_id` PRIMARY KEY(`id`),
	CONSTRAINT `cron_clave_idx` UNIQUE(`clave`)
);
--> statement-breakpoint
CREATE TABLE `gestiones_catalogo` (
	`id` bigint unsigned AUTO_INCREMENT NOT NULL,
	`slug` varchar(40) NOT NULL,
	`titulo` varchar(160) NOT NULL,
	`dolor` varchar(240) NOT NULL,
	`incluye` text NOT NULL,
	`precio` int NOT NULL,
	`precioDesde` boolean NOT NULL DEFAULT false,
	`plazoDias` int NOT NULL,
	`activa` boolean NOT NULL DEFAULT true,
	`createdAt` timestamp NOT NULL DEFAULT (now()),
	CONSTRAINT `gestiones_catalogo_id` PRIMARY KEY(`id`),
	CONSTRAINT `gestiones_catalogo_slug_unique` UNIQUE(`slug`)
);
--> statement-breakpoint
CREATE TABLE `iva_closes` (
	`id` bigint unsigned AUTO_INCREMENT NOT NULL,
	`userId` bigint unsigned NOT NULL,
	`period` varchar(7) NOT NULL,
	`ventasNetas` int NOT NULL DEFAULT 0,
	`comprasNetas` int NOT NULL DEFAULT 0,
	`debitoFiscal` int NOT NULL DEFAULT 0,
	`creditoFiscal` int NOT NULL DEFAULT 0,
	`ivaDeterminado` int NOT NULL DEFAULT 0,
	`remanenteMes` int NOT NULL DEFAULT 0,
	`ppm` int NOT NULL DEFAULT 0,
	`retenciones` int NOT NULL DEFAULT 0,
	`totalF29` int NOT NULL DEFAULT 0,
	`status` enum('en_curso','cerrado','pagada','vencida') NOT NULL DEFAULT 'en_curso',
	`closeDate` timestamp NOT NULL,
	`dueDate` timestamp NOT NULL,
	`paidAt` timestamp,
	`folio` varchar(40),
	`isDemo` boolean NOT NULL DEFAULT false,
	`createdAt` timestamp NOT NULL DEFAULT (now()),
	`updatedAt` timestamp NOT NULL DEFAULT (now()),
	CONSTRAINT `iva_closes_id` PRIMARY KEY(`id`),
	CONSTRAINT `iva_user_period_idx` UNIQUE(`userId`,`period`)
);
--> statement-breakpoint
CREATE TABLE `notif_prefs` (
	`id` bigint unsigned AUTO_INCREMENT NOT NULL,
	`userId` bigint unsigned NOT NULL,
	`canal` enum('whatsapp','mail','ambos') NOT NULL DEFAULT 'mail',
	`whatsapp` varchar(20),
	`email` varchar(320),
	`activa` boolean NOT NULL DEFAULT true,
	`createdAt` timestamp NOT NULL DEFAULT (now()),
	`updatedAt` timestamp NOT NULL DEFAULT (now()),
	CONSTRAINT `notif_prefs_id` PRIMARY KEY(`id`),
	CONSTRAINT `notif_prefs_userId_unique` UNIQUE(`userId`),
	CONSTRAINT `notif_user_idx` UNIQUE(`userId`)
);
--> statement-breakpoint
CREATE TABLE `pagos_webpay` (
	`id` bigint unsigned AUTO_INCREMENT NOT NULL,
	`solicitudId` bigint unsigned NOT NULL,
	`userId` bigint unsigned NOT NULL,
	`buyOrder` varchar(26) NOT NULL,
	`token` varchar(128) NOT NULL,
	`monto` int NOT NULL,
	`status` enum('creada','autorizada','rechazada','abortada') NOT NULL DEFAULT 'creada',
	`authorizationCode` varchar(12),
	`cardLast4` varchar(4),
	`paymentType` varchar(6),
	`transactionDate` timestamp,
	`createdAt` timestamp NOT NULL DEFAULT (now()),
	`updatedAt` timestamp NOT NULL DEFAULT (now()),
	CONSTRAINT `pagos_webpay_id` PRIMARY KEY(`id`),
	CONSTRAINT `pagos_webpay_buyOrder_unique` UNIQUE(`buyOrder`)
);
--> statement-breakpoint
CREATE TABLE `sii_certificates` (
	`id` bigint unsigned AUTO_INCREMENT NOT NULL,
	`userId` bigint unsigned NOT NULL,
	`rut` varchar(20) NOT NULL,
	`nombre` varchar(200) NOT NULL,
	`contenido` mediumtext NOT NULL,
	`createdAt` timestamp NOT NULL DEFAULT (now()),
	`updatedAt` timestamp NOT NULL DEFAULT (now()),
	CONSTRAINT `sii_certificates_id` PRIMARY KEY(`id`),
	CONSTRAINT `sii_certificates_userId_unique` UNIQUE(`userId`),
	CONSTRAINT `sii_cert_user_idx` UNIQUE(`userId`)
);
--> statement-breakpoint
CREATE TABLE `sii_credentials` (
	`id` bigint unsigned AUTO_INCREMENT NOT NULL,
	`userId` bigint unsigned NOT NULL,
	`rut` varchar(12) NOT NULL,
	`claveCifrada` text NOT NULL,
	`createdAt` timestamp NOT NULL DEFAULT (now()),
	`updatedAt` timestamp NOT NULL DEFAULT (now()),
	CONSTRAINT `sii_credentials_id` PRIMARY KEY(`id`),
	CONSTRAINT `sii_credentials_userId_unique` UNIQUE(`userId`),
	CONSTRAINT `sii_cred_user_idx` UNIQUE(`userId`)
);
--> statement-breakpoint
CREATE TABLE `solicitud_docs` (
	`id` bigint unsigned AUTO_INCREMENT NOT NULL,
	`solicitudId` bigint unsigned NOT NULL,
	`nombre` varchar(200) NOT NULL,
	`tipo` varchar(100) NOT NULL,
	`tamano` int NOT NULL,
	`contenido` mediumtext NOT NULL,
	`createdAt` timestamp NOT NULL DEFAULT (now()),
	CONSTRAINT `solicitud_docs_id` PRIMARY KEY(`id`)
);
--> statement-breakpoint
CREATE TABLE `solicitudes_gestion` (
	`id` bigint unsigned AUTO_INCREMENT NOT NULL,
	`userId` bigint unsigned NOT NULL,
	`gestionId` bigint unsigned NOT NULL,
	`anotacionId` bigint unsigned,
	`detalle` text,
	`status` enum('solicitada','en_curso','resuelta','sin_efecto') NOT NULL DEFAULT 'solicitada',
	`resueltaAt` timestamp,
	`valorCotizado` int,
	`pagoUrl` varchar(500),
	`pagadaAt` timestamp,
	`createdAt` timestamp NOT NULL DEFAULT (now()),
	`updatedAt` timestamp NOT NULL DEFAULT (now()),
	CONSTRAINT `solicitudes_gestion_id` PRIMARY KEY(`id`)
);
--> statement-breakpoint
CREATE TABLE `tareas_orden` (
	`id` bigint unsigned AUTO_INCREMENT NOT NULL,
	`userId` bigint unsigned NOT NULL,
	`period` varchar(7) NOT NULL,
	`clave` varchar(30) NOT NULL,
	`titulo` varchar(160) NOT NULL,
	`done` boolean NOT NULL DEFAULT false,
	`doneAt` timestamp,
	`createdAt` timestamp NOT NULL DEFAULT (now()),
	CONSTRAINT `tareas_orden_id` PRIMARY KEY(`id`),
	CONSTRAINT `orden_user_period_clave_idx` UNIQUE(`userId`,`period`,`clave`)
);
--> statement-breakpoint
CREATE TABLE `users` (
	`id` bigint unsigned AUTO_INCREMENT NOT NULL,
	`unionId` varchar(255) NOT NULL,
	`name` varchar(255),
	`email` varchar(320),
	`avatar` text,
	`role` enum('user','admin') NOT NULL DEFAULT 'user',
	`createdAt` timestamp NOT NULL DEFAULT (now()),
	`updatedAt` timestamp NOT NULL DEFAULT (now()),
	`lastSignInAt` timestamp NOT NULL DEFAULT (now()),
	CONSTRAINT `users_id` PRIMARY KEY(`id`),
	CONSTRAINT `users_unionId_unique` UNIQUE(`unionId`)
);
--> statement-breakpoint
CREATE INDEX `anot_user_idx` ON `anotaciones` (`userId`);--> statement-breakpoint
CREATE INDEX `iva_user_idx` ON `iva_closes` (`userId`);--> statement-breakpoint
CREATE INDEX `webpay_solicitud_idx` ON `pagos_webpay` (`solicitudId`);--> statement-breakpoint
CREATE INDEX `webpay_token_idx` ON `pagos_webpay` (`token`);--> statement-breakpoint
CREATE INDEX `sol_doc_solicitud_idx` ON `solicitud_docs` (`solicitudId`);--> statement-breakpoint
CREATE INDEX `sol_user_idx` ON `solicitudes_gestion` (`userId`);--> statement-breakpoint
CREATE INDEX `sol_gestion_idx` ON `solicitudes_gestion` (`gestionId`);--> statement-breakpoint
CREATE INDEX `orden_user_idx` ON `tareas_orden` (`userId`);