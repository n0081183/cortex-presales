import type { Config } from "tailwindcss";

/**
 * Cortex Presales — design tokens.
 *
 * The bar: Tableau / Snowflake / Salesforce. NOT ChatGPT.
 *
 * Palette
 *   * Neutral surface: zinc (zinc-50 → zinc-950). Backgrounds and
 *     text live here.
 *   * Single accent: indigo-700. Used for primary buttons, focus
 *     rings, active tab indicator. NEVER for warnings or success.
 *   * Status: amber-600 (warning), red-700 (error), emerald-700
 *     (success), sky-700 (info). All desaturated; no fluorescent
 *     greens or party-store reds.
 *
 * Typography
 *   * Inter via Google Fonts (loaded in index.html).
 *   * Scale is tight: xs(12)/sm(13)/base(14)/lg(16)/xl(18)/2xl(22).
 *     14px body is the enterprise norm; 16px feels childish here.
 *
 * Spacing & corners
 *   * 4px grid. The base unit (1) = 4px.
 *   * Border radius caps at md (6px). No rounded-2xl / rounded-3xl.
 *   * Shadows: sm on hover/active states; lg only on slide-overs and
 *     dropdowns. Cards have a border, not a shadow.
 */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        sans: [
          "Inter",
          "system-ui",
          "-apple-system",
          "Segoe UI",
          "Roboto",
          "sans-serif",
        ],
        mono: [
          "JetBrains Mono",
          "ui-monospace",
          "SFMono-Regular",
          "monospace",
        ],
      },
      fontSize: {
        xs: ["12px", { lineHeight: "16px" }],
        sm: ["13px", { lineHeight: "18px" }],
        base: ["14px", { lineHeight: "20px" }],
        lg: ["16px", { lineHeight: "22px" }],
        xl: ["18px", { lineHeight: "24px" }],
        "2xl": ["22px", { lineHeight: "28px" }],
        "3xl": ["28px", { lineHeight: "34px" }],
      },
      colors: {
        accent: {
          50: "#eef2ff",
          100: "#e0e7ff",
          200: "#c7d2fe",
          300: "#a5b4fc",
          400: "#818cf8",
          500: "#6366f1",
          600: "#4f46e5",
          700: "#4338ca",
          800: "#3730a3",
          900: "#312e81",
        },
      },
      borderRadius: {
        none: "0",
        sm: "2px",
        DEFAULT: "4px",
        md: "6px",
        lg: "8px",
      },
      boxShadow: {
        sm: "0 1px 2px rgba(0,0,0,0.04)",
        lg: "0 10px 30px rgba(0,0,0,0.08)",
        none: "none",
      },
    },
  },
  plugins: [],
} satisfies Config;
