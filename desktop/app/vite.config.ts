import { defineConfig } from "vitest/config";
import { svelte } from "@sveltejs/vite-plugin-svelte";

// The Tauri webview serves this bundle from its own origin under a `self`-only CSP, so every
// asset (fonts, workers, chunks) must be emitted as a same-origin file — never a blob:/data: script.
// The website's docs, shown (and copied) from Help — never fetched. Overridable at build time.
const DOCS_URL = process.env.VITE_CG_DOCS_URL || "https://github.com/jvattimo1/canongraph#readme";

export default defineConfig({
  plugins: [svelte()],
  define: { "import.meta.env.VITE_CG_DOCS_URL": JSON.stringify(DOCS_URL) },
  base: "./",
  clearScreen: false,
  server: { port: 5199, strictPort: true },
  worker: { format: "es" },
  build: {
    outDir: "dist",
    emptyOutDir: true,
    target: "safari16",
    assetsInlineLimit: 0,
    chunkSizeWarningLimit: 900,
    // Never ship source maps: they would carry the original TypeScript/Svelte source into the app.
    sourcemap: false,
  },
  test: {
    include: ["tests/**/*.test.ts"],
    environment: "node",
    setupFiles: ["tests/setup-conflicts-on.ts"],
  },
});
