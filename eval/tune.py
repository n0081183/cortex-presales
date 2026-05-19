"""Wave C: tune `LikelihoodParams` against the gold set.

Strategy
========

A small grid search over the 5 tunable scalars in `LikelihoodParams`.
The objective is to minimise Expected Calibration Error on the decisive
predictions, subject to keeping the pass rate at 100% on the training
split.

The gold set is split 80/20: 80% for parameter selection, 20% held out
for validation. With 45 total cases that's 36 train / 9 val.

The split is deterministic — sorted by case_id then taken as a strided
slice — so re-running the tuner is reproducible.

Defaults written back to `LikelihoodParams` come from this tuner. The
selected params are also persisted to `eval/reports/tuned_params.json`
for audit.
"""
from __future__ import annotations

import argparse
import itertools
import json
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

# Bootstrap: make `eval` importable from script context.
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from eval.case_schema import GoldCase, load_cases  # noqa: E402
from eval.runner import (  # noqa: E402
    DEFAULT_GOLD_DIR, DEFAULT_REPORTS_DIR, _expected_calibration_error,
    build_report, run_case,
)
import cortex_pipeline.stages.calibrate_bayes as bayes_mod  # noqa: E402


# ─── Train / val split ─────────────────────────────────────────────


def split_cases(
    cases: list[GoldCase], val_fraction: float = 0.20,
) -> tuple[list[GoldCase], list[GoldCase]]:
    """Deterministic 80/20 split by stride over sorted case_ids."""
    s = sorted(cases, key=lambda c: c.case_id)
    n = len(s)
    n_val = max(1, int(round(n * val_fraction)))
    stride = max(1, n // n_val)
    val_ids = {s[i].case_id for i in range(0, n, stride)}
    val_ids = set(list(val_ids)[:n_val])
    val = [c for c in s if c.case_id in val_ids]
    train = [c for c in s if c.case_id not in val_ids]
    return train, val


# ─── Evaluate one parameter set ────────────────────────────────────


def evaluate(
    cases: list[GoldCase], params: bayes_mod.LikelihoodParams,
) -> tuple[float, int, int]:
    """Run all cases under given params. Returns (ece_decisive, pass, total)."""
    # Monkey-patch DEFAULT_PARAMS for this evaluation. The Bayesian
    # calibrator reads DEFAULT_PARAMS at call time via the import in
    # calibrate.py, so this works without re-imports.
    saved = bayes_mod.DEFAULT_PARAMS
    bayes_mod.DEFAULT_PARAMS = params
    try:
        results = []
        with tempfile.TemporaryDirectory() as td:
            td_root = Path(td)
            for case in cases:
                case_tmp = td_root / case.case_id
                case_tmp.mkdir(parents=True, exist_ok=True)
                results.append(run_case(case, case_tmp))
        ece = _expected_calibration_error(results, decisive_only=True)
        passes = sum(1 for r in results if r.passed)
        return ece, passes, len(results)
    finally:
        bayes_mod.DEFAULT_PARAMS = saved


# ─── Grid ──────────────────────────────────────────────────────────


# Compact grid — keep search space tractable. Each axis spans the
# plausible range; finer search can refine around the winner.
_GRID = {
    "diag": (0.62, 0.75, 0.85),
    "alpha_rerank": (2.0, 3.0, 4.5),
    "alpha_recency": (0.4, 0.8),
    "alpha_polarity": (0.6, 1.0),
    "bias": (-0.3, 0.0, 0.3),
}


def _all_params() -> list[bayes_mod.LikelihoodParams]:
    keys = list(_GRID.keys())
    out: list[bayes_mod.LikelihoodParams] = []
    for combo in itertools.product(*(_GRID[k] for k in keys)):
        kwargs = dict(zip(keys, combo))
        out.append(bayes_mod.LikelihoodParams(**kwargs))
    return out


# ─── Main ──────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Tune LikelihoodParams against a gold set",
    )
    parser.add_argument("--gold-dir", type=Path, default=DEFAULT_GOLD_DIR,
                        help="Set to OPTIMIZE on (minimize ECE).")
    parser.add_argument("--regression-dir", type=Path, default=None,
                        help=(
                            "Optional safety-check set that must keep "
                            "100% pass after tuning. Parameter sets that "
                            "regress this set are excluded from candidates. "
                            "Use this when --gold-dir is a probe set so the "
                            "main regression contract isn't violated."
                        ))
    parser.add_argument("--max-evals", type=int, default=400,
                        help="Cap on grid evaluations (for fast iteration)")
    parser.add_argument("--no-save", action="store_true",
                        help="Don't write tuned_params.json")
    parser.add_argument("--require-pass", action="store_true",
                        help=(
                            "Require 100% train pass on --gold-dir (legacy "
                            "regression-tuning behaviour). Off by default "
                            "when --gold-dir is a probe set."
                        ))
    args = parser.parse_args(argv)

    cases = load_cases(args.gold_dir)
    train, val = split_cases(cases, val_fraction=0.20)
    print(f"Optimizing on: {args.gold_dir.name}")
    print(f"Train: {len(train)} cases, Val: {len(val)} cases")
    if args.regression_dir is not None:
        regression_cases = load_cases(args.regression_dir)
        print(f"Regression safety check: {len(regression_cases)} cases "
              f"from {args.regression_dir.name}")
    else:
        regression_cases = None
    print()

    grid = _all_params()
    if len(grid) > args.max_evals:
        stride = len(grid) // args.max_evals
        grid = grid[::stride][:args.max_evals]
        print(f"Grid: {len(_all_params())} combos -> "
              f"subsampled to {len(grid)} (stride {stride})\n")

    best_train_ece = float("inf")
    best_params: bayes_mod.LikelihoodParams | None = None
    best_train_passes = 0
    n_skipped_pass = 0
    n_skipped_regression = 0
    for i, p in enumerate(grid):
        ece, passes, total = evaluate(train, p)
        if args.require_pass and passes != total:
            n_skipped_pass += 1
            continue
        # Regression safety check.
        if regression_cases is not None:
            r_ece, r_pass, r_total = evaluate(regression_cases, p)
            if r_pass != r_total:
                n_skipped_regression += 1
                continue
        if ece < best_train_ece:
            best_train_ece = ece
            best_params = p
            best_train_passes = passes
        if (i + 1) % 50 == 0:
            print(f"  {i+1}/{len(grid)} evaluated, "
                  f"best train ECE so far: {best_train_ece:.4f} "
                  f"(skipped: pass={n_skipped_pass} "
                  f"regression={n_skipped_regression})")

    if best_params is None:
        print(f"\nNo viable parameter set found. "
              f"Skipped: pass={n_skipped_pass}, "
              f"regression={n_skipped_regression}, "
              f"out of {len(grid)} grid points.")
        return 2

    val_ece, val_passes, val_total = evaluate(val, best_params)
    print()
    print("─" * 60)
    print("Selected parameters:")
    for k, v in asdict(best_params).items():
        if isinstance(v, tuple):
            continue
        print(f"  {k:<28} {v}")
    print()
    print(f"  Train  passes: {best_train_passes}/{len(train)}")
    print(f"  Train  ECE:    {best_train_ece:.4f}")
    print(f"  Val    passes: {val_passes}/{val_total}")
    print(f"  Val    ECE:    {val_ece:.4f}")
    if regression_cases is not None:
        r_ece, r_pass, r_total = evaluate(regression_cases, best_params)
        print(f"  Regression: {r_pass}/{r_total} pass, ECE {r_ece:.4f}")
    print("─" * 60)

    if not args.no_save:
        out_path = DEFAULT_REPORTS_DIR / "tuned_params.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(
                {
                    "params": {k: v for k, v in asdict(best_params).items()
                               if not isinstance(v, tuple)},
                    "train_passes": f"{best_train_passes}/{len(train)}",
                    "train_ece": best_train_ece,
                    "val_passes": f"{val_passes}/{val_total}",
                    "val_ece": val_ece,
                    "optimized_on": str(args.gold_dir),
                    "regression_dir": str(args.regression_dir) if args.regression_dir else None,
                },
                indent=2,
            ) + "\n",
            encoding="utf-8",
        )
        print(f"  Wrote {out_path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
