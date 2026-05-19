# Cortex Presales

Pre-sales requirement analysis for Palo Alto Networks Cortex products.
Bilingual PL/EN, offline-first, evidence-first.

> **Status:** Phase 8+ — full verify/generate/batch/sync pipeline with
> the React web UI and the `cortex-doctor` diagnostics package. See
> [CHANGELOG.md](CHANGELOG.md). The legacy HTMX surface at `apps/api/`
> is kept for backward compatibility; the canonical web app is
> **cortex-web** (`python -m cortex_web.server`), which is what
> `make serve` and the Docker image now boot.

## What it does

Four modes, all driven by the same evidence-first pipeline:

| Mode | Input | Output | Network |
|---|---|---|---|
| **verify** | Single requirement (PL or EN), product scope | Verdict with citations or `inconclusive` | Offline |
| **generate** | Functional description, target product(s) | Draft RFP/SIWZ requirements, post-verified | Offline¹ |
| **batch** | PDF or DOCX (RFP/SIWZ) | Per-requirement verdicts, exportable | Offline |
| **sync** | — | Updated Cortex docs mirror + reindex | **Online** (docs portal) |

¹ The current `generate` path is deterministic and template-based — no
LLM is consulted. An optional LLM-grounded grounding pass is reserved
for a later phase and would route through the same offline-first
network gate (`cortex_observability.online_window`) that `sync`
already uses; see ADR-0002.

Plus **alternative mode**: when a requirement is `inconclusive` or `unsupported`,
the system proposes ≥2 product/bundle alternatives. Every alternative output
carries a mandatory "requires Cortex Domain Consultant review" banner in the
UI, watermark in exports, and `alt_mode=true` audit flag.

## What it does *not* do

- Does not call a generative LLM in the verdict path. Verdicts are deterministic
  over typed rules. See `docs/adr/ADR-0002-no-llm-in-verdict-path.md`.
- Does not replace a Cortex Domain Consultant.
- Does not phone home. Telemetry is local-only.

## Hardware targets

- **Local:** MacBook Pro M3 Pro, 18 GB unified memory, macOS 14+.
- **Hosted:** Linux x86_64 container (single-tenant). See `infra/docker/`.
- **v2 reindex:** RunPod RTX 5090. See `infra/runpod/` (scaffold only in v1).

## Quick start

```bash
git clone --recurse-submodules https://github.com/<org>/cortex-presales.git
cd cortex-presales
make bootstrap          # sync deps · build frontend (if npm present) · doctor --fix
# If bootstrap skipped the frontend (npm not found):
make frontend-build     # requires Node.js 20+
export CORTEX_WEB_TOKEN="$(openssl rand -hex 32)"
export CORTEX_WEB_ADMINS='["shared"]'
make serve              # http://127.0.0.1:8080
```

