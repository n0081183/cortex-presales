"""Mock-server tests for RunPodApiAdapter.

A tiny http.server.HTTPServer running in a thread plays the role of
RunPod. Each test configures the server's behavior (status sequence,
artifact bytes, etc) and the adapter calls it via stdlib urllib.

NO real RunPod credentials needed; everything runs against 127.0.0.1.
"""
from __future__ import annotations

import io
import json
import socket
import tarfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
import yaml

from cortex_sync.fetchers import MockFetcher
from cortex_sync.ir import SourceDefinition
from cortex_sync.parser import parse_raw_snapshot
from cortex_sync.runpod import RemoteBuildJob
from cortex_sync.runpod_api import (
    InMemoryTransport, RunPodApiAdapter, RunPodApiConfig,
)
from cortex_sync.runpod_container import _build_remote, _extract_payload
from cortex_sync.snapshots import write_raw_snapshot


REPO = Path(__file__).resolve().parents[3]
MANIFEST_SCHEMA = REPO / "packages/corpus/src/cortex_corpus/schema/manifest.sql"


# ─── Mock RunPod server ───────────────────────────────────────────


class _MockRunPodHandler(BaseHTTPRequestHandler):
    """Per-server state lives on the server object itself.

    The server has a `scenario` attribute (set by the test) — a dict
    mapping run_id (assigned on submit) to a list of status responses
    that get returned one-by-one as the adapter polls.
    """

    def log_message(self, *args, **kwargs):  # noqa: D401, A003
        # Silence stderr in tests.
        pass

    def _send_json(self, status_code: int, body: dict) -> None:
        payload = json.dumps(body).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):  # noqa: N802
        # /v2/<endpoint>/run
        if not self.path.endswith("/run"):
            self._send_json(404, {"error": "not found"})
            return
        # Auth: require non-empty bearer.
        auth = self.headers.get("Authorization", "")
        if not (auth.startswith("Bearer ") and len(auth) > len("Bearer ")):
            self._send_json(401, {"error": "missing or empty bearer"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)  # we don't actually inspect the body
        run_id = f"rp-{self.server.next_run_seq:08x}"  # type: ignore[attr-defined]
        self.server.next_run_seq += 1  # type: ignore[attr-defined]
        # Initialize scenario for this run.
        scenario = self.server.scenario_factory()  # type: ignore[attr-defined]
        self.server.runs[run_id] = scenario  # type: ignore[attr-defined]
        self._send_json(200, {"id": run_id, "status": "IN_QUEUE"})

    def do_GET(self):  # noqa: N802
        # /v2/<endpoint>/status/<run_id>
        parts = self.path.rstrip("/").split("/")
        if len(parts) < 3 or parts[-2] != "status":
            self._send_json(404, {"error": "not found"})
            return
        run_id = parts[-1]
        runs = self.server.runs  # type: ignore[attr-defined]
        if run_id not in runs:
            self._send_json(404, {"error": f"no such run: {run_id}"})
            return
        scenario = runs[run_id]
        if scenario:
            # Pop the next scripted response.
            response = scenario.pop(0)
        else:
            # Drained scenarios stay at their last status.
            response = self.server.last_response.get(  # type: ignore[attr-defined]
                run_id, {"status": "FAILED", "error": "exhausted scenario"}
            )
        self.server.last_response[run_id] = response  # type: ignore[attr-defined]
        self._send_json(200, response)


def _find_free_port() -> int:
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _MockRunPodServer:
    """Start/stop helper. Use as a context manager."""

    def __init__(self, scenario_factory):
        self.scenario_factory = scenario_factory
        self.port = _find_free_port()
        self.server: HTTPServer | None = None
        self.thread: threading.Thread | None = None

    def __enter__(self):
        self.server = HTTPServer(("127.0.0.1", self.port), _MockRunPodHandler)
        self.server.runs = {}  # type: ignore[attr-defined]
        self.server.last_response = {}  # type: ignore[attr-defined]
        self.server.next_run_seq = 1  # type: ignore[attr-defined]
        self.server.scenario_factory = self.scenario_factory  # type: ignore[attr-defined]
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True,
        )
        self.thread.start()
        return self

    def __exit__(self, *exc):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
        if self.thread is not None:
            self.thread.join(timeout=2)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


