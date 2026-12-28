// cg344 - screenshots of the project map (map, side panel, list), light and dark, 1280x800, on the mock engine.
//   node scripts/cg344-shots.mjs [name-part ...]      -> ~/cg-measure/shots-map/<nn>-<what>-<light|dark>.png
// Headless, one browser, its own dev server on a free port. Prints a warning for a console error or a sideways scroll.
import { createServer } from "vite";
import { chromium } from "playwright";
import { mkdirSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { homedir } from "node:os";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const OUT = process.env.OUT ? resolve(process.env.OUT) : join(homedir(), "cg-measure/shots-map");
mkdirSync(OUT, { recursive: true });
const only = process.argv.slice(2);
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const scrollTo = async (page, sel, nth = 0) => { await page.locator(sel).nth(nth).scrollIntoViewIfNeeded(); await wait(250); };

const OV = (extra) => `/?overview=${extra}`;
const ovTab = async (page) => { await page.waitForSelector("[data-testid=tab-panel]"); await wait(900); };

const SHOTS = [
  ["01-map", "/#/projects", async (p) => { await p.waitForSelector("[data-testid=project-card]"); await wait(500); }],
  ["02-map-side-panel", "/#/projects", async (p) => { await p.waitForSelector("[data-testid=project-card]"); await p.click("[data-card=Alder]"); await p.waitForSelector("[data-testid=side-name]"); await wait(400); }],
  ["03-map-walled-and-closed", "/#/projects", async (p) => { await p.waitForSelector("[data-testid=project-card]"); await p.click("[data-card=Sorrel]"); await wait(400); }],
  ["04-map-ask-to-link", "/#/projects", async (p) => { await p.waitForSelector("[data-testid=project-card]"); await p.click("[data-card=Hawthorn]"); await p.selectOption("[data-testid=side-link-pick]", "Rowan"); await p.click("[data-testid=side-link-pick] ~ button"); await p.waitForSelector("[data-testid=ask-how]"); await wait(300); }],
  ["05-list", "/#/projects", async (p) => { await p.waitForSelector("[data-testid=project-card]"); await p.click("[data-testid=view-list]"); await p.waitForSelector("[data-testid=list]"); await wait(400); }],
  ["07-map-filtered-note", "/#/projects", async (p) => { await p.waitForSelector("[data-testid=project-card]"); await p.selectOption("[data-testid=status-filter]", "active"); await p.waitForSelector("[data-testid=hidden-links]"); await wait(400); }],
  ["08-map-dashed-line", "/#/projects", async (p) => { await p.waitForSelector("[data-testid=project-card]"); await p.click("[data-card=Sorrel]"); await p.waitForSelector("[data-testid=not-in-use]"); await wait(400); }],
  ["09-map-one-way-arrow-hover", "/#/projects", async (p) => { await p.waitForSelector("[data-testid=project-card]"); await p.focus("[data-testid=line-one-way]"); await p.waitForSelector("[data-testid=line-tip]"); await wait(300); }],
  ["10-map-side-panel-one-way", "/#/projects", async (p) => { await p.waitForSelector("[data-testid=project-card]"); await p.click("[data-card=Hawthorn]"); await p.waitForSelector("[data-testid=side-read-by]"); await wait(400); }],
  ["11-map-how-to-link-two-way-pair", "/#/projects", async (p) => { await p.waitForSelector("[data-testid=project-card]"); await p.click("[data-card=Larch]"); await p.selectOption("[data-testid=side-link-pick]", "Hawthorn"); await p.click("[data-testid=side-link-pick] ~ button"); await p.waitForSelector("[data-testid=ask-how]"); await wait(300); }],
  ["06-one-project", "/?projects=one#/projects", async (p) => { await p.waitForSelector("[data-testid=empty]"); await wait(400); }],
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
        const side = await page.evaluate(() => [...document.querySelectorAll("*")].filter((e) => e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflowX === "visible" && e.clientWidth > 200).slice(0, 3).map((e) => `${e.tagName}.${e.className}`));
        await page.screenshot({ path: join(OUT, `${name}-${theme}.png`) });
        console.log(`ok ${name}-${theme}${errors.length ? "  ERR " + errors.join(" | ") : ""}${side.length ? "  WIDE " + side.join(",") : ""}`);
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
