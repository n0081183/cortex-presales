"""Entry point for `make eval-gold`. Delegates to eval.runner.

Usage:
  python eval/runners/run_gold.py [--smoke] [--no-csv] [--verbose]

This wrapper exists so the Makefile target `eval-gold` and direct
script invocation both work without requiring the caller to run
`python -m eval.runner` from the repo root.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Direct script invocation places this file's parent (eval/runners/)
# on sys.path, not the repo root. Prepend the repo root so `eval` is
# importable as a top-level package.
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from eval.runner import main  # noqa: E402


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
