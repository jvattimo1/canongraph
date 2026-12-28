// cg329 — screenshots of the screens built in cg320 to cg327, light and dark, at 1280x800, on the mock engine.
//   node scripts/cg329-shots.mjs [name-part ...]      -> ~/cg-measure/shots-O/<nn>-<what>-<light|dark>.png
// Headless, one browser, its own dev server on a free port. Prints a warning for a console error or a sideways scroll.
import { createServer } from "vite";
import { chromium } from "playwright";
import { mkdirSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { homedir } from "node:os";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const OUT = process.env.OUT ? resolve(process.env.OUT) : join(homedir(), "cg-measure/shots-O");
mkdirSync(OUT, { recursive: true });
const only = process.argv.slice(2);
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const scrollTo = async (page, sel, nth = 0) => { await page.locator(sel).nth(nth).scrollIntoViewIfNeeded(); await wait(250); };

const OV = (extra) => `/?overview=${extra}`;
const ovTab = async (page) => { await page.waitForSelector("[data-testid=tab-panel]"); await wait(900); };

const SHOTS = [
  ["01-requests-legal", OV("requests&tab=requests#/overview"), async (p) => { await ovTab(p); await p.selectOption("[data-testid=requests-category]", "Legal"); await wait(300); }],
  ["02-requests-all-changes", OV("requests&tab=requests#/overview"), async (p) => { await ovTab(p); await scrollTo(p, "[data-testid=requests-changes]"); await p.evaluate(() => document.querySelector(".ov")?.scrollBy(0, 9999)); await wait(300); }],
  ["03-findings", "/?findings=full#/findings", async (p) => { await p.waitForSelector("[data-testid=group-action_open]"); await wait(400); }],
  ["04-findings-filtered", "/?findings=full#/findings", async (p) => { await p.waitForSelector("[data-testid=kind-filter]"); await p.selectOption("[data-testid=kind-filter]", "said_vs_documents"); await wait(300); }],
  ["05-findings-empty", "/?findings=empty#/findings", async (p) => { await p.waitForSelector("[data-testid=empty]"); }],
  ["06-findings-show-marked", "/?findings=full#/findings", async (p) => { await p.waitForSelector("[data-testid=marked-toggle]"); await p.check("[data-testid=marked-toggle]"); await wait(300); await p.evaluate(() => document.querySelector(".fnd")?.scrollBy(0, 9999)); await wait(300); }],
  ["07-findings-all-marked", "/?findings=allmarked#/findings", async (p) => { await p.waitForSelector("[data-testid=empty]"); }],
  ["08-overview-written-section", OV("workspace&tab=t:1#/overview"), async (p) => { await ovTab(p); await p.evaluate(() => document.querySelector(".ov")?.scrollTo(0, 0)); }],
  ["09-overview-flow", OV("workspace&tab=t:1#/overview"), async (p) => { await ovTab(p); await scrollTo(p, "[data-type=flow]"); }],
  ["10-overview-swimlane", OV("workspace&tab=t:1#/overview"), async (p) => { await ovTab(p); await scrollTo(p, "[data-type=swimlane]"); }],
  ["11-overview-matrix", OV("workspace&tab=t:1#/overview"), async (p) => { await ovTab(p); await scrollTo(p, "[data-type=matrix]"); }],
  ["12-overview-text-editor", OV("workspace&tab=t:1#/overview"), async (p) => { await ovTab(p); await p.click("[data-testid=edit-text]"); await wait(500); }],
  ["13-overview-diagram-form", OV("workspace&tab=t:1#/overview"), async (p) => { await ovTab(p); await p.click("[data-testid=edit-diagram] >> nth=1"); await wait(500); await scrollTo(p, "[data-testid=diagram-block] >> nth=1"); }],
  ["14-overview-what-you-can-do", OV("full#/overview"), async (p) => { await p.waitForSelector("[data-testid=what-strip]"); await wait(300); }],
  ["15-overview-empty-custom-page", OV("workspace-empty&tab=t:1#/overview"), async (p) => { await p.waitForSelector("[data-testid=what-empty]"); await wait(300); }],
  ["16-overview-panels-tab", OV("panels&tab=panels#/overview"), async (p) => { await ovTab(p); await wait(600); }],
  ["17-overview-proposal-sections", OV("proposal-sections&tab=t:1#/overview"), async (p) => { await ovTab(p); await p.waitForSelector("[data-testid=proposals]"); await wait(300); }],
  ["18-overview-wrong-menu", OV("rows&tab=customers#/overview"), async (p) => { await ovTab(p); await p.locator("[data-testid=wrong-open]").first().click({ force: true }); await p.click("[data-testid=wrong-reason][data-reason=other_company]"); await wait(600); }],
  ["19-overview-one-source", OV("rows&tab=customers#/overview"), async (p) => { await ovTab(p); await p.click("[data-testid=one-source-line] button"); await wait(400); }],
  ["20-overview-change-drafted", OV("change&tab=t:1#/overview"), async (p) => { await ovTab(p); await p.click("[data-testid=change-page-open]"); await p.fill("[data-testid=change-text]", "Put the timeline first and hide Locations"); await wait(300); }],
  ["21-overview-change-declined", OV("change&tab=t:1#/overview"), async (p) => { await ovTab(p); await p.click("[data-testid=change-page-open]"); await p.fill("[data-testid=change-text]", "Make the headings blue and use a bigger font"); await p.click("[data-testid=change-send]"); await p.waitForSelector("[data-testid=change-error]"); await wait(300); }],
  ["22-calls-since-last-call", "/?calls=since#/calls", async (p) => { await p.waitForSelector("[data-testid=call-row]"); await p.click("[data-testid=call-row] >> nth=1"); await p.waitForSelector("[data-testid=sum-since]"); await scrollTo(p, "[data-testid=sum-since]"); }],
  ["23-calls-prepare", "/?calls=few#/calls", async (p) => { await p.waitForSelector("[data-testid=open-prepare]"); await p.click("[data-testid=open-prepare]"); await p.waitForSelector("[data-testid=brief-person]"); await p.click("[data-testid=brief-person] >> nth=0"); await p.click("[data-testid=brief-person] >> nth=1"); await p.click("[data-testid=brief-show]"); await p.waitForSelector("[data-testid=brief-page]"); await wait(400); }],
  ["24-calls-recheck-one", "/?calls=few&recheck=one#/calls", async (p) => { await p.waitForSelector("[data-testid=recheck-line]"); await wait(300); }],
  ["25-calls-recheck-three", "/?calls=few&recheck=three#/calls", async (p) => { await p.waitForSelector("[data-testid=recheck-list]"); await wait(300); }],
  ["26-settings-ai", "/#/settings/ai", async (p) => { await p.waitForSelector(".settings"); await wait(700); }],
  ["27-settings-project", "/#/settings/project", async (p) => { await p.waitForSelector(".settings"); await wait(700); }],
  ["28-settings-calls", "/#/settings/calls", async (p) => { await p.waitForSelector(".settings"); await wait(900); }],
  ["29-settings-appearance", "/#/settings/appearance", async (p) => { await p.waitForSelector(".settings"); await wait(700); }],
  ["30-settings-advanced", "/#/settings/advanced", async (p) => { await p.waitForSelector(".settings"); await wait(700); }],
  ["32-overview-direct-mark", OV("direct&tab=t:1#/overview"), async (p) => { await ovTab(p); await p.evaluate(() => document.querySelector(".ov")?.scrollTo(0, 0)); await wait(300); }],
  ["33-overview-direct-why", OV("direct&tab=t:1#/overview"), async (p) => { await ovTab(p); await p.click("[data-testid=direct-why] >> nth=0"); await p.waitForSelector("[data-testid=direct-why-list]"); await wait(300); }],
  ["34-overview-proposal-held", OV("proposal-sections&tab=t:1#/overview"), async (p) => { await ovTab(p); await p.waitForSelector("[data-testid=proposal-held]"); await scrollTo(p, "[data-testid=proposal-held]"); }],
  ["35-settings-ai-direct", "/#/settings/ai", async (p) => { await p.waitForSelector("[data-testid=direct-panel]"); await scrollTo(p, "[data-testid=direct-panel]"); await wait(400); }],
  ["31-settings-calls-permissions", "/#/settings/calls", async (p) => { await p.waitForSelector(".settings"); await wait(900); await p.getByRole("heading", { name: "Permissions" }).first().scrollIntoViewIfNeeded(); await wait(300); }],
  ["32-documents-this-is-a-call", "/?recheck=dismissed#/library", async (p) => { await p.waitForSelector(".doc-row"); await wait(600); await p.locator(".doc-row", { hasText: "Tech DD findings" }).first().hover(); await wait(300); }],
  ["33-document-this-is-a-call", "/?recheck=dismissed#/library/Tech%20DD%20findings.docx", async (p) => { await p.waitForSelector("[data-testid=this-is-a-call]"); await wait(300); }],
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
