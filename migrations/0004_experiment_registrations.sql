-- Migration 0004: experiment registration (W-D battery amendment guard)
-- One row per experiment_id ever run against this ledger file. The recorded
-- content hash is the pre-registration identity: a battery invocation whose
-- contract hash differs while recorded matches exist is REFUSED (amending an
-- experiment with completed cells = new id/revision, never an edit).
CREATE TABLE IF NOT EXISTS experiment_registrations (
    experiment_id TEXT PRIMARY KEY,
    content_hash  TEXT NOT NULL,
    registered_at TEXT NOT NULL
);
