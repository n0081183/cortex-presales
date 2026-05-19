"""HTTP API server for the Cortex Presales web UI.

Extends the Wave K read-only `cortex_sync.status_api` with mutating
endpoints under `/api/` for verify, generate, recommend, intake, and
batch flows. The UI is a single-page React app served from
`packages/web/frontend/dist` in production; in development it runs
on Vite (port 5173) and talks to this server (port 8765) via CORS.
"""
