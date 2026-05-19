/**
 * TokenPrompt — full-screen overlay that asks for a bearer token.
 *
 * Rendered by AuthShell when the AuthProvider says ``needsToken``.
 * The token is held only on this component's local state until the
 * user submits; submission calls ``setToken`` on the AuthProvider,
 * which persists to sessionStorage and triggers re-mount.
 *
 * Trim-and-validate logic: we strip leading "Bearer " prefixes that
 * users sometimes paste from API tooling. Empty input is blocked
 * client-side because submitting it would cause an immediate 401
 * loop.
 *
 * The form is a real <form> with onSubmit so Enter works as expected.
 */
import { useState } from "react";

import { useAuth } from "@/auth";

export function TokenPrompt() {
  const { setToken } = useAuth();
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);

  function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    let cleaned = value.trim();
    // Tolerate pasted "Bearer XXX" tokens.
    if (cleaned.toLowerCase().startsWith("bearer ")) {
      cleaned = cleaned.slice(7).trim();
    }
    if (cleaned.length === 0) {
      setError("Token cannot be empty");
      return;
    }
    setToken(cleaned);
  }

  return (
    <div
      className="min-h-screen flex items-center justify-center px-4 bg-zinc-50"
      role="dialog"
      aria-modal="true"
      aria-labelledby="token-prompt-title"
      data-testid="token-prompt"
    >
      <form
        onSubmit={onSubmit}
        className="card max-w-md w-full px-8 py-7"
        noValidate
      >
        <div className="flex items-center gap-2 mb-4">
          <div className="w-2 h-2 rounded-sm bg-accent-700" />
          <span className="font-semibold text-sm">Cortex Presales</span>
        </div>
        <h1
          id="token-prompt-title"
          className="text-lg font-semibold mb-1"
        >
          Sign in
        </h1>
        <p className="text-sm text-zinc-600 mb-5">
          This deployment is access-controlled. Paste the bearer token
          your operator gave you to continue.
        </p>
        <label className="label" htmlFor="token-input">
          Bearer token
        </label>
        <input
          id="token-input"
          type="password"
          autoComplete="off"
          autoFocus
          className="input font-mono"
          placeholder="paste token"
          value={value}
          onChange={(e) => {
            setValue(e.target.value);
            if (error) setError(null);
          }}
          data-testid="token-prompt-input"
        />
        {error ? (
          <p
            role="alert"
            className="mt-1 text-xs text-red-700"
            data-testid="token-prompt-error"
          >
            {error}
          </p>
        ) : null}
        <div className="mt-4 flex justify-end">
          <button
            type="submit"
            className="btn-primary"
            data-testid="token-prompt-submit"
          >
            Continue
          </button>
        </div>
        <p className="text-xs text-zinc-400 mt-6 pt-4 border-t border-zinc-100">
          The token is stored in <code>sessionStorage</code> and
          cleared when you close the browser.
        </p>
      </form>
    </div>
  );
}
