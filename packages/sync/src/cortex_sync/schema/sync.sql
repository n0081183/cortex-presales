-- sync.db: long-running ledger of every operation in the SYNC pipeline.
-- Distinct from manifest.sqlite (the verify-side index): manifest.sqlite
-- holds the FINAL bundle contents; sync.db holds the OPERATIONAL history
-- (what was fetched when, what failed, what was packaged, what was
-- imported, what's currently active).
--
-- Designed for idempotent re-runs: a sync_run row stays "started" until
-- the run either commits ('succeeded') or fails ('failed'); a re-run with
-- the same (source_id, started_at-resolution) is a NEW row that picks up
-- partial outputs on disk via content hashes.

CREATE TABLE IF NOT EXISTS schema_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
INSERT OR IGNORE INTO schema_meta (key, value) VALUES ('version', '1');

-- One row per configured upstream document source.
CREATE TABLE IF NOT EXISTS sources (
    source_id     TEXT PRIMARY KEY,
    label         TEXT NOT NULL,
    base_url      TEXT NOT NULL,
    fetcher_kind  TEXT NOT NULL,
    enabled       INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0,1)),
    registered_at TEXT NOT NULL,
    options_json  TEXT
);

-- Each pipeline invocation: fetch / parse / diff / build / package /
-- import / switch / rollback. Sub-steps reference the same run_id.
CREATE TABLE IF NOT EXISTS sync_runs (
    run_id       TEXT PRIMARY KEY,
    source_id    TEXT,
    action       TEXT NOT NULL,
    status       TEXT NOT NULL CHECK (status IN
                     ('started','succeeded','failed','skipped')),
    started_at   TEXT NOT NULL,
    finished_at  TEXT,
    error_msg    TEXT,
    payload_json TEXT,
    FOREIGN KEY (source_id) REFERENCES sources(source_id)
);
CREATE INDEX IF NOT EXISTS idx_sync_runs_source ON sync_runs(source_id);
CREATE INDEX IF NOT EXISTS idx_sync_runs_action ON sync_runs(action);
CREATE INDEX IF NOT EXISTS idx_sync_runs_started ON sync_runs(started_at);

-- Raw snapshots: one row per (source, fetched_at).
CREATE TABLE IF NOT EXISTS raw_snapshots (
    snapshot_id   TEXT PRIMARY KEY,
    source_id     TEXT NOT NULL,
    fetched_at    TEXT NOT NULL,
    document_count INTEGER NOT NULL,
    content_sha256 TEXT NOT NULL,
    storage_path  TEXT NOT NULL,
    sync_log_path TEXT,
    FOREIGN KEY (source_id) REFERENCES sources(source_id)
);
CREATE INDEX IF NOT EXISTS idx_raw_snapshots_source
    ON raw_snapshots(source_id, fetched_at);

-- Parsed snapshots: one row per parse of a raw snapshot.
CREATE TABLE IF NOT EXISTS parsed_snapshots (
    parsed_id          TEXT PRIMARY KEY,
    raw_snapshot_id    TEXT NOT NULL,
    parser_version     INTEGER NOT NULL,
    chunk_count        INTEGER NOT NULL,
    content_sha256     TEXT NOT NULL,
    storage_path       TEXT NOT NULL,
    parsed_at          TEXT NOT NULL,
    FOREIGN KEY (raw_snapshot_id) REFERENCES raw_snapshots(snapshot_id)
);

-- Diff records: one row per (new_parsed, old_parsed) comparison.
CREATE TABLE IF NOT EXISTS diffs (
    diff_id            TEXT PRIMARY KEY,
    new_parsed_id      TEXT NOT NULL,
    old_parsed_id      TEXT,
    additions          INTEGER NOT NULL,
    removals           INTEGER NOT NULL,
    modifications      INTEGER NOT NULL,
    report_path        TEXT NOT NULL,
    computed_at        TEXT NOT NULL,
    FOREIGN KEY (new_parsed_id) REFERENCES parsed_snapshots(parsed_id),
    FOREIGN KEY (old_parsed_id) REFERENCES parsed_snapshots(parsed_id)
);

-- Built bundles: one row per build (local OR remote/RunPod).
-- This is the SYNC-side index of bundle builds. The actual bundle
-- contents (chunks + embeddings + manifest) live in bundles/<bundle_id>/
-- on disk. After install, the same bundle_id is mirrored into the
-- consumer-side manifest.sqlite's 'bundles' table.
CREATE TABLE IF NOT EXISTS built_bundles (
    bundle_id          TEXT PRIMARY KEY,
    parsed_id          TEXT NOT NULL,
    diff_id            TEXT,
    builder_kind       TEXT NOT NULL CHECK (builder_kind IN ('local','runpod')),
    builder_run_id     TEXT,
    embedding_model_id TEXT NOT NULL,
    embedding_model_sha TEXT NOT NULL,
    chunk_count        INTEGER NOT NULL,
    document_count     INTEGER NOT NULL,
    bundle_sha256      TEXT NOT NULL,
    storage_path       TEXT NOT NULL,
    built_at           TEXT NOT NULL,
    FOREIGN KEY (parsed_id) REFERENCES parsed_snapshots(parsed_id),
    FOREIGN KEY (diff_id) REFERENCES diffs(diff_id)
);

-- Packaged artifacts: one row per (bundle, .tar.gz file).
CREATE TABLE IF NOT EXISTS artifacts (
    artifact_id    TEXT PRIMARY KEY,
    bundle_id      TEXT NOT NULL,
    storage_path   TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    size_bytes     INTEGER NOT NULL,
    packaged_at    TEXT NOT NULL,
    FOREIGN KEY (bundle_id) REFERENCES built_bundles(bundle_id)
);

-- Active-bundle history: every time the active bundle changes, a row
-- lands here. Rollback walks this table to find the previous active
-- bundle. The CURRENT active bundle is the row with the largest id.
CREATE TABLE IF NOT EXISTS active_history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    bundle_id   TEXT NOT NULL,
    switched_at TEXT NOT NULL,
    reason      TEXT NOT NULL CHECK (reason IN ('install','switch','rollback')),
    FOREIGN KEY (bundle_id) REFERENCES built_bundles(bundle_id)
);
CREATE INDEX IF NOT EXISTS idx_active_history_switched
    ON active_history(switched_at);

-- Notification dedup ledger. One row per (event_type, dedup_key);
-- the orchestrator consults this before firing a webhook to avoid
-- re-notifying on a re-run / resumed pipeline. dedup_key shape is
-- event-type-specific (run_id for sync_failure, diff_id for
-- diff_threshold, etc).
CREATE TABLE IF NOT EXISTS notifications (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type    TEXT NOT NULL,
    dedup_key     TEXT NOT NULL,
    fired_at      TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN
                      ('sent','failed','suppressed','dryrun')),
    target_url    TEXT,
    response_code INTEGER,
    payload_json  TEXT,
    UNIQUE (event_type, dedup_key)
);
CREATE INDEX IF NOT EXISTS idx_notifications_fired
    ON notifications(fired_at);
