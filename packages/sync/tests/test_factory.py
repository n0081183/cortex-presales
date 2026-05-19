"""Tests for VerifyEngineFactory + hot-swap.

The key claim: switching active.txt from bundle A → bundle B causes
the next get_engine() call to return an engine whose verdict differs,
proving the swap took effect without process restart.
"""
from __future__ import annotations

import time
from pathlib import Path

import pytest
import yaml

from cortex_audit.writer import AuditWriter
from cortex_corpus.aliases import load_aliases
from cortex_corpus.ontology import load_ontology
from cortex_ir.chunk import Chunk
from cortex_ir.documents import DocumentRecord
from cortex_ir.types import utcnow
from cortex_corpus.manifest import ManifestStore

from cortex_sync.factory import VerifyEngineFactory
from cortex_sync.fetchers import MockFetcher
from cortex_sync.ir import SourceDefinition
from cortex_sync.ledger import SyncLedger
from cortex_sync.orchestrator import SyncEngine
from cortex_sync.packager import read_active, write_active
from cortex_sync.workspace import Workspace


REPO = Path(__file__).resolve().parents[3]
MANIFEST_SCHEMA = REPO / "packages/corpus/src/cortex_corpus/schema/manifest.sql"
ONTOLOGY_PATH = REPO / "corpus/ontology/cortex.yaml"
ALIASES_PATH = REPO / "corpus/aliases.yaml"


# ─── Fixtures: two different bundles with different evidence ──────


def _make_bundle(workspace_root: Path, ledger: SyncLedger,
                 source_id: str, fixture_content: dict) -> str:
    """Helper: produce a bundle by running the sync pipeline against a
    one-off fixture dir. Returns the bundle_id."""
    fix = workspace_root / f"fix-{source_id}"
    fix.mkdir(parents=True, exist_ok=True)
    for pub_id, doc in fixture_content.items():
        (fix / f"{pub_id}.yaml").write_text(yaml.safe_dump(doc),
                                            encoding="utf-8")
    ledger.register_source(SourceDefinition(
        source_id=source_id, label=f"src-{source_id}",
        base_url="https://x.example", fetcher_kind="mock",
        options={"fixture_root": str(fix)},
    ))
    workspace = Workspace(root=workspace_root)
    engine = SyncEngine(
        workspace=workspace, ledger=ledger,
        manifest_schema_path=MANIFEST_SCHEMA,
    )
    out = engine.run_source(source_id)
    return out["bundle_id"]


@pytest.fixture
def two_bundles(tmp_path):
    """Build bundle A (with UEBA evidence) and bundle B (without).

    Returns (workspace, bundle_a, bundle_b).
    """
    workspace = Workspace.at(tmp_path / "ws")
    ledger = SyncLedger.open(workspace.ledger_path)

    # Bundle A: rich evidence for "Cortex XSIAM natively provides UEBA"
    bundle_a = _make_bundle(
        workspace.root, ledger, source_id="src_a",
        fixture_content={
            "xsiam_a": {
                "product_id": "xsiam",
                "title": "Cortex XSIAM",
                "source_url": "https://docs-cortex.paloaltonetworks.com/r/xsiam-a",
                "content": (
                    "Cortex XSIAM natively provides UEBA out of the box.\n\n"
                    "The platform applies behavioral analytics to detect "
                    "anomalous user activity natively."
                ),
            },
        },
    )

    # Bundle B: same product but NO UEBA mention — XDR talk only.
    bundle_b = _make_bundle(
        workspace.root, ledger, source_id="src_b",
        fixture_content={
            "xsiam_b": {
                "product_id": "xsiam",
                "title": "Cortex XSIAM",
                "source_url": "https://docs-cortex.paloaltonetworks.com/r/xsiam-b",
                "content": (
                    "Cortex XSIAM is the platform that powers SOC operations. "
                    "It includes telemetry pipelines and case management."
                ),
            },
        },
    )

    ledger.close()
    assert bundle_a != bundle_b
    return workspace, bundle_a, bundle_b


@pytest.fixture
def audit_writer(tmp_path):
    audit_path = tmp_path / "audit.sqlite"
    schema = REPO / "packages/audit/src/cortex_audit/schema/audit.sql"
    return AuditWriter.open(audit_path, schema)


@pytest.fixture
def factory(two_bundles, audit_writer):
    workspace, _bundle_a, _bundle_b = two_bundles
    return VerifyEngineFactory(
        workspace=workspace,
        ontology=load_ontology(ONTOLOGY_PATH),
        aliases=load_aliases(ALIASES_PATH),
        audit=audit_writer,
        manifest_schema_path=MANIFEST_SCHEMA,
    )


# ─── Tests ────────────────────────────────────────────────────────


