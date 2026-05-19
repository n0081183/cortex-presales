"""HTTP bearer-token authentication for the web API.

Three modes, selected by environment:

  ``CORTEX_WEB_TOKENS``
    JSON object mapping token → user_id. The richest mode; supports
    multiple users with distinct audit identities. Example::

        CORTEX_WEB_TOKENS='{"abc123": "alice", "xyz789": "bob"}'

  ``CORTEX_WEB_TOKEN`` (+ optional ``CORTEX_WEB_USER``)
    Single shared token. Convenient for a one-user deployment. If
    ``CORTEX_WEB_USER`` is unset, audit rows are stamped with
    ``"shared"``.

  *neither*
    Auth is disabled — every request resolves to ``user_id="anonymous"``
    with no header required. Intended ONLY for local development and
    the test suite. The deployment-time check in
    :func:`load_token_registry` logs a warning so this can't be
    confused with production.

The contract upward is :class:`AuthContext`, a small dataclass with
``user_id``, ``token_hash`` (sha256 hex prefix, useful for audit
joins without leaking the token), and ``auth_disabled`` (true when
we're in "no env vars" mode so callers can render a banner).

Tokens are compared with :func:`hmac.compare_digest` to keep timing
attacks out of the picture even though one-shot HTTP RTT dwarfs any
realistic delta.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
from dataclasses import dataclass
from typing import Mapping

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class AuthContext:
    """Result of authentication.

    ``user_id``  identity for audit logging. ``"anonymous"`` when auth
        is disabled.
    ``token_hash``  sha256(token)[:16] hex. ``None`` when auth is
        disabled — there is no token to hash.
    ``auth_disabled``  True if neither ``CORTEX_WEB_TOKENS`` nor
        ``CORTEX_WEB_TOKEN`` was set at startup.
    ``is_admin``  True if ``user_id`` is in ``CORTEX_WEB_ADMINS``,
        OR if auth is disabled (the dev/test path is implicitly
        super-user so an operator can poke at /api/admin/* without
        configuring tokens).
    """
    user_id: str
    token_hash: str | None
    auth_disabled: bool
    is_admin: bool = False


@dataclass(frozen=True)
class TokenRegistry:
    """In-memory token → user mapping built at startup.

    Held by the app via the ``app.state.token_registry`` slot so the
    dependency can fetch it without a module-global.

    ``admins`` is a frozenset of user_ids granted admin access (read
    from ``CORTEX_WEB_ADMINS`` — a JSON list of strings). Empty when
    not configured; the dependency also treats auth-disabled mode as
    admin-true so dev work isn't gated.
    """
    tokens: Mapping[str, str]  # token → user_id
    enabled: bool
    admins: frozenset[str] = frozenset()

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "TokenRegistry":
        env = env if env is not None else os.environ
        admins = _load_admins(env)
        raw_map = env.get("CORTEX_WEB_TOKENS")
        if raw_map:
            try:
                parsed = json.loads(raw_map)
            except json.JSONDecodeError as e:
                raise RuntimeError(
                    f"CORTEX_WEB_TOKENS is not valid JSON: {e}"
                ) from e
            if not isinstance(parsed, dict) or not all(
                isinstance(k, str) and isinstance(v, str)
                for k, v in parsed.items()
            ):
                raise RuntimeError(
                    "CORTEX_WEB_TOKENS must be a JSON object of "
                    "string-to-string entries"
                )
            return cls(tokens=dict(parsed), enabled=True, admins=admins)

        single = env.get("CORTEX_WEB_TOKEN")
        if single:
            user = env.get("CORTEX_WEB_USER", "shared")
            return cls(
                tokens={single: user}, enabled=True, admins=admins,
            )

        log.warning(
            "auth is DISABLED — CORTEX_WEB_TOKEN(S) not set. "
            "This is fine for development but unsafe for production."
        )
        return cls(tokens={}, enabled=False, admins=admins)


def _load_admins(env: Mapping[str, str]) -> frozenset[str]:
    """Parse ``CORTEX_WEB_ADMINS`` (JSON list of user_ids).

    Returns an empty frozenset when unset. We raise on malformed
    input — silent fallback would let a deployment think it had no
    admins when really it had a typo.
    """
    raw = env.get("CORTEX_WEB_ADMINS")
    if not raw:
        return frozenset()
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as e:
        raise RuntimeError(
            f"CORTEX_WEB_ADMINS is not valid JSON: {e}"
        ) from e
    if not isinstance(parsed, list) or not all(
        isinstance(x, str) for x in parsed
    ):
        raise RuntimeError(
            "CORTEX_WEB_ADMINS must be a JSON array of user_id strings"
        )
    return frozenset(parsed)


def _hash_token(token: str) -> str:
    """Stable, non-reversible token tag for audit joins."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]


def _resolve(token: str, registry: TokenRegistry) -> str | None:
    """Return user_id for a token, or None if no match.

    Uses hmac.compare_digest per registered token to make a timing
    attack uniform across registry size. With dozens of users this is
    plenty; if the registry grew to thousands we'd switch to a
    constant-time hashtable lookup over hashed keys.
    """
    for known_token, user_id in registry.tokens.items():
        if hmac.compare_digest(known_token, token):
            return user_id
    return None


# Auto-error=False lets us produce our own 401 body shape and lets
# the disabled-auth path skip the header entirely.
_bearer = HTTPBearer(auto_error=False)


def get_auth(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> AuthContext:
    """FastAPI dependency that resolves the request's :class:`AuthContext`.

    Pulls the :class:`TokenRegistry` from ``request.app.state``; the
    app initialiser puts it there during ``build_app``.
    """
    registry: TokenRegistry = request.app.state.token_registry
    if not registry.enabled:
        # Dev/test mode is implicitly admin so the dashboards aren't
        # blocked for a single-operator local run. Production
        # operators are expected to configure tokens + admins.
        return AuthContext(
            user_id="anonymous", token_hash=None,
            auth_disabled=True, is_admin=True,
        )
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=401,
            detail="missing or malformed Authorization header",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user_id = _resolve(credentials.credentials, registry)
    if user_id is None:
        raise HTTPException(
            status_code=401,
            detail="invalid bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return AuthContext(
        user_id=user_id,
        token_hash=_hash_token(credentials.credentials),
        auth_disabled=False,
        is_admin=user_id in registry.admins,
    )


def require_admin(
    auth: AuthContext = Depends(get_auth),
) -> AuthContext:
    """Dependency that 403s when the caller isn't an admin.

    Uses 403 (Forbidden), not 401 (Unauthorized) — the caller is
    authenticated, just lacks the role.
    """
    if not auth.is_admin:
        raise HTTPException(
            status_code=403, detail="admin role required",
        )
    return auth
