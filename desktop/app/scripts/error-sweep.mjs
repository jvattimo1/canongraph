// Error-path sweep (CG 2.3): every screen × every way the engine can let you down, on the mock
// transport. For each cell it records page errors, whether the screen is stuck on skeletons, and
// whether it SAYS something (an error/empty message) — then screenshots it for a person to check.
//
//   node scripts/error-sweep.mjs            → screenshots/sweep/*.png + a summary table
//   OUT=/tmp/x node scripts/error-sweep.mjs
import { createServer } from "vite";
import { chromium } from "playwright";
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const OUT = process.env.OUT ? resolve(process.env.OUT) : join(ROOT, "screenshots", "sweep");
mkdirSync(OUT, { recursive: true });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

const SCREENS = ["ask", "activity", "library", "graph", "conflicts", "schema", "settings/memories", "settings/models", "settings/diagnostics", "settings/connections", "settings/sources"];
const CASES = {
  down: "?scenario=down",
  "500": "?fail=.&status=500",
  slow: "?latency=8",
  empty: "?scenario=empty",
  huge: "?perf=5000",
  busy: "?scenario=busy",
  "disk-full-ingest": "?fail=ingest_file&status=507",
};
// what counts as the screen telling the person something — required when something FAILED
// (down / 500 / busy); an empty or healthy screen only has to render (not blank, no errors)
const SAYS = /error|could not|couldn't|failed|not running|isn't running|stopped|try again|retry|restart|nothing|no documents|empty|drop|add|busy|another|in use|loading|waiting|full|space/i;

const server = await createServer({ root: ROOT, server: { port: 5199, strictPort: false }, logLevel: "error" });
await server.listen();
const base = server.resolvedUrls.local[0].replace(/\/$/, "");
const browser = await chromium.launch();
const rows = [];
try {
  for (const [cname, q] of Object.entries(CASES)) {
    for (const scr of SCREENS) {
      const context = await browser.newContext({ viewport: { width: 1280, height: 800 }, colorScheme: "dark" });
      context.setDefaultTimeout(15000);
      await context.addInitScript(() => localStorage.clear());
      const page = await context.newPage();
      const errors = [];
      try {
      page.on("pageerror", (e) => errors.push(String(e).split("\n")[0]));
      await page.goto(`${base}/${q}#/${scr}`, { waitUntil: "domcontentloaded" });
      await wait(cname === "slow" ? 2500 : cname === "huge" ? 6000 : 3500);
      if (cname === "disk-full-ingest" && scr === "library") {
        await page.evaluate(() => window.__cgMock.drop(["/Users/demo/Documents/new-notes.md"]));
        await wait(2500);
      }
      const info = await page.evaluate(() => {
        const main = document.querySelector("main, .main, #app") ?? document.body;
        const text = main.innerText || "";
        return { text: text.slice(0, 4000), skeletons: document.querySelectorAll(".skeleton").length, blank: text.trim().length < 40 };
      });
      const file = `${cname}--${scr.replace("/", "-")}.png`;
      await page.screenshot({ path: join(OUT, file) });
      const row = { case: cname, screen: scr, pageErrors: errors, skeletons: info.skeletons, blank: info.blank, says: SAYS.test(info.text), file };
      rows.push(row);
      console.error(`… ${cname} ${scr}`);
      } catch (e) {
        rows.push({ case: cname, screen: scr, pageErrors: [...errors, `HARNESS ${String(e.message).split("\n")[0]}`], skeletons: 0, blank: true, says: false, file: "" });
      }
      await context.close().catch(() => {});
    }
  }
} finally {
  await browser.close();
  await server.close();
}
writeFileSync(join(OUT, "summary.json"), JSON.stringify(rows, null, 2));
let bad = 0;
for (const r of rows) {
  const flags = [r.pageErrors.length ? `ERR ${r.pageErrors.join(" | ")}` : "", r.blank ? "BLANK" : "", r.skeletons > 2 && r.case !== "slow" ? `stuck(${r.skeletons} skeletons)` : "", !r.says && ["down", "500", "busy"].includes(r.case) ? "silent" : ""].filter(Boolean);
  if (flags.length) bad++;
  console.log(`${flags.length ? "✗" : "✓"} ${r.case.padEnd(17)} ${r.screen.padEnd(22)} ${flags.join("; ")}`);
}
console.log(`\n${rows.length} cells · ${bad} flagged · screenshots in ${OUT}`);
