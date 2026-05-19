#!/usr/bin/env bash
# remote_build.sh — runs ON the RunPod pod, AFTER remote_bootstrap.sh.
#
# Builds an index bundle end-to-end using the local-adapter on the
# pod (the pod IS the heavy compute now). The flow:
#
#   1. (Optional) Run cortex-docs-sync-v3 to fetch docs from
#      docs.paloaltonetworks.com. Produces a directory of YAML +
#      content files at $DOCS_OUT.
#   2. Register a source of kind cortex_docs_sync_v3 in the pod's
#      sync_workspace, pointing at the offline_root from step 1.
#      (If step 1 was skipped, you provided your own dump.)
#   3. `cortex sync run <source>` — fetch (no-op for offline_root) +
#      parse + diff + build + package.
#   4. The packaged artifact tarball lives at
#      sync_workspace/artifacts/<artifact_id>.tar.gz on the pod —
#      the orchestrator on the local side rsyncs it back.
#
# Env vars (all optional unless noted):
#   DOCS_SYNC_PROFILE     profile name for cortex-docs-sync-v3
#                         (default: palo-alto-cortex)
#   DOCS_SYNC_SKIP        "1" to skip running cortex-docs-sync-v3
#                         (you've placed a dump at $DOCS_OUT yourself).
#   DOCS_OUT              where cortex-docs-sync-v3 writes its dump.
#                         Default: $HOME/cortex-docs-out
#   SOURCE_ID             id to register in the ledger. Default: cortex-docs.
#   POD_WORKSPACE         sync_workspace path on the pod.
#                         Default: $HOME/sync_workspace
#   ARTIFACT_OUT          where to symlink the latest artifact for
#                         easy rsync. Default: $HOME/build_out/latest.tar.gz.

set -euo pipefail

cd "$(dirname "$0")/.."   # repo root on the pod
REPO="$(pwd)"

DOCS_SYNC_PROFILE="${DOCS_SYNC_PROFILE:-palo-alto-cortex}"
DOCS_OUT="${DOCS_OUT:-$HOME/cortex-docs-out}"
SOURCE_ID="${SOURCE_ID:-cortex-docs}"
POD_WORKSPACE="${POD_WORKSPACE:-$HOME/sync_workspace}"
ARTIFACT_OUT="${ARTIFACT_OUT:-$HOME/build_out/latest.tar.gz}"

export PATH="$HOME/.local/bin:$PATH"

echo "==> remote_build: starting"
echo "    repo=$REPO"
echo "    pod_workspace=$POD_WORKSPACE"
echo "    docs_out=$DOCS_OUT"
echo "    source_id=$SOURCE_ID"

# ─── 1. Fetch docs ────────────────────────────────────────────────

if [ "${DOCS_SYNC_SKIP:-0}" = "1" ]; then
  echo "==> step 1: skipping cortex-docs-sync-v3 (DOCS_SYNC_SKIP=1)"
  if [ ! -d "$DOCS_OUT" ]; then
    echo "    ERROR: DOCS_SYNC_SKIP=1 but $DOCS_OUT does not exist."
    echo "    Provide a docs dump there before re-running."
    exit 2
  fi
else
  DOCS_SYNC_DIR="$HOME/cortex-docs-sync-v3"
  if [ ! -d "$DOCS_SYNC_DIR" ]; then
    echo "    ERROR: $DOCS_SYNC_DIR missing — re-run remote_bootstrap.sh."
    exit 2
  fi
  mkdir -p "$DOCS_OUT"
  echo "==> step 1: running cortex-docs-sync-v3 → $DOCS_OUT"
  echo "    profile=$DOCS_SYNC_PROFILE"
  # The exact invocation depends on the docs-sync-v3 CLI shape.
  # Adjust the next line to match the actual binary if needed.
  if [ -x "$DOCS_SYNC_DIR/bin/cortex-docs-sync" ]; then
    BIN="$DOCS_SYNC_DIR/bin/cortex-docs-sync"
  elif [ -f "$DOCS_SYNC_DIR/pyproject.toml" ]; then
    # Python project: install + run via uv.
    (cd "$DOCS_SYNC_DIR" && uv sync --all-extras 2>&1 | tail -5)
    BIN="uv run --project $DOCS_SYNC_DIR cortex-docs-sync"
  else
    echo "    ERROR: cannot find a cortex-docs-sync entry point in $DOCS_SYNC_DIR"
    exit 2
  fi
  $BIN --profile "$DOCS_SYNC_PROFILE" --output "$DOCS_OUT"
