-- Generate-mode persistence schema. One run per row; full
-- GenerateResult IR stored as JSON. Designed for replay and audit.

CREATE TABLE IF NOT EXISTS schema_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

INSERT OR IGNORE INTO schema_meta (key, value) VALUES ('version', '1');

CREATE TABLE IF NOT EXISTS generate_runs (
    run_id              TEXT PRIMARY KEY,
    language            TEXT NOT NULL,
    n_requirements      INTEGER NOT NULL,
    requested_at        TEXT NOT NULL,
    completed_at        TEXT,
    requires_dc_review  INTEGER NOT NULL DEFAULT 1,
    has_comparison      INTEGER NOT NULL DEFAULT 0,
    result_json         TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_generate_runs_requested
    ON generate_runs(requested_at);

CREATE TABLE IF NOT EXISTS generate_requirements (
    candidate_id        TEXT NOT NULL,
    run_id              TEXT NOT NULL,
    category_id         TEXT NOT NULL,
    capability_id       TEXT NOT NULL,
    grounding_label     TEXT NOT NULL,
    verify_kind         TEXT,
    verify_confidence   REAL,
    text                TEXT NOT NULL,
    PRIMARY KEY (run_id, candidate_id),
    FOREIGN KEY (run_id) REFERENCES generate_runs(run_id)
);

CREATE INDEX IF NOT EXISTS idx_generate_requirements_run
    ON generate_requirements(run_id);
CREATE INDEX IF NOT EXISTS idx_generate_requirements_grounding
    ON generate_requirements(grounding_label);
