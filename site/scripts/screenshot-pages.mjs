// Screenshot every page at 1440×900 and 390×844 (phone), dark and (optionally) light.
//   npm run build && npx astro preview --port 4321 &
//   BASE_URL=http://localhost:4321/ OUT=/tmp/shots node scripts/screenshot-pages.mjs [--light] [--full]
// Playwright is resolved from this package or, in the source repo, from desktop/app.
import { mkdirSync } from "node:fs";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

async function loadPlaywright() {
  try {
    return await import("playwright");
  } catch {
    return await import(pathToFileURL(resolve(process.cwd(), "..", "desktop", "app", "node_modules", "playwright", "index.mjs")).href);
  }
}
const { chromium } = await loadPlaywright();
const BASE = process.env.BASE_URL || "http://localhost:4321/";
const OUT = resolve(process.env.OUT || "shots");
mkdirSync(OUT, { recursive: true });
const light = process.argv.includes("--light");
const full = !process.argv.includes("--fold");

const PAGES = ["", "download/", "docs/", "docs/use-with-your-ai/", "docs/templates-and-calls/", "developers/", "docs/privacy-and-data/", "docs/troubleshooting/", "changelog/", "privacy/", "license/", "acknowledgements/", "404.html"];
const VIEWPORTS = [
  { name: "desktop", width: 1440, height: 900, dpr: 1 },
  { name: "phone", width: 390, height: 844, dpr: 2 },
];

const browser = await chromium.launch();
for (const vp of VIEWPORTS) {
  const ctx = await browser.newContext({ viewport: { width: vp.width, height: vp.height }, deviceScaleFactor: vp.dpr, reducedMotion: "reduce" });
  if (light) await ctx.addInitScript(() => localStorage.setItem("cg-site-theme", "light"));
  const page = await ctx.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  for (const p of PAGES) {
    await page.goto(new URL(p, BASE).href, { waitUntil: "networkidle" });
    // lazy images: scroll through so they load before a full-page capture
    await page.evaluate(async () => {
      for (let y = 0; y < document.body.scrollHeight; y += 700) {
        window.scrollTo(0, y);
        await new Promise((r) => setTimeout(r, 60));
      }
      window.scrollTo(0, 0);
    });
    await page.waitForTimeout(300);
    const name = `${vp.name}${light ? "-light" : ""}-${(p || "home").replace(/\/$/, "").replace(/[/.]/g, "_")}.png`;
    await page.screenshot({ path: join(OUT, name), fullPage: full });
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    console.log(`${name}${overflow > 0 ? `  ⚠ horizontal overflow ${overflow}px` : ""}`);
  }
  if (errors.length) console.log(`  errors (${vp.name}):\n  ${errors.join("\n  ")}`);
  await ctx.close();
}
await browser.close();
