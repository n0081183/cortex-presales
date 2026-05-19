/**
 * i18n runtime.
 *
 * `LanguageProvider` wraps the app and surfaces the current language
 * + a `t(...)` accessor. The hook returns three things:
 *
 *   - `lang`: the current Language ('en' | 'pl')
 *   - `t`: the typed bundle (use as `t.verify.title` etc.) — no
 *          stringly-typed keys; TypeScript catches every typo.
 *   - `setLanguage(lang)`: change the language and persist it.
 *
 * The bundle's strings carry `{name}` placeholders. To interpolate,
 * use the small `fmt` helper: `fmt(t.batch.extractedCount, {n: 5,
 * filename: 'rfp.pdf'})`. We keep this as a separate helper rather
 * than a templated React component because the templated form makes
 * cell-level string concatenation in tables awkward.
 */
import {
  createContext, useContext, useEffect, useMemo, useState,
} from "react";

import en from "./en";
import pl from "./pl";
import type { Language, Translations } from "./types";

const BUNDLES: Record<Language, Translations> = { en, pl };

interface LanguageContextValue {
  lang: Language | null;
  t: Translations;
  setLanguage: (lang: Language) => void;
  clearLanguage: () => void;
}

const LanguageContext = createContext<LanguageContextValue | null>(null);

const STORAGE_KEY = "cortex-presales.language";

function readPersisted(): Language | null {
  if (typeof localStorage === "undefined") return null;
  const raw = localStorage.getItem(STORAGE_KEY);
  return raw === "en" || raw === "pl" ? raw : null;
}

interface LanguageProviderProps {
  initialLanguage?: Language | null;
  children: React.ReactNode;
}

export function LanguageProvider({
  initialLanguage,
  children,
}: LanguageProviderProps) {
  const [lang, setLang] = useState<Language | null>(
    initialLanguage ?? readPersisted(),
  );

  const value = useMemo<LanguageContextValue>(() => {
    return {
      lang,
      // When language is unset (the welcome screen flow), fall back
      // to the English bundle so any component that reads `t` still
      // gets stable strings.
      t: BUNDLES[lang ?? "en"],
      setLanguage: (next: Language) => {
        try {
          localStorage.setItem(STORAGE_KEY, next);
        } catch {
          // Private mode / quota — silent fallback.
        }
        setLang(next);
      },
      clearLanguage: () => {
        try {
          localStorage.removeItem(STORAGE_KEY);
        } catch {
          // ignored
        }
        setLang(null);
      },
    };
  }, [lang]);

  // Reflect the chosen language on <html> so browser AT and CSS
  // pseudo-selectors (`:lang(pl)`) work as expected.
  useEffect(() => {
    if (typeof document !== "undefined" && lang) {
      document.documentElement.lang = lang;
    }
  }, [lang]);

  return (
    <LanguageContext.Provider value={value}>
      {children}
    </LanguageContext.Provider>
  );
}

export function useLanguage(): LanguageContextValue {
  const ctx = useContext(LanguageContext);
  if (ctx === null) {
    throw new Error(
      "useLanguage must be used inside <LanguageProvider>",
    );
  }
  return ctx;
}

/**
 * String interpolation. Replaces `{name}` placeholders with the
 * stringified values from `vars`. Unknown placeholders pass through
 * untouched so an outdated bundle doesn't crash the UI.
 *
 *     fmt("Hello, {who}!", { who: "world" })  → "Hello, world!"
 */
export function fmt(
  template: string,
  vars: Record<string, string | number>,
): string {
  return template.replace(/\{(\w+)\}/g, (_, key) => {
    if (key in vars) return String(vars[key]);
    return `{${key}}`;
  });
}
