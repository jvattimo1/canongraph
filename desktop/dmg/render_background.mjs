// Renders background.html to background.tiff (660x420 @1x + @2x in one TIFF, which Finder picks
// by display density). Run from desktop/app (it has playwright):  node ../dmg/render_background.mjs
// The TIFF is committed; re-run only when the design changes.
import { createRequire } from "node:module";
import { execFileSync } from "node:child_process";
import { unlinkSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
// playwright lives in desktop/app/node_modules; resolve it from there, not from this file.
const { chromium } = createRequire(join(here, "..", "app", "package.json"))("playwright");
const browser = await chromium.launch();
for (const scale of [1, 2]) {
  const page = await browser.newPage({ viewport: { width: 660, height: 420 }, deviceScaleFactor: scale });
  await page.goto("file://" + join(here, "background.html"));
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path: join(here, scale === 1 ? "background.png" : "background@2x.png") });
  await page.close();
}
await browser.close();
execFileSync("/usr/bin/tiffutil", ["-cathidpicheck", join(here, "background.png"), join(here, "background@2x.png"),
  "-out", join(here, "background.tiff")]);
for (const f of ["background.png", "background@2x.png"]) unlinkSync(join(here, f));
console.log("wrote", join(here, "background.tiff"));
