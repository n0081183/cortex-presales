# Threat model (v1)

## Trust boundaries

- Untrusted: user-supplied PDFs/DOCX, requirement text, sync targets.
- Trusted: ontology, aliases, rules (git-tracked, PR-reviewed).
- Confidential: customer-named RFP content in batch uploads.

## Mitigations

- PDF parsing runs in a subprocess with resource limits (Phase 6).
- Bind to `127.0.0.1` by default; LAN binding requires explicit config flag and startup warning.
- FileVault is the at-rest control on macOS; no SQLCipher in v1.
- `secrets.env` chmod 600, gitignored.
- All model weights pinned by SHA-256.
- HTTPS-only for outbound calls (Anthropic, Cortex docs portal).
- No telemetry. Audit is local-only.
