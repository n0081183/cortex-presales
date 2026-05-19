#!/usr/bin/env bash
# Mac-local reindex. Phase 3+.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../../.."
uv run cortex sync corpus
uv run cortex index build