def test_factory_raises_when_no_active(factory):
    """No active.txt → get_engine() must raise."""
    with pytest.raises(RuntimeError, match="no active bundle"):
        factory.get_engine()


def test_factory_loads_active_bundle(two_bundles, factory):
    workspace, bundle_a, _ = two_bundles
    write_active(workspace.active_marker, bundle_a)
    engine = factory.get_engine()
    assert engine is not None
    assert factory.current_bundle_id() == bundle_a


def test_factory_hot_swap_changes_verdict(two_bundles, factory):
    """The key claim. Verify a query against bundle A → record verdict.
    Switch to bundle B → wait for the CoW reload to drain → re-verify
    same query → expect a DIFFERENT verdict.

    Wave L's CoW semantics mean the FIRST get_engine() after a switch
    returns the OLD engine (in-flight verifies don't block on load).
    The test explicitly waits for the background reload to finish
    before re-querying."""
    workspace, bundle_a, bundle_b = two_bundles

    # Activate bundle A
    write_active(workspace.active_marker, bundle_a)
    engine_a = factory.get_engine()
    out_a = engine_a.verify(
        input_text="Does Cortex XSIAM provide UEBA natively?",
        language="en", product_scope=["xsiam"],
    )
    kind_a = out_a.result.overall_support_kind
    conf_a = out_a.result.overall_confidence

    # Switch to bundle B. Use sleep to ensure mtime ticks.
    time.sleep(0.05)
    write_active(workspace.active_marker, bundle_b)

    # First get_engine() after the switch kicks off the reload. The
    # CoW contract: it returns CURRENT engine and the load happens in
    # the background. Tickle it so the thread starts.
    factory.get_engine()
    # Wait for the background reload to complete.
    if factory._reload_thread is not None:  # noqa: SLF001
        factory._reload_thread.join(timeout=10.0)  # noqa: SLF001

    # Now the next get_engine() returns the freshly-loaded bundle B.
    engine_b = factory.get_engine()
    out_b = engine_b.verify(
        input_text="Does Cortex XSIAM provide UEBA natively?",
        language="en", product_scope=["xsiam"],
    )
    kind_b = out_b.result.overall_support_kind
    conf_b = out_b.result.overall_confidence

    # The active bundle id observed by the factory must have flipped.
    assert factory.current_bundle_id() == bundle_b
    # And the verdicts must differ.
    assert (kind_a, round(conf_a, 2)) != (kind_b, round(conf_b, 2)), (
        f"expected swap to change verdict but both were "
        f"{kind_a}@{conf_a:.3f} vs {kind_b}@{conf_b:.3f}"
    )


def test_factory_no_reload_when_mtime_unchanged(two_bundles, factory):
    """If active.txt mtime doesn't change between calls, the factory
    must NOT reload — same VerifyEngine instance returned."""
    workspace, bundle_a, _ = two_bundles
    write_active(workspace.active_marker, bundle_a)
    e1 = factory.get_engine()
    e2 = factory.get_engine()
    assert e1 is e2  # same object, no reload happened


def test_factory_request_reload_forces_reload(two_bundles, factory):
    """request_reload() must force a reload even if mtime hasn't ticked.

    CoW semantics: the reload happens in a background thread, and the
    NEXT get_engine() after it completes returns the new instance.
    """
    workspace, bundle_a, _ = two_bundles
    write_active(workspace.active_marker, bundle_a)
    e1 = factory.get_engine()
    factory.request_reload()
    # Kick the reload then drain.
    factory.get_engine()
    if factory._reload_thread is not None:  # noqa: SLF001
        factory._reload_thread.join(timeout=10.0)  # noqa: SLF001
    e2 = factory.get_engine()
    # Different VerifyEngine instances because the factory re-built it.
    assert e1 is not e2


def test_factory_handles_missing_bundle_dir(two_bundles, factory):
    """active.txt points at a non-existent bundle → factory does not
    silently keep serving the old one. It raises."""
    workspace, _, _ = two_bundles
    write_active(workspace.active_marker, "bundle_doesnotexist1234")
    with pytest.raises(RuntimeError, match="no active bundle"):
        factory.get_engine()


def test_factory_signal_handler_install_doesnt_crash(factory):
    """SIGUSR1 install is best-effort and must not blow up the test."""
    import signal as _signal
    if hasattr(_signal, "SIGUSR1"):
        factory.install_signal_handler()
        # Trigger it to make sure the wired-up handler doesn't crash.
        # (We can't easily send signals to ourselves in a test without
        # threading complications; we'll just exercise the API path.)
        factory._on_signal(_signal.SIGUSR1, None)  # noqa: SLF001
        assert factory._reload_requested.is_set()  # noqa: SLF001
