# infra/runpod/

V2 reindex tier on RunPod RTX 5090. Intentionally scaffold-only in v1
(see ADR-0004). The end-to-end flow (bundle build → cosign → atomic swap
→ rollback) is designed but unimplemented.

When v1 ships and measurement justifies the cost, this becomes the
template for the GPU reindex pipeline.
