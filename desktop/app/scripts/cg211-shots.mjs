// cg211 — screenshots of the Calls screen on the mock engine at the app's default window (1180x760).
//   node scripts/cg211-shots.mjs            -> ~/cg-measure/calls/cg211-shots/
// Headless; opens no window on the screen. Fails on a console error, sideways scroll or overlap.
import { createServer } from "vite";
import { chromium } from "playwright";
import { mkdirSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { homedir } from "node:os";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const OUT = process.env.OUT ? resolve(process.env.OUT) : join(homedir(), "cg-measure/calls/cg211-shots");
mkdirSync(OUT, { recursive: true });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

async function layout(page, name) {
  const bad = await page.evaluate(() => {
    const out = [];
    for (const sel of [".calls", ".list", ".view"]) {
      const el = document.querySelector(sel);
      if (el && el.scrollWidth > el.clientWidth + 1) out.push(`${sel} scrolls sideways`);
    }
    for (const row of document.querySelectorAll(".row .l1")) {
      const kids = [...row.children].map((k) => k.getBoundingClientRect()).filter((r) => r.width > 0);
      for (let i = 1; i < kids.length; i++) if (kids[i].left < kids[i - 1].right - 1) out.push("parts of a row overlap");
      const c = row.getBoundingClientRect();
      for (const k of kids) if (k.right > c.right + 1) out.push("a row part runs out of its row");
    }
    return out;
  });
  if (bad.length) throw new Error(`${name}: ${[...new Set(bad)].join("; ")}`);
}

const server = await createServer({ root: ROOT, server: { port: 0 }, logLevel: "error" });
await server.listen();
const base = server.resolvedUrls.local[0].replace(/\/$/, "");
const browser = await chromium.launch({ headless: true });
const errors = [];
async function shot(name, url, run) {
  const ctx = await browser.newContext({ viewport: { width: 1180, height: 760 }, deviceScaleFactor: 2 });
  const page = await ctx.newPage();
  page.on("console", (m) => { if (m.type() === "error") errors.push(`${name}: ${m.text()}`); });
  page.on("pageerror", (e) => errors.push(`${name}: ${e.message}`));
  await page.goto(base + url);
  await page.waitForSelector(".calls", { timeout: 20000 });
  await wait(900);
  if (run) await run(page);
  await wait(300);
  await layout(page, name);
  await page.screenshot({ path: join(OUT, `${name}.png`) });
  await ctx.close();
}

await shot("01-empty", "/?calls=empty#/calls");
await shot("02-few-nothing-open", "/?calls=few#/calls");
await shot("03-few-filed-call", "/?calls=few#/calls", async (p) => { await p.click('[data-testid=call-row] >> nth=1'); await p.waitForSelector("[data-testid=call-summary] .what"); });
await shot("04-few-unfiled-checklist", "/?calls=few#/calls", async (p) => {
  await p.click('[data-testid=call-row] >> nth=0'); await p.waitForSelector("[data-testid=action-tick]");
  await p.click("[data-testid=action-tick] >> nth=0");
  await p.click("[data-testid=file-open]");
});
await shot("05-not-filed-tab-multiselect", "/?calls=few#/calls", async (p) => {
  await p.click("[data-testid=tab-not]"); await wait(300);
  await p.check("[data-testid=call-tick] >> nth=0"); await p.check("[data-testid=call-tick] >> nth=1");
  await p.selectOption("[data-testid=bulk-to]", { index: 1 });
});
await shot("06-many-200", "/?calls=many#/calls");
await shot("07-many-long-title-open", "/?calls=many#/calls", async (p) => { await p.click('[data-testid=call-row] >> nth=0'); await p.waitForSelector("[data-testid=call-summary] .what"); });
await shot("08-live-recording", "/?calls=live#/calls");
await shot("09-imported-copy-link", "/?calls=imported#/calls", async (p) => { await p.click("[data-testid=tab-not]"); await wait(300); await p.click('[data-testid=call-row] >> nth=0'); await p.waitForSelector("[data-testid=imported-from]"); });
await shot("10-transcript-show-all", "/?calls=few#/calls", async (p) => {
  await p.click('[data-testid=call-row] >> nth=1'); await p.waitForSelector("[data-testid=show-all]"); await p.click("[data-testid=show-all]");
  await p.evaluate(() => document.querySelector("[data-testid=transcript]")?.scrollIntoView());
});
await browser.close();
await server.close();
if (errors.length) { console.error(errors.join("\n")); process.exit(1); }
console.log("ok");
