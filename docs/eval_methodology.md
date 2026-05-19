# Eval methodology

## Gold sets

`eval/gold/{en,pl}/*.yaml`. Each case has input, product scope,
expected `support_kind`, expected confidence band, and ≥1 expected
citation URL pattern.

Authoring rules:
- ≥30 seed cases per language before phase exit.
- Domain expert sign-off required.
- Negative cases (`unsupported`) must equal ≥20 % of total.

## Metrics

- **recall@10** — fraction of cases whose expected citation appears in top-10.
- **MRR** — mean reciprocal rank of expected citation.
- **verdict_accuracy** — fraction with matching `support_kind`.
- **calibration** — reliability diagram + ECE; downgrade threshold derived from this.

## Regression gate

CI runs `eval/runners/run_gold.py` nightly. A PR cannot merge if it drops
`recall@10` by >2 percentage points or `verdict_accuracy` by >1 point on
either language's gold set.
