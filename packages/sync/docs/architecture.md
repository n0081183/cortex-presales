# SYNC architecture

## Why a separate subsystem

The VERIFY pipeline answers requirements against a pre-built index. SYNC is the
subsystem that **produces, packages, and updates** that index. It is deliberately
decoupled from VERIFY:

* VERIFY runs on operator hardware (laptops, light VMs) and must work **offline**.
* SYNC runs on a build machine (or RunPod) that has network access to upstream
  sources and may need GPUs for large embedders.

The handoff between them is a single **immutable artifact** (`.tar.gz`) that the
operator imports and switches to. Once imported, VERIFY does not need network.

## Pipeline stages

```
┌─ Source ─┐  fetch   ┌─ Raw snapshot ─┐  parse   ┌─ Parsed snapshot ─┐
│ upstream │ ───────► │ raw/ +         │ ───────► │ chunks.jsonl +    │
│ (URL)    │          │ snapshot.yaml  │          │ parsed.yaml       │
└──────────┘          └────────────────┘          └─────────┬─────────┘
                                                            │ diff
                                                            ▼
                                                  ┌─ Change report ─┐
                                                  │ change_report.md│
                                                  └─────────┬───────┘
                                                            │
                                                            ▼
                                                  ┌─ Bundle ────────┐
                                                  │ manifest.sqlite │
                                                  │ manifest.yaml   │
                                                  │ provenance.yaml │
                                                  │ change_report.md│
                                                  │ bundle.sha256   │
                                                  └─────────┬───────┘
                                                            │ package
                                                            ▼
                                                  ┌─ Artifact ──────┐
                                                  │ <id>.tar.gz +   │
                                                  │ <id>.tar.gz.sha │
                                                  └─────────┬───────┘
                                                            │ ship
                                                            ▼
                                                       (operator)
                                                            │ import
                                                            ▼
                                                  ┌─ Installed ─────┐
                                                  │ bundles/<id>/   │
                                                  │ active.txt      │
                                                  └─────────────────┘
```

Each stage has one CLI command, one Python entry point, and one ledger row.
Stages are idempotent: re-running with the same content produces the same
output, found in the ledger by content-addressed ID.

## Content-addressed IDs

| ID prefix  | Hashed from                                      |
| ---------- | ------------------------------------------------ |
| `raw_`     | source_id + rolling SHA of document content      |
| `parsed_`  | raw_snapshot_id + parser_version + chunk hashes  |
| `diff_`    | new_parsed_id + old_parsed_id                    |
| `bundle_`  | parsed_id + embedder + IR/chunker/ontology/aliases/rules versions |
| `art_`     | SHA256 of the tar.gz file                        |
| `run_`     | random UUID (each run is unique)                 |

The bundle_id changes whenever **any** of the inputs that affect the index
changes — different parsed snapshot, different embedder, different IR/rules
version. This makes "which bundle did this run produce" unambiguous.

## Ledger (sync.db)

Authoritative source of operational history. Tables:

* `sources` — registered upstream sources
* `sync_runs` — every stage invocation, with `started → succeeded/failed`
  transitions; failed runs keep `error_msg`
* `raw_snapshots`, `parsed_snapshots` — per content-addressed ID
* `diffs` — change-report metadata
* `built_bundles` — local OR remote builds; provenance lives on disk
* `artifacts` — packaged .tar.gz files
* `active_history` — every active-bundle switch; rollback walks this table

The same `bundles` table from `manifest.sqlite` (verify-side) is mirrored
from the sync side at install time. SYNC has its own `built_bundles` table
for build-side state (which adapter, which run_id, etc) so the verify-side
schema stays focused on consumption.

## Provenance

Every bundle directory contains `provenance.yaml` with:

* `bundle_id`, `parsed_id`, `diff_id`, `previous_bundle_id`
* `source_ids`, `builder_kind` (local/runpod), `builder_run_id`, `builder_hostname`
* `builder_started_at`, `builder_completed_at`
* `embedding_model_id`, `embedding_model_sha`
* `ir_version`, `ontology_version`, `aliases_version`, `chunker_version`, `rules_version`

This is enough to: (1) reproduce a bundle from raw inputs, (2) attribute a
verify run's decision to a specific build, (3) audit the chain on import.

## Failure handling

* **Fetcher retries**: `with_retries(op, attempts=3)` does exponential backoff
  on `TransientFetchError`. `PermanentFetchError` raises immediately.
* **Subprocess timeouts**: `CortexDocsSyncFetcher` enforces `timeout_s`
  (default 1800s); SIGKILL/timeout is classified transient.
* **Ledger journalling**: every `ledger.run(...)` context inserts a 'started'
  row up front; an exception updates to 'failed' with the repr; clean exit
  updates to 'succeeded'.
* **Atomic active switch**: `write_active()` writes via temp file + rename;
  a crash mid-switch leaves either the old or new file, never partial.
* **Idempotent commits**: bundle build, package, import all short-circuit on
  pre-existing content-addressed outputs.

## RunPod offload

`RunPodAdapter` is a Protocol with three methods:

```python
def submit(job: RemoteBuildJob) -> remote_run_id
def poll(remote_run_id: str) -> "pending"|"running"|"succeeded"|"failed"
def fetch_result(remote_run_id: str) -> Path  # local artifact .tar.gz
```

Shipped implementations:

* **LocalAdapter** — runs the build in-process. Useful for tests, dev loops,
  and environments without RunPod credentials. The integration tests use
  this adapter exclusively; production swaps in a real RunPod implementation.
* **StubRunPodAdapter** — placeholder that raises `NotImplementedError` on
  `submit()`. Exists so configuration paths and the CLI can reference it
  without forcing a real implementation.

The wire format `RemoteBuildJob` is the contract between the two sides; a
real RunPod implementation tarballs the job, uploads to a pod, runs
`cortex sync build` inside the pod, and returns the artifact bytes.

## External sources

`fetcher_kind="cortex_docs_sync_v3"` invokes the external tool from
[github.com/n0081183/cortex-docs-sync-v3](https://github.com/n0081183/cortex-docs-sync-v3)
as a subprocess. Configuration via `source.options`:

* `binary` — path to `cortex-docs-sync` (defaults to PATH lookup)
* `profile` — sync profile (e.g. `palo-alto-cortex`)
* `offline_root` — pre-recorded sync_output directory for sandboxed runs
* `timeout_s` — subprocess timeout (default 1800)

The contract: the external tool writes `<output_dir>/sync_output.yaml`
containing a `documents:` list. Our fetcher reads that manifest and yields
the raw bytes.

When `offline_root` is set we skip the subprocess and just read the
pre-recorded manifest. Used in CI and the sandboxed test environment.
