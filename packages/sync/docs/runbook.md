# SYNC runbook

Operator guide for the SYNC subsystem. All commands take
`--workspace <dir>` (default `$CORTEX_SYNC_WORKSPACE` or `./sync_workspace`).

## Setup

One-time per workspace. Register an upstream source:

```bash
# Mock fetcher (offline, fixture-driven)
cortex sync sources add \
  --id cortex_docs --label "Cortex docs" \
  --base-url https://docs-cortex.paloaltonetworks.com \
  --kind mock --fixture-root ./fixtures

# Real fetcher via cortex-docs-sync-v3
cortex sync sources add \
  --id cortex_docs --label "Cortex docs" \
  --base-url https://docs-cortex.paloaltonetworks.com \
  --kind cortex_docs_sync_v3 --profile palo-alto-cortex

# Same, but for a sandboxed/CI environment with a pre-recorded snapshot
cortex sync sources add \
  --id cortex_docs --label "Cortex docs" \
  --base-url https://docs-cortex.paloaltonetworks.com \
  --kind cortex_docs_sync_v3 --offline-root ./recorded_sync_output
```

Then `cortex sync sources list` to confirm.

## Routine sync

Full pipeline (fetch → parse → diff → build → package) for one source:

```bash
cortex sync run cortex_docs
```

Output is a JSON blob with every produced ID. The artifact `.tar.gz`
lands in `<workspace>/artifacts/`.

Inspect:

```bash
cortex sync status
cortex sync list bundles
cortex sync list artifacts
cortex sync list runs
```

## Per-stage operation

Sometimes you want to drive stages individually — to inspect intermediate
output, retry a failed step, or experiment.

```bash
cortex sync fetch cortex_docs
# → snapshot_id=raw_abc123...
cortex sync parse raw_abc123...
# → parsed_id=parsed_def456...
cortex sync diff parsed_def456... --against parsed_PREVIOUS
# → diff_id=diff_ghi789...
cortex sync build parsed_def456... --diff diff_ghi789...
# → bundle_id=bundle_jkl012...
cortex sync package bundle_jkl012...
# → artifact_id=art_mno345... at <workspace>/artifacts/art_mno345....tar.gz
```

## Force a remote rebuild on RunPod

The default `--remote local` builds in-process. For a real GPU build:

```bash
cortex sync reindex parsed_def456... --remote runpod
```

This re-runs build + package against the remote adapter. The remote adapter
returns a `.tar.gz` artifact, which gets imported into the local workspace
automatically and recorded in the ledger.

## Deploy to an offline machine

On the build machine, after `cortex sync run`:

```bash
# Copy the artifact + its sha sidecar to the offline target
scp $WS/artifacts/art_*.tar.gz $WS/artifacts/art_*.tar.gz.sha256 \
    operator@offline:/data/incoming/
```

On the offline target:

```bash
SHA=$(cat /data/incoming/art_*.tar.gz.sha256)
cortex sync import /data/incoming/art_*.tar.gz --expect-sha "$SHA"
# Inspect the imported bundle
cortex sync list bundles
# Activate it
cortex sync switch bundle_jkl012...
cortex sync status
```

The VERIFY engine reads from `<workspace>/bundles/<active>/manifest.sqlite`.
Once `active.txt` points at a valid bundle, the engine can answer
requirements with **no network access** to upstream.

## Rollback after a bad import

`cortex sync switch <bad_bundle_id>` recorded the switch in `active_history`.
To revert:

```bash
cortex sync rollback
```

This walks the active history one step back and writes the previous bundle_id
into `active.txt` atomically. If you've switched multiple times and want to
land on a specific bundle, use `cortex sync switch <specific_bundle_id>`
directly.

## Recovery: failed run mid-pipeline

If a stage crashed (network flake, OOM, etc), the ledger has a `failed`
run row but the on-disk state is whatever the stage managed to write.

```bash
cortex sync list runs
cortex sync logs <failed_run_id>     # JSON dump of the run row
```

Then re-run the stage. The content-addressed IDs mean a re-run with the
same input produces the same output ID; the ledger records the new run as
a separate row (so the failure is still visible in the history) but the
on-disk content is re-emitted cleanly.

For partial bundle directories (interrupted `build`), the builder checks
for `bundle.sha256` as the commit marker; without that file, it re-builds
from scratch.

## Inspect a bundle's provenance

Each bundle directory contains `provenance.yaml` answering "where did this
come from":

```bash
cat <workspace>/bundles/<bundle_id>/provenance.yaml
```

