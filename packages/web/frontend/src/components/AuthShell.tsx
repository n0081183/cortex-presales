/**
 * AuthShell — chooses what to render based on the auth state.
 *
 * Runs the bootstrap /api/whoami request once on mount. While that's
 * in flight, the user sees a thin loading bar instead of the welcome
 * or mode pages — otherwise we'd flash the welcome screen and then
 * jump to the prompt for a privileged deployment.
 *
 * After bootstrap:
 *   * Auth disabled         → render children.
 *   * Token present + valid → render children.
 *   * No token              → render <TokenPrompt />.
 *
 * The whoami call uses React Query with retry: 0 because a 401
 * doesn't deserve a retry; AuthProvider already cleared the token.
 */
import { useEffect } from "react";
import { useQuery } from "@tanstack/react-query";

import { api } from "@/api/client";
import { useAuth } from "@/auth";

import { TokenPrompt } from "./TokenPrompt";

export function AuthShell({ children }: { children: React.ReactNode }) {
  const {
    token, needsToken, bootstrapping, signOut, applyWhoami,
  } = useAuth();

  const { isLoading, isError, isSuccess } = useQuery({
    queryKey: ["whoami", token],
    queryFn: api.whoami,
    retry: false,
    refetchOnWindowFocus: false,
    staleTime: 5 * 60 * 1000,
  });

  // Sync the auth state with the query outcome. Success path is
  // already handled inside `api.whoami` (it pipes the response to
  // the sink). On error we have to clear the token ourselves —
  // the 401 interceptor in the client did that for actual 401s,
  // but other failures (network, 5xx) also need to mark bootstrap
  // as finished or AuthShell stays in skeleton forever.
  useEffect(() => {
    if (!isError) return;
    if (token !== null) {
      // Whoami failed with a stored token: assume the token is bad
      // (the 401 path already called signOut for 401, but other
      // statuses end here). Clear it and re-prompt.
      signOut();
    } else {
      // No token and whoami failed (e.g. server requires auth):
      // mark bootstrap done so `needsToken` flips to true.
      applyWhoami({ user_id: "", auth_disabled: false });
    }
  }, [isError, token, signOut, applyWhoami]);

  // Skeleton ONLY when truly undecided: no token, query in flight.
  if (bootstrapping && isLoading && token === null) {
    return (
      <div
        className="min-h-screen flex items-center justify-center"
        role="status"
        aria-busy="true"
        data-testid="auth-bootstrapping"
      >
        <div className="skeleton h-2 w-32" />
      </div>
    );
  }

  if (needsToken) {
    return <TokenPrompt />;
  }

  // Mark `isSuccess` as used so the compiler doesn't complain in
  // strict mode (linters were flagging it as unused).
  void isSuccess;

  return <>{children}</>;
}
