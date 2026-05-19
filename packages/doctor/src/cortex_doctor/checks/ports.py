"""Port-binding checks.

The web backend listens on a configurable port (default 8000). We
attempt to bind it briefly; if we can't, we report a WARN with the
likely cause (something else is listening, or the port is
privileged). We don't ERROR — the user can always start the server
on a different port via ``PORT=...``.

Implementation note: we use the helper :func:`~cortex_doctor._base.port_is_free`
so tests can stub it out without spinning real sockets.
"""
from __future__ import annotations

import os

from cortex_doctor._base import (
    CheckResult, Severity, port_is_free, time_check,
)
from cortex_doctor.constants import DEFAULT_WEB_PORT


@time_check
def check_web_port_free() -> CheckResult:
    """Bindable means we can start the web server here.

    Privileged ports (< 1024) need root on POSIX. We don't even try
    those — the default is 8000 so it's not normally an issue, but
    if someone overrides PORT=80 we report a clearer error than
    "Permission denied"."""
    port = int(os.environ.get("PORT", DEFAULT_WEB_PORT))
    if port < 1 or port > 65535:
        return CheckResult(
            name="web-port", category="ports",
            severity=Severity.ERROR,
            summary=f"$PORT={port} out of range [1, 65535]",
            fix_hint="Set PORT to a valid TCP port.",
        )
    if port < 1024 and os.name == "posix" and os.geteuid() != 0:
        return CheckResult(
            name="web-port", category="ports",
            severity=Severity.WARN,
            summary=f"port {port} is privileged",
            detail=(
                "Ports below 1024 require root on POSIX. Either run "
                "the server as root (not recommended) or use a "
                "reverse proxy to map a privileged port to "
                "something >= 1024."
            ),
            fix_hint="Set PORT to a value >= 1024.",
        )
    if not port_is_free("127.0.0.1", port):
        return CheckResult(
            name="web-port", category="ports",
            severity=Severity.WARN,
            summary=f"port {port} appears to be in use",
            detail=(
                "Another process is listening here. The server can "
                "start on a different port; this is informational."
            ),
            fix_hint=(
                f"Find the listener with `lsof -i :{port}` (POSIX) "
                f"or `netstat -ano | findstr :{port}` (Windows), or "
                "set PORT to an unused port."
            ),
        )
    return CheckResult(
        name="web-port", category="ports",
        severity=Severity.OK,
        summary=f"port {port} bindable",
    )


def checks():
    return [check_web_port_free]
