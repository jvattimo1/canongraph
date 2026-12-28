// Copy the documents the site renders into site/content/, so site/ builds on its own — in this
// repo, and after being copied into the public releases-only repo (where ../legal and
// ../CHANGELOG.md do not exist). A missing source is left alone: the committed copy is used.
import { copyFileSync, existsSync, mkdirSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const SITE = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const REPO = resolve(SITE, "..");
const OUT = join(SITE, "content");
mkdirSync(OUT, { recursive: true });

const SOURCES = {
  "CHANGELOG.md": "CHANGELOG.md",
  "PRIVACY.md": "legal/PRIVACY.md",
  "DEVELOPER-GUIDE.md": "docs/DEVELOPER-GUIDE.md",
  "THIRD_PARTY_NOTICES.md": "legal/THIRD_PARTY_NOTICES.md",
};
for (const [name, rel] of Object.entries(SOURCES)) {
  const src = join(REPO, rel);
  if (existsSync(src)) {
    copyFileSync(src, join(OUT, name));
    console.log(`[sync] ${rel} → content/${name}`);
  } else {
    console.log(`[sync] ${rel} not found — ${existsSync(join(OUT, name)) ? "keeping the committed copy" : "the page shows a placeholder"}`);
  }
}