`make bootstrap` calls `cortex-doctor --fix` automatically — workspace
dirs and the empty audit DB are created on first run. See
[Startup & diagnostics](#startup--diagnostics) for the full doctor
reference, and [Production](#production) for auth tokens, TLS, and
reverse-proxy hardening.

## Layout

- `apps/api/`            FastAPI + HTMX backend.
- `apps/cli/`            typer CLI (peer of the API).
- `apps/web_assets/`     Tailwind build (Node optional).
- `packages/ir/`         Pydantic IR contracts.
- `packages/corpus/`     Ontology + alias loaders, manifest store.
- `packages/audit/`      Session + sync + append-only audit on SQLite.
- `packages/doctor/`     Startup, bootstrap & diagnostics (zero runtime deps).
- `packages/observability/`  structlog + request_id contextvar.
- `packages/pipeline/`   (Phase 3+) parse/normalize/retrieve/rerank/nli/reason/calibrate.
- `packages/intake/`     (Phase 6) PDF/DOCX subsystem.
- `packages/indexstore/` (Phase 3+) LanceDB + tantivy.
- `packages/generate/`   (Phase 8) Anthropic client + post-verifier.
- `corpus/`              Ontology/aliases/rules, gold tests.
- `eval/`                Gold sets and regression harness.
- `infra/`               Mac, Docker, RunPod scaffolding.
- `docs/`                Long-form docs + ADRs.

## Knowledge artifacts

The runtime reads its domain knowledge from version-controlled YAML
under `corpus/`. These files are the single source of truth for the
parts of the pipeline that change frequently as the product evolves;
editing them does **not** require Python changes.

| File | Purpose | Schema | Loaded by |
|---|---|---|---|
| `corpus/aliases.yaml` | PL↔EN↔canonical term clusters. Each cluster is typed `capability` (a domain concept that can be asked about, e.g. `ueba`, `edr`) or `predicate` (a way support is delivered, e.g. `native_support`, `bundle`). | `cortex_ir.aliases.AliasMap` (Pydantic, `extra="forbid"`). | `cortex_corpus.aliases.load_aliases`. |
| `corpus/rules/extractors.yaml` | Claim-extraction patterns for Stage 7 (one entry per rule: verbs, modifiers, targets, negation markers, window, polarity, support hint). Per language. | `cortex_pipeline.stages.extract_evidence.ExtractorsFile` (Pydantic, `extra="forbid"`). | `cortex_pipeline.stages.extract_evidence.load_extractors`; cached at module level. |
| `corpus/ontology/cortex.yaml` | Product / capability / bundle ontology. | `cortex_ir.ontology.ProductOntology`. | `cortex_corpus.ontology.load_ontology`. |

**Adding a new claim extractor** (no Python required):

1. Edit `corpus/rules/extractors.yaml`, add a new entry under `extractors:`.
2. Open a PR. CI runs `test_extractor_yaml_schema_validates` and the
   round-trip test, which will fail if the YAML is malformed, has
   unknown fields, an invalid polarity, or a duplicate `id`.
3. Once merged, the new `rule_id` appears in audit-log
   `extract_evidence` entries the next time the pipeline runs.

The previous `corpus/rules/verdict_rules.yaml` was unused-by-code (the
confidence weights and thresholds it documented were hardcoded
defaults in `cortex_pipeline.stages.calibrate`). A future wave should
move those into a similarly schema-validated `calibration.yaml`; until
then, the calibrate module is the source of truth.

## Configuration

Layered (later wins): defaults → `config/runtime.toml` → `CORTEX_*` env →
`config/secrets.env`. Network gate on by default; `allow_online=true` only
unblocks `generate` and `sync` routes.

## Development

```bash
make sync-deps      # uv sync
make lint           # ruff
make typecheck      # mypy strict
make test           # pytest (offline by default)
make test-cov
make eval-gold      # Phase 3+
make serve-dev      # reload + console logs
```

## Non-negotiable invariants

These are software properties, not aspirations — each one has a
runtime or test-time enforcement point.

| # | Invariant | Enforced at |
|---|---|---|
| 1 | No generative LLM in the verdict path | `packages/generate/draft.py` (deterministic templates); ADR-0002 |
| 2 | Every verdict carries citations or is `inconclusive` | `cortex_pipeline.calibrate`; gold tests in `eval/` |
| 3 | Every pipeline stage persists its IR for audit replay | `cortex_audit.writer.AuditWriter.append`; `test_append_only_blocks_updates_and_deletes` |
| 4 | `aliases.yaml`, `rules/*.yaml`, `ontology/cortex.yaml` are git-tracked and test-gated | `corpus/tests/`; CI lint |
| 5 | Generate mode is post-verified; unsupported atoms block export | `cortex_generate.validate.validate_drafts` |
| 6 | Alternative mode always carries DC-review banner, watermark, audit flag | `requires_dc_review` flag through to UI + export |
| 7 | Online network permitted only in `generate` and `sync` | `cortex_observability.GatedTransport`; middleware in `cortex_web.api.build_app`; `tests/integration/test_offline_mode.py` |
| 8 | Bind to `127.0.0.1` by default; LAN requires explicit `--bind-public` | `cortex_web.server.main` |
| 9 | Model weights pinned by SHA-256 | `IndexBundleManifest.embedding_model_sha` |
| 10 | Compatibility verified, not assumed | `IndexBundleManifest.is_compatible()` called at packager import AND engine activation (`packages/sync/src/cortex_sync/factory.py`) |

## Production

Going from a local dev box to a deployment requires a small, finite
checklist. The doctor and CI gates check most of it; this section
is the operator-facing summary.

### Required environment

| Var | Required? | Purpose |
|---|---|---|
| `CORTEX_WEB_TOKEN` *or* `CORTEX_WEB_TOKENS` | **Yes** | Bearer-token auth. Single token (with optional `CORTEX_WEB_USER`) or a JSON map `{token: user_id}`. Server logs `auth is DISABLED` if neither is set — never deploy in that state. |
| `CORTEX_WEB_ADMINS` | Recommended | JSON array of `user_id`s that may reach `/admin` and `/api/admin/*`. |
| `CORTEX_NETWORK__ALLOW_ONLINE` | Recommended | `"false"` for offline-first deployments. The network gate refuses outbound calls except inside an `online_window` regardless. |
| `CORTEX_OBSERVABILITY__LOG_FORMAT` | Recommended | `"json"` in production. |
| `CORTEX_WORKSPACE` | Optional | Workspace root override (default `./workspace`); doctor uses this too. |
| `PORT` | Optional | Port the doctor probes for availability (default `8000`). |
| `NO_COLOR` | Optional | Disable ANSI in doctor output. |

### Hardening defaults (always on)

- **Security headers** — `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, restrictive
  `Content-Security-Policy` with `frame-ancestors 'none'`. Added via
  middleware in `cortex_web.api.build_app`; a reverse proxy can override
  with `setdefault()`-friendly stricter values.
- **CORS off** — `enable_cors_dev=False` by default. Only the dev
  origin (`http://localhost:5173`) is whitelisted, and only when
  `--cors-dev` is explicitly passed to `python -m cortex_web.server`.
- **Loopback bind** — server refuses to start on a non-loopback host
  unless `--bind-public` is passed; intended to be paired with a
  documented reverse proxy.
- **Append-only audit** — SQLite triggers reject `UPDATE` and
  `DELETE` on `audit_log`. Verified by
  `test_append_only_blocks_updates_and_deletes`.

### Recommended deployment shapes

```
# Option A — Docker (single-tenant)
docker compose -f infra/docker/compose.yml up -d
# compose.yml mounts ./config:ro and a named volume for the workspace;
# CORTEX_WEB_TOKEN is required (compose will refuse to start without it).

# Option B — systemd on a host
[Service]
User=cortex
ReadWritePaths=/var/lib/cortex
Environment=CORTEX_WEB_TOKEN=...
Environment=CORTEX_WEB_ADMINS=["alice"]
ExecStart=/usr/local/bin/python -m cortex_web.server \
    --workspace /var/lib/cortex/workspace --host 127.0.0.1 --port 8080
```

Front either option with nginx or Caddy terminating TLS. The backend
binds loopback; the proxy passes through `Authorization: Bearer …`.

### Pre-flight gate

```bash
PYTHONPATH=packages/doctor/src \
    python -m cortex_doctor --strict --json --log-file /var/log/cortex/doctor.jsonl
```

Strict mode promotes `degraded` to exit 1 — wire this into your
deployment job so a missing bundle or unwritable workspace fails
the rollout instead of failing the first user request.

## Startup & diagnostics

`cortex-doctor` is the single user-facing entry point for verifying
that the stack is ready to run. It detects the OS, architecture, and
Python version; verifies that required Python packages and external
tools are present; checks that the workspace layout, audit DB,
bundles, ports, and filesystem permissions are all in good shape;
and applies safe auto-fixes (creating directories, initializing an
empty audit DB) when asked.

It uses only the Python standard library — by design, so it can run
*before* `pip install` succeeds. On a fresh checkout, `cortex-doctor`
is the first command you should run.

### Architecture

```
                       ┌─────────────────────────┐
                       │     cortex-doctor       │   (entrypoint)
                       │       (cli.py)          │
                       └────────────┬────────────┘
                                    │
                       ┌────────────▼────────────┐
                       │       runner.py         │   (orchestrate)
                       └────────────┬────────────┘
                                    │
            ┌───────────────┬───────┴───────┬───────────────┐
            ▼               ▼               ▼               ▼
      ┌──────────┐   ┌──────────┐    ┌──────────┐    ┌──────────┐
      │ checks/  │   │ checks/  │    │ checks/  │    │ checks/  │
      │ environ- │   │ depen-   │    │ work-    │    │ ports +  │
      │ ment.py  │   │ dencies  │    │ space +  │    │ perms    │
      │          │   │          │    │ artifacts│    │          │
      └────┬─────┘   └────┬─────┘    └────┬─────┘    └────┬─────┘
           │              │               │               │
           └──────────────┴───────┬───────┴───────────────┘
                                  │
                       ┌──────────▼──────────┐
                       │   DoctorReport      │
                       │  (data, immutable)  │
                       └──────────┬──────────┘
                                  │
                  ┌───────────────┼───────────────┐
                  ▼               ▼               ▼
            ┌──────────┐   ┌──────────┐    ┌──────────┐
            │ report.py│   │ logging  │    │  fix.py  │
            │ (human + │   │  .py     │    │ (apply   │
            │  json)   │   │ (JSONL)  │    │  safe)   │
            └──────────┘   └──────────┘    └──────────┘
```

The four check categories run in fixed order so the human report
reads top-to-bottom in the same order each run. Every check returns
a pure-data `CheckResult` (name, category, severity, summary, hint,
auto-fixable flag, timing). The runner aggregates them into a
`DoctorReport`; the renderer turns that into either a human report
on stdout or JSON for CI.

### Diagnostics flow

```
                     ┌────────────────────────┐
                     │   $ cortex-doctor      │
                     │   [flags...]           │
                     └───────────┬────────────┘
                                 ▼
                     ┌────────────────────────┐
                     │   parse args →         │
                     │   RunOptions           │
                     └───────────┬────────────┘
                                 ▼
                     ┌────────────────────────┐
                     │ open_event_log()       │
                     │  (file | stderr | nop) │
                     └───────────┬────────────┘
                                 ▼
                       emit "run_start"
                                 │
                                 ▼
              ┌──────────────────────────────────────┐
              │  for module in all_check_modules():  │
              │     for fn in module.checks():       │
              │         result = fn()                │
              │         (catch exceptions → ERROR)   │
              │         mark auto_fixable if known   │
              │         emit "check_complete"        │
              │         append to results            │
              └──────────────────┬───────────────────┘
                                 ▼
                  ┌──────────────────────────┐
                  │  --fix was passed?       │
                  └────────┬─────────────┬───┘
                       yes │             │ no
                           ▼             │
              ┌──────────────────────┐   │
              │ for r in results:    │   │
              │   if auto_fixable    │   │
              │      and WARN/ERROR: │   │
              │     fix = apply_fix  │   │
              │     emit fix_complete│   │
              │     append to fixes  │   │
              └──────────┬───────────┘   │
                         │               │
                         └───────┬───────┘
                                 ▼
                         emit "run_complete"
                                 ▼
                   ┌───────────────────────────┐
                   │  build DoctorReport       │
                   │   .status = ready |       │
                   │             degraded |    │
                   │             blocked       │
                   └─────────────┬─────────────┘
                                 ▼
                  ┌──────────────┴──────────────┐
                  ▼                             ▼
        ┌──────────────────┐         ┌──────────────────┐
        │ render_human()   │   or    │  render_json()   │
        │ → stdout         │         │  → stdout        │
        └──────────────────┘         └──────────────────┘
                                 │
                                 ▼
                       exit code: 0 | 1 | 2
```

Note: `--fix` does **not** re-run the checks after applying fixes.
The report you see still reflects the pre-fix state — re-run
`cortex-doctor` (no flags) to confirm green.

### Usage

```bash
# Primary entrypoint
cortex-doctor                           # human report (only non-OK rows)
cortex-doctor -v                        # include OK + INFO rows
cortex-doctor --diagnose                # deeper checks (DB row counts, bundle listing)
cortex-doctor --fix                     # apply safe auto-fixes
cortex-doctor --json                    # machine-readable
cortex-doctor --json --strict           # CI-friendly (any WARN → exit 1)
cortex-doctor --log-file /tmp/doc.jsonl # append a JSONL event log
cortex-doctor --no-color                # disable ANSI (also honors $NO_COLOR)

# Bootstrap wrappers (handy if Python isn't on PATH yet)
./scripts/bootstrap.sh                  # POSIX
.\scripts\bootstrap.ps1                 # Windows PowerShell

# Programmatic access (e.g. from a /healthz endpoint)
python -c 'from cortex_doctor import run, RunOptions; \
           r = run(RunOptions()); print(r.status, r.is_ready)'
```

### Flag reference

| Flag | Effect |
|---|---|
| `-v, --verbose` | Show OK and INFO rows (default hides them) |
| `--diagnose` | Slower, deeper checks: DB row counts, bundle inventory |
| `--fix` | Apply safe auto-fixes (mkdir + empty-DB init) |
| `--json` | Emit `DoctorReport.to_dict()` JSON instead of human report |
| `--log-file PATH` | Append JSONL events to PATH |
| `--log-format json` | Mirror events to stderr while stdout carries the human report |
| `--no-color` | Disable ANSI (also honors `$NO_COLOR`) |
| `--strict` | `degraded → exit 1`. For CI gates. |

### Environment variables

| Var | Purpose |
|---|---|
| `CORTEX_WORKSPACE` | Workspace root (default `./workspace`) |
| `PORT` | Web port to probe for availability (default `8000`) |
| `NO_COLOR` | Disable ANSI output ([no-color.org](https://no-color.org/)) |
| `CORTEX_DOCTOR_FORCE_COLOR` | Force ANSI on even when stdout isn't a TTY |

### Exit codes

| Code | Meaning |
|---|---|
| `0` | `ready` or `degraded` (or `degraded` without `--strict`) |
| `1` | `blocked` (one or more ERROR rows), or `--strict` with any WARN |
| `2` | Internal error in the runner itself (rare; reported on stderr) |

### Severity legend

| Glyph | Severity | Meaning |
|---|---|---|
| `[ok]` | `OK` | check passed |
| `[ ?]` | `INFO` | informational only (e.g. "Apple Silicon detected") |
| `[ !]` | `WARN` | non-critical issue (e.g. optional package missing) |
| `[XX]` | `ERROR` | blocking — required component absent or broken |

### Auto-fixes

`--fix` applies only the following write operations, all of which
are idempotent and refuse to overwrite anything:

| Check | Fix |
|---|---|
| `workspace-root` | `mkdir -p $CORTEX_WORKSPACE` |
| `workspace-dir:sources` | `mkdir -p $CORTEX_WORKSPACE/sources` |
| `workspace-dir:parsed` | `mkdir -p $CORTEX_WORKSPACE/parsed` |
| `workspace-dir:bundles` | `mkdir -p $CORTEX_WORKSPACE/bundles` |
| `workspace-dir:artifacts` | `mkdir -p $CORTEX_WORKSPACE/artifacts` |
| `audit-db-present` | Create empty `audit.sqlite` with seed schema (refuses if file already exists) |

Everything else (installing pip packages, modifying system config,
opening firewall ports) is **never** automatic — the report just
suggests it.

### Structured event log (JSONL)

When `--log-file PATH` is set, every interesting moment in the run
emits one JSON object on its own line in `PATH`. When
`--log-format json` is set, the same events also go to stderr while
the human report stays on stdout.

Event kinds and their fields:

```jsonc
// One per run, emitted first
{"ts":"2026-05-19T14:00:00+00:00","event":"run_start",
 "hostname":"...","args":["--fix"]}

// One per check
{"ts":"...","event":"check_complete",
 "name":"python-version","category":"environment",
 "severity":"ok","summary":"Python 3.12.1 (CPython)",
 "elapsed_ms":1}

// One per auto-fix applied (only if --fix)
{"ts":"...","event":"fix_complete",
 "name":"workspace-root","applied":true,
 "summary":"created workspace at /path/to/ws","elapsed_ms":0}

// One per run, emitted last
{"ts":"...","event":"run_complete","status":"degraded",
 "counts":{"ok":25,"info":2,"warn":1,"error":0},
 "duration_ms":574}
```

Pipe it through `jq` for ops dashboards, archive for compliance,
or surface in your existing logging pipeline.

### What each check looks for

**Environment** — `cortex_doctor/checks/environment.py`
- `os` — Linux / macOS / Windows / WSL detection
- `architecture` — x86_64, arm64, etc. (informational)
- `python-version` — Python ≥ 3.11 (ERROR if older)
- `python-executable` — path of the running interpreter (informational; helps debug pip/python mismatch)

**Dependencies** — `cortex_doctor/checks/dependencies.py`
- Required Python packages: `fastapi`, `pydantic`, `uvicorn`, `yaml`, `sqlite3` (ERROR if missing)
- Optional Python packages: `pypdf`, `docx` (WARN if missing)
- External tools: `node`, `npm` (WARN), `git` (INFO)

**Workspace** — `cortex_doctor/checks/workspace.py`
- `workspace-root` — directory exists (ERROR if missing, auto-fixable)
- `workspace-dir:*` — `sources`, `parsed`, `bundles`, `artifacts` subdirs (WARN if missing, auto-fixable)
- `workspace-writable` — write probe (ERROR if read-only)
- `repo-file:*` — `corpus/ontology/cortex.yaml`, `corpus/aliases.yaml` (ERROR if missing or empty)

**Artifacts** — `cortex_doctor/checks/artifacts.py`
- `audit-db-present` — `audit.sqlite` exists (WARN if missing, auto-fixable)
- `audit-db-integrity` — `PRAGMA integrity_check`; in `--diagnose` adds `audit_log` row count (ERROR on corruption)
- `bundles-dir` — at least one built bundle (WARN if empty); `--diagnose` lists each

**Permissions** — `cortex_doctor/checks/permissions.py`
- `tmp-writable` — probe `tempfile.NamedTemporaryFile` (WARN if read-only)
- `cwd-readable` — `os.access(cwd, R_OK)` (ERROR if not)

**Ports** — `cortex_doctor/checks/ports.py`
- `web-port` — bind probe on `$PORT` (default 8000); WARN if in use, ERROR if out of range, WARN on privileged ports without root

### Programmatic API

The doctor is importable. The web backend can expose a `/healthz`
endpoint that reuses the runner without subprocess overhead:

```python
from cortex_doctor import run, RunOptions, Severity

def healthz():
    report = run(RunOptions())
    return {
        "status": report.status,           # ready | degraded | blocked
        "ready": report.is_ready,          # bool
        "counts": report.counts(),         # severity histogram
        "errors": [
            r.to_dict() for r in report.results
            if r.severity == Severity.ERROR
        ],
    }
```

## RunPod reindex (large corpora)

For corpora that need real bandwidth and compute — fetching the
full Palo Alto Networks docs (~150 documents / 1.6 GB / ~60k chunks)
via [cortex-docs-sync-v3](https://github.com/n0081183/cortex-docs-sync-v3),
parsing, and packaging — a remote pod is materially faster than a
laptop on residential WiFi. The flow is SSH-driven, no RunPod API
key required (any pod with SSH works).

### Pipeline

```
local (dev box)              pod (RunPod RTX 4090/5090)
────────────────             ──────────────────────────
make runpod-build
   │
   ├─[1]─ ssh probe ─────────────────► hostname check
   │
   ├─[2]─ rsync repo ─────────────────► /workspace/cortex-presales/
   │
   ├─[3]─ remote_bootstrap.sh ─────────► apt install python3.12 + uv
   │                                     uv sync --all-extras
   │                                     pip install torch (cu124) +
   │                                       sentence-transformers IF GPU
   │                                     git clone cortex-docs-sync-v3
   │
   ├─[4]─ remote_build.sh ─────────────► cortex-docs-sync-v3 → ./out
   │                                     cortex sync sources add
   │                                     cortex sync run cortex-docs
   │                                     symlink → $HOME/build_out/
   │                                                latest.tar.gz
   │
   ├─[5]─ rsync ◄────────────────────── ./incoming/bundle.tar.gz
   │                                    ./incoming/bundle.meta.json
   │     (SHA verified by orchestrator)
   │
   ├─[6]─ cortex sync import (--expect-sha)
   │
   ├─[7]─ cortex sync switch <bundle_id>
   │
   └─[8]─ cortex-doctor --diagnose
```

### Usage

```bash
export RUNPOD_HOST=root@1.2.3.4         # ssh endpoint of the pod
export RUNPOD_PORT=22000                # RunPod commonly uses 22XXX
export RUNPOD_SSH_KEY=~/.ssh/runpod_id  # optional (ssh-agent default otherwise)
make runpod-build                       # one-shot end-to-end

# After completion, the local active.txt points at the new bundle.
# Restart the server to load it:
make serve
```

### Configurables

| Env var | Default | Purpose |
|---|---|---|
| `RUNPOD_HOST` | (required) | SSH host, e.g. `root@1.2.3.4` |
| `RUNPOD_PORT` | (required) | SSH port |
| `RUNPOD_SSH_KEY` | ssh-agent | Path to private key |
| `RUNPOD_REMOTE_PATH` | `/workspace/cortex-presales` | Workdir on the pod |
| `DOCS_SYNC_PROFILE` | `palo-alto-cortex` | cortex-docs-sync-v3 profile |
| `DOCS_SYNC_SKIP` | `0` | `1` to reuse an existing dump at `$DOCS_OUT` on the pod |
| `LOCAL_WORKSPACE` | `./sync_workspace` | Where to install the bundle locally |
| `SKIP_BOOTSTRAP` | `0` | `1` to skip step 3 on re-runs (deps already there) |

### Step-by-step (if `make runpod-build` fails mid-flight)

Each step is a separate command — re-run only what failed:

```bash
# Step 2 — sync repo to pod
rsync -avP --delete -e "ssh -p $RUNPOD_PORT" \
    --exclude='.venv/' --exclude='node_modules/' --exclude='.git/' \
    ./ "$RUNPOD_HOST:/workspace/cortex-presales/"

# Step 3 — bootstrap (install everything; GPU stack if pod has nvidia-smi)
ssh -p $RUNPOD_PORT $RUNPOD_HOST \
    "cd /workspace/cortex-presales && bash infra/runpod/remote_bootstrap.sh"

# Step 4 — run the heavy pipeline (docs-sync-v3 → cortex sync run)
ssh -p $RUNPOD_PORT $RUNPOD_HOST \
    "cd /workspace/cortex-presales && bash infra/runpod/remote_build.sh"

# Step 5 — pull the artifact back
rsync -avP -e "ssh -p $RUNPOD_PORT" --copy-links \
    "$RUNPOD_HOST:~/build_out/latest.tar.gz" ./incoming/bundle.tar.gz
rsync -avP -e "ssh -p $RUNPOD_PORT" \
    "$RUNPOD_HOST:~/build_out/latest.meta.json" ./incoming/bundle.meta.json

# Step 6 — import locally (SHA-verified)
EXPECTED=$(python3 -c "import json; print(json.load(open('./incoming/bundle.meta.json'))['sha256'])")
uv run python -m cortex_sync.cli --workspace ./sync_workspace \
    import ./incoming/bundle.tar.gz --expect-sha "$EXPECTED"

# Step 7 — activate
BID=$(python3 -c "import json; print(json.load(open('./incoming/bundle.meta.json'))['bundle_id'])")
uv run python -m cortex_sync.cli --workspace ./sync_workspace switch "$BID"

# Step 8 — verify
make doctor ARGS=--diagnose
```

### What about real GPU embeddings?

The current pipeline uses a TF-IDF-flavored in-memory lexical index
(`cortex_indexstore.inmemory`), which is CPU-bound. The bootstrap
installs CUDA-enabled PyTorch + sentence-transformers anyway, so the
day a dense-embedding stage lands it can flip on without re-touching
the pod. Until then, GPU is mostly there for fast tokenization and
the embedding-readiness check in the manifest (`embedding_model_id`,
`embedding_model_sha`).

## License

MIT — see `LICENSE`.
