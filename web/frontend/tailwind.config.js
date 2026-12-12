/** @type {import('tailwindcss').Config} */
export default {
  darkMode: "class",
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        paper: "rgb(var(--paper) / <alpha-value>)",
        surface: "rgb(var(--surface) / <alpha-value>)",
        ink: "rgb(var(--ink) / <alpha-value>)",
        muted: "rgb(var(--muted) / <alpha-value>)",
        rule: "rgb(var(--rule) / <alpha-value>)",
        answered: "rgb(var(--answered) / <alpha-value>)",
        waiting: "rgb(var(--waiting) / <alpha-value>)",
        focus: "rgb(var(--focus) / <alpha-value>)",
        brand: "rgb(var(--brand) / <alpha-value>)",
      },
      fontFamily: {
        display: ['"Bricolage Grotesque"', '"Avenir Next"', "system-ui", "sans-serif"],
        body: ['"Public Sans"', '"Helvetica Neue"', "Arial", "sans-serif"],
        mono: ['"JetBrains Mono"', "ui-monospace", "Menlo", "monospace"],
      },
      keyframes: { slide: { from: { transform: "translateX(-100%)" }, to: { transform: "translateX(300%)" } } },
      animation: { slide: "slide 1.6s ease-in-out infinite" },
    },
  },
  plugins: [],
};
