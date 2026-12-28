// @ts-check
import { defineConfig } from "astro/config";
import { writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { config, site, base } from "./src/lib/config.mjs";

/** Writes dist/CNAME when a custom domain is configured (GitHub Pages reads it from the artifact). */
const cname = {
  name: "cname",
  hooks: {
    "astro:build:done": ({ dir }) => {
      if (config.domain) writeFileSync(fileURLToPath(new URL("CNAME", dir)), `${config.domain}\n`);
    },
  },
};

export default defineConfig({
  site,
  base,
  trailingSlash: "always",
  build: { format: "directory", inlineStylesheets: "always" },
  integrations: [cname],
  devToolbar: { enabled: false },
  vite: { server: { fs: { allow: [".."] } } },
});
