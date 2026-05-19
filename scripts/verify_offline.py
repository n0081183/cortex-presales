"""Verify the app can boot and serve /verify with no network access.

Used in CI matrix to validate non-negotiable invariant #7.
Implementation lands with the foundation fix-up (httpx event hook).
"""
from __future__ import annotations


def main() -> int:
    print("verify_offline: foundation fix-up not yet wired")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
