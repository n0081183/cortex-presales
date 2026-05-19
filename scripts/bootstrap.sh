#!/usr/bin/env bash
# Idempotent one-command install. Safe to re-run.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

# ─── Prerequisites ────────────────────────────────────────────────

echo "==> bootstrap: checking prerequisites"
if ! command -v uv >/dev/null 2>&1; then
  echo "ERROR: uv not found."
  echo "       Install: https://docs.astral.sh/uv/getting-started/installation/"
  exit 1
fi

# ─── Workspace sync ───────────────────────────────────────────────

echo "==> bootstrap: syncing workspace"
uv sync --all-extras

# uv silently skips installation when a stale uv.lock marks the venv
# as current even though the venv was just (re)created. We detect this
# by checking that a key runtime package is importable.
if ! uv run python -c "import fastapi" 2>/dev/null; then
  echo "==> bootstrap: detected incomplete install — reinstalling workspace packages"
  uv pip install \
    -e packages/ir \
    -e packages/observability \
    -e packages/audit \
    -e packages/corpus \
    -e packages/pipeline \
    -e packages/intake \
    -e packages/indexstore \
    -e packages/generate \
    -e packages/sync \
    -e packages/web/backend \
    -e packages/doctor \
    -e apps/api \
    -e apps/cli
fi

# ─── Config ───────────────────────────────────────────────────────

echo "==> bootstrap: seeding config"
[ -f config/runtime.toml ] || cp config/runtime.example.toml config/runtime.toml
[ -f config/secrets.env  ] || {
  cp config/secrets.env.example config/secrets.env
  chmod 600 config/secrets.env
}

# ─── Pre-commit ───────────────────────────────────────────────────

echo "==> bootstrap: pre-commit hooks"
if uv run pre-commit --version >/dev/null 2>&1; then
  uv run pre-commit install
else
  echo "    (pre-commit not found — skipping. Run"
  echo "     'pip install pre-commit && pre-commit install' to enable.)"
fi

# ─── Frontend ─────────────────────────────────────────────────────

echo "==> bootstrap: frontend"
if command -v npm >/dev/null 2>&1; then
  (cd packages/web/frontend && npm ci --silent && npm run build)
  echo "    built → packages/web/frontend/dist/"
else
  echo "    (npm not found — UI not built. Install Node.js 20+ then:"
  echo "     make frontend-build)"
fi

# ─── Data directories ─────────────────────────────────────────────

echo "==> bootstrap: creating data directories"
mkdir -p ~/cortex-presales/{corpus/cortex_docs,index,models,exports}

# ─── Doctor ───────────────────────────────────────────────────────

echo "==> bootstrap: doctor (auto-fix)"

_DOCTOR_ARGS="--log-file /tmp/cortex-doctor-bootstrap.jsonl"
_DOCTOR_ENV="PYTHONPATH=\"$(pwd)/packages/doctor/src${PYTHONPATH:+:$PYTHONPATH}\""

if [ -d packages/doctor/src ]; then
  # Pass 1: apply safe fixes (create workspace dirs, seed audit DB).
  # Run quietly — the report reflects the pre-fix state which would
  # show BLOCKED even though fixes are being applied, which is confusing.
  eval "$_DOCTOR_ENV uv run python -m cortex_doctor --fix --no-color \
    $_DOCTOR_ARGS" > /tmp/_doctor_fix_out.txt 2>&1 || true

  # Pass 2: show the real post-fix state.
  echo ""
  eval "$_DOCTOR_ENV uv run python -m cortex_doctor --no-color" 2>&1 || true
  echo ""
else
  uv run python scripts/doctor.py || true
fi

# ─── Done ─────────────────────────────────────────────────────────

echo "==> bootstrap: done."
echo ""
echo "  Next steps:"
echo "    export CORTEX_WEB_TOKEN=\"\$(openssl rand -hex 32)\""
echo "    export CORTEX_WEB_ADMINS='[\"shared\"]'"
echo "    make serve           # http://127.0.0.1:8080"
echo ""
echo "  Repeat anytime:       make doctor"
echo "  Fix reported issues:  make doctor ARGS=--fix"
