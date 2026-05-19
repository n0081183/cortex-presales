"""Tests for ``cortex_doctor._base``.

Asserts the shape of CheckResult/DoctorReport, the status
aggregation logic (which the CLI consults for exit codes), and the
small helpers like ``port_is_free`` and ``time_check``.

Status aggregation is the hottest area to test: a wrong rollup
means the doctor returns the wrong exit code, which means CI lies.
"""
from __future__ import annotations

import time

from cortex_doctor._base import (
    CheckResult, DoctorReport, Severity, port_is_free, time_check,
    utc_now_iso,
)


def _r(name, sev, **kw):
    """Tiny factory: keeps tests under 80 columns."""
    return CheckResult(
        name=name, category=kw.get("category", "test"),
        severity=sev, summary=kw.get("summary", name),
    )


def _report(results):
    return DoctorReport(
        started_at="2024-01-01T00:00:00+00:00",
        finished_at="2024-01-01T00:00:01+00:00",
        hostname="testhost", workspace="/tmp/ws",
        results=results,
    )


def test_status_ready_when_all_ok():
    r = _report([_r("a", Severity.OK), _r("b", Severity.OK)])
    assert r.status == "ready"
    assert r.is_ready
    assert r.exit_code == 0


def test_status_ready_with_info_only():
    """INFO is purely informational and must not change the status."""
    r = _report([_r("a", Severity.OK), _r("b", Severity.INFO)])
    assert r.status == "ready"


def test_status_degraded_with_warn():
    r = _report([_r("a", Severity.OK), _r("b", Severity.WARN)])
    assert r.status == "degraded"
    assert r.is_ready          # degraded still starts
    assert r.exit_code == 0


def test_status_blocked_with_any_error():
    """Even one ERROR among many OKs flips status to blocked."""
    r = _report([
        _r("a", Severity.OK), _r("b", Severity.WARN),
        _r("c", Severity.ERROR), _r("d", Severity.OK),
    ])
    assert r.status == "blocked"
    assert not r.is_ready
    assert r.exit_code == 1


def test_counts_histogram():
    r = _report([
        _r("a", Severity.OK), _r("b", Severity.OK),
        _r("c", Severity.WARN), _r("d", Severity.ERROR),
        _r("e", Severity.INFO),
    ])
    counts = r.counts()
    assert counts == {"ok": 2, "info": 1, "warn": 1, "error": 1}


def test_check_result_to_dict_is_json_safe():
    """Severity must serialize to its string value, not a repr."""
    import json
    r = _r("foo", Severity.WARN, summary="oops")
    d = r.to_dict()
    assert d["severity"] == "warn"
    # JSON round-trips without an encoder hook.
    assert json.loads(json.dumps(d))["severity"] == "warn"


def test_report_to_dict_round_trip():
    import json
    rep = _report([_r("a", Severity.OK), _r("b", Severity.ERROR)])
    serialized = json.dumps(rep.to_dict())
    parsed = json.loads(serialized)
    assert parsed["status"] == "blocked"
    assert len(parsed["results"]) == 2


def test_time_check_decorator_populates_elapsed_ms():
    """The decorator should produce a result whose elapsed_ms is at
    least the sleep duration. Bound generously to avoid CI flakes."""

    @time_check
    def slow_check():
        time.sleep(0.05)  # 50ms
        return CheckResult(
            name="slow", category="test",
            severity=Severity.OK, summary="zzz",
        )

    r = slow_check()
    # 50ms sleep ± OS jitter. Sub-100ms is a safe ceiling.
    assert r.elapsed_ms >= 40
    assert r.elapsed_ms < 1000


def test_time_check_passes_through_non_check_results():
    """If a wrapped function returns something other than a
    CheckResult (e.g. a FixResult), the decorator should not blow
    up — it just returns the value unchanged."""

    @time_check
    def returns_dict():
        return {"hello": "world"}

    assert returns_dict() == {"hello": "world"}


def test_port_is_free_for_high_random_port():
    """A high ephemeral port chosen by the OS is, by definition,
    free at the moment of probing. Use port 0 + getsockname to
    ask the OS for one, then immediately probe it."""
    import socket
    sock = socket.socket()
    try:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    finally:
        sock.close()
    # Port is now released; should be bindable again.
    assert port_is_free("127.0.0.1", port) is True


def test_port_is_free_returns_false_when_taken():
    """Bind a socket, then assert port_is_free returns False for
    the port while the socket is still open."""
    import socket
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    port = sock.getsockname()[1]
    try:
        assert port_is_free("127.0.0.1", port) is False
    finally:
        sock.close()


def test_utc_now_iso_shape():
    """Stable ISO-8601 with seconds precision, UTC zone."""
    s = utc_now_iso()
    # 2024-01-01T00:00:00+00:00 → 25 chars
    assert len(s) == 25
    assert s.endswith("+00:00")
    assert "T" in s
