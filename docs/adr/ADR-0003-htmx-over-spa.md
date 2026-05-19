# ADR-0003: HTMX over SPA

- **Status:** Accepted
- **Date:** 2026-05-17

## Context

UI scope: ~5 screens (verify, generate, batch, sync, audit) plus a
comparison-table sub-view. Single user, local. SvelteKit was originally
proposed; review found it imposed a Node toolchain and SPA cognitive load
without a UX requirement justifying it.

## Decision

FastAPI + Jinja2 + HTMX + Tailwind. Tailwind built once via `apps/web_assets/`;
the runtime needs only the compiled CSS. No Node in the runtime path.

## Consequences

- One language and one toolchain.
- Faster dev cycles; no frontend build between server changes.
- SPA can be added in v2 if a UX requirement emerges.

## References

- Design review §6.