Tells you: source IDs, parsed_id, parent bundle, embedder used, build
hostname, build duration, all IR/ontology/aliases/rules versions in effect.

## Inspect the diff between two bundles

The bundle directory also has `change_report.md` (copied from the diff stage):

```bash
cat <workspace>/bundles/<bundle_id>/change_report.md
```

Lists added/removed/modified publications since the previous build.

## Health checks

* `cortex sync status` — current active, recent runs at a glance
* `cortex sync list runs` — last 20 stage invocations with status
* Any row with `status=failed` is an unresolved problem; `cortex sync logs <run_id>`
  for details

## Anti-patterns

* **Don't edit `active.txt` by hand.** Use `switch` or `rollback` so the
  active_history table records the change.
* **Don't delete bundle directories.** The ledger still references them
  and `cortex sync status` will show stale data. If you really must,
  delete the matching `built_bundles` row first.
* **Don't trust an artifact without `--expect-sha`** when importing from
  an untrusted location. The sidecar `.sha256` file is the integrity
  contract.

## Streaming sync progress (long fetches)

Real upstream syncs of cortex-docs-sync-v3 can take 30+ minutes for
thousands of pages. The streaming fetcher emits per-document progress
into the run's `payload_json` so an operator can see liveness without
tailing the log.

While a sync is running, you can poll progress with:

```bash
cortex sync logs <run_id>
```

The output is a JSON blob; the `payload_json` field carries the
running progress dict:

```json
{
  "progress": {
    "total": 412,
    "fetched": 187,
    "failed": 2,
    "retried": 4,
    "last_publication": "xsiam-runbook-chapter-7",
    "last_status": "fetched",
    "failed_publications": ["xsiam-deprecated-eol-list", "xdr-bd-bundle"]
  }
}
```

Interpretation:

* **`fetched + failed < total`** → still in flight; refresh.
* **`failed_publications`** is the deduplicated list of publication IDs
  that the upstream fetcher gave up on after its internal retries.
  These are usually transient infra issues at the upstream host; a
  re-run typically picks them up.
* **`last_status == "done"`** with `failed > 0` → the run finished but
  some publications are missing from the snapshot. The bundle is still
  built from what came through; if those publications matter, re-run
  the sync once upstream stabilizes.

The streaming fetcher is enabled by passing a `progress_callback` to
`StreamingCortexDocsSyncFetcher`; the orchestrator wires this into
the ledger's `update_run_payload(run_id, ...)` automatically. Existing
non-streaming `CortexDocsSyncFetcher` callers keep working unchanged.

## Pruning with `gc`

Workspaces accumulate every snapshot, parsed snapshot, bundle, and
artifact ever produced. `gc` prunes the workspace while protecting
the active bundle.

```bash
# Dry-run by default — see what would be deleted
cortex sync gc --keep-active --keep-latest 3

# Apply for real
cortex sync gc --keep-active --keep-latest 3 --apply
```

Two non-negotiables:

1. **`--keep-active` is mandatory.** Argparse rejects a `gc` call
   without it. This is friction by design — explicit acknowledgement
   that you accept that the currently-active bundle is preserved.
2. **The active bundle is preserved even at `--keep-latest 0`.** GC
   filters the active bundle out of the deletion list after reference-
   walking, so no flag combination can orphan a running engine.

What `gc` keeps:

* The **active** bundle (always) + its parsed snapshot + its raw snapshot.
* The **N most recent** bundles + their parsed + raw snapshots
  (reference-walked, so the chain stays consistent).
