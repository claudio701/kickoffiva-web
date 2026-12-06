-- Base D1 «kickoffiva» (puente en Cloudflare hasta Google Cloud): firmas, consentimientos y solicitudes de revisión.
-- Los datos personales van cifrados (AES-256-GCM) por el Worker antes de llegar aquí; RUT, correo e IP solo como HMAC.

CREATE TABLE IF NOT EXISTS firmas (
  id INTEGER PRIMARY KEY,
  rut_hash TEXT NOT NULL UNIQUE,
  datos_cifrados TEXT NOT NULL,          -- {nombre, rut, email}
  region TEXT NOT NULL,
  revisar_caso INTEGER NOT NULL DEFAULT 0,
  noticias INTEGER NOT NULL DEFAULT 0,
  ref TEXT,
  version_peticion TEXT NOT NULL,
  token_hash TEXT,
  ip_hash TEXT NOT NULL,
  creada TEXT NOT NULL,                  -- ISO UTC
  confirmada TEXT,
  confirmada_dia TEXT                    -- AAAA-MM-DD hora de Chile
);
CREATE INDEX IF NOT EXISTS ix_firmas_token ON firmas(token_hash);
CREATE INDEX IF NOT EXISTS ix_firmas_ip ON firmas(ip_hash, creada);
CREATE INDEX IF NOT EXISTS ix_firmas_dia ON firmas(confirmada_dia);

-- Prueba de cada consentimiento (Ley 21.719): solo se agrega, nunca se modifica ni se borra.
CREATE TABLE IF NOT EXISTS consentimientos (
  id INTEGER PRIMARY KEY,
  titular_hash TEXT NOT NULL,
  tipo TEXT NOT NULL,
  otorgado INTEGER NOT NULL,
  version_texto TEXT NOT NULL,
  texto_hash TEXT NOT NULL,
  origen TEXT NOT NULL,
  ip_hash TEXT,
  creado TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_consent_titular ON consentimientos(titular_hash);
CREATE TRIGGER IF NOT EXISTS consentimientos_sin_cambios BEFORE UPDATE ON consentimientos
BEGIN SELECT RAISE(ABORT, 'consentimientos: solo se puede agregar'); END;
CREATE TRIGGER IF NOT EXISTS consentimientos_sin_borrar BEFORE DELETE ON consentimientos
BEGIN SELECT RAISE(ABORT, 'consentimientos: solo se puede agregar'); END;

CREATE TABLE IF NOT EXISTS solicitudes_revision (
  id TEXT PRIMARY KEY,                   -- REV-xxxxxxxx
  datos_cifrados TEXT NOT NULL,          -- {nombre, rut, email, telefono, que_pasa}
  rut_hash TEXT NOT NULL,
  mandato INTEGER NOT NULL DEFAULT 0,
  origen TEXT NOT NULL,
  ip_hash TEXT NOT NULL,
  estado TEXT NOT NULL DEFAULT 'nuevo',
  creada TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_revision_ip ON solicitudes_revision(ip_hash, creada);
