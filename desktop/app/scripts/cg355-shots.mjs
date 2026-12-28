// cg355 - screenshots of the Network view of the project map, light and dark, 1280x800, on the mock engine.
//   node scripts/cg355-shots.mjs [name-part ...]      -> ~/cg-measure/shots-map/network/<nn>-<what>-<light|dark>.png
// Headless, one browser, its own dev server on a free port. Prints a warning for a console error or a sideways scroll.
import { createServer } from "vite";
import { chromium } from "playwright";
import { mkdirSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { homedir } from "node:os";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const OUT = process.env.OUT ? resolve(process.env.OUT) : join(homedir(), "cg-measure/shots-map/network");
mkdirSync(OUT, { recursive: true });
const only = process.argv.slice(2);
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const ready = async (p) => { await p.waitForSelector("[data-testid=network-node]"); await wait(500); };
const WIDE = "/?projects=wide#/projects";

const SHOTS = [
  ["01-network-14", WIDE, async (p) => { await ready(p); }],
  ["02-network-selected", WIDE, async (p) => { await ready(p); await p.click("[data-card=Linden] .dot"); await p.waitForSelector("[data-testid=side-name]"); await wait(300); }],
  ["03-one-way-hover", WIDE, async (p) => {
    await ready(p);
    await p.click("[data-card=Linden] .dot");
    const pt = await p.evaluate(() => {
      const el = document.querySelector('[data-line="Hawthorn>Linden"]');
      const m = el.getScreenCTM(), pt = el.getPointAtLength(el.getTotalLength() * 0.55);
      return { x: m.a * pt.x + m.e, y: m.d * pt.y + m.f };
    });
    await p.mouse.move(pt.x, pt.y);
    await p.waitForSelector("[data-testid=line-tip]");
    await wait(300);
  }],
  ["04-arrange-around", WIDE, async (p) => { await ready(p); await p.click("[data-card=Hawthorn] .dot"); await p.click("[data-testid=arrange]"); await p.click("[data-testid=arrange-around]"); await p.waitForSelector("[data-testid=arranged]"); await wait(500); }],
  ["05-network-60", "/?projects=many#/projects", async (p) => { await ready(p); await wait(300); }],
  ["06-legend-closed", WIDE, async (p) => { await ready(p); await p.click("[data-testid=legend-toggle]"); await wait(300); }],
  ["07-cards-unchanged", WIDE, async (p) => { await p.evaluate(() => localStorage.setItem("cg.projects.layout", "cards")); await p.reload(); await p.waitForSelector("[data-testid=project-card]"); await wait(500); }],
  ["08-network-60-zoomed", "/?projects=many#/projects", async (p) => {
    await ready(p);
    const box = await p.locator("[data-testid=canvas]").boundingBox();
    await p.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    for (let i = 0; i < 6; i++) { await p.mouse.wheel(0, -200); await wait(60); }
    await wait(400);
  }],
  ["09-arrange-by-kind-60", "/?projects=many#/projects", async (p) => {
    await ready(p);
    await p.click("[data-testid=arrange]"); await p.click("[data-testid=arrange-kind]");
    if (await p.locator("[data-testid=arrange-all]").count()) await p.click("[data-testid=arrange-all]");
    await p.waitForSelector("[data-testid=arranged]"); await wait(600);
    console.log("   hidden names:", await p.locator("[data-testid=names-hidden]").count() ? await p.textContent("[data-testid=names-hidden]") : "none");
  }],
  ["10-arrange-by-kind-14", WIDE, async (p) => {
    await ready(p);
    await p.click("[data-testid=arrange]"); await p.click("[data-testid=arrange-kind]");
    if (await p.locator("[data-testid=arrange-all]").count()) await p.click("[data-testid=arrange-all]");
    await p.waitForSelector("[data-testid=arranged]"); await wait(600);
  }],
  ["11-toolbar-menu", WIDE, async (p) => { await ready(p); await p.click("[data-testid=arrange]"); await wait(300); }],
];

const server = await createServer({ root: ROOT, server: { port: 0 }, logLevel: "error" });
await server.listen();
const base = server.resolvedUrls.local[0].replace(/\/$/, "");
const browser = await chromium.launch({ headless: true });
let bad = 0;
try {
  for (const [name, url, run] of SHOTS) {
    if (only.length && !only.some((o) => name.includes(o))) continue;
    for (const theme of ["light", "dark"]) {
      const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: 1, colorScheme: theme });
      await ctx.addInitScript((t) => {
        if (sessionStorage.getItem("cg.shot.init")) return;
        sessionStorage.setItem("cg.shot.init", "1");
        localStorage.clear();
        localStorage.setItem("cg.theme", t);
        localStorage.setItem("cg.tutorial.v1", JSON.stringify({ tipsSeen: { schema: true, packs: true, tables: true, worlds: true, sources: true } }));
      }, theme);
      const page = await ctx.newPage();
      const errors = [];
      page.on("pageerror", (e) => errors.push(String(e)));
      page.on("console", (m) => { if (m.type() === "error" && !/409|memory_in_use|not running/.test(m.text())) errors.push(m.text()); });
      try {
        await page.goto(base + url);
        await run(page);
        const rows = await page.evaluate(() => { const t = document.querySelector(".tools"); if (!t) return 0; return new Set([...t.children].map((c) => { const r = c.getBoundingClientRect(); return Math.round((r.top + r.bottom) / 2 / 6); })).size; });
        if (rows > 1) console.log("   WARNING toolbar on", rows, "rows");
        await page.screenshot({ path: join(OUT, `${name}-${theme}.png`) });
        console.log(`ok ${name}-${theme}${errors.length ? "  ERR " + errors.join(" | ") : ""}`);
        if (errors.length) bad++;
      } catch (e) {
        bad++;
        console.log(`FAIL ${name}-${theme}: ${String(e.message).split("\n")[0]}`);
        await page.screenshot({ path: join(OUT, `${name}-${theme}.FAILED.png`) }).catch(() => {});
      }
      await ctx.close();
    }
  }
} finally {
  await browser.close();
  await server.close();
}
console.log(bad ? `${bad} with problems` : "all ok");