# ─── Fixtures: a real parsed snapshot to use as payload ───────────


@pytest.fixture
def parsed_dir(tmp_path):
    """A real parsed snapshot the adapter can tarball + submit."""
    fix = tmp_path / "fixtures"
    fix.mkdir()
    (fix / "xsiam.yaml").write_text(yaml.safe_dump({
        "product_id": "xsiam",
        "source_url": "https://docs-cortex.paloaltonetworks.com/xsiam",
        "title": "XSIAM",
        "content": "Cortex XSIAM provides UEBA natively out of the box.",
    }), encoding="utf-8")
    src = SourceDefinition(
        source_id="src1", label="src", base_url="https://x.example",
        fetcher_kind="mock", options={"fixture_root": str(fix)},
    )
    fetcher = MockFetcher(fix)
    docs = fetcher.fetch(src, tmp_path / "log")
    snap = write_raw_snapshot("src1", docs, tmp_path / "snap")
    parsed, _ = parse_raw_snapshot(Path(snap.storage_path), tmp_path / "p")
    return Path(parsed.storage_path), parsed.parsed_id


@pytest.fixture
def remote_job(parsed_dir):
    parsed_path, parsed_id = parsed_dir
    return RemoteBuildJob(
        parsed_id=parsed_id, parsed_dir=parsed_path,
        builder_run_id="r-test", diff_id=None,
        diff_report_path=None, previous_bundle_id=None,
        source_ids=["src1"],
    )


# ─── Tests ────────────────────────────────────────────────────────


def test_runpod_adapter_happy_path(remote_job, tmp_path):
    """Submit → IN_QUEUE → IN_PROGRESS → COMPLETED → fetch_result.

    Pre-builds the artifact bytes upfront (same code path the real
    container runs), uploads them to the transport, and scripts the
    mock server to return COMPLETED with that artifact URL.
    """
    transport = InMemoryTransport()

    # Pre-build the artifact via _build_remote (same as the container).
    payload = _make_payload_tarball(remote_job.parsed_dir)
    result = _build_remote(
        config={
            "parsed_id": remote_job.parsed_id,
            "builder_run_id": remote_job.builder_run_id,
            "diff_id": None, "previous_bundle_id": None,
            "source_ids": ["src1"],
        },
        payload_bytes=payload,
        upload_url="http://unused",
        manifest_schema_path=MANIFEST_SCHEMA,
        work_dir=tmp_path / "remote-work",
        http_put=None,  # capture artifact_path; we upload via transport below
    )
    artifact_bytes = Path(result["artifact_path"]).read_bytes()
    artifact_url = transport.upload(
        f"art/{remote_job.parsed_id}.tar.gz", artifact_bytes,
    )

    def scenario_factory():
        return [
            {"status": "IN_QUEUE"},
            {"status": "IN_PROGRESS"},
            {"status": "COMPLETED",
             "output": {"artifact_url": artifact_url,
                        "bundle_id": result["bundle_id"]}},
        ]

    with _MockRunPodServer(scenario_factory) as srv:
        config = RunPodApiConfig(
            base_url=srv.base_url, endpoint_id="testep",
            api_key="testkey", request_timeout_s=5,
        )
        adapter = RunPodApiAdapter(config, transport)
        rid = adapter.submit(remote_job)
        assert rid.startswith("rp-")
        # Drive the state machine.
        assert adapter.poll(rid) == "pending"
        assert adapter.poll(rid) == "running"
        assert adapter.poll(rid) == "succeeded"
        # fetch_result downloads from transport, writes locally.
        local = adapter.fetch_result(rid)
        assert local.exists()
        assert local.stat().st_size > 0
        # Sanity: the downloaded artifact is a real bundle tarball.
        with tarfile.open(local) as tf:
            names = tf.getnames()
            assert any(n == "bundle/manifest.sqlite" for n in names)


