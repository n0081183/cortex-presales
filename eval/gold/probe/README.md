# Calibration probe set

This directory holds cases used **only** for measuring expected
calibration error (ECE). Unlike `eval/gold/verify/`, the probe set
deliberately spans the confidence spectrum — some cases are designed
to elicit mid-confidence outputs, others low-confidence. The point is
to measure whether the model's stated confidence matches its actual
accuracy at each level, not to enforce 100% pass.

## Why a separate set

The regression gold set targets 100% pass rate. With every decisive
prediction correct, ECE on that set is structurally floored at
`1 − mean(decisive_confidence) ≈ 0.30` regardless of calibrator quality.
The probe set decouples calibration measurement from regression
correctness.

## How to run

    python -m eval.runner --gold-dir eval/gold/probe --probe

The `--probe` flag tells the runner not to fail on cases that don't
hit their expected support_kind — that's intentional behavior for
calibration probes.

## Targets

ECE on probe set < 0.10 = well-calibrated.
Current target is exploratory; the first run is the baseline.

## Naming

    probe_<difficulty>_<scenario>.yaml

Where difficulty ∈ {strong, mid, low} reflects evidence strength.
