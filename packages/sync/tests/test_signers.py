"""Tests for presigned-URL signers + make_transport factory.

The boto3 path is skipped when boto3 isn't installed (the test
environment for this repo doesn't have boto3; CI environments with
it should still pass). The endpoint-based path is fully exercised
via a threaded HTTPServer that mimics the operator's signer
microservice.
"""
from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from cortex_sync.runpod_api import HttpTransport, InMemoryTransport
from cortex_sync.signers import (
    EndpointPresignedSigner, S3PresignedSigner, make_transport,
)


# ─── Fake signer server ───────────────────────────────────────────


class _FakeSignerHandler(BaseHTTPRequestHandler):
    def log_message(self, *args, **kwargs):  # noqa: D401, A003
        pass

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        return json.loads(body) if body else {}

    def _send_json(self, code: int, body: dict) -> None:
        payload = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):  # noqa: N802
        # Path-based routing for different scenarios.
        if self.path == "/sign":
            auth = self.headers.get("Authorization", "")
            if self.server.require_auth:  # type: ignore[attr-defined]
                if not (auth.startswith("Bearer ") and len(auth) > 7):
                    self._send_json(401, {"error": "missing bearer"})
                    return
            req = self._read_json()
            key = req.get("key", "<no-key>")
            self.server.signed_keys.append(key)  # type: ignore[attr-defined]
            base = (
                f"http://127.0.0.1:{self.server.server_port}/storage"
            )
            self._send_json(200, {
                "upload_url": f"{base}/{key}?op=put",
                "download_url": f"{base}/{key}?op=get",
            })
            return
        if self.path == "/sign-bad-response":
            # Returns a 200 but missing the keys.
            self._send_json(200, {"unexpected": "shape"})
            return
        if self.path == "/sign-bad-status":
            self._send_json(403, {"error": "denied"})
            return
        self._send_json(404, {"error": "not found"})


def _find_free_port() -> int:
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _FakeSignerServer:
    def __init__(self, require_auth: bool = True):
        self.require_auth = require_auth
        self.port = _find_free_port()
        self.server: HTTPServer | None = None
        self.thread: threading.Thread | None = None

    def __enter__(self):
        self.server = HTTPServer(("127.0.0.1", self.port), _FakeSignerHandler)
        self.server.require_auth = self.require_auth  # type: ignore[attr-defined]
        self.server.signed_keys = []  # type: ignore[attr-defined]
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


# ─── EndpointPresignedSigner ──────────────────────────────────────


def test_endpoint_signer_happy_path():
    """Returns the upload/download URLs the endpoint provides."""
    with _FakeSignerServer() as srv:
        signer = EndpointPresignedSigner(
            signer_url=f"{srv.base_url}/sign", api_key="abc123",
        )
        upload, download = signer("payloads/foo.tar.gz")
        assert upload.endswith("?op=put")
        assert download.endswith("?op=get")
        assert "payloads/foo.tar.gz" in upload
        assert srv.server.signed_keys == ["payloads/foo.tar.gz"]


def test_endpoint_signer_requires_bearer():
    with _FakeSignerServer(require_auth=True) as srv:
        signer = EndpointPresignedSigner(
            signer_url=f"{srv.base_url}/sign",
            api_key=None,  # missing → 401
        )
        with pytest.raises(RuntimeError, match="401"):
            signer("k")


def test_endpoint_signer_surfaces_bad_response_shape():
    with _FakeSignerServer(require_auth=False) as srv:
        signer = EndpointPresignedSigner(
            signer_url=f"{srv.base_url}/sign-bad-response",
            api_key=None,
        )
        with pytest.raises(RuntimeError, match="missing field"):
            signer("k")


def test_endpoint_signer_surfaces_bad_status():
    with _FakeSignerServer(require_auth=False) as srv:
        signer = EndpointPresignedSigner(
            signer_url=f"{srv.base_url}/sign-bad-status",
            api_key=None,
        )
        with pytest.raises(RuntimeError, match="403"):
            signer("k")


# ─── S3PresignedSigner ────────────────────────────────────────────


def test_s3_signer_raises_when_boto3_missing():
    """In environments without boto3, instantiation must give a
    helpful error rather than a cryptic ImportError elsewhere."""
    try:
        import boto3  # noqa: F401
        pytest.skip("boto3 is installed; the no-boto3 path can't run here")
    except ImportError:
        pass
    with pytest.raises(RuntimeError, match="requires boto3"):
        S3PresignedSigner(bucket="b")


# ─── make_transport factory ───────────────────────────────────────


def test_make_transport_memory():
    t = make_transport({"kind": "memory"})
    assert isinstance(t, InMemoryTransport)


def test_make_transport_custom_endpoint():
    """factory wires an HttpTransport with an EndpointPresignedSigner."""
    with _FakeSignerServer() as srv:
        t = make_transport({
            "kind": "custom_endpoint",
            "signer_url": f"{srv.base_url}/sign",
            "api_key": "xyz",
        })
        assert isinstance(t, HttpTransport)
        # And the signer actually works:
        upload, _ = t.url_signer("test-key")
        assert "test-key" in upload


def test_make_transport_s3_only_when_boto3():
    """S3 transport instantiation fails fast when boto3 is missing."""
    try:
        import boto3  # noqa: F401
    except ImportError:
        with pytest.raises(RuntimeError, match="requires boto3"):
            make_transport({"kind": "s3", "bucket": "b"})


def test_make_transport_unknown_kind():
    with pytest.raises(ValueError, match="unknown transport kind"):
        make_transport({"kind": "ftp"})


# ─── End-to-end: signer + HttpTransport upload+download ───────────


def test_endpoint_transport_end_to_end_with_fake_storage(tmp_path):
    """Run an integrated flow:
       1. EndpointPresignedSigner asks the fake signer for URLs.
       2. HttpTransport PUTs bytes to the upload URL.
       3. HttpTransport GETs bytes from the download URL.

    The fake "storage" handler accepts PUT/GET at /storage/<key>.
    """
    storage: dict[str, bytes] = {}

    class StorageAndSignerHandler(BaseHTTPRequestHandler):
        def log_message(self, *args, **kwargs):  # noqa: D401, A003
            pass

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length)
            req = json.loads(body) if body else {}
            key = req["key"]
            base = f"http://127.0.0.1:{self.server.server_port}/storage/{key}"
            payload = json.dumps({
                "upload_url": base + "?op=put",
                "download_url": base + "?op=get",
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_PUT(self):  # noqa: N802
            # /storage/<key>?op=put
            path = self.path.split("?", 1)[0]
            assert path.startswith("/storage/")
            key = path[len("/storage/"):]
            length = int(self.headers.get("Content-Length") or 0)
            storage[key] = self.rfile.read(length)
            self.send_response(204)
            self.end_headers()

        def do_GET(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            assert path.startswith("/storage/")
            key = path[len("/storage/"):]
            if key not in storage:
                self.send_response(404)
                self.end_headers()
                return
            data = storage[key]
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    port = _find_free_port()
    server = HTTPServer(("127.0.0.1", port), StorageAndSignerHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        transport = make_transport({
            "kind": "custom_endpoint",
            "signer_url": f"http://127.0.0.1:{port}/",
            "api_key": None,
        })
        url = transport.upload("payloads/x.bin", b"hello-cortex")
        assert "payloads/x.bin" in url
        roundtrip = transport.download(url)
        assert roundtrip == b"hello-cortex"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
