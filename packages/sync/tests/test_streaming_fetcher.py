"""Tests for the streaming cortex-docs-sync wrapper.

A small Python "binary" written into the temp dir plays the role of
cortex-docs-sync-v3: it emits JSON events to stdout and writes a
sync_output.yaml at the end.
"""
from __future__ import annotations

import os
import stat
import textwrap
from pathlib import Path

import pytest
import yaml

from cortex_sync.ir import SourceDefinition
from cortex_sync.streaming_fetcher import (
    StreamingCortexDocsSyncFetcher, StreamingProgress,
)


# ─── helpers: write a fake cortex-docs-sync that emits events ─────


def _write_fake_binary(
    target: Path, events: list[str], sync_output_yaml: str,
    exit_code: int = 0,
) -> Path:
    """Create an executable script that prints `events` to stdout in
    order, writes sync_output.yaml, and exits with `exit_code`.

    Each event is a literal string that will be printed on its own
    line (so callers can pass non-JSON lines for "log noise" tests).
    """
    sync_out_str = sync_output_yaml.replace('"', '\\"')
    script = textwrap.dedent(f"""
        #!/usr/bin/env python3
        import os, sys, time
        # Find the --output arg
        argv = sys.argv
        output = None
        for i, a in enumerate(argv):
            if a == "--output" and i + 1 < len(argv):
                output = argv[i + 1]
                break
        events = {events!r}
        for line in events:
            print(line, flush=True)
            time.sleep(0.005)
        if output:
            os.makedirs(output, exist_ok=True)
            with open(os.path.join(output, "sync_output.yaml"), "w") as f:
                f.write({sync_output_yaml!r})
        sys.exit({exit_code})
    """).strip()
    target.write_text(script, encoding="utf-8")
    target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP)
    return target


