-- state.sqlite: operational state.

CREATE TABLE IF NOT EXISTS schema_meta (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    schema_version INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    locale TEXT NOT NULL CHECK (locale IN ('en','pl')),
    product_scope_json TEXT NOT NULL,
    alt_mode_enabled INTEGER NOT NULL DEFAULT 0 CHECK (alt_mode_enabled IN (0,1)),
    state TEXT NOT NULL CHECK (state IN ('active','closed','exported','archived')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    closed_at TEXT,
    analysis_count INTEGER NOT NULL DEFAULT 0 CHECK (analysis_count >= 0),
    notes TEXT
);
CREATE INDEX IF NOT EXISTS idx_sessions_state ON sessions(state);
CREATE INDEX IF NOT EXISTS idx_sessions_updated ON sessions(updated_at);

CREATE TABLE IF NOT EXISTS analyses (
    run_id TEXT PRIMARY KEY,
    session_id TEXT REFERENCES sessions(session_id) ON DELETE CASCADE,
    mode TEXT NOT NULL CHECK (mode IN ('verify','batch','generate','alt')),
    input_text TEXT NOT NULL,
    language TEXT NOT NULL CHECK (language IN ('en','pl')),
    product_scope_json TEXT NOT NULL,
    overall_support_kind TEXT,
    overall_confidence REAL CHECK (overall_confidence IS NULL
                                   OR (overall_confidence BETWEEN 0.0 AND 1.0)),
    requires_dc_review INTEGER NOT NULL DEFAULT 0 CHECK (requires_dc_review IN (0,1)),
    result_json TEXT,
    created_at TEXT NOT NULL,
    completed_at TEXT,
    error_message TEXT
);
CREATE INDEX IF NOT EXISTS idx_analyses_session ON analyses(session_id);
CREATE INDEX IF NOT EXISTS idx_analyses_mode    ON analyses(mode);
CREATE INDEX IF NOT EXISTS idx_analyses_conf    ON analyses(overall_confidence);

CREATE TABLE IF NOT EXISTS sync_runs (
    sync_run_id TEXT PRIMARY KEY,
    state TEXT NOT NULL CHECK (state IN ('pending','running','success','partial','failed')),
    products_json TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    documents_fetched INTEGER NOT NULL DEFAULT 0 CHECK (documents_fetched >= 0),
    documents_skipped INTEGER NOT NULL DEFAULT 0 CHECK (documents_skipped >= 0),
    documents_failed  INTEGER NOT NULL DEFAULT 0 CHECK (documents_failed  >= 0),
    error_message TEXT
);
CREATE INDEX IF NOT EXISTS idx_sync_runs_state   ON sync_runs(state);
CREATE INDEX IF NOT EXISTS idx_sync_runs_started ON sync_runs(started_at);

CREATE TABLE IF NOT EXISTS sync_log_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sync_run_id TEXT NOT NULL REFERENCES sync_runs(sync_run_id) ON DELETE CASCADE,
    publication_id TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('fetched','skipped','failed')),
    bytes INTEGER CHECK (bytes IS NULL OR bytes >= 0),
    duration_ms INTEGER CHECK (duration_ms IS NULL OR duration_ms >= 0),
    error_message TEXT,
    logged_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sync_log_run ON sync_log_entries(sync_run_id);

CREATE TABLE IF NOT EXISTS exports (
    export_id TEXT PRIMARY KEY,
    session_id TEXT REFERENCES sessions(session_id) ON DELETE SET NULL,
    format TEXT NOT NULL CHECK (format IN ('xlsx','csv','json')),
    file_path TEXT NOT NULL,
    file_sha256 TEXT NOT NULL,
    row_count INTEGER NOT NULL CHECK (row_count >= 0),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_exports_session ON exports(session_id);
