"""Presigned-URL signer implementations for Transport.

The `Transport` Protocol from runpod_api.py takes a `url_signer`
callable. This module supplies two real implementations:

  S3PresignedSigner          — boto3-backed when boto3 is installed.
                               Generates a presigned PUT URL and a
                               presigned GET URL for each key.
  EndpointPresignedSigner    — urllib-only fallback that delegates
                               URL minting to an operator-supplied
                               HTTP endpoint. Useful when:
                                 - boto3 isn't allowed in the runtime
                                 - the storage layer is R2/GCS/MinIO
                                   with a custom signer microservice

Both implement the same signature:

    signer(key: str) -> tuple[upload_url: str, download_url: str]

so they're drop-in for `HttpTransport(url_signer=...)`.

Factory:

    make_transport(spec) -> Transport
        spec = {"kind": "memory"}                   → InMemoryTransport
        spec = {"kind": "s3", "bucket": "X",
                "region": "us-east-1",
                "expires_s": 3600}                  → S3 backed
        spec = {"kind": "custom_endpoint",
                "signer_url": "https://signer/x",
                "api_key": "..."}                   → endpoint fallback

The factory is the single place adapter code constructs a transport
from configuration. Tests use the memory kind; production picks s3
or custom_endpoint.
"""
from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable, Protocol

from cortex_sync.runpod_api import (
    HttpTransport, InMemoryTransport, Transport,
)


log = logging.getLogger(__name__)


UrlSigner = Callable[[str], tuple[str, str]]


# ─── boto3-backed S3 signer ───────────────────────────────────────


class S3PresignedSigner:
    """Generates presigned PUT + GET URLs for an S3 (or S3-API-
    compatible) bucket.

    Loads boto3 lazily: import is deferred so test envs without boto3
    don't break at import time. If boto3 is not installed, instances
    of this class raise on construction with a clear message.
    """

    def __init__(
        self, bucket: str, region: str | None = None,
        expires_s: int = 3600,
        endpoint_url: str | None = None,
        aws_access_key_id: str | None = None,
        aws_secret_access_key: str | None = None,
    ):
        try:
            import boto3  # noqa: F401
        except ImportError as e:
            raise RuntimeError(
                "S3PresignedSigner requires boto3. Either install "
                "boto3, or use EndpointPresignedSigner instead "
                "(custom_endpoint transport kind)."
            ) from e
        import boto3
        self.bucket = bucket
        self.region = region or os.environ.get("AWS_REGION", "us-east-1")
        self.expires_s = expires_s
        self.endpoint_url = endpoint_url
        # Build a session client. Credentials default to the standard
        # boto3 chain (env vars, ~/.aws/credentials, instance profile);
        # explicit kwargs override.
        kwargs: dict = {"region_name": self.region}
        if endpoint_url is not None:
            kwargs["endpoint_url"] = endpoint_url
        if aws_access_key_id and aws_secret_access_key:
            kwargs["aws_access_key_id"] = aws_access_key_id
            kwargs["aws_secret_access_key"] = aws_secret_access_key
        self._client = boto3.client("s3", **kwargs)

    def __call__(self, key: str) -> tuple[str, str]:
        upload_url = self._client.generate_presigned_url(
            "put_object",
            Params={"Bucket": self.bucket, "Key": key,
                    "ContentType": "application/octet-stream"},
            ExpiresIn=self.expires_s, HttpMethod="PUT",
        )
        download_url = self._client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=self.expires_s, HttpMethod="GET",
        )
        return upload_url, download_url


# ─── Endpoint-backed signer (urllib only) ─────────────────────────


@dataclass
class EndpointPresignedSigner:
    """Delegates URL minting to an operator-supplied HTTP endpoint.

    Contract — the signer endpoint must:
      - accept POST {signer_url} with body {"key": "<key>"}
      - return 200 with body {"upload_url": "...", "download_url": "..."}
      - return non-200 on failure (we surface the response body)

    Auth is via a Bearer token in the api_key arg (omitted when None).

    Why this exists: in environments that disallow boto3 (security
    scope, embedded runtimes) the operator runs a tiny microservice
    that holds the credentials and signs URLs on behalf of the
    runtime. The runtime needs only urllib + a Bearer token to mint
    URLs, and never sees the underlying cloud credentials.
    """
    signer_url: str
    api_key: str | None = None
    request_timeout_s: int = 10

    def __call__(self, key: str) -> tuple[str, str]:
        body = json.dumps({"key": key}).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(
            self.signer_url, data=body, method="POST", headers=headers,
        )
        try:
            with urllib.request.urlopen(
                req, timeout=self.request_timeout_s,
            ) as resp:
                payload = json.loads(resp.read())
        except urllib.error.HTTPError as e:
            # Read the body so the operator gets a useful diagnostic.
            try:
                detail = e.read().decode("utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                detail = ""
            raise RuntimeError(
                f"signer endpoint {self.signer_url} returned "
                f"{e.code}: {detail}"
            ) from e

        try:
            upload_url = payload["upload_url"]
            download_url = payload["download_url"]
        except KeyError as e:
            raise RuntimeError(
                f"signer endpoint response missing field: {e!s}; "
                f"got {payload!r}"
            ) from e
        return upload_url, download_url


# ─── Factory ──────────────────────────────────────────────────────


def make_transport(spec: dict) -> Transport:
    """Construct a Transport from a config dict.

    Recognized kinds:
      memory             — InMemoryTransport (tests only)
      s3                 — boto3-backed presigned URLs
      custom_endpoint    — urllib + signer microservice
    """
    kind = spec.get("kind")
    if kind == "memory":
        return InMemoryTransport()
    if kind == "s3":
        signer = S3PresignedSigner(
            bucket=spec["bucket"],
            region=spec.get("region"),
            expires_s=int(spec.get("expires_s", 3600)),
            endpoint_url=spec.get("endpoint_url"),
            aws_access_key_id=spec.get("aws_access_key_id"),
            aws_secret_access_key=spec.get("aws_secret_access_key"),
        )
        return HttpTransport(url_signer=signer)
    if kind == "custom_endpoint":
        signer = EndpointPresignedSigner(
            signer_url=spec["signer_url"],
            api_key=spec.get("api_key"),
            request_timeout_s=int(spec.get("request_timeout_s", 10)),
        )
        return HttpTransport(url_signer=signer)
    raise ValueError(
        f"unknown transport kind: {kind!r}. "
        f"Use 'memory', 's3', or 'custom_endpoint'."
    )
