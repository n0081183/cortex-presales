# Changelog

## [Unreleased]

### Production-readiness audit (post-Wave-R)
- **Test collection fix**: pytest switched to `--import-mode=importlib`;
  colliding `__init__.py` files removed from `tests/` and
  `packages/*/tests/`. Root `pytest` now collects all packages.
- **Workspace completeness**: `cortex-sync` and `cortex-web` added
  as uv workspace members and sources. `uv sync` resolves the full
  graph from a fresh clone.
- **Release wrappers**: `make serve` and `infra/docker/Dockerfile`
  boot the canonical `cortex_web.server` (was the legacy
  `cortex_api.main`). Dockerfile is now multi-stage with a Vite SPA
  build; `compose.yml` requires `CORTEX_WEB_TOKEN`.
- **Network gate enforcement**: new
  `cortex_observability.network_gate` with `GatedTransport`,
  `online_window()`, `OfflineModeViolation`. Middleware in
  `cortex_web.api.build_app` opens the window only for
  `/api/generate` and `/sync/*`. `tests/integration/test_offline_mode.py`
  un-skipped with three real assertions.
- **Bundle compatibility defense-in-depth**:
  `cortex_sync.factory._build_engine` revalidates
  `IndexBundleManifest.is_compatible()` at engine activation in
  addition to the packager's import-time check.
- **Security headers**: `X-Content-Type-Options`, `X-Frame-Options`,
  `Referrer-Policy`, and a restrictive `Content-Security-Policy` are
  set on every response. CORS dev mode opt-in via `--cors-dev`
  (default off).
- **CI gates**: workflow split into Python and Frontend jobs.
  Frontend now runs `tsc --noEmit`, `vitest`, production build, and
  the OpenAPI types drift guard. Python adds `OpenAPI drift guard`
  and a strict `cortex-doctor` preflight. Coverage target corrected
  to `--cov=apps --cov=packages`.
- **CLI doctor**: `cortex doctor` (typer) forwards to the
  `cortex-doctor` package.
- **Docs**: README "Production" section added with required env
  vars, hardening defaults, deployment shapes. "What it does"
  table fixed (`generate` is offline / template-based).
  `INVENTORY.md` rewritten to match shipped state.

### Startup, bootstrap & diagnostics
- New `cortex-doctor` package and console entrypoint
  (`packages/doctor/`, also `python -m cortex_doctor` and
  `make doctor`).
- Six check categories (environment, dependencies, workspace,
  artifacts, permissions, ports) with severity-graded results
  (OK / INFO / WARN / ERROR) and a final status of ready /
  degraded / blocked.
- Auto-fix for the safe set: workspace tree creation, audit DB
  seeding. Pip installs, system config, firewall changes are
  reported but never automated.
- Two output modes (human + `--json`), structured JSONL event log
  via `--log-file`, `--diagnose` for deeper integrity checks,
  `--strict` for CI gates.
- Cross-platform bootstrap wrappers: POSIX (`scripts/bootstrap.sh`)
  and Windows PowerShell (`scripts/bootstrap.ps1`); legacy
  `scripts/doctor.py` reduced to a thin compat shim.
- Zero runtime dependencies — the doctor uses only the Python
  stdlib so it can run *before* `pip install` succeeds.

### Phase 2 — Backend foundation and data contracts
- Pydantic IRs in `packages/ir/`: types, ontology, aliases, documents, parsed,
  chunk, bundle, analysis, export, session, sync.
- SQLite persistence (`packages/audit/`, `packages/corpus/`): state, audit, manifest.
- FastAPI skeleton with `/health`, `/config`, `/products`, `/sessions`, `/export`.
- structlog with request_id contextvar, network gate middleware (consumer hook deferred).
- PL/EN i18n loader and locales.

### Phase 1 — Architecture and scaffold
- Repository scaffold with workspace layout, ADRs, CI, pre-commit, Makefile.
- Knowledge artifacts: ontology, aliases, rules, gold seed.

[Unreleased]: https://github.com/your-org/cortex-presales
