/**
 * App router.
 *
 * Routing model:
 *   * Welcome screen at `/` when no language is set.
 *   * Once language is chosen, default route is `/verify`.
 *   * Mode pages live under the shared `<Layout />`.
 *
 * The Welcome → mode transition happens via navigate inside the
 * Welcome page (after setLanguage). The router is otherwise
 * unaware of language state.
 */
import { Navigate, Route, Routes, useLocation } from "react-router-dom";

import { AuthShell } from "@/components/AuthShell";
import { Layout } from "@/components/Layout";
import { useLanguage } from "@/i18n";

import { AdminUsage } from "./pages/AdminUsage";
import { BatchMode } from "./pages/BatchMode";
import { GenerateMode } from "./pages/GenerateMode";
import { RecommendMode } from "./pages/RecommendMode";
import { VerifyMode } from "./pages/VerifyMode";
import { Welcome } from "./pages/Welcome";

export function App() {
  const { lang } = useLanguage();
  const location = useLocation();

  // No language chosen yet → force the welcome screen regardless
  // of the URL the user landed on. The welcome screen is unauthed
  // so we don't gate it behind AuthShell — language picker first,
  // then auth, then the app.
  if (lang === null) {
    return (
      <Routes>
        <Route path="*" element={<Welcome />} />
      </Routes>
    );
  }

  if (location.pathname === "/") {
    return <Navigate to="/verify" replace />;
  }

  return (
    <AuthShell>
      <Routes>
        <Route element={<Layout />}>
          <Route path="/verify" element={<VerifyMode />} />
          <Route path="/generate" element={<GenerateMode />} />
          <Route path="/batch" element={<BatchMode />} />
          <Route path="/recommend" element={<RecommendMode />} />
          <Route path="/admin" element={<AdminUsage />} />
          <Route path="*" element={<Navigate to="/verify" replace />} />
        </Route>
      </Routes>
    </AuthShell>
  );
}
