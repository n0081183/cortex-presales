# ADR-0004: Defer RunPod reindex tier to v2

- **Status:** Accepted
- **Date:** 2026-05-17

## Context

Corpus is ~500 publications. Full reembed with BGE-m3 on Apple Silicon MPS
is on the order of hours, not days. RunPod tier brings significant
operational surface (SSH, container, cosign, atomic swap, rollback).

## Decision

V1 ships Mac-only reindex. `infra/runpod/` exists as a scaffold; no v1
workflow exercises it. RunPod re-evaluated only after measured pain.

## Consequences

- Simpler operational model.
- No RunPod cost or availability dependency.
- Reindex wall time bounded by Mac, not GPU.

## References

- Design review §5 R5, §6 "v2 when v1 ships".
