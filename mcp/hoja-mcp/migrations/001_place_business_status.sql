-- Business-status overlay for diary places (closed-place filtering).
-- Keyed by normalized name+address (see normalize_place_key in
-- place_repository.py) so one status covers a shop copied into several
-- diaries, across v1 legacy tables and v2 normalized places.
-- Idempotent; safe to re-run. Old places default to 'unknown' (no row),
-- so nothing is filtered out until a closure is actually confirmed.
CREATE TABLE IF NOT EXISTS hoja_place_status (
    status_key TEXT PRIMARY KEY,
    display_name TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    business_status TEXT NOT NULL DEFAULT 'unknown'
        CHECK (business_status IN ('open','temporarily_closed',
               'permanently_closed','reported_closed','unknown')),
    status_source TEXT NOT NULL DEFAULT '',
    status_checked_at TIMESTAMPTZ,
    evidence_url TEXT NOT NULL DEFAULT '',
    google_place_id TEXT NOT NULL DEFAULT '',
    successor_name TEXT NOT NULL DEFAULT '',
    successor_address TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Audit trail: who reported what, with which evidence, and what the
-- resulting status was. Rows are never deleted by the MCP.
CREATE TABLE IF NOT EXISTS hoja_place_status_reports (
    id BIGSERIAL PRIMARY KEY,
    status_key TEXT NOT NULL,
    reporter_subject TEXT NOT NULL,
    requested_status TEXT NOT NULL,
    resulting_status TEXT NOT NULL,
    evidence_url TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS hoja_place_status_reports_key_idx
    ON hoja_place_status_reports (status_key, created_at);
