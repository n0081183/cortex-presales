# Architecture (v1)

See ADR-0001 for the baseline decision.

## Pipeline

```
Parse → Normalize → Atomize → Retrieve → Rerank → NLI → Reason → Calibrate
```

Each stage is pure over typed IRs, persists its IR to `audit.sqlite`, and is
replayable. The verdict path contains no generative LLM.

## Storage

- `corpus/manifest.sqlite` — documents + chunks + bundles.
- `state.sqlite` — sessions + analyses + sync_runs + exports.
- `audit.sqlite` — append-only IR trace.

## Modes

- **verify** — single requirement → verdict + citations or `inconclusive`.
- **batch** — PDF/DOCX → per-requirement verdicts.
- **generate** — functional description → drafted RFP text, post-verified.
- **sync** — Cortex docs mirror + incremental reindex.
- **alternative** — proposes ≥2 product/bundle alternatives with DC banner.

## Non-negotiables

See README §"Non-negotiable invariants".
