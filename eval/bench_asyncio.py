"""Wave E item 4: asyncio vs threaded latency benchmark.

Question: does wrapping extract_evidence in `asyncio.wait_for` (running
under `asyncio.to_thread`) deliver ≥20% p99 improvement over the
threaded version that uses `concurrent.futures.ThreadPoolExecutor` via
`cortex_pipeline.timeouts.with_timeout`?

Spoiler answer (recorded for honesty): extract_evidence is pure-Python
regex + dict lookups (CPU-bound). asyncio.to_thread runs work on the
SAME thread pool that with_timeout uses, plus event-loop overhead.
Theoretical ceiling is ~equal performance, with realistic measurements
showing small overhead from event-loop scheduling.

Usage
=====

    python -m eval.bench_asyncio --n 3
        Runs the gold set 3 times in each mode, reports median p50/p95/p99.

The benchmark monkey-patches `cortex_pipeline.orchestrator.extract_evidence`
to route through either the threaded or the asyncio path. The
underlying stage function is unchanged in both cases — only the
timeout wrapper differs.
"""
from __future__ import annotations

import argparse
import asyncio
import statistics
import sys
import tempfile
import time
from concurrent.futures import (
    ThreadPoolExecutor, TimeoutError as FutureTimeout,
)
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from eval.case_schema import GoldCase, load_cases  # noqa: E402
from eval.runner import _build_engine  # noqa: E402

DEFAULT_GOLD_DIR = _REPO_ROOT / "eval" / "gold" / "verify"


# ─── Async-via-asyncio variant of with_timeout ────────────────────


_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="bench-async")


async def with_timeout_asyncio(fn, *, timeout: float | None, stage_name: str):
    """Async parallel of cortex_pipeline.timeouts.with_timeout.

    Note: asyncio.to_thread itself uses a ThreadPoolExecutor under the
    hood (the loop's default executor). We use our own pool so the
    measurement isn't contaminated by the loop's other work — but at
    the cost of an extra thread hop.
    """
    if timeout is None or timeout <= 0:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(_POOL, fn)
    loop = asyncio.get_running_loop()
    try:
        return await asyncio.wait_for(
            loop.run_in_executor(_POOL, fn),
            timeout=timeout,
        )
    except asyncio.TimeoutError:
        from cortex_pipeline.timeouts import StageTimeout
        raise StageTimeout(stage_name, timeout) from None


# ─── Bench harness ────────────────────────────────────────────────


def bench_threaded(cases: list[GoldCase], tmp_dir: Path) -> list[float]:
    """Run gold set with the existing threaded timeouts. Returns
    per-case latencies in ms."""
    latencies: list[float] = []
    for case in cases:
        case_tmp = tmp_dir / "threaded" / case.case_id
        case_tmp.mkdir(parents=True, exist_ok=True)
        t0 = time.perf_counter()
        engine = _build_engine(case, case_tmp)
        engine.verify(
            input_text=case.requirement,
            language=case.language,  # type: ignore[arg-type]
            product_scope=case.product_scope,
        )
        latencies.append((time.perf_counter() - t0) * 1000.0)
    return latencies


def bench_asyncio(cases: list[GoldCase], tmp_dir: Path) -> list[float]:
    """Run gold set with asyncio-wrapped extract_evidence. Returns
    per-case latencies in ms.

    Monkey-patches the orchestrator's call to extract_evidence so it
    runs through `asyncio.run(with_timeout_asyncio(...))` instead of
    the synchronous `with_timeout`.
    """
    import cortex_pipeline.orchestrator as orch_mod
    import cortex_pipeline.stages.extract_evidence as ee_mod

    real_extract_evidence = ee_mod.extract_evidence

    def _async_wrapped(ranked, normalized, aliases):
        return asyncio.run(with_timeout_asyncio(
            lambda: real_extract_evidence(ranked, normalized, aliases),
            timeout=2.0,
            stage_name="extract_evidence_asyncio",
        ))

    # Replace the symbol in the orchestrator module (where it was
    # imported by name) so engine.verify uses the async wrapper.
    orig = orch_mod.extract_evidence
    orch_mod.extract_evidence = _async_wrapped
    try:
        latencies: list[float] = []
        for case in cases:
            case_tmp = tmp_dir / "asyncio" / case.case_id
            case_tmp.mkdir(parents=True, exist_ok=True)
            t0 = time.perf_counter()
            engine = _build_engine(case, case_tmp)
            engine.verify(
                input_text=case.requirement,
                language=case.language,  # type: ignore[arg-type]
                product_scope=case.product_scope,
            )
            latencies.append((time.perf_counter() - t0) * 1000.0)
        return latencies
    finally:
        orch_mod.extract_evidence = orig


