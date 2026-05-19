/**
 * Welcome — first screen the user sees, before any mode.
 *
 * Asks for the language and persists it. The two language buttons
 * are deliberately large and equal-weight (no "default"): the
 * Polish-speaking sales engineer and the English-speaking one are
 * peer users, and pre-selecting English would feel American-centric
 * for a tool that explicitly supports both.
 *
 * Routing: this page is rendered only when `lang === null` (see
 * App.tsx). After picking, `setLanguage` flips state and the route
 * navigates to /verify automatically.
 */
import { useNavigate } from "react-router-dom";

import { useLanguage } from "@/i18n";
import en from "@/i18n/en";
import pl from "@/i18n/pl";
import type { Language } from "@/api/types";

export function Welcome() {
  const { setLanguage } = useLanguage();
  const navigate = useNavigate();

  function choose(lang: Language) {
    setLanguage(lang);
    navigate("/verify", { replace: true });
  }

  return (
    <div className="min-h-screen flex items-center justify-center px-4
                    bg-zinc-50">
      <main
        className="card max-w-xl w-full px-8 py-10"
        data-testid="welcome-page"
      >
        <div className="flex items-center gap-2 mb-6">
          <div className="w-2 h-2 rounded-sm bg-accent-700" />
          <span className="font-semibold text-sm">Cortex Presales</span>
        </div>
        <h1 className="text-2xl font-semibold mb-2">
          {en.welcome.headline} · {pl.welcome.headline}
        </h1>
        <p className="text-sm text-zinc-600 mb-1">
          {en.welcome.subhead}
        </p>
        <p className="text-sm text-zinc-600 mb-8">
          {pl.welcome.subhead}
        </p>

        <fieldset className="space-y-3">
          <legend className="label">
            {en.welcome.chooseLanguage} · {pl.welcome.chooseLanguage}
          </legend>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <button
              type="button"
              onClick={() => choose("en")}
              className="card px-5 py-4 text-left hover:border-accent-600
                         transition-colors focus-visible:ring-2
                         ring-accent-600 ring-offset-1"
              data-testid="choose-en"
            >
              <p className="text-sm font-medium">English</p>
              <p className="text-xs text-zinc-500 mt-0.5">EN</p>
            </button>
            <button
              type="button"
              onClick={() => choose("pl")}
              className="card px-5 py-4 text-left hover:border-accent-600
                         transition-colors focus-visible:ring-2
                         ring-accent-600 ring-offset-1"
              data-testid="choose-pl"
            >
              <p className="text-sm font-medium">Polski</p>
              <p className="text-xs text-zinc-500 mt-0.5">PL</p>
            </button>
          </div>
        </fieldset>

        <p className="text-xs text-zinc-400 mt-8 pt-4 border-t border-zinc-100">
          {en.app.poweredBy}
        </p>
      </main>
    </div>
  );
}
