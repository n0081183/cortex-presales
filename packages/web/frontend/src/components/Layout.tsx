/**
 * Layout — the app shell wrapping every mode page.
 *
 * Structure:
 *   ┌─────────────────────────────────────────────────────┐
 *   │  TopBar: title · mode tabs · lang · diag · sync     │
 *   ├─────────────────────────────────────────────────────┤
 *   │  Main: <Outlet />                                   │
 *   │                                                     │
 *   │  ─── SyncLogPanel (collapsible from bottom) ───     │
 *   └─────────────────────────────────────────────────────┘
 *   (DiagnosticsPanel and EvidencePanel render as slide-overs)
 *
 * The mode tabs are wide (each is its own column, label-only) so
 * they read as primary navigation, not as auxiliary actions.
 * Active mode gets a 2px bottom border in the accent color and
 * darker text.
 */
import { NavLink, Outlet } from "react-router-dom";

import { DiagnosticsPanel } from "./DiagnosticsPanel";
import { EvidencePanel } from "./EvidencePanel";
import { SyncLogPanel } from "./SyncLogPanel";

import { useAuth } from "@/auth";
import { useLanguage } from "@/i18n";
import { useUiStore } from "@/store";

const MODES = [
  { path: "/verify", labelKey: "verify" as const },
  { path: "/generate", labelKey: "generate" as const },
  { path: "/batch", labelKey: "batch" as const },
  { path: "/recommend", labelKey: "recommend" as const },
];

export function Layout() {
  const { t, lang, setLanguage } = useLanguage();
  const auth = useAuth();
  const setDiag = useUiStore((s) => s.setDiagnosticsOpen);
  const setSync = useUiStore((s) => s.setSyncLogOpen);
  const syncOpen = useUiStore((s) => s.syncLogOpen);

  return (
    <div className="min-h-screen flex flex-col">
      <header className="bg-white border-b border-zinc-200 sticky top-0 z-20">
        <div className="px-5 h-12 flex items-center gap-6">
          <div className="flex items-center gap-2">
            <div className="w-2 h-2 rounded-sm bg-accent-700" />
            <span className="font-semibold text-sm text-zinc-900">
              {t.app.title}
            </span>
          </div>
          <nav
            className="flex items-center gap-1"
            aria-label="Modes"
            data-testid="mode-nav"
          >
            {MODES.map((m) => (
              <NavLink
                key={m.path}
                to={m.path}
                end={false}
                className={({ isActive }) =>
                  "px-3 h-12 flex items-center text-sm font-medium " +
                  "border-b-2 -mb-px transition-colors " +
                  (isActive
                    ? "border-accent-700 text-zinc-900"
                    : "border-transparent text-zinc-600 hover:text-zinc-900")
                }
                data-testid={`mode-tab-${m.labelKey}`}
              >
                {t.nav.modes[m.labelKey]}
              </NavLink>
            ))}
            {auth.isAdmin ? (
              // Sub-link visually separated from the mode tabs so it
              // doesn't read as a fifth user mode. Smaller font, dot
              // separator, only renders for admins so non-admin
              // users don't see a forbidden link.
              <NavLink
                to="/admin"
                end={false}
                className={({ isActive }) =>
                  "ml-3 pl-3 border-l border-zinc-200 " +
                  "h-12 flex items-center text-xs font-medium " +
                  "uppercase tracking-wide " +
                  (isActive
                    ? "text-accent-700"
                    : "text-zinc-500 hover:text-zinc-900")
                }
                data-testid="mode-tab-admin"
              >
                Admin
              </NavLink>
            ) : null}
          </nav>
          <div className="flex-1" />
          <div className="flex items-center gap-1">
            <div
              className="text-xs border border-zinc-200 rounded overflow-hidden flex"
              role="group"
              aria-label={t.nav.languageSwitch}
            >
              {(["en", "pl"] as const).map((l) => (
                <button
                  key={l}
                  type="button"
                  onClick={() => setLanguage(l)}
                  className={
                    "px-2 py-1 uppercase font-medium " +
                    (lang === l
                      ? "bg-zinc-100 text-zinc-900"
                      : "text-zinc-500 hover:text-zinc-900")
                  }
                  data-testid={`lang-${l}`}
                  aria-pressed={lang === l}
                >
                  {l}
                </button>
              ))}
            </div>
            <button
              type="button"
              onClick={() => setDiag(true)}
              className="btn-ghost text-xs"
              data-testid="open-diagnostics"
            >
              {t.nav.diagnostics}
            </button>
            <button
              type="button"
              onClick={() => setSync(!syncOpen)}
              className="btn-ghost text-xs"
              data-testid="toggle-sync-log"
            >
              {syncOpen ? t.nav.syncLogHide : t.nav.syncLogShow}
            </button>
            <SessionIndicator
              userId={auth.userId}
              authDisabled={auth.authDisabled}
              onSignOut={auth.signOut}
            />
          </div>
        </div>
      </header>

      <main className="flex-1 px-5 py-6 max-w-screen-2xl w-full mx-auto pb-24">
        <Outlet />
      </main>

      {/* Drawers / overlays */}
      <SyncLogPanel />
      <DiagnosticsPanel />
      <EvidencePanel />
    </div>
  );
}

/**
 * SessionIndicator — small pill in the top bar showing the current
 * user. When auth is disabled, shows "no auth" instead of a username
 * so the deployment mode is obvious. The pill is a button: clicking
 * it signs out (when there's a token) or does nothing useful (when
 * auth is disabled).
 */
function SessionIndicator({
  userId,
  authDisabled,
  onSignOut,
}: {
  userId: string | null;
  authDisabled: boolean;
  onSignOut: () => void;
}) {
  if (authDisabled) {
    return (
      <span
        className="text-xs text-zinc-500 border border-zinc-200 rounded px-2 py-1"
        data-testid="session-no-auth"
        title="The server has no auth configured (development mode)"
      >
        no auth
      </span>
    );
  }
  if (!userId) {
    // Bootstrapping or signed out — render a neutral placeholder so
    // the top bar doesn't flicker width.
    return (
      <span className="text-xs text-zinc-300" data-testid="session-empty">
        …
      </span>
    );
  }
  return (
    <button
      type="button"
      onClick={onSignOut}
      className="text-xs flex items-center gap-1.5 border border-zinc-200
                 rounded px-2 py-1 hover:border-zinc-300 hover:bg-zinc-50"
      data-testid="session-signed-in"
      title="Sign out"
    >
      <span className="w-1.5 h-1.5 rounded-full bg-emerald-600" />
      <span className="font-mono text-zinc-700">{userId}</span>
    </button>
  );
}
