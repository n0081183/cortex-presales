# infra/

Deployment scaffolding. Local Mac is first-class in v1; Docker is the
hosted-deployment target; RunPod is v2 and intentionally minimal here.

- `mac/`     — launchd plist + install/uninstall scripts.
- `docker/`  — Dockerfile, compose, README. Hosted single-tenant.
- `runpod/`  — reindex tier scaffold (v2). Not wired in v1.
