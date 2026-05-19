# ADR-0006: Walking skeleton first, IRs formalised after

- **Status:** Accepted
- **Date:** 2026-05-17

## Context

Original Phase 2 plan was IR-first (full Pydantic IRs + audit substrate
before any pipeline code). Risk: over-fitting IRs to imagined cases.

## Decision

Phase 2 ships data-contract IRs and persistence foundation only (no
pipeline). Phase 3 builds the walking skeleton end-to-end on XSIAM EN.
Pipeline IRs (ParsedRequirement, NormalizedClaim, etc.) lock after the
skeleton informs their shape.

## Consequences

- Initial AnalysisResult IR is intentionally minimal.
- Audit replay full-fidelity arrives once pipeline IRs exist (Phase 5).
- No mid-phase IR migration; v1 IRs frozen after walking skeleton informs them.
