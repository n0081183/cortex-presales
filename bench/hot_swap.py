"""Hot-swap performance benchmark for VerifyEngineFactory.

What we measure:

  1. Bundle load time     — how long it takes the factory to swap
                            from one bundle to another. Wall-clock
                            from active.txt update to get_engine()
                            returning the new engine.

  2. Verify latency       — wall-clock for one verify() call against
                            a freshly-loaded engine. p50/p95/p99 over
                            100 calls per bundle.

  3. Steady-state vs cold — first verify after a swap is "cold"
                            (engine fresh); subsequent verifies are
                            "warm". We report both.

Bundle sizes: 100, 1000, 10000 chunks (synthetic).

Gate (from Wave K prompt):
    swap_time < 2 * verify_latency_p50(smallest_bundle)

Output: a CSV at bench/reports/hot_swap-<timestamp>.csv plus a
markdown summary at bench/reports/hot_swap-<timestamp>.md. Both are
appended-to: every run leaves a record so we have history. The gate
result is printed to stdout with an exit code (0 pass, 1 fail).
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import statistics
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from cortex_audit.writer import AuditWriter
from cortex_corpus.aliases import load_aliases
from cortex_corpus.manifest import ManifestStore
from cortex_corpus.ontology import load_ontology
from cortex_ir.chunk import Chunk
from cortex_ir.documents import DocumentRecord
from cortex_ir.bundle import IndexBundleManifest
from cortex_ir.types import utcnow
from cortex_ir.version import (
    ALIASES_VERSION, CHUNKER_VERSION, IR_VERSION,
    ONTOLOGY_VERSION, RULES_VERSION,
)

from cortex_sync.factory import VerifyEngineFactory
from cortex_sync.packager import write_active
from cortex_sync.workspace import Workspace


REPO = Path(__file__).resolve().parents[1]
MANIFEST_SCHEMA = REPO / "packages/corpus/src/cortex_corpus/schema/manifest.sql"
ONTOLOGY_PATH = REPO / "corpus/ontology/cortex.yaml"
ALIASES_PATH = REPO / "corpus/aliases.yaml"
AUDIT_SCHEMA = REPO / "packages/audit/src/cortex_audit/schema/audit.sql"


# ─── Synthetic bundle construction ────────────────────────────────


def _synth_chunk(
    publication_id: str, idx: int, language: str = "en",
) -> Chunk:
    text = (
        f"Cortex XSIAM section {idx}. The platform provides UEBA "
        f"natively in publication {publication_id}. Synthetic chunk "
        f"used by the benchmark to exercise retrieval at scale."
    )
    return Chunk(
        chunk_id=Chunk.compute_id(
            publication_id=publication_id, topic_id=f"t{idx}",
            char_offset_start=0, char_offset_end=len(text), text=text,
        ),
        publication_id=publication_id, topic_id=f"t{idx}",
        product_id="xsiam",
        source_url=f"https://x.example/{publication_id}",
        language=language, text=text,
        char_offset_start=0, char_offset_end=len(text),
        content_sha256=Chunk.compute_content_sha(text),
        created_at=utcnow(),
        breadcrumb=[f"Section {idx}"],
    )


def _build_synthetic_bundle(
    bundle_dir: Path, bundle_id: str, n_chunks: int,
) -> None:
    """Write a minimal bundle the factory can load: manifest.sqlite +
    manifest.yaml + bundle.sha256. No artifact tarball needed — we're
    not exercising the import path."""
    bundle_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = bundle_dir / "manifest.sqlite"
    if manifest_path.exists():
        manifest_path.unlink()
    manifest = ManifestStore.open(manifest_path, MANIFEST_SCHEMA)
    # One doc per ~50 chunks to keep doc/chunk ratio realistic
    docs_count = max(1, n_chunks // 50)
    pub_ids = [f"pub_{i:04d}" for i in range(docs_count)]
    for pid in pub_ids:
        manifest.upsert_document(DocumentRecord(
            publication_id=pid, product_id="xsiam",
            title=f"Synthetic {pid}",
            source_url=f"https://x.example/{pid}",
            local_path=f"synth/{pid}",
            state="indexed",
            last_synced_at=utcnow(),
            last_parsed_at=utcnow(),
            last_indexed_at=utcnow(),
        ))
    chunks = [
        _synth_chunk(pub_ids[i % docs_count], i)
        for i in range(n_chunks)
    ]
    manifest.upsert_chunks(chunks)
    ibm = IndexBundleManifest(
        bundle_id=bundle_id,
        embedding_model_id="tfidf-stand-in",
        embedding_model_sha="0" * 64,
        chunker_version=CHUNKER_VERSION, ir_version=IR_VERSION,
        rules_version=RULES_VERSION,
        ontology_version=ONTOLOGY_VERSION,
        aliases_version=ALIASES_VERSION,
        chunk_count=n_chunks, document_count=docs_count,
        built_at=utcnow(),
    )
    manifest.insert_bundle(ibm)
    # Sidecar files the factory needs.
    import hashlib
    sha = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    (bundle_dir / "bundle.sha256").write_text(sha + "\n", encoding="utf-8")
    import yaml
    (bundle_dir / "manifest.yaml").write_text(
        yaml.safe_dump(ibm.model_dump(mode="json"),
                       sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


# ─── Benchmark ────────────────────────────────────────────────────


@dataclass
class BundleResult:
    bundle_id: str
    n_chunks: int
    load_seconds: float
    verify_seconds: list[float] = field(default_factory=list)

    @property
    def cold_verify_seconds(self) -> float:
        return self.verify_seconds[0] if self.verify_seconds else 0.0

    @property
    def warm_verifies(self) -> list[float]:
        return self.verify_seconds[1:]

    def percentile(self, p: float) -> float:
        if not self.warm_verifies:
            return 0.0
        return _percentile(self.warm_verifies, p)


def _percentile(values: list[float], p: float) -> float:
    """Simple linear-interpolation percentile (no numpy)."""
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * (p / 100.0)
    f = int(k)
    c = min(f + 1, len(s) - 1)
    return s[f] + (s[c] - s[f]) * (k - f)


def run_benchmark(
    sizes: list[int], n_verifies_per_bundle: int,
    workspace_root: Path,
) -> dict:
    """Run the full benchmark, returning a dict report."""
    workspace = Workspace.at(workspace_root)
    audit_path = workspace.root / ".bench-audit.sqlite"
    if audit_path.exists():
        audit_path.unlink()
    audit = AuditWriter.open(audit_path, AUDIT_SCHEMA)

    # Pre-build all bundles upfront so the load-time measurement
    # captures only the factory's load cost, not the build.
    bundles = []
    for size in sizes:
        bundle_id = f"bench_{size:08d}_aabbccdd"
        bundle_dir = workspace.bundles_root / bundle_id
        _build_synthetic_bundle(bundle_dir, bundle_id, size)
        bundles.append((bundle_id, size))

    factory = VerifyEngineFactory(
        workspace=workspace,
        ontology=load_ontology(ONTOLOGY_PATH),
        aliases=load_aliases(ALIASES_PATH),
        audit=audit,
        manifest_schema_path=MANIFEST_SCHEMA,
    )

    results: list[BundleResult] = []
    for i, (bundle_id, size) in enumerate(bundles):
        # Wave L: factory swaps via CoW — kick the reload, then wait
        # for the background thread to finish so load_seconds captures
        # the actual swap duration rather than just the kick-off cost.
        write_active(workspace.active_marker, bundle_id)
        factory.request_reload()
        t0 = time.perf_counter()
        factory.get_engine()  # kicks the reload
        # Drain the background load thread before stopping the clock.
        if factory._reload_thread is not None:  # noqa: SLF001
            factory._reload_thread.join(timeout=60.0)  # noqa: SLF001
        engine = factory.get_engine()  # now serving the new bundle
        load_seconds = time.perf_counter() - t0

        verify_seconds: list[float] = []
        for n in range(n_verifies_per_bundle):
            t1 = time.perf_counter()
            engine.verify(
                input_text="Does Cortex XSIAM provide UEBA natively?",
                language="en", product_scope=["xsiam"],
            )
            verify_seconds.append(time.perf_counter() - t1)

        results.append(BundleResult(
            bundle_id=bundle_id, n_chunks=size,
            load_seconds=load_seconds, verify_seconds=verify_seconds,
        ))
        print(
            f"  [{i+1}/{len(bundles)}] chunks={size:>6d}  "
            f"load={load_seconds*1000:.1f}ms  "
            f"cold={results[-1].cold_verify_seconds*1000:.1f}ms  "
            f"warm_p50={results[-1].percentile(50)*1000:.1f}ms  "
            f"warm_p95={results[-1].percentile(95)*1000:.1f}ms",
            flush=True,
        )

    factory.close()
    return _shape_report(results, n_verifies_per_bundle)


def _shape_report(results: list[BundleResult], n_verifies: int) -> dict:
    smallest = results[0]
    smallest_p50 = smallest.percentile(50)
    gate_threshold_s = 2.0 * smallest_p50 if smallest_p50 > 0 else 0.0
    biggest_load = max(r.load_seconds for r in results)
    gate_pass = biggest_load < gate_threshold_s if gate_threshold_s > 0 else False
    return {
        "timestamp_utc": utcnow().isoformat(),
        "n_verifies_per_bundle": n_verifies,
        "bundles": [
            {
                "bundle_id": r.bundle_id,
                "n_chunks": r.n_chunks,
                "load_seconds": r.load_seconds,
                "cold_verify_seconds": r.cold_verify_seconds,
                "warm_p50_seconds": r.percentile(50),
                "warm_p95_seconds": r.percentile(95),
                "warm_p99_seconds": r.percentile(99),
                "warm_mean_seconds": (
                    statistics.fmean(r.warm_verifies)
                    if r.warm_verifies else 0.0
                ),
            }
            for r in results
        ],
        "gate": {
            "rule": "max_load < 2 * smallest_verify_p50",
            "smallest_chunk_count": smallest.n_chunks,
            "smallest_verify_p50_seconds": smallest_p50,
            "threshold_seconds": gate_threshold_s,
            "max_load_seconds": biggest_load,
            "passed": gate_pass,
        },
    }


# ─── Report writers ───────────────────────────────────────────────


def write_csv_report(report: dict, csv_path: Path) -> None:
    """Append (or create) a CSV summary; one row per bundle in this run.

    Headers: timestamp_utc, n_chunks, load_ms, cold_ms, p50_ms, p95_ms,
    p99_ms, mean_ms, gate_passed.
    """
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    is_new = not csv_path.exists()
    with open(csv_path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if is_new:
            w.writerow([
                "timestamp_utc", "n_chunks",
                "load_ms", "cold_verify_ms", "warm_p50_ms",
                "warm_p95_ms", "warm_p99_ms", "warm_mean_ms",
                "gate_passed",
            ])
        for b in report["bundles"]:
            w.writerow([
                report["timestamp_utc"], b["n_chunks"],
                round(b["load_seconds"] * 1000, 3),
                round(b["cold_verify_seconds"] * 1000, 3),
                round(b["warm_p50_seconds"] * 1000, 3),
                round(b["warm_p95_seconds"] * 1000, 3),
                round(b["warm_p99_seconds"] * 1000, 3),
                round(b["warm_mean_seconds"] * 1000, 3),
                report["gate"]["passed"],
            ])


def write_md_report(report: dict, md_path: Path) -> None:
    """Append a human-readable markdown summary."""
    md_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f"## Run {report['timestamp_utc']}",
        f"- N verifies per bundle: {report['n_verifies_per_bundle']}",
        "",
        "| chunks | load (ms) | cold (ms) | p50 (ms) | p95 (ms) | p99 (ms) | mean (ms) |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for b in report["bundles"]:
        lines.append(
            f"| {b['n_chunks']} "
            f"| {b['load_seconds']*1000:.2f} "
            f"| {b['cold_verify_seconds']*1000:.2f} "
            f"| {b['warm_p50_seconds']*1000:.2f} "
            f"| {b['warm_p95_seconds']*1000:.2f} "
            f"| {b['warm_p99_seconds']*1000:.2f} "
            f"| {b['warm_mean_seconds']*1000:.2f} |"
        )
    g = report["gate"]
    lines += [
        "",
        f"**Gate:** `{g['rule']}` — "
        f"`{g['max_load_seconds']*1000:.2f}ms < "
        f"{g['threshold_seconds']*1000:.2f}ms` → "
        f"**{'PASS' if g['passed'] else 'FAIL'}**",
        "",
    ]
    header_needed = not md_path.exists()
    with open(md_path, "a", encoding="utf-8") as f:
        if header_needed:
            f.write("# Hot-swap benchmark history\n\n")
        f.write("\n".join(lines) + "\n")


# ─── CLI ──────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cortex bench hot_swap")
    parser.add_argument(
        "--sizes", default="100,1000,10000",
        help="Comma-separated chunk counts (default: 100,1000,10000).",
    )
    parser.add_argument(
        "--verifies", type=int, default=100,
        help="Number of verify calls per bundle (default: 100).",
    )
    parser.add_argument(
        "--workspace", default=None,
        help="Workspace root for synthetic bundles. Default: tempdir.",
    )
    parser.add_argument(
        "--reports-dir",
        default=str(REPO / "bench" / "reports"),
        help="Where to write CSV + Markdown reports.",
    )
    args = parser.parse_args(argv)

    sizes = [int(s) for s in args.sizes.split(",") if s.strip()]
    reports_dir = Path(args.reports_dir)

    if args.workspace:
        ws_root = Path(args.workspace)
    else:
        ws_root = Path(tempfile.mkdtemp(prefix="cortex-bench-"))

    print(f"benchmark: sizes={sizes} verifies={args.verifies} ws={ws_root}",
          flush=True)
    report = run_benchmark(
        sizes=sizes, n_verifies_per_bundle=args.verifies,
        workspace_root=ws_root,
    )

    csv_path = reports_dir / "hot_swap.csv"
    md_path = reports_dir / "hot_swap.md"
    write_csv_report(report, csv_path)
    write_md_report(report, md_path)
    print(f"wrote {csv_path} and {md_path}")

    g = report["gate"]
    print(
        f"gate: max_load={g['max_load_seconds']*1000:.2f}ms vs "
        f"threshold={g['threshold_seconds']*1000:.2f}ms → "
        f"{'PASS' if g['passed'] else 'FAIL'}"
    )
    return 0 if g["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