fi

# Sanity check: docs-sync-v3 must produce sync_output.yaml at the root.
if [ ! -f "$DOCS_OUT/sync_output.yaml" ]; then
  echo "    WARNING: $DOCS_OUT/sync_output.yaml not found — the"
  echo "    CortexDocsSyncFetcher expects this. If your dump uses a"
  echo "    different layout, you'll need a small adapter step."
fi

# ─── 2. Register source ───────────────────────────────────────────

echo "==> step 2: registering source '$SOURCE_ID' in $POD_WORKSPACE"
mkdir -p "$POD_WORKSPACE"
uv run python -m cortex_sync.cli \
    --workspace "$POD_WORKSPACE" \
    sources add \
    --id "$SOURCE_ID" \
    --label "Palo Alto Cortex docs (via docs-sync-v3)" \
    --base-url "https://docs.paloaltonetworks.com" \
    --kind cortex_docs_sync_v3 \
    --profile "$DOCS_SYNC_PROFILE" \
    --offline-root "$DOCS_OUT" \
  2>&1 | tail -3 || \
  echo "    (source '$SOURCE_ID' already registered — continuing)"

# ─── 3. Run the full pipeline ─────────────────────────────────────

echo "==> step 3: cortex sync run $SOURCE_ID (fetch → parse → build → package)"
echo "    this is the slow step — expect minutes for ~60k chunks"
RUN_OUTPUT=$(uv run python -m cortex_sync.cli \
    --workspace "$POD_WORKSPACE" \
    run "$SOURCE_ID")
echo "$RUN_OUTPUT"

# Extract the artifact path from the JSON output.
ARTIFACT_PATH=$(echo "$RUN_OUTPUT" | python3 -c \
    "import json,sys; print(json.load(sys.stdin)['artifact_path'])")
BUNDLE_ID=$(echo "$RUN_OUTPUT" | python3 -c \
    "import json,sys; print(json.load(sys.stdin)['bundle_id'])")

if [ ! -f "$ARTIFACT_PATH" ]; then
  echo "    ERROR: expected artifact at $ARTIFACT_PATH — not found."
  exit 3
fi

# ─── 4. Symlink for easy rsync ────────────────────────────────────

mkdir -p "$(dirname "$ARTIFACT_OUT")"
ln -sf "$ARTIFACT_PATH" "$ARTIFACT_OUT"

# Write a sidecar with metadata.
cat > "$(dirname "$ARTIFACT_OUT")/latest.meta.json" <<JSON
{
  "bundle_id":     "$BUNDLE_ID",
  "artifact_path": "$ARTIFACT_PATH",
  "artifact_size": $(stat -c %s "$ARTIFACT_PATH" 2>/dev/null || \
                     stat -f %z "$ARTIFACT_PATH"),
  "sha256":        "$(sha256sum "$ARTIFACT_PATH" | awk '{print $1}')",
  "built_at":      "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
  "host":          "$(hostname)"
}
JSON

echo "==> remote_build: done."
echo "    bundle_id=$BUNDLE_ID"
echo "    artifact:   $ARTIFACT_OUT  (→ $ARTIFACT_PATH)"
echo "    metadata:   $(dirname "$ARTIFACT_OUT")/latest.meta.json"
echo ""
echo "    Rsync back with:"
echo "      rsync -avP runpod:$ARTIFACT_OUT ./incoming.tar.gz"
echo "      rsync -avP runpod:$(dirname "$ARTIFACT_OUT")/latest.meta.json ./incoming.meta.json"