# ─── Stats ────────────────────────────────────────────────────────


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = max(0, min(len(s) - 1, int(round(q / 100.0 * (len(s) - 1)))))
    return s[idx]


def _summarize(name: str, runs: list[list[float]]) -> dict:
    """Aggregate N runs of the gold set. Each run is a list of
    per-case latencies."""
    p50s = [_percentile(r, 50) for r in runs]
    p95s = [_percentile(r, 95) for r in runs]
    p99s = [_percentile(r, 99) for r in runs]
    return {
        "mode": name,
        "p50_median": round(statistics.median(p50s), 2),
        "p95_median": round(statistics.median(p95s), 2),
        "p99_median": round(statistics.median(p99s), 2),
        "p50_runs": [round(x, 1) for x in p50s],
        "p99_runs": [round(x, 1) for x in p99s],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Benchmark threaded vs asyncio extract_evidence."
    )
    parser.add_argument("--gold-dir", type=Path, default=DEFAULT_GOLD_DIR)
    parser.add_argument("--n", type=int, default=3,
                        help="Number of runs per mode (default 3)")
    args = parser.parse_args(argv)

    cases = load_cases(args.gold_dir)
    print(f"Loaded {len(cases)} cases from {args.gold_dir}")

    with tempfile.TemporaryDirectory() as td:
        td_root = Path(td)
        threaded_runs: list[list[float]] = []
        asyncio_runs: list[list[float]] = []
        for i in range(args.n):
            print(f"\nrun {i+1}/{args.n}:")
            t = bench_threaded(cases, td_root / f"t{i}")
            print(f"  threaded:  p50={_percentile(t, 50):.1f}  "
                  f"p95={_percentile(t, 95):.1f}  "
                  f"p99={_percentile(t, 99):.1f} ms")
            threaded_runs.append(t)
            a = bench_asyncio(cases, td_root / f"a{i}")
            print(f"  asyncio:   p50={_percentile(a, 50):.1f}  "
                  f"p95={_percentile(a, 95):.1f}  "
                  f"p99={_percentile(a, 99):.1f} ms")
            asyncio_runs.append(a)

    t_sum = _summarize("threaded", threaded_runs)
    a_sum = _summarize("asyncio", asyncio_runs)
    print("\n─" * 30)
    print(f"\nthreaded  median p50/p95/p99: "
          f"{t_sum['p50_median']}/{t_sum['p95_median']}/{t_sum['p99_median']} ms")
    print(f"asyncio   median p50/p95/p99: "
          f"{a_sum['p50_median']}/{a_sum['p95_median']}/{a_sum['p99_median']} ms")

    # Verdict against the 20% improvement threshold.
    p99_delta_pct = (
        (t_sum["p99_median"] - a_sum["p99_median"])
        / max(t_sum["p99_median"], 1e-9) * 100
    )
    print(f"\np99 change vs threaded: {p99_delta_pct:+.1f}%  "
          f"(target: -20% or better for asyncio to ship)")
    print(f"verdict: "
          f"{'ASYNCIO WINS (expand prototype)' if p99_delta_pct >= 20 else 'KEEP THREADED (drop prototype)'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
