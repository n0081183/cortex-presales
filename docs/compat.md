# Compatibility matrix

Per Operating Principle #5: compatibility is checked, not assumed.
Updated only after running a smoke test on the actual target.
UNVERIFIED rows block release.

## Operating systems

| OS | Architecture | Status | Notes |
|---|---|---|---|
| macOS 14.x (Sonoma) | arm64 | UNVERIFIED | Primary local target |
| macOS 15.x (Sequoia) | arm64 | UNVERIFIED | |
| Ubuntu 24.04 LTS | x86_64 | UNVERIFIED | Hosted deployment target |
| Ubuntu 22.04 LTS | x86_64 | UNVERIFIED | |

## Python + tooling

| Component | Version | Status |
|---|---|---|
| Python | 3.12.x | UNVERIFIED |
| uv | latest stable | UNVERIFIED |
| ruff | 0.7.x | UNVERIFIED |
| mypy | 1.13.x | UNVERIFIED |
| FastAPI | 0.115.x | UNVERIFIED |
| Pydantic | 2.9.x | UNVERIFIED |

## ML stack — local (Apple Silicon, Phase 3+)

| Component | Version | Backend | Status |
|---|---|---|---|
| sentence-transformers | TBD | MPS | UNVERIFIED |
| BGE-m3 | model SHA TBD | MPS / CPU | UNVERIFIED |
| BGE-reranker-v2-m3 | model SHA TBD | MPS / CPU | UNVERIFIED |
| mDeBERTa-v3 NLI | model SHA TBD | CPU | UNVERIFIED |
| LanceDB | latest | embedded | UNVERIFIED |
| tantivy-py | latest | embedded | UNVERIFIED |

## Verification protocol

For each row marked UNVERIFIED:
1. Boot the target.
2. `make bootstrap`.
3. `make doctor` — all checks `ok`.
4. `make test`.
5. `make eval-gold` if models are present.
6. Record exact versions; update status to `OK <date>`.