def test_runpod_adapter_failure_path(remote_job):
    """Submit → COMPLETED-style FAILED → fetch_result raises."""
    transport = InMemoryTransport()

    def scenario_factory():
        return [
            {"status": "IN_QUEUE"},
            {"status": "FAILED", "error": "OOM during embedding"},
        ]

    with _MockRunPodServer(scenario_factory) as srv:
        config = RunPodApiConfig(
            base_url=srv.base_url, endpoint_id="testep",
            api_key="testkey", request_timeout_s=5,
        )
        adapter = RunPodApiAdapter(config, transport)
        rid = adapter.submit(remote_job)
        assert adapter.poll(rid) == "pending"
        assert adapter.poll(rid) == "failed"
        with pytest.raises(RuntimeError, match="no artifact URL"):
            adapter.fetch_result(rid)


def test_runpod_adapter_timeout_path(remote_job):
    """wait_for() returns 'failed' when the job never reaches a
    terminal state inside the timeout window."""
    transport = InMemoryTransport()

    def scenario_factory():
        # Infinite IN_PROGRESS — adapter must give up on timeout.
        return [
            {"status": "IN_PROGRESS"},
            {"status": "IN_PROGRESS"},
            {"status": "IN_PROGRESS"},
            {"status": "IN_PROGRESS"},
        ]

    with _MockRunPodServer(scenario_factory) as srv:
        config = RunPodApiConfig(
            base_url=srv.base_url, endpoint_id="testep",
            api_key="testkey", request_timeout_s=2,
        )
        adapter = RunPodApiAdapter(config, transport)
        rid = adapter.submit(remote_job)
        result = adapter.wait_for(
            rid, poll_interval_s=0.05, timeout_s=0.4,
        )
        assert result == "failed"


def test_runpod_adapter_auth_required(remote_job):
    """Missing bearer token → adapter raises a network-level error."""
    transport = InMemoryTransport()

    def scenario_factory():
        return [{"status": "IN_QUEUE"}]

    with _MockRunPodServer(scenario_factory) as srv:
        config = RunPodApiConfig(
            base_url=srv.base_url, endpoint_id="testep",
            api_key="",  # empty — server returns 401
            request_timeout_s=5,
        )
        adapter = RunPodApiAdapter(config, transport)
        with pytest.raises(Exception):  # urllib HTTPError 401
            adapter.submit(remote_job)


def test_runpod_payload_tarball_round_trips(remote_job, tmp_path):
    """Tarball produced by submit() unpacks to a usable parsed_dir."""
    transport = InMemoryTransport()
    config = RunPodApiConfig(
        base_url="http://nothing", endpoint_id="ep", api_key="k",
    )
    adapter = RunPodApiAdapter(config, transport)
    blob = adapter._build_payload_tarball(remote_job)  # noqa: SLF001
    parsed_dir = _extract_payload(blob, tmp_path / "out")
    assert parsed_dir.is_dir()
    assert (parsed_dir / "parsed.yaml").exists()
    assert (parsed_dir / "chunks.jsonl").exists()


# ─── Remote container script (in-process round-trip) ──────────────


def test_remote_container_build_in_process(parsed_dir, tmp_path):
    """Drive _build_remote() directly as the container would, but
    skip the actual HTTP PUT. Asserts the container produces a
    valid bundle artifact."""
    parsed_path, parsed_id = parsed_dir
    # Build payload bytes the way the adapter does.
    payload = _make_payload_tarball(parsed_path)
    result = _build_remote(
        config={
            "parsed_id": parsed_id, "builder_run_id": "r-rem",
            "diff_id": None, "previous_bundle_id": None,
            "source_ids": ["src1"],
        },
        payload_bytes=payload,
        upload_url="http://unused",
        manifest_schema_path=MANIFEST_SCHEMA,
        work_dir=tmp_path / "work",
        http_put=None,
    )
    assert result["status"] == "succeeded"
    assert result["bundle_id"].startswith("bundle_")
    assert Path(result["artifact_path"]).exists()


# ─── helpers ──────────────────────────────────────────────────────


def _make_payload_tarball(parsed_dir: Path) -> bytes:
    """Same tarball format the adapter produces — used by tests that
    want to exercise the remote container directly."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for entry in sorted(Path(parsed_dir).rglob("*")):
            if entry.is_file():
                tf.add(entry, arcname=f"parsed/{entry.relative_to(parsed_dir)}")
    return buf.getvalue()
