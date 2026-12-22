/// <reference types="vitest/config" />
import { resolve } from "node:path";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Two outputs: the widget page (loaded in an iframe) and embed.js, the loader a host page
// includes. embed.js keeps a stable name so hosts can reference it.
export default defineConfig({
  plugins: [react()],
  build: {
    target: "es2022",
    // Fonts are always served as files: the pages' CSP allows fonts from 'self' only, so an
    // inlined data: font would be blocked. Other small assets keep Vite's default inlining.
    assetsInlineLimit: (file) => (/\.(woff2?|ttf|otf)$/.test(file) ? false : undefined),
    rollupOptions: {
      input: {
        widget: resolve(import.meta.dirname, "widget.html"),
        embed: resolve(import.meta.dirname, "src/embed.ts"),
      },
      output: {
        entryFileNames: (chunk) =>
          chunk.name === "embed" ? "embed.js" : "assets/[name]-[hash].js",
      },
    },
  },
  server: {
    port: 5173,
    // The API in development; in production the pages and API share an origin or CORS allows it.
    proxy: { "/v1": "http://127.0.0.1:8000" },
  },
  test: { environment: "jsdom", include: ["src/**/*.test.{ts,tsx}"] },
});
