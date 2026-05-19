/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    "../api/src/cortex_api/templates/**/*.html",
  ],
  theme: { extend: {} },
  plugins: [
    require("@tailwindcss/forms"),
    require("@tailwindcss/typography"),
  ],
};
