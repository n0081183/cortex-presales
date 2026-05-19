# Single-tenant hosted deployment image for cortex-web (the canonical app).
# Multi-stage: 1) install uv + Python deps, 2) build the Vite SPA,
# 3) compose a minimal runtime image.

# ─── Stage 1: Python deps via uv ──────────────────────────────────
FROM python:3.12-slim AS pybuild
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential curl ca-certificates && rm -rf /var/lib/apt/lists/*
RUN curl -LsSf https://astral.sh/uv/install.sh | sh
ENV PATH="/root/.cargo/bin:/root/.local/bin:${PATH}"

WORKDIR /app
COPY pyproject.toml ./
COPY apps ./apps
COPY packages ./packages
RUN uv sync --frozen --no-dev || uv sync --no-dev

# ─── Stage 2: Frontend (Vite) build ───────────────────────────────
FROM node:20-slim AS jsbuild
WORKDIR /web
COPY packages/web/frontend ./
RUN npm ci && npm run build

# ─── Stage 3: Runtime ─────────────────────────────────────────────
FROM python:3.12-slim AS runtime
RUN useradd -r -u 10001 -m -d /home/cortex cortex
WORKDIR /app
COPY --from=pybuild /app /app
COPY --from=jsbuild /web/dist /app/packages/web/frontend/dist
COPY corpus ./corpus
USER cortex

# CORTEX_WEB_TOKEN(S) and CORTEX_WEB_ADMINS must be set in the
# orchestrator (compose / k8s manifest). The server refuses to bind
# off-host unless --bind-public is passed.
EXPOSE 8080
ENTRYPOINT ["/app/.venv/bin/python", "-m", "cortex_web.server", \
            "--workspace", "/home/cortex/sync_workspace", \
            "--host", "0.0.0.0", "--port", "8080", "--bind-public"]
