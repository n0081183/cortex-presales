# ADR-0001: Architecture baseline

- **Status:** Accepted
- **Date:** 2026-05-17
- **Deciders:** Principal architect

## Context

Cortex Presales must analyze customer requirements against Cortex product
documentation with maximum precision, run offline by default, and support
both bilingual PL/EN and a local + hosted + RunPod deployment topology.

## Decision

Modular monolith in Python 3.12. FastAPI + HTMX (no SPA in v1). Modular
pipeline (parse → normalize → atomize → retrieve → rerank → NLI → reason →
calibrate) with no generative LLM in the verdict path. Hybrid retrieval
(BGE-m3 dense + tantivy BM25 + BGE-reranker). SQLite for persistence.
LanceDB embedded. RunPod tier deferred to v2.

## Consequences

- One Python stack; no Node toolchain in core.
- Deterministic verdicts; byte-stable replay from audit.
- Recall bounded by retrieval; requires investment in alias coverage.
- Operational simplicity: one process, one venv, three SQLite files.

## Alternatives considered

See design review (turn 6) §5 "Rejected alternatives": SPA, microservices,
LLM-as-judge, LangChain, RunPod-from-day-1, etc.

## References

- Design review (PR-merged).
