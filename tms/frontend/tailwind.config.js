const path = require("path");

/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    path.join(__dirname, "app/**/*.{ts,tsx}"),
    path.join(__dirname, "components/**/*.{ts,tsx}"),
    path.join(__dirname, "lib/**/*.{ts,tsx}"),
  ],
  theme: {
    extend: {
      colors: {
        ink: "#ffffff",
        muted: "#8f8f8f",
        line: "rgba(255, 255, 255, 0.06)",
        brand: "#f5f5f5",
        "brand-dark": "#d4d4d4",
        canvas: "#131313",
        surface: "#161616",
        "surface-2": "#1c1c1c",
        accent: {
          DEFAULT: "#0285ff",
          hover: "#0072e3",
        },
      },
      borderRadius: {
        card: "16px",
        pill: "9999px",
      },
      keyframes: {
        "fade-in": { from: { opacity: "0" }, to: { opacity: "1" } },
        "modal-pop": {
          from: { opacity: "0", transform: "translateY(8px) scale(0.96)" },
          to: { opacity: "1", transform: "translateY(0) scale(1)" },
        },
        "toast-in": {
          from: { opacity: "0", transform: "translateX(16px)" },
          to: { opacity: "1", transform: "translateX(0)" },
        },
        "slide-up": {
          from: { opacity: "0", transform: "translateY(8px)" },
          to: { opacity: "1", transform: "translateY(0)" },
        },
        "slide-in-left": {
          from: { transform: "translateX(-100%)" },
          to: { transform: "translateX(0)" },
        },
      },
      animation: {
        "fade-in": "fade-in .15s ease-out",
        "modal-pop": "modal-pop .18s cubic-bezier(.16,1,.3,1)",
        "toast-in": "toast-in .2s cubic-bezier(.16,1,.3,1)",
        "slide-up": "slide-up .2s ease-out",
        "slide-in-left": "slide-in-left .22s ease-out",
      },
      boxShadow: {
        soft: "0 1px 2px rgba(0,0,0,.4), 0 8px 24px rgba(0,0,0,.4)",
        glow: "0 0 0 1px rgba(255,255,255,.06), 0 8px 30px rgba(0,0,0,.5)",
        "brand-glow": "0 8px 30px rgba(255,255,255,.06)",
      },
      fontFamily: {
        sans: [
          "var(--font-geist-sans)",
          "var(--font-noto-sc)",
          "Inter",
          "PingFang SC",
          "Hiragino Sans GB",
          "Microsoft YaHei",
          "system-ui",
          "-apple-system",
          "sans-serif",
        ],
      },
    },
  },
  plugins: [],
};