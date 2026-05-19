#!/usr/bin/env bash
# remote_bootstrap.sh — runs ON the RunPod pod.
#
# Brings a bare pod up to "ready to build a bundle":
#   * detect GPU (nvidia-smi); report driver + CUDA version.
#   * install system deps (python3.12, build tools, git, curl).
#   * install uv (no network deps for python).
#   * uv sync the workspace (editable installs).
#   * install CUDA-enabled torch + sentence-transformers IF a GPU is
#     present (used by the future embedding stage; harmless to have
#     installed today).
#   * clone or update cortex-docs-sync-v3 (the upstream fetcher).
#   * write a small machine-readable status file the orchestrator can
#     curl back if needed.
#
# Idempotent. Safe to re-run.

set -euo pipefail

cd "$(dirname "$0")/.."   # repo root on the pod (rsynced from local)
REPO="$(pwd)"

echo "==> remote_bootstrap: repo=$REPO host=$(hostname)"

# ─── GPU detection ────────────────────────────────────────────────

if command -v nvidia-smi >/dev/null 2>&1; then
  echo "==> GPU detected:"
  nvidia-smi --query-gpu=name,driver_version,memory.total \
             --format=csv,noheader
  HAS_GPU=1
else
  echo "==> No GPU detected (nvidia-smi missing). Continuing on CPU."
  HAS_GPU=0
fi

# ─── System packages ──────────────────────────────────────────────

echo "==> apt: installing baseline tools"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends \
    python3.12 python3.12-venv python3-pip \
    git curl ca-certificates build-essential \
    >/dev/null

# ─── uv ───────────────────────────────────────────────────────────

if ! command -v uv >/dev/null 2>&1; then
  echo "==> installing uv"
  curl -LsSf https://astral.sh/uv/install.sh | sh
  # Make uv visible in this shell + future ones.
  export PATH="$HOME/.local/bin:$PATH"
  echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
fi
echo "==> uv $(uv --version 2>/dev/null || echo 'NOT FOUND')"

# ─── Workspace sync ───────────────────────────────────────────────

echo "==> uv sync --all-extras"
uv sync --all-extras

# Catch the same "Checked in 0.05ms" issue we hit locally: when uv
# resolves but installs nothing, force editable installs of every
# workspace member.
if ! uv run python -c "import fastapi" 2>/dev/null; then
  echo "==> remote_bootstrap: forcing editable installs of workspace"
  uv pip install \
    -e packages/ir -e packages/observability -e packages/audit \
    -e packages/corpus -e packages/pipeline -e packages/intake \
    -e packages/indexstore -e packages/generate -e packages/sync \
    -e packages/web/backend -e packages/doctor \
    -e apps/api -e apps/cli
fi

# ─── GPU-only extras ──────────────────────────────────────────────

if [ "$HAS_GPU" = "1" ]; then
  echo "==> installing CUDA-enabled torch + sentence-transformers"
  # cu124 wheels — RTX 40xx/50xx work fine. RunPod images usually
  # ship CUDA 12.x drivers. If your pod has a different CUDA, change
  # the index URL: cu118 / cu121 / cu124.
  uv pip install \
      --index-url https://download.pytorch.org/whl/cu124 \
      torch || \
    echo "    (torch CUDA install failed — embeddings stage will fall back to CPU)"
  uv pip install sentence-transformers || \
    echo "    (sentence-transformers install failed — embeddings stage off)"
fi

# ─── cortex-docs-sync-v3 ─────────────────────────────────────────

DOCS_SYNC_DIR="$HOME/cortex-docs-sync-v3"
if [ ! -d "$DOCS_SYNC_DIR" ]; then
  echo "==> cloning cortex-docs-sync-v3 → $DOCS_SYNC_DIR"
  git clone --depth 1 https://github.com/n0081183/cortex-docs-sync-v3 \
      "$DOCS_SYNC_DIR" || \
    echo "    (clone failed — set DOCS_SYNC_SKIP=1 if you'll provide an offline dump)"
fi
if [ -d "$DOCS_SYNC_DIR" ]; then
  echo "==> updating cortex-docs-sync-v3"
  (cd "$DOCS_SYNC_DIR" && git pull --ff-only 2>/dev/null || true)
fi

# ─── Status file ──────────────────────────────────────────────────

cat > /tmp/cortex_pod_status.json <<JSON
{
  "host": "$(hostname)",
  "has_gpu": ${HAS_GPU},
  "repo": "${REPO}",
  "uv_version": "$(uv --version 2>/dev/null || echo unknown)",
  "python_version": "$(python3 --version 2>&1)",
  "docs_sync_present": $( [ -d "$DOCS_SYNC_DIR" ] && echo true || echo false )
}
JSON

echo "==> remote_bootstrap: done"
cat /tmp/cortex_pod_status.json