@pytest.fixture
def fake_source(tmp_path):
    """A SourceDefinition pointing at a fake cortex-docs-sync binary
    that fetches one document."""
    binary = tmp_path / "fake_cortex_sync"
    # The output dir doesn't exist yet; the script creates it.
    output_dir = tmp_path / "raw-sync-output"

    # A minimal "fetched" document that the fake will reference.
    doc_path = output_dir / "doc1.html"
    sync_output = yaml.safe_dump({
        "documents": [
            {"publication_id": "doc1", "product_id": "xsiam",
             "source_url": "https://x.example/doc1",
             "title": "Doc 1", "content_path": "doc1.html"},
        ],
    })
    # The fake script will write its own sync_output.yaml; doc1.html
    # needs to exist when the fetcher reads it. We'll write it
    # post-spawn by adding a tiny shim that the fake invokes.
    events = [
        '{"event":"start","total":1}',
        '{"event":"document","publication_id":"doc1","status":"fetched"}',
        '{"event":"done","fetched":1,"failed":0}',
    ]
    sync_output_with_doc = textwrap.dedent("""\
        documents:
          - publication_id: doc1
            product_id: xsiam
            source_url: https://x.example/doc1
            title: Doc 1
            content_path: doc1.html
        """)
    # Hand-rolled fake that also writes doc1.html
    script = textwrap.dedent(f"""
        #!/usr/bin/env python3
        import os, sys, time
        argv = sys.argv
        output = None
        for i, a in enumerate(argv):
            if a == "--output" and i + 1 < len(argv):
                output = argv[i + 1]
                break
        events = {events!r}
        for line in events:
            print(line, flush=True)
            time.sleep(0.005)
        if output:
            os.makedirs(output, exist_ok=True)
            with open(os.path.join(output, "sync_output.yaml"), "w") as f:
                f.write({sync_output_with_doc!r})
            with open(os.path.join(output, "doc1.html"), "w") as f:
                f.write("<html><body>Doc1 content</body></html>")
        sys.exit(0)
    """).strip()
    binary.write_text(script, encoding="utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP)

    return SourceDefinition(
        source_id="src1", label="Fake source", base_url="https://x.example",
        fetcher_kind="cortex_docs_sync_v3", options={"profile": "test"},
    ), str(binary), output_dir.parent


# ─── progress event parsing ───────────────────────────────────────


def test_parse_event_valid_json():
    e = StreamingCortexDocsSyncFetcher._parse_event(
        '{"event":"start","total":42}',
    )
    assert e == {"event": "start", "total": 42}


def test_parse_event_ignores_non_json():
    assert StreamingCortexDocsSyncFetcher._parse_event(
        "[cortex-docs-sync-v3] starting…",
    ) is None
    assert StreamingCortexDocsSyncFetcher._parse_event("") is None
    assert StreamingCortexDocsSyncFetcher._parse_event(
        '{"no_event_key": true}',
    ) is None


def test_parse_event_ignores_malformed_json():
    assert StreamingCortexDocsSyncFetcher._parse_event(
        '{"event":"start"',  # unclosed
    ) is None


def test_apply_event_aggregates_progress():
    p = StreamingProgress()
    f = StreamingCortexDocsSyncFetcher._apply_event
    f({"event": "start", "total": 3}, p)
    assert p.total == 3
    f({"event": "document", "publication_id": "a", "status": "fetched"}, p)
    f({"event": "document", "publication_id": "b", "status": "failed",
       "error": "503"}, p)
    f({"event": "document", "publication_id": "c", "status": "retrying",
       "attempt": 2}, p)
    f({"event": "document", "publication_id": "c", "status": "fetched"}, p)
    f({"event": "done", "fetched": 2, "failed": 1}, p)
    assert p.fetched == 2
    assert p.failed == 1
    assert p.retried == 1
    assert p.failed_publications == ["b"]
    assert p.last_publication == "c"
    assert p.last_status == "done"


# ─── end-to-end with fake binary ──────────────────────────────────


def test_streaming_fetcher_invokes_callback(fake_source, tmp_path):
    """Per-event callback fires for every JSON event the binary emits."""
    source, binary, output_root = fake_source
    progress_history: list[dict] = []

    fetcher = StreamingCortexDocsSyncFetcher(
        binary=binary,
        output_root=output_root,
        timeout_s=30,
        progress_callback=lambda p: progress_history.append(dict(p)),
    )
    log_path = tmp_path / "fetch.log"
    docs = fetcher.fetch(source, log_path)
    assert len(docs) == 1
    assert docs[0].publication_id == "doc1"

    # We saw at least 3 progress events (start, document, done)
    assert len(progress_history) >= 3
    # The last progress carries the final fetched count
    final = progress_history[-1]
    assert final["fetched"] == 1
    assert final["failed"] == 0
    assert final["last_status"] == "done"
    # Log file captures the raw stream
    log_text = log_path.read_text()
    assert '"event":"start"' in log_text
    assert '"event":"done"' in log_text


def test_streaming_fetcher_no_callback_is_ok(fake_source, tmp_path):
    """Without a callback, the fetcher still succeeds."""
    source, binary, output_root = fake_source
    fetcher = StreamingCortexDocsSyncFetcher(
        binary=binary, output_root=output_root, timeout_s=30,
    )
    docs = fetcher.fetch(source, tmp_path / "log")
    assert len(docs) == 1


def test_streaming_fetcher_non_json_lines_logged_not_dispatched(
    fake_source, tmp_path,
):
    """Non-JSON noise lines from the binary appear in the log but
    don't break parsing or trigger spurious progress events."""
    source, _binary, output_root = fake_source
    # Override the binary to also emit non-JSON garbage.
    binary = tmp_path / "noisy_bin"
    events = [
        "[cortex-docs-sync-v3] initialising profile…",
        '{"event":"start","total":1}',
        "HTTP GET https://x.example/doc1",
        '{"event":"document","publication_id":"doc1","status":"fetched"}',
        "all done.",
        '{"event":"done","fetched":1,"failed":0}',
    ]
    sync_output_with_doc = textwrap.dedent("""\
        documents:
          - publication_id: doc1
            product_id: xsiam
            source_url: https://x.example/doc1
            title: Doc 1
            content_path: doc1.html
        """)
    binary.write_text(textwrap.dedent(f"""
        #!/usr/bin/env python3
        import os, sys, time
        argv = sys.argv
        output = None
        for i, a in enumerate(argv):
            if a == "--output" and i + 1 < len(argv):
                output = argv[i + 1]
                break
        for line in {events!r}:
            print(line, flush=True)
            time.sleep(0.005)
        os.makedirs(output, exist_ok=True)
        with open(os.path.join(output, "sync_output.yaml"), "w") as f:
            f.write({sync_output_with_doc!r})
        with open(os.path.join(output, "doc1.html"), "w") as f:
            f.write("<html>hi</html>")
        sys.exit(0)
    """).strip(), encoding="utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP)

    history: list[dict] = []
    fetcher = StreamingCortexDocsSyncFetcher(
        binary=str(binary), output_root=output_root, timeout_s=30,
        progress_callback=lambda p: history.append(dict(p)),
    )
    docs = fetcher.fetch(source, tmp_path / "log2")
    assert len(docs) == 1
    # Callback only fired for JSON events (3 of them), not for the
    # 3 noise lines.
    assert len(history) == 3
    # Log captures EVERY line — JSON and noise.
    log_text = (tmp_path / "log2").read_text()
    assert "initialising profile" in log_text
    assert "HTTP GET" in log_text
    assert '"event":"start"' in log_text


def test_streaming_fetcher_offline_root_path(tmp_path):
    """If options.offline_root is set, the streaming fetcher falls
    back to the offline reader (same shape as CortexDocsSyncFetcher)."""
    offline = tmp_path / "recorded"
    offline.mkdir()
    (offline / "doc1.html").write_text("<html>offline</html>")
    (offline / "sync_output.yaml").write_text(yaml.safe_dump({
        "documents": [{
            "publication_id": "doc1", "product_id": "xsiam",
            "source_url": "https://x.example/doc1",
            "title": "Offline doc", "content_path": "doc1.html",
        }],
    }), encoding="utf-8")
    source = SourceDefinition(
        source_id="src_off", label="Offline", base_url="https://x.example",
        fetcher_kind="cortex_docs_sync_v3",
        options={"offline_root": str(offline)},
    )
    fetcher = StreamingCortexDocsSyncFetcher()
    docs = fetcher.fetch(source, tmp_path / "log")
    assert len(docs) == 1
    assert docs[0].content == b"<html>offline</html>"
