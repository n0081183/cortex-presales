"""Check modules. Each module exports a ``checks()`` function
returning a list of zero-arg callables, each producing one
:class:`~cortex_doctor._base.CheckResult`.

The runner imports each module and calls its ``checks()``; results
are appended in module order so the report's layout is stable.
"""
from cortex_doctor.checks import (
    artifacts,
    dependencies,
    environment,
    permissions,
    ports,
    workspace,
)


def all_check_modules():
    """Ordered list of check modules. Order is the order they
    appear in the human report; chosen to match the user's mental
    model: "what's my computer → what's installed → what's on disk →
    what can I touch → what ports are free"."""
    return [
        environment,
        dependencies,
        workspace,
        artifacts,
        permissions,
        ports,
    ]


__all__ = ["all_check_modules"]
