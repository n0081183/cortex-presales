# Inventory

What's in the repository, current as of the production-readiness
audit. Test counts measured at audit time with `pytest` + `vitest`
in offline mode.

## Workspace packages

| Package | Path | Purpose |
|---|---|---|
| `cortex-ir` | `packages/ir/` | Pydantic IR contracts; pinned version constants. |
| `cortex-observability` | `packages/observability/` | structlog, request-id contextvar, **network gate** (`GatedTransport`, `online_window`). |
| `cortex-audit` | `packages/audit/` | `SqliteRepository` base; append-only `AuditWriter`; `AuditReader`; `SessionStore`; `SyncLog`; replay; schema SQL. |
| `cortex-corpus` | `packages/corpus/` | Ontology + alias loaders; `ManifestStore`; schema SQL. |
| `cortex-pipeline` | `packages/pipeline/` | parse → normalize → retrieve → rerank → extract_evidence → reason → calibrate. |
| `cortex-intake` | `packages/intake/` | PDF/DOCX subsystem; segment extractor; batch persistence; markdown export (compact + parity). |
| `cortex-indexstore` | `packages/indexstore/` | In-memory index + lexical cache. |
| `cortex-generate` | `packages/generate/` | Deterministic, template-based requirement drafting; orchestrator; capability resolver; post-verify. |
| `cortex-sync` | `packages/sync/` | Bundle builder, packager, factory (with **defense-in-depth compatibility check** at activation), differ, GC, RunPod scaffolding, status sub-app. |
| `cortex-web` | `packages/web/backend/` | FastAPI app with `/api/verify`, `/api/generate`, `/api/recommend`, `/api/intake/upload`, `/api/batch/*`, `/api/admin/usage`, `/api/admin/latency`, `/api/whoami`, `/api/diagnostics`. Bearer-token auth, admin gating, SSE for batch progress. |
| `cortex-doctor` | `packages/doctor/` | Startup, bootstrap & diagnostics; zero runtime deps; six check categories; safe auto-fix; JSONL event log. |
| `cortex-api` | `apps/api/` | Legacy HTMX surface (Phase-2). Kept for backward compatibility; the canonical web app is `cortex-web`. |
| `cortex-cli` | `apps/cli/` | typer entry; `cortex doctor` forwards to the doctor package. |

## Frontend

- `packages/web/frontend/` — Vite + React + TypeScript + Tailwind.
  51 vitest tests. PL/EN i18n (142 shared keys, parity). Admin
  dashboard with "By user" + "Latency" tabs.

## Tests

| Layer | Count | Run via |
|---|---|---|
| Python (root pytest) | 547 + 3 explicit integration skips | `make test` |
| `cortex-doctor` | 70 (subset of the above; isolated runs supported) | `PYTHONPATH=packages/doctor/src pytest packages/doctor/tests` |
| Frontend (vitest) | 51 | `cd packages/web/frontend && npx vitest run` |
| **Grand total** | **598** | |

## Key infrastructure files

- `pyproject.toml` — uv workspace listing all 13 members.
  `--import-mode=importlib` for pytest (post-audit fix).
- `Makefile` — `bootstrap`, `doctor` (forwards `ARGS=…`),
  `serve` (boots `cortex_web.server`), `test`, `test-cov`
  (`--cov=apps --cov=packages`), `lint`, `fmt`, `typecheck`.
- `.github/workflows/ci.yml` — two jobs:
  Python (lint + mypy + pytest + OpenAPI drift + `cortex-doctor --strict` + gitleaks)
  and Frontend (npm ci + tsc + vitest + production build + types drift).
- `infra/docker/Dockerfile` — three stages: Python deps (uv), Vite
  SPA build (Node), runtime image.
- `infra/docker/compose.yml` — requires `CORTEX_WEB_TOKEN`; mounts a
  read-only `config/`; named volume for the sync workspace.
- `scripts/bootstrap.sh`, `scripts/bootstrap.ps1` — POSIX + Windows
  preflight that runs `cortex-doctor`.

## Post-audit state

The production-readiness audit identified 6 critical, 7 medium, and
7 low defects. Patches 1–10 have been applied:

- **C1–C3** (architecture, test collection, workspace members) — done.
- **C4** (network gate enforcement) — `cortex_observability.GatedTransport`
  + middleware in `cortex_web.api`; integration tests un-skipped and
  passing.
- **C5** (CI gates) — workflow rewritten with both Python and frontend
  jobs; OpenAPI drift + doctor preflight wired in.
- **C6** (Docker SPA) — Dockerfile now multi-stage with a Vite build.
- **M1** (CLI doctor) — typer subcommand forwards to package.
- **M4** (compatibility check at activation) — `factory._build_engine`
  revalidates `IndexBundleManifest.is_compatible()`.
- **M5** (CORS lockdown) — `enable_cors_dev=False` by default;
  `--cors-dev` opt-in.
- **M6** (security headers) — middleware always on.
- **M7** (coverage target) — `--cov=apps --cov=packages` (was `--cov=cortex`).
- **M8** (integration skips) — `tests/integration/test_offline_mode.py`
  un-skipped; three real tests passing. `test_walking_skeleton.py`
  remains explicitly skipped (superseded by per-stage tests across
  the pipeline package).
- **M9** (README accuracy) — "What it does" table corrected.
- **M10** (request-log middleware unification) — pending; logging
  works through structlog + the audit-log row that records
  `endpoint`, `duration_ms`, `user_id`, `support_kind`,
  `confidence`, etc.
- **L1, L2, L4, L5** (cruft, `__init__.py`, Makefile help, testpaths)
  — done.

## Running it

```bash
unzip cortex-presales.zip
cd cortex-presales
make bootstrap                                # uv sync, pre-commit, doctor
export CORTEX_WEB_TOKEN="$(openssl rand -hex 32)"
export CORTEX_WEB_ADMINS='["shared"]'
make test                                     # 547 passing, 3 skipped
cd packages/web/frontend && npm ci && npx vitest run   # 51 passing
make serve                                    # http://127.0.0.1:8080
```

`uv.lock` is generated on the first `uv sync` (requires network).
Subsequent `uv sync --frozen` runs are offline.
