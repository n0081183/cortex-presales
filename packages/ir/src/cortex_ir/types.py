"""Shared scalar types and ID generators.

ID strategy:
  - run/session/export/sync_run: random 32-hex (UUID4 hex). Time-order is
    derived from created_at, not from the ID itself.
  - chunk_id: SHA-256 of a deterministic content key. Idempotent across
    re-runs; same content -> same ID.
  - bundle_id: human-readable timestamped slug set externally.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import AfterValidator, Field

Locale = Literal["en", "pl"]

ProductId = Annotated[
    str, Field(pattern=r"^[a-z][a-z0-9_]{0,31}$",
               description="Snake-case product identifier.")
]
CapabilityId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
BundleId     = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,127}$")]

Sha256Hex = Annotated[
    str, Field(pattern=r"^[0-9a-f]{64}$",
               description="Lowercase hex-encoded SHA-256.")
]

_HEX32 = r"^[0-9a-f]{32}$"
RunId       = Annotated[str, Field(pattern=_HEX32)]
SessionId   = Annotated[str, Field(pattern=_HEX32)]
ExportId    = Annotated[str, Field(pattern=_HEX32)]
SyncRunId   = Annotated[str, Field(pattern=_HEX32)]

ChunkId = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]

PublicationId = Annotated[str, Field(min_length=1, max_length=128)]
TopicId       = Annotated[str, Field(min_length=1, max_length=128)]


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        raise ValueError("datetime must be timezone-aware (UTC)")
    return dt.astimezone(timezone.utc)


UtcDatetime = Annotated[datetime, AfterValidator(_ensure_utc)]


def utcnow() -> datetime:
    """Single source of 'now' across the system."""
    return datetime.now(timezone.utc)


def new_id() -> str:
    """32-hex random id (UUID4 without dashes)."""
    return uuid4().hex


new_run_id      = new_id
new_session_id  = new_id
new_export_id   = new_id
new_sync_run_id = new_id
