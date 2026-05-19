# ADR-0002: No generative LLM in the verdict path

- **Status:** Accepted
- **Date:** 2026-05-17

## Context

Cortex Presales' business priority is precision, not fluency. Verdicts
inform technical recommendations that result in customer-facing claims.
Generative LLMs exhibit silent fabrication, selective citation, and
non-determinism that prevents byte-stable audit replay.

## Decision

Verify, batch, and alternative-recommendation paths produce verdicts via a
deterministic pipeline. Reason is a structured matcher over typed
token/dep features; NLI is a fixed, SHA-pinned cross-encoder whose output
is a discrete label. No generative LLM in the verdict path.

Generative LLM use restricted to `generate` mode, where it phrases prose
around already-verified atomic claims. Post-verification re-atomizes
through the same pipeline; unsupported atoms block export.

## Consequences

- Verdicts byte-stable for fixed inputs/models/rules.
- Audit traces complete; every rule firing carries matched span + rule_id.
- Cannot reason past missed citations; forces investment in retrieval.
- Tuning gated by gold-set regression, not chat-time iteration.

## References

- Design review §3, §7.
- Non-negotiable invariant #1.
