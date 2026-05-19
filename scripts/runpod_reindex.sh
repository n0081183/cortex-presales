#!/usr/bin/env bash
# runpod_reindex.sh — drive an end-to-end reindex on a RunPod pod.
#
# This is the LOCAL orchestrator. It does, in order:
#
#   1. Validate SSH connectivity to the pod.
#   2. rsync the repo to the pod (excluding bulky build artefacts and
#      the local venv).
#   3. Run infra/runpod/remote_bootstrap.sh ON the pod (installs deps,
#      detects GPU, installs CUDA torch + sentence-transformers when
#      available, clones cortex-docs-sync-v3).
#   4. Run infra/runpod/remote_build.sh ON the pod (runs docs-sync-v3,
#      registers a source, runs the full cortex-sync pipeline, ends
#      with a packaged artifact .tar.gz).
#   5. rsync the artifact + its sidecar metadata back to the local
#      machine into ./incoming/.
#   6. `cortex sync import` the artifact into the LOCAL workspace,
#      verifying the SHA256 reported by the pod.
#   7. `cortex sync switch <bundle_id>` to activate it locally.
#   8. Run `cortex-doctor --diagnose` to confirm the local install.
#
# Required env vars (or args):
#   RUNPOD_HOST    SSH host of the pod, e.g. root@123.45.67.89
#   RUNPOD_PORT    SSH port (RunPod commonly uses 22XXX)
#
# Optional env vars:
#   RUNPOD_SSH_KEY      path to private key (default: ssh-agent default)
#   RUNPOD_REMOTE_PATH  workdir on pod (default: /workspace/cortex-presales)
#   DOCS_SYNC_PROFILE   docs-sync-v3 profile (default: palo-alto-cortex)
#   DOCS_SYNC_SKIP      "1" to skip docs-sync-v3 (use existing dump)
#   LOCAL_WORKSPACE     local sync workspace (default: ./sync_workspace)
#   SKIP_BOOTSTRAP      "1" to skip the remote bootstrap step (re-runs).
#
# Usage:
#   export RUNPOD_HOST=root@1.2.3.4
#   export RUNPOD_PORT=22000
#   make runpod-build                      # or ./scripts/runpod_reindex.sh
#
# Idempotent. Safe to re-run from any failed stage.

set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

# ─── Inputs ───────────────────────────────────────────────────────

: "${RUNPOD_HOST:?Set RUNPOD_HOST=user@host (e.g. root@1.2.3.4)}"
: "${RUNPOD_PORT:?Set RUNPOD_PORT (RunPod commonly uses 22XXX)}"

RUNPOD_SSH_KEY="${RUNPOD_SSH_KEY:-}"
RUNPOD_REMOTE_PATH="${RUNPOD_REMOTE_PATH:-/workspace/cortex-presales}"
DOCS_SYNC_PROFILE="${DOCS_SYNC_PROFILE:-palo-alto-cortex}"
DOCS_SYNC_SKIP="${DOCS_SYNC_SKIP:-0}"
LOCAL_WORKSPACE="${LOCAL_WORKSPACE:-./sync_workspace}"
SKIP_BOOTSTRAP="${SKIP_BOOTSTRAP:-0}"

SSH_OPTS=(-p "$RUNPOD_PORT" \
          -o StrictHostKeyChecking=accept-new \
          -o ServerAliveInterval=30)
RSYNC_SSH="ssh -p $RUNPOD_PORT -o StrictHostKeyChecking=accept-new"
if [ -n "$RUNPOD_SSH_KEY" ]; then
  SSH_OPTS+=( -i "$RUNPOD_SSH_KEY" )
  RSYNC_SSH="$RSYNC_SSH -i $RUNPOD_SSH_KEY"
fi

INCOMING_DIR="./incoming"
mkdir -p "$INCOMING_DIR"

# ─── 1. Probe SSH ────────────────────────────────────────────────

echo "==> 1/8 testing SSH: $RUNPOD_HOST:$RUNPOD_PORT"
if ! ssh "${SSH_OPTS[@]}" "$RUNPOD_HOST" "echo 'ssh ok: '\$(hostname)"; then
  echo "ERROR: cannot reach $RUNPOD_HOST on port $RUNPOD_PORT."
  echo "       Check RUNPOD_HOST / RUNPOD_PORT / RUNPOD_SSH_KEY."
  exit 1
fi

# ─── 2. rsync repo → pod ─────────────────────────────────────────

echo "==> 2/8 rsyncing repo to pod: $RUNPOD_REMOTE_PATH"
# Ensure target dir exists on the pod (--mkpath isn't portable).
ssh "${SSH_OPTS[@]}" "$RUNPOD_HOST" "mkdir -p '$RUNPOD_REMOTE_PATH'"

