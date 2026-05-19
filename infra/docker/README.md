# infra/docker/

Single-tenant hosted deployment.

```bash
docker compose -f infra/docker/compose.yml build
docker compose -f infra/docker/compose.yml up -d
curl -s http://127.0.0.1:8080/health | jq
```

Volume `cortex-data` persists corpus, index, and SQLite files. Models are
downloaded on first start unless mounted from the host.

> Known gap: schema SQL files are repo-relative absolute paths (review W2).
> Image works because the layout is copied; `pip install cortex-presales`
> on a host without the repo will not. Foundation fix-up moves SQL to
> `importlib.resources`.
