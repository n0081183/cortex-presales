"""Per-request audit helper.

The pipeline-level :class:`AuditWriter` already stores ``audit_log``
rows tagged by ``stage`` and ``run_id``. We piggy-back: every API
write call appends an extra row with ``stage="web_request"`` whose
``ir_json`` payload carries the request metadata we care about for
per-user retrospection:

  * ``user_id`` — the authenticated identity (or ``"anonymous"``).
  * ``token_hash`` — sha256(token)[:16], or null when auth is off.
  * ``endpoint`` — e.g. ``"verify"``, ``"generate"``, ``"batch_run"``.
  * ``run_id`` — the verify/generate/batch identifier this request
    produced. Lets queries like "what did Alice run last week" join
    onto the existing IR audit rows.
  * ``language`` and ``product_scope`` — useful for slicing
    calibration health by audience.

We deliberately keep this in a tiny module rather than scattering
audit calls through api.py: the call sites stay readable
(``record_web_request(audit, ctx, endpoint="verify", run_id=...)``)
and there's one place to extend the payload when more fields matter.
"""
from __future__ import annotations

from typing import Any

from cortex_audit.writer import AuditWriter

from cortex_web.auth import AuthContext


def record_web_request(
    audit: AuditWriter,
    auth: AuthContext,
    *,
    endpoint: str,
    run_id: str,
    duration_ms: int | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    """Append a single ``web_request`` row tagged with the user.

    ``duration_ms`` is propagated both to the structured IR payload
    (so admin queries can read it without joining tables) and to the
    AuditWriter's native ``duration_ms`` column (which already exists
    in the schema and is convenient for plain-SQL analytics).

    Swallows audit-write failures (logs them via :class:`AuditWriter`
    internals if it raises) — losing an audit row should never break
    a user request. Whether to make this strict in the future is a
    deployment policy call.
    """
    payload: dict[str, Any] = {
        "user_id": auth.user_id,
        "token_hash": auth.token_hash,
        "auth_disabled": auth.auth_disabled,
        "endpoint": endpoint,
    }
    if duration_ms is not None:
        payload["duration_ms"] = duration_ms
    if extra:
        payload.update(extra)
    try:
        audit.append(
            run_id=run_id,
            stage="web_request",
            ir=payload,
            duration_ms=duration_ms,
        )
    except Exception:  # noqa: BLE001
        # Audit writes shouldn't take down the request. The audit
        # layer logs the underlying error itself.
        pass
