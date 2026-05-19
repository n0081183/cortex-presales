/**
 * AuthProvider — bearer-token session for the web UI.
 *
 * Storage decision: ``sessionStorage`` (not ``localStorage``). Tokens
 * shouldn't survive a browser close — operators get re-prompted on
 * the next visit. The performance cost is one extra prompt; the
 * security upside is no token left on a coffee-shop laptop. If a
 * given customer prefers persistence, we can add an opt-in toggle
 * without changing this shape.
 *
 * Flow:
 *   1. App boots. AuthProvider reads ``sessionStorage[KEY]``.
 *   2. If no token, AuthProvider sets ``needsToken=true`` — Layout
 *      renders the prompt overlay instead of the mode pages.
 *   3. The first useQuery for /api/whoami fires once a token is set.
 *      ``user_id`` / ``auth_disabled`` flow into the Layout indicator.
 *   4. On a 401 from any request, AuthProvider clears the token and
 *      re-prompts. The api client surfaces 401 via the global onError
 *      handler the provider registered.
 *
 * The "auth disabled" path: when /api/whoami returns
 * ``auth_disabled: true``, we render a small "no auth" pill and skip
 * the prompt entirely. This is the local-dev mode where the operator
 * runs the server with no env vars.
 */
import {
  createContext, useCallback, useContext, useEffect, useMemo, useState,
} from "react";

const KEY = "cortex-presales.token";

export interface AuthState {
  /** The current bearer token, or null when not signed in. */
  token: string | null;
  /** True until we've checked /api/whoami at least once. */
  bootstrapping: boolean;
  /** The user_id from /api/whoami, or null when we don't know yet. */
  userId: string | null;
  /** True when the server has no auth configured (dev mode). */
  authDisabled: boolean;
  /** True when the user has the admin role (Wave P). */
  isAdmin: boolean;
  /** The prompt overlay is visible (needs a token to proceed). */
  needsToken: boolean;
}

interface AuthContextValue extends AuthState {
  /** Persist a token (e.g. after the prompt) and trigger a refetch. */
  setToken: (token: string) => void;
  /** Clear the token and re-prompt. Called on 401 or explicit sign-out. */
  signOut: () => void;
  /** Called by the API client to mark a known-good identity. */
  applyWhoami: (info: {
    user_id: string; auth_disabled: boolean; is_admin?: boolean;
  }) => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

function readPersisted(): string | null {
  try {
    return sessionStorage.getItem(KEY);
  } catch {
    return null;
  }
}

interface AuthProviderProps {
  /** Optional initial token for tests (bypasses sessionStorage). */
  initialToken?: string | null;
  children: React.ReactNode;
}

export function AuthProvider({
  initialToken, children,
}: AuthProviderProps) {
  const [token, setTokenState] = useState<string | null>(
    initialToken !== undefined ? initialToken : readPersisted(),
  );
  const [userId, setUserId] = useState<string | null>(null);
  const [authDisabled, setAuthDisabled] = useState(false);
  const [isAdmin, setIsAdmin] = useState(false);
  const [bootstrapping, setBootstrapping] = useState(true);

  const setToken = useCallback((next: string) => {
    try {
      sessionStorage.setItem(KEY, next);
    } catch {
      // Private mode / quota — fall through; the session still works
      // in-memory, just won't survive a reload.
    }
    setTokenState(next);
    setUserId(null);  // force whoami refresh
    setBootstrapping(true);
  }, []);

  const signOut = useCallback(() => {
    try {
      sessionStorage.removeItem(KEY);
    } catch {
      // ignored
    }
    setTokenState(null);
    setUserId(null);
    setAuthDisabled(false);
    setIsAdmin(false);
    setBootstrapping(false);
  }, []);

  const applyWhoami = useCallback(
    (info: {
      user_id: string; auth_disabled: boolean; is_admin?: boolean;
    }) => {
      setUserId(info.user_id);
      setAuthDisabled(info.auth_disabled);
      // Older server builds may not return is_admin; default to false
      // for safety so non-admin UIs aren't exposed.
      setIsAdmin(Boolean(info.is_admin));
      setBootstrapping(false);
    },
    [],
  );

  // Wire the api client to this auth context.
  //
  // The sink is registered ONCE on mount (empty deps) and only
  // unregistered on unmount. Re-registering on every token change
  // creates a null window: React runs the cleanup (sink = null)
  // before the new effect (sink = updated fn), and React Query can
  // fire a request in that gap — sending a naked request and
  // triggering a 401 loop even though the token was just set.
  //
  // getToken reads sessionStorage directly instead of closing over
  // `token`. sessionStorage is written by setToken *synchronously
  // before* the React state update, so it is always at least as
  // current as the React render cycle. signOut and applyWhoami are
  // created with useCallback([]) and reference only stable setState
  // setters, so they are safe to capture on mount without going
  // stale.
  useEffect(() => {
    __setAuthSink({
      getToken: () => {
        try {
          return sessionStorage.getItem(KEY);
        } catch {
          return null;
        }
      },
      onUnauthorized: signOut,
      onWhoami: applyWhoami,
    });
    return () => __setAuthSink(null);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []); // intentionally empty: sink is stable for the lifetime of AuthProvider

  const value = useMemo<AuthContextValue>(() => ({
    token,
    bootstrapping,
    userId,
    authDisabled,
    isAdmin,
    needsToken:
      !bootstrapping &&
      token === null &&
      !authDisabled,
    setToken, signOut, applyWhoami,
  }), [
    token, bootstrapping, userId, authDisabled, isAdmin,
    setToken, signOut, applyWhoami,
  ]);

  return (
    <AuthContext.Provider value={value}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be inside <AuthProvider>");
  return ctx;
}

// ─── Module-level sink used by the api client ──────────────────────
//
// React Query's queryFn runs outside React. We expose a tiny mutable
// sink the AuthProvider registers, so the client can read the token
// and signal 401s without importing useAuth (which is a hook).

interface AuthSink {
  getToken: () => string | null;
  onUnauthorized: () => void;
  onWhoami: (info: { user_id: string; auth_disabled: boolean }) => void;
}

let sink: AuthSink | null = null;

export function __setAuthSink(s: AuthSink | null): void {
  sink = s;
}

export function __getAuthSink(): AuthSink | null {
  return sink;
}
