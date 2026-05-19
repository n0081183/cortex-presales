"""Hot-swap benchmark.

Builds bundles at three sizes (100 / 1000 / 10000 chunks), drives N
verify calls through a VerifyEngineFactory for each, switches the
active bundle between batches, and reports p50/p95/p99 latency plus
the bundle-load (swap) time.

Gate: the swap must take less than 2x the time of a single verify
call against the smallest bundle. If it doesn't, the build fails
and Wave L is the prompt to optimize swap.

Output: bench/reports/verify_hot_swap_<utc-iso>.json with:
    {
      "ran_at": "2026-...",
      "bundle_sizes": [100, 1000, 10000],
      "verifies_per_bundle": 100,
      "per_bundle": [
        {"chunks": 100, "load_ms": 12.3,
         "verify_p50_ms": 1.1, "verify_p95_ms": 2.0, "verify_p99_ms": 3.4},
        ...
      ],
      "gate": {
        "swap_p50_ms": ...,
        "smallest_verify_p50_ms": ...,
        "swap_under_2x_smallest_verify": true|false
      }
    }
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

from cortex_audit.writer import AuditWriter
from cortex_corpus.aliases import load_aliases
from cortex_corpus.ontology import load_ontology

from cortex_sync.factory import VerifyEngineFactory
from cortex_sync.fetchers import MockFetcher
from cortex_sync.ir import SourceDefinition
from cortex_sync.ledger import SyncLedger
from cortex_sync.orchestrator import SyncEngine
from cortex_sync.packager import write_active
from cortex_sync.workspace import Workspace


REPO = Path(__file__).resolve().parents[1]
MANIFEST_SCHEMA = REPO / "packages/corpus/src/cortex_corpus/schema/manifest.sql"
AUDIT_SCHEMA = REPO / "packages/audit/src/cortex_audit/schema/audit.sql"
ONTOLOGY_PATH = REPO / "corpus/ontology/cortex.yaml"
ALIASES_PATH = REPO / "corpus/aliases.yaml"


def _build_bundle_of_size(
    workspace: Workspace, ledger: SyncLedger, source_id: str, n_chunks: int,
) -> str:
    """Run the sync pipeline once with synthetic content sized to
    produce roughly n_chunks chunks. Returns the bundle_id.

    Each fixture YAML file produces ~5 chunks (one per paragraph in
    a 5-paragraph body), so we emit ceil(n_chunks / 5) documents.
    """
    fix = workspace.root / f"fix-{source_id}"
    fix.mkdir(parents=True, exist_ok=True)
    docs_needed = max(1, (n_chunks + 4) // 5)
    for i in range(docs_needed):
        # Synthetic content: 5 paragraphs with stable, indexable words.
        paragraphs = [
            f"Cortex XSIAM module {i} paragraph {p}: a sentence "
            f"with stable evidence about behavior analytics and "
            f"native UEBA capabilities."
            for p in range(5)
        ]
        (fix / f"doc_{i}.yaml").write_text(yaml.safe_dump({
            "product_id": "xsiam",
            "title": f"XSIAM module {i}",
            "source_url": f"https://docs.example/x{i}",
            "content": "\n\n".join(paragraphs),
        }), encoding="utf-8")
    ledger.register_source(SourceDefinition(
        source_id=source_id, label=f"src-{source_id}",
        base_url="https://x.example", fetcher_kind="mock",
        options={"fixture_root": str(fix)},
    ))
    engine = SyncEngine(
        workspace=workspace, ledger=ledger,
        manifest_schema_path=MANIFEST_SCHEMA,
    )
    out = engine.run_source(source_id)
    return out["bundle_id"]


def _percentiles(samples: list[float]) -> dict:
    if not samples:
        return {"p50_ms": 0.0, "p95_ms": 0.0, "p99_ms": 0.0}
    s = sorted(samples)
    def pct(p):
        # Linear interpolation, scipy-free
        idx = (len(s) - 1) * p
        lo, hi = int(idx), min(int(idx) + 1, len(s) - 1)
        frac = idx - lo
        return s[lo] + (s[hi] - s[lo]) * frac
    return {
        "p50_ms": round(pct(0.50) * 1000, 4),
        "p95_ms": round(pct(0.95) * 1000, 4),
        "p99_ms": round(pct(0.99) * 1000, 4),
    }


def run_benchmark(
    workspace_root: Path,
    bundle_sizes: list[int],
    verifies_per_bundle: int,
) -> dict:
    """Execute the benchmark and return the report dict."""
    workspace = Workspace.at(workspace_root)
    ledger = SyncLedger.open(workspace.ledger_path)

    bundle_ids: dict[int, str] = {}
    print(f"Building bundles at sizes: {bundle_sizes}")
    for size in bundle_sizes:
        t0 = time.perf_counter()
        bid = _build_bundle_of_size(
            workspace, ledger, f"src_{size}", n_chunks=size,
        )
        print(f"  {size} chunks → {bid} "
              f"(build wall {(time.perf_counter()-t0):.2f}s)")
        bundle_ids[size] = bid

    audit = AuditWriter.open(
        workspace.root / ".bench-audit.sqlite", AUDIT_SCHEMA,
    )
    factory = VerifyEngineFactory(
        workspace=workspace,
        ontology=load_ontology(ONTOLOGY_PATH),
        aliases=load_aliases(ALIASES_PATH),
        audit=audit,
        manifest_schema_path=MANIFEST_SCHEMA,
    )

    INPUT = "Does Cortex XSIAM provide UEBA natively?"
    PRODUCT = ["xsiam"]

    per_bundle: list[dict] = []
    swap_times: list[float] = []
    smallest_verify_samples: list[float] = []

    for i, size in enumerate(bundle_sizes):
        bundle_id = bundle_ids[size]

        # Trigger a swap by writing active.txt. Time the factory's
        # next get_engine() — that's the "load" cost.
        write_active(workspace.active_marker, bundle_id)
        # Force the factory to notice via request_reload(); this
        # measures the *bundle load*, not "did we notice the swap".
        factory.request_reload()

        t0 = time.perf_counter()
        engine = factory.get_engine()
        load_s = time.perf_counter() - t0
        # First bundle's swap isn't really a swap — it's the initial
        # load. Treat subsequent ones as swaps.
        if i > 0:
            swap_times.append(load_s)
        print(f"Bundle {size}: loaded in {load_s*1000:.2f} ms")

        verify_samples: list[float] = []
        for _ in range(verifies_per_bundle):
            t = time.perf_counter()
            engine.verify(
                input_text=INPUT, language="en", product_scope=PRODUCT,
            )
            verify_samples.append(time.perf_counter() - t)

        if size == bundle_sizes[0]:
            smallest_verify_samples = list(verify_samples)

        pctiles = _percentiles(verify_samples)
        print(f"Bundle {size}: verify "
              f"p50={pctiles['p50_ms']:.2f}ms "
              f"p95={pctiles['p95_ms']:.2f}ms "
              f"p99={pctiles['p99_ms']:.2f}ms")
        per_bundle.append({
            "chunks": size, "bundle_id": bundle_id,
            "load_ms": round(load_s * 1000, 4),
            **pctiles,
            "verify_count": verifies_per_bundle,
        })

    # Gate
    smallest_p50 = _percentiles(smallest_verify_samples)["p50_ms"]
    swap_p50 = (statistics.median(swap_times) * 1000) if swap_times else 0.0
    swap_under_2x = (
        swap_p50 < 2.0 * smallest_p50 if smallest_p50 > 0 else True
    )

    return {
        "ran_at": datetime.now(timezone.utc).isoformat(),
        "bundle_sizes": bundle_sizes,
        "verifies_per_bundle": verifies_per_bundle,
        "per_bundle": per_bundle,
        "gate": {
            "swap_p50_ms": round(swap_p50, 4),
            "smallest_verify_p50_ms": smallest_p50,
            "swap_under_2x_smallest_verify": swap_under_2x,
            "note": "swap is the time get_engine() takes after a "
                    "request_reload(); it includes opening the bundle's "
                    "manifest.sqlite and rehydrating the InMemoryIndex.",
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--workspace", default=None,
        help="Workspace root (default: a fresh temp dir).",
    )
    parser.add_argument(
        "--sizes", default="100,1000,10000",
        help="Comma-separated bundle sizes in chunks.",
    )
    parser.add_argument(
        "--verifies", type=int, default=100,
        help="Verify calls per bundle.",
    )
    parser.add_argument(
        "--report-dir", default=str(REPO / "bench" / "reports"),
        help="Where to drop the JSON report.",
    )
    args = parser.parse_args(argv)
    sizes = [int(x) for x in args.sizes.split(",") if x.strip()]

    if args.workspace is None:
        import tempfile
        ws_root = Path(tempfile.mkdtemp(prefix="bench-hotswap-"))
    else:
        ws_root = Path(args.workspace)

    report = run_benchmark(ws_root, sizes, args.verifies)

    report_dir = Path(args.report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    stamp = report["ran_at"].replace(":", "").replace("-", "").split(".")[0]
    out_path = report_dir / f"verify_hot_swap_{stamp}.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nReport: {out_path}")

    gate = report["gate"]
    print(
        f"GATE: swap p50 = {gate['swap_p50_ms']:.2f} ms, "
        f"smallest verify p50 = {gate['smallest_verify_p50_ms']:.2f} ms, "
        f"under-2x = {gate['swap_under_2x_smallest_verify']}"
    )
    if not gate["swap_under_2x_smallest_verify"]:
        print("GATE FAILED — swap is slower than 2x the smallest verify p50.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
