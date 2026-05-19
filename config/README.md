# config/

- `runtime.toml` — copy from `runtime.example.toml` to override defaults.
- `secrets.env` — gitignored. Copy from `secrets.env.example` and `chmod 600`.

Layered settings resolution (later wins):

1. defaults in code
2. `runtime.toml`
3. `CORTEX_*` env vars
4. `secrets.env` (secrets only)
