/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The ops console: a standalone single-page app, deployed on its own (see Dockerfile).
// In development /v1 goes to the local API; in production set VITE_API_BASE, or serve the
// console behind the same origin as the API.
export default defineConfig({
  plugins: [react()],
  build: {
    target: "es2022",
    // Fonts are always served as files: the pages' CSP allows fonts from 'self' only, so an
    // inlined data: font would be blocked. Other small assets keep Vite's default inlining.
    assetsInlineLimit: (file) => (/\.(woff2?|ttf|otf)$/.test(file) ? false : undefined),
  },
  server: { port: 5174, proxy: { "/v1": "http://127.0.0.1:8000" } },
  preview: { port: 4174 },
  test: { environment: "jsdom", include: ["src/**/*.test.{ts,tsx}"] },
});
