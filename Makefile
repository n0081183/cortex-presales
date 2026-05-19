SHELL := bash
.SHELLFLAGS := -eu -o pipefail -c
.DEFAULT_GOAL := help
PY := uv run python
UV := uv

.PHONY: help bootstrap sync-deps lint fmt typecheck test test-cov eval-gold serve serve-dev sync-corpus index-build doctor frontend-build seed runpod-build css clean

help:
	@awk 'BEGIN{FS=":.*##"} /^[a-zA-Z_-]+:.*?##/ {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

bootstrap:        ## One-command install (idempotent)
	bash scripts/bootstrap.sh

sync-deps:        ## uv sync from lockfile
	$(UV) sync --frozen

lint:             ## ruff lint
	$(UV) run ruff check .

fmt:              ## ruff format
	$(UV) run ruff format .

typecheck:        ## mypy strict
	$(UV) run mypy apps packages

test:             ## Tests (offline by default)
	$(UV) run pytest

test-cov:         ## Tests with coverage
	$(UV) run pytest --cov=apps --cov=packages --cov-report=term-missing

eval-gold:        ## Run gold-set regression
	$(UV) run python eval/runners/run_gold.py

serve:            ## Run the web API (production-like; loopback bind)
	@if [ ! -d packages/web/frontend/dist ]; then \
	    echo "WARNING: frontend not built — run 'make frontend-build' first."; \
	    echo "         API will run but '/' shows a dev-mode placeholder page."; \
	fi
	$(UV) run python -m cortex_web.server \
	    --workspace ./sync_workspace --host 127.0.0.1 --port 8080

serve-dev:        ## Run with console logs (dev-mode CORS opt-in)
	@if [ ! -d packages/web/frontend/dist ]; then \
	    echo "WARNING: frontend not built — run 'make frontend-build' first."; \
	fi
	CORTEX_OBSERVABILITY__LOG_FORMAT=console \
	$(UV) run python -m cortex_web.server \
	    --workspace ./sync_workspace --host 127.0.0.1 --port 8080 --cors-dev

frontend-build:   ## Build the React SPA (requires Node 20+)
	cd packages/web/frontend && npm ci && npm run build

seed:             ## Build a small starter bundle from eval/seed_fixtures/ (local, no GPU)
	@echo "==> seed: registering mock source"
	-$(UV) run python -m cortex_sync.cli \
	    --workspace ./sync_workspace \
	    sources add \
	    --id seed --label "Seed (eval fixtures)" \
	    --base-url "https://seed.local" \
	    --kind mock --fixture-root "$$(pwd)/eval/seed_fixtures" 2>/dev/null || \
	  echo "    (source 'seed' already registered — continuing)"
	@echo "==> seed: fetch → parse → build (local adapter, no GPU)"
	@out=$$($(UV) run python -m cortex_sync.cli \
	    --workspace ./sync_workspace run seed); \
	  echo "$$out"; \
	  bid=$$(echo "$$out" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['bundle_id'])"); \
	  echo "==> seed: activating bundle $$bid"; \
	  $(UV) run python -m cortex_sync.cli \
	    --workspace ./sync_workspace switch "$$bid"
	@echo "==> seed: done. Restart 'make serve' to load the active bundle."

runpod-build:     ## Reindex on a RunPod pod (set RUNPOD_HOST / RUNPOD_PORT first)
	@bash scripts/runpod_reindex.sh

sync-corpus:      ## Fetch Cortex docs (online, polite)
	$(UV) run cortex sync corpus

index-build:      ## Build local indices
	$(UV) run cortex index build

doctor:           ## Local diagnostics (cortex-doctor; use ARGS="--fix" etc.)
	PYTHONPATH="$$(pwd)/packages/doctor/src$${PYTHONPATH:+:$$PYTHONPATH}" \
	    $(UV) run python -m cortex_doctor $(ARGS)

css:              ## Tailwind build
	cd apps/web_assets && npm run build

clean:            ## Remove caches and builds
	rm -rf .pytest_cache .ruff_cache .mypy_cache .hypothesis dist build htmlcov coverage.xml .coverage
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
