# eval/

Gold sets, regression runner, parameter tuner, replay harness, and
CI-gated reports for the verify pipeline.

## Layout

```
eval/
├── case_schema.py             Pydantic schemas (GoldCase, ExpectedVerdict, ...)
├── runner.py                  Harness: loads cases, builds engines, judges,
│                              emits text + CSV reports with per-class
│                              precision/recall, reliability diagram, ECE,
│                              and latency percentiles.
├── tune.py                    Wave C: grid search over LikelihoodParams,
│                              deterministic 80/20 train/val split,
│                              optimises ECE under "100% train pass" constraint.
├── replay.py                  Wave C: re-runs past audit runs against the
│                              current engine; classifies STABLE /
│                              EXPECTED_DRIFT / REGRESSION based on
│                              engine_version comparison.
├── runners/
│   └── run_gold.py            Thin wrapper invoked by `make eval-gold`.
├── gold/
│   ├── verify/                Self-contained YAML cases (45 cases — 15 EN
│   │                          baseline + 15 PL baseline + 15 hard-mode,
│   │                          5 EN hard / 5 PL hard / 5 inconclusive hard).
│   ├── en/                    Legacy seed cases (no inline corpus; rely on
│   └── pl/                    real Cortex docs once `sync` is wired).
└── reports/                   CSV outputs, tuned_params.json (gitignored).
```

## Running

```bash
make eval-gold                              # all cases, full report
python -m eval.runner                       # same
python -m eval.runner --smoke               # one case per (lang × verdict) bucket
python -m eval.runner --verbose --no-csv    # print full report, skip CSV

python -m eval.tune --max-evals 60          # tune LikelihoodParams against gold set
python -m eval.replay path/to/audit.sqlite  # re-run past audits, detect drift
```

Exit codes: `0` all passed, `1` at least one failed, `2` runner error.

## Gold case schema (`eval/gold/verify/*.yaml`)

Each YAML is one self-contained case: a requirement, product scope,
the corpus the engine retrieves over, and the expected verdict. The
schema is enforced by `eval.case_schema.GoldCase` (`extra="forbid"`).

See `eval/case_schema.py` for the authoritative schema; see
`eval/gold/verify/en_native_001_xsiam_ueba.yaml` for the canonical
example. Wave B.5 introduced the schema; Wave C added 15 hard-mode
cases under names matching `*_hard_*.yaml`.

## Wave C metrics

The runner emits:

| Metric | What it measures |
|---|---|
| Pass rate | Cases where every `expected` assertion held (kind, reason, confidence band, citations). |
| Confusion matrix | `(expected_kind, predicted_kind)` count grid. |
| Per-class precision / recall | One row per support_kind. |
| Reliability diagram | 10 buckets of predicted confidence × per-bucket accuracy. |
| ECE (decisive only) | Σ_b (\|B_b\| / N) · \|acc(B_b) - conf(B_b)\|. Excludes inconclusive verdicts (their confidence is 0 by convention). |
| Latency p50 / p95 / p99 / max | Wall-clock per case (build_engine + verify). CI gates p95 at 2s. |

## Tuner (`eval/tune.py`)

Grid search over `LikelihoodParams`:

```python
diag           ∈ {0.62, 0.75, 0.85}
alpha_rerank   ∈ {2.0, 3.0, 4.5}
alpha_recency  ∈ {0.4, 0.8}
alpha_polarity ∈ {0.6, 1.0}
bias           ∈ {-0.3, 0.0, 0.3}
```

Deterministic 80/20 train/val split (`split_cases` strides over sorted
case_ids). Objective: minimise ECE-decisive on training subject to
100% pass rate. Selected parameters are written back to defaults in
`cortex_pipeline.stages.calibrate_bayes.LikelihoodParams` and to
`eval/reports/tuned_params.json` for audit.

## Replay harness (`eval/replay.py`)

Reads a past `audit.sqlite`, finds the `run_meta` row emitted at the
start of each verify run, re-executes the current engine against the
same input + scope + manifest, and compares the result.

Classification:

| Status | Condition |
|---|---|
| `stable` | Same predicted_kind, confidence within tolerance, same inconclusive_reason. |
| `expected_drift` | past_engine_version ≠ current_engine_version AND differences within `drift_tolerance` (default 0.25). |
| `regression` | past_engine_version == current_engine_version BUT verdict differs, OR differences exceed `drift_tolerance` after a version bump. |
| `skip_no_meta` | Pre-Wave-C audit row without `run_meta` — replay can't reconstruct input. |

The replay harness is the test-time mechanism for "every IR has a
version and any drift is intentional." `tests/test_replay.py` covers
all four classifications.

## Coverage requirements

Wave B.5 + Wave C combined ship 45 cases:

| Category                                  | Baseline | Hard | Total |
|-------------------------------------------|----------|------|-------|
| `native`                                  | 6        | 3    | 9     |
| `bundle`                                  | 2        | 1    | 3     |
| `integration`                             | 4        | 1    | 5     |
| `partial`                                 | 2        | 1    | 3     |
| `unsupported`                             | 5        | 3    | 8     |
| `inconclusive(no_evidence)`               | 3        | 1    | 4     |
| `inconclusive(unresolved_terms)`          | 3        | 0    | 3     |
| `inconclusive(contradictions)`            | 3        | 0    | 3     |
| `inconclusive(scope_mismatch)`            | 2        | 0    | 2     |
| `inconclusive(low_confidence)` (hard)     | 0        | 5    | 5     |
| **total**                                 | **30**   | **15** | **45** |

## Adding a new case

1. Pick an unused `case_id` matching `^[a-z0-9_]+$`.
2. Create `eval/gold/verify/<case_id>.yaml`.
3. Run `python -m eval.runner --verbose --no-csv` — the new case
   appears in the report.
4. Commit. CI runs `make eval-gold`; PRs that break the gold set are
   blocked.

## CI smoke

`make eval-gold` produces a text report ending with a line like
`Pass: 45/45 (100.0%)`. Any non-zero exit gates the merge.
