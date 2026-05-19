"""Unit-level coverage of the gate primitives.

Note: end-to-end gate behavior (request → contextvar → outbound httpx
blocked) is intentionally NOT tested here — it's W3/W4 of the review and
lands in the foundation fix-up phase via tests/integration/test_offline_mode.py.
"""
from cortex_api.middleware.network_gate import (
    OfflineModeViolation, is_online_permitted,
)


def test_violation_class_is_runtimeerror():
    assert issubclass(OfflineModeViolation, RuntimeError)


def test_is_online_permitted_defaults_false_outside_request():
    assert is_online_permitted() is False
