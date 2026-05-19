# ADR-0005: Structured matcher over regex for verdict rules

- **Status:** Accepted
- **Date:** 2026-05-17

## Context

Initial draft used regex over evidence text. Real Cortex docs produce false
positives ("supported on prior versions only", "not supported in legacy mode
but supported now"). Regex has no negation scope.

## Decision

Verdict rules express patterns over `(lemma, POS, dep)` tuples via spaCy.
Negation handled at the dependency arc. Each rule firing emits a typed
`RuleApplication` with the matched span.

## Consequences

- Higher per-token cost; mitigated by reranker top-K filter.
- spaCy PL + EN models added to memory budget (~400 MB total).
- Rule files become authoritative; gold-set delta gate covers changes.
