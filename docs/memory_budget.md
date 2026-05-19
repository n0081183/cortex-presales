# Memory budget (M3 Pro 18 GB unified)

Per NN-I: components declare and respect a budget. Total v1 ceiling 11 GB.

| Component | Resident steady-state | Peak | Notes |
|---|---|---|---|
| macOS + system | 4–5 GB | 6 GB | Out of our control |
| FastAPI process | 200 MB | 400 MB | |
| LanceDB (mmap) | 500 MB | 1.5 GB | OS handles cache |
| tantivy | 100 MB | 300 MB | |
| BGE-m3 (FP16) | 2.3 GB | 2.5 GB | Lazy load on first retrieval |
| BGE-reranker-v2-m3 | 2.3 GB | 2.5 GB | Lazy load on first rerank |
| mDeBERTa-v3-base NLI | 1.1 GB | 1.3 GB | Lazy load on first entailment |
| spaCy PL+EN | 200 MB | 400 MB | |
| Audit + state SQLite | 50 MB | 200 MB | WAL bounded |
| **v1 ceiling** | **~11 GB** | **~15 GB** | ≥3 GB margin |

Rules:

- No generative LLM resident in v1.
- Models load lazily; API boots in <1 s.
- Reranker and NLI mutually exclusive in peak; pipeline runs sequentially.
- Batch mode capped at concurrency 1 on M3 Pro.
- PRs touching model loaders include `memray` profile in `eval/reports/memory/`.