* The N most recent parsed snapshots in their own right (so a bundle-less
  parse you ran for inspection won't disappear after one cycle).
* The N most recent raw snapshots in their own right.
* All **artifacts** whose bundle is kept, plus the N most recent
  artifacts in their own right.

What `gc` deletes:

* On disk: the bundle directory (rmtree), parsed snapshot directory
  (rmtree), raw snapshot directory (rmtree), artifact `.tar.gz` plus
  its `.sha256` sidecar.
* In the ledger: matching rows in `built_bundles`, `parsed_snapshots`,
  `raw_snapshots`, `artifacts`, and any `diffs` rows that referenced
  the deleted parsed_id (so we don't keep dangling diffs).

`active_history` rows are NEVER deleted — they're the rollback ledger
and stay forever.

## Heavy reindex on RunPod

If the embedder is GPU-heavy or the corpus is large, build off-host.
The CLI calls it the same way as local:

```bash
cortex sync reindex <parsed_id> --remote runpod
```

The orchestrator hands the job to `RunPodApiAdapter` (or the
`LocalAdapter` stand-in in dev / CI). What happens on the wire:

1. **submit**: the adapter tarballs the parsed snapshot, uploads it to
   object storage via the configured `Transport`, then POSTs to
   `{base_url}/v2/{endpoint_id}/run` with the payload URL + a small
   config blob. The pod's container reads this and starts work.
2. **poll**: `GET /v2/{endpoint_id}/status/{run_id}` every few seconds.
   RunPod status strings (`IN_QUEUE`, `IN_PROGRESS`, `COMPLETED`,
   `FAILED`) map onto `pending`/`running`/`succeeded`/`failed`.
3. **fetch_result**: once `COMPLETED`, the status payload carries
   `output.artifact_url`. The adapter downloads from there, hands the
   `.tar.gz` to the orchestrator which `import_artifact`s it locally
   (with full SHA + IndexBundleManifest compatibility checks).

If the job stalls past `wait_for`'s timeout (default 30min), the
adapter returns `failed`; re-running `reindex` is safe (the parsed_id
is content-addressed, so the previous half-built artifact is just
ignored).

The remote-side build script (what the pod runs) is `cortex_sync.runpod_container`.
Operators don't invoke it directly; it's the container entrypoint
baked into the pod image. Building a new pod image:

```bash
# Sketch — actual Dockerfile lives in ops/runpod/
FROM cortex-presales-base:latest
COPY . /app
ENTRYPOINT ["python", "-m", "cortex_sync.runpod_container"]
```

The container reads `JOB_CONFIG_JSON`, `PAYLOAD_URL`,
`ARTIFACT_UPLOAD_URL`, `MANIFEST_SCHEMA_PATH` from its environment
(set by RunPod from the job's `input` JSON) and writes its result to
`/tmp/runpod_output.json` for RunPod to scrape into the COMPLETED
status response.

## Hot-swap active bundle while VERIFY is running

The VERIFY engine reads its index from whatever `active.txt` points
at. A new bundle becomes live without process restart via
`VerifyEngineFactory`:

```python
from cortex_sync.factory import VerifyEngineFactory

factory = VerifyEngineFactory(
    workspace=workspace,
    ontology=ontology, aliases=aliases, audit=audit,
    manifest_schema_path=manifest_schema_path,
)
# Optional: SIGUSR1 triggers an explicit reload (POSIX only)
factory.install_signal_handler()

while True:
    engine = factory.get_engine()  # cheap — one stat() per call
    out = engine.verify(input_text="…", language="en", product_scope=["xsiam"])
    ...
```

On every `get_engine()` call the factory `stat()`s `active.txt`; if
the mtime has ticked OR a SIGUSR1 was delivered OR `request_reload()`
was called, the next call returns a freshly-built engine pointed at
the new bundle. There's no "engine restart" — the previous engine
just goes out of scope.

The contract: `cortex sync switch <bundle_id>` writes `active.txt`
atomically (temp + rename), so the factory either sees the old marker
or the new marker, never a partial one. The next `get_engine()` call
after the switch returns the new engine.

## Operator notifications

Out of the box SYNC is silent — a failed fetch sits in `sync_runs`
and the operator has to look. To push events somewhere visible
(Slack, PagerDuty, a status dashboard), drop a `notify.yaml` in the
workspace root:

```yaml
enabled: true
diff_semantic_threshold_min: 5
webhooks:
  - name: ops-slack
    url: https://hooks.slack.com/services/XXX
    events: [sync_run_failed, bundle_incompatible]
    timeout_s: 1.0
  - name: data-alerts
    url: https://hooks.example/data
    events: [diff_semantic_threshold]
    bearer: tok-xxx
```

Three event kinds are emitted:

* `sync_run_failed` — any row in `sync_runs` that transitions to
  `failed`. Carries the `run_id`, `action`, `source_id`, and
  `error_msg`.
* `diff_semantic_threshold` — a diff whose `modifications` count is
  at or above `diff_semantic_threshold_min`. Carries the diff_id and
  the additions/removals/modifications counts.
* `bundle_incompatible` — a fresh local build whose
  `IndexBundleManifest.is_compatible()` returned False. Should be
  impossible in steady state; surfacing it loudly is the point.

Three operational guarantees:

1. **Non-blocking.** Webhook POSTs run on a thread pool with a hard
   1-second budget per send. A slow or unreachable webhook does NOT
   stall the sync orchestrator. Send failures are logged but never
   propagated.
2. **Dedup.** Each event has a dedup key (`run_id` for run failures,
   `diff_id` for diffs, `bundle_id` for compat failures) persisted in
   the `notify_dedup` table inside `sync.db`. A retry of the same
   event is suppressed; only genuinely new events get sent.
3. **Stdout fallback.** When no webhooks are configured (or the
   webhook list is empty), the notifier writes one JSON line per
   event to stdout. Useful for unit tests and operator-supervised
   one-shot runs.

For ad-hoc catchup (e.g. after a crash where inline notifications
didn't fire), `sweep_pending_notifications(workspace, ledger)` walks
recent ledger rows and emits anything dedup hasn't already covered.

## Status API (read-only HTTP)

For a UI dashboard that needs sync state without shelling out to the
CLI, the status API exposes a small HTTP surface:

```bash
python -m cortex_sync.status_api --workspace ./sync_workspace
# listens on 127.0.0.1:8765 by default
```

Endpoints (all GET, all JSON unless noted):

| Endpoint | Purpose |
| --- | --- |
| `/sync/status` | Workspace summary: active + previous bundle, last 5 runs, latest 5 bundles, disk-usage breakdown by subdir |
| `/sync/runs?limit=N&offset=O&status=X` | Paginated `sync_runs`, optionally filtered by status |
| `/sync/runs/{run_id}` | One run with its full `payload_json` (parsed dict) |
| `/sync/bundles` | All `built_bundles` reverse-chronologically |
| `/sync/diffs/{diff_id}/report` | The Markdown `change_report.md` as `text/plain` |

**Security defaults are conservative:**

* Binds **127.0.0.1** by default. The CLI **refuses** to bind any
  non-loopback host without an explicit `--bind-public` flag, exiting
  with code 2 and a clear error.
* Binding `0.0.0.0` even with `--bind-public` prints a warning to
  stderr reminding the operator to put a reverse proxy in front.
* No auth baked in. In production, run this behind nginx/Caddy/HAProxy
  that handles TLS and operator auth. In a multi-tenant deployment,
  per-workspace API processes bind 127.0.0.1 on distinct ports and
  the proxy routes by hostname.

The API uses short-lived `SyncLedger` connections (one per request)
so it's safe against concurrent `cortex sync` CLI invocations on the
same workspace.

## Verify CLI (`cortex verify`)

For interactive or scripted verification against the active bundle:

```bash
# Single requirement
cortex verify --workspace ./sync_workspace \
  --input "Does Cortex XSIAM provide UEBA natively?" \
  --product xsiam --language en

# Multiple inputs in one process — factory loads the bundle ONCE
cortex verify --workspace ./sync_workspace \
  --input "Does X provide Y?" --input "Does X provide Z?" \
  --product xsiam

# Batch from file
cortex verify --workspace ./sync_workspace \
  --input-file requirements.txt --product xsiam
```

Output is one compact JSON object per line (JSONL), so you can pipe
to `jq` or a dashboard ingestor:

```bash
cortex verify --workspace ./ws --input-file batch.txt --product xsiam \
  | jq -r 'select(.overall_support_kind == "inconclusive") | .input_text'
```

Exit codes:

* `0` — verifies completed (even if some were inconclusive)
* `2` — workspace has no `active.txt`, or it points at a missing
  bundle, or no `--input`/`--input-file` was supplied
* `3` — the engine loaded but a specific verify raised unexpectedly;
  stderr carries the exception repr

The `cortex verify` command keeps the `VerifyEngineFactory` alive for
the whole invocation, so batches of N requirements pay one bundle-
load cost.

## Hot-swap benchmark

The factory + bundle loader has a performance budget: a switch should
take less than 2× the verify latency over the smallest bundle.
`bench/hot_swap.py` exercises that:

```bash
# Default: 100 / 1000 / 10000 chunks × 100 verifies each
python bench/hot_swap.py
```

Output is appended to `bench/reports/hot_swap.csv` (one row per
bundle per run) and `bench/reports/hot_swap.md` (run-by-run markdown
summary). Both files accumulate history across runs so a regression
between two checkouts is easy to spot.

Exit code: 0 if the gate passes, 1 if not. A gate failure is the
trigger for a Wave-L follow-up; the reports still get written so the
regression is captured.

The benchmark uses synthetic bundles (constructed in-place by
`_build_synthetic_bundle`) rather than running the full sync
pipeline, so measurements isolate the factory + index-load cost from
fetch/parse/diff variance.