rsync -avP --delete \
    --exclude='.venv/' \
    --exclude='node_modules/' \
    --exclude='__pycache__/' \
    --exclude='*.pyc' \
    --exclude='.pytest_cache/' \
    --exclude='*.egg-info/' \
    --exclude='dist/' \
    --exclude='.vite/' \
    --exclude='packages/web/frontend/dist/' \
    --exclude='incoming/' \
    --exclude='sync_workspace/' \
    --exclude='.git/' \
    -e "$RSYNC_SSH" \
    ./ "$RUNPOD_HOST:$RUNPOD_REMOTE_PATH/" \
  | tail -5

# ─── 3. Bootstrap on the pod ─────────────────────────────────────

if [ "$SKIP_BOOTSTRAP" = "1" ]; then
  echo "==> 3/8 skipping remote bootstrap (SKIP_BOOTSTRAP=1)"
else
  echo "==> 3/8 running remote bootstrap (installs uv + deps + GPU stack)"
  ssh "${SSH_OPTS[@]}" "$RUNPOD_HOST" \
      "cd '$RUNPOD_REMOTE_PATH' && bash infra/runpod/remote_bootstrap.sh"
fi

# ─── 4. Build on the pod ─────────────────────────────────────────

echo "==> 4/8 running remote build (docs-sync-v3 → cortex sync run)"
echo "    this is the slow step — sit back."
ssh "${SSH_OPTS[@]}" "$RUNPOD_HOST" \
    "cd '$RUNPOD_REMOTE_PATH' && \
     DOCS_SYNC_PROFILE='$DOCS_SYNC_PROFILE' \
     DOCS_SYNC_SKIP='$DOCS_SYNC_SKIP' \
     bash infra/runpod/remote_build.sh"

# ─── 5. Pull the artifact + sidecar back ─────────────────────────

echo "==> 5/8 rsyncing artifact back to ./incoming/"
# remote_build.sh symlinks the latest artifact at $HOME/build_out/latest.tar.gz
# and writes $HOME/build_out/latest.meta.json beside it.
REMOTE_HOME=$(ssh "${SSH_OPTS[@]}" "$RUNPOD_HOST" 'echo $HOME')
rsync -avP -e "$RSYNC_SSH" --copy-links \
    "$RUNPOD_HOST:$REMOTE_HOME/build_out/latest.tar.gz" \
    "$INCOMING_DIR/bundle.tar.gz"
rsync -avP -e "$RSYNC_SSH" \
    "$RUNPOD_HOST:$REMOTE_HOME/build_out/latest.meta.json" \
    "$INCOMING_DIR/bundle.meta.json"

EXPECTED_SHA=$(python3 -c \
    "import json; print(json.load(open('$INCOMING_DIR/bundle.meta.json'))['sha256'])")
BUNDLE_ID=$(python3 -c \
    "import json; print(json.load(open('$INCOMING_DIR/bundle.meta.json'))['bundle_id'])")

echo "    bundle_id:     $BUNDLE_ID"
echo "    expected_sha:  $EXPECTED_SHA"

# ─── 6. Import locally (SHA-verified) ────────────────────────────

echo "==> 6/8 cortex sync import (SHA-verified)"
mkdir -p "$LOCAL_WORKSPACE"

# Doctor + sync are installable; prefer 'uv run' but tolerate missing uv.
if command -v uv >/dev/null 2>&1; then
  RUN="uv run python -m cortex_sync.cli"
else
  RUN="python3 -m cortex_sync.cli"
fi

$RUN --workspace "$LOCAL_WORKSPACE" \
     import "$INCOMING_DIR/bundle.tar.gz" \
     --expect-sha "$EXPECTED_SHA"

# ─── 7. Activate locally ─────────────────────────────────────────

echo "==> 7/8 cortex sync switch $BUNDLE_ID"
$RUN --workspace "$LOCAL_WORKSPACE" switch "$BUNDLE_ID"

# ─── 8. Doctor ────────────────────────────────────────────────────

echo "==> 8/8 cortex-doctor --diagnose"
PYTHONPATH="$(pwd)/packages/doctor/src${PYTHONPATH:+:$PYTHONPATH}" \
    CORTEX_WORKSPACE="$LOCAL_WORKSPACE" \
    ${RUN%-m cortex_sync.cli} -m cortex_doctor --diagnose 2>&1 | tail -20 || true

echo ""
echo "==> runpod_reindex: done."
echo "    Active bundle: $BUNDLE_ID"
echo "    Restart 'make serve' to load it."
