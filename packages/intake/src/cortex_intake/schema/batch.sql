-- batch.sqlite: persistent storage for BATCH mode.
--
-- One row per imported document in `batches`. Requirements link to
-- their batch and survive user edits (original_text preserved for
-- diff display). Verify results are append-only per requirement —
-- re-running a batch updates the requirement's verify_result via
-- INSERT OR REPLACE.

CREATE TABLE IF NOT EXISTS schema_meta (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    schema_version INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS batches (
    batch_id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL,
    source_filename TEXT NOT NULL,
    source_format TEXT NOT NULL CHECK (source_format IN ('pdf', 'docx')),
    parsed_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN ('extracted', 'reviewed', 'verified', 'exported')
    ),
    warnings_json TEXT NOT NULL DEFAULT '[]',
    page_count INTEGER,
    used_ocr INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_batches_document ON batches(document_id);
CREATE INDEX IF NOT EXISTS idx_batches_status   ON batches(status);

CREATE TABLE IF NOT EXISTS requirements (
    requirement_id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL,
    text TEXT NOT NULL,
    original_text TEXT NOT NULL,
    classification TEXT NOT NULL CHECK (
        classification IN ('technical', 'non_technical', 'metadata')
    ),
    original_classification TEXT NOT NULL,
    classification_confidence REAL NOT NULL,
    classification_reasons TEXT NOT NULL,
    source_json TEXT NOT NULL,
    parent_block_id TEXT NOT NULL,
    language TEXT NOT NULL CHECK (language IN ('en', 'pl')),
    is_compound_split INTEGER NOT NULL DEFAULT 0,
    user_edited INTEGER NOT NULL DEFAULT 0,
    user_excluded INTEGER NOT NULL DEFAULT 0,
    position INTEGER NOT NULL,  -- preserve document order in listings
    local_context_scope_json TEXT NOT NULL DEFAULT '[]',  -- Wave E item 1
    FOREIGN KEY (batch_id) REFERENCES batches(batch_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_requirements_batch ON requirements(batch_id);
CREATE INDEX IF NOT EXISTS idx_requirements_class ON requirements(classification);
CREATE INDEX IF NOT EXISTS idx_requirements_pos   ON requirements(batch_id, position);

CREATE TABLE IF NOT EXISTS verify_results (
    requirement_id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    support_kind TEXT NOT NULL,
    confidence REAL NOT NULL,
    inconclusive_reason TEXT,
    answer_text TEXT NOT NULL,
    markdown TEXT NOT NULL,
    citations_json TEXT NOT NULL,
    requires_dc_review INTEGER NOT NULL,
    completed_at TEXT NOT NULL,
    FOREIGN KEY (requirement_id) REFERENCES requirements(requirement_id)
        ON DELETE CASCADE,
    FOREIGN KEY (batch_id) REFERENCES batches(batch_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_verify_batch ON verify_results(batch_id);
CREATE INDEX IF NOT EXISTS idx_verify_kind  ON verify_results(support_kind);
