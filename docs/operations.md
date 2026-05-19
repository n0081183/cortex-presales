# Operations runbook

## Install

```bash
git clone --recurse-submodules <repo>
cd cortex-presales
make bootstrap
make doctor
```

## Start / stop

```bash
make serve            # foreground
make serve-dev        # reload + console logs
# stop: Ctrl-C, or kill the uvicorn PID
```

## Sync (Phase 3+)

```bash
make sync-corpus      # fetch Cortex docs (polite, rate-limited)
make index-build      # build local indices
```

## Rollback

`index/` is atomic-swapped; `index.previous/` holds one cycle back.

```bash
# Manual rollback to previous bundle:
mv index index.broken && mv index.previous index
```

## Health checks

```bash
curl -s http://127.0.0.1:8080/health        | jq
curl -s http://127.0.0.1:8080/health/ready  | jq
```

## When Anthropic API is down

`generate` mode fails fast with a clear UI message. `verify` / `batch` /
`sync` continue working.

## When network is down

The same. Verify/batch/audit are fully offline.
