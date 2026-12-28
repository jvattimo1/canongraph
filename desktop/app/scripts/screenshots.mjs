// Screenshot every screen against the mock transport at 1440×900 (2× DPR).
//
//   npm run screenshots                 all shots → screenshots/
//   npm run screenshots -- ask graph    only the named shots
//   OUT=/tmp/x npm run screenshots      write elsewhere (for iteration)
//
// Starts its own Vite dev server, drives chromium through Playwright, and fails loudly on any
// console error or page error — a screenshot of a broken page is worse than no screenshot.
import { createServer } from "vite";
import { chromium } from "playwright";
import { mkdirSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const OUT = process.env.OUT ? resolve(process.env.OUT) : join(ROOT, "screenshots");
mkdirSync(OUT, { recursive: true });
const only = process.argv.slice(2);

const wait = (ms) => new Promise((r) => setTimeout(r, ms));

async function chooseSample(page) {
  await page.waitForSelector("[data-testid=sample-row]");
  await page.click("[data-testid=sample-row]");
  await page.waitForSelector("[data-testid=look-summary]");
  await page.waitForSelector("[data-testid^=send-]");
  await wait(500);
}

/** Tab until the wanted control has focus: fails when the keyboard cannot reach it. */
async function tabTo(page, selector) {
  for (let i = 0; i < 80; i++) {
    if (await page.evaluate((q) => document.activeElement?.matches(q) ?? false, selector)) return;
    await page.keyboard.press("Tab");
  }
  throw new Error(`the keyboard does not reach ${selector}`);
}

async function openDossier(page, name) {
  await page.waitForSelector(".toolbar");
  await page.waitForFunction(() => window.__cgLayout && window.__cgLayout.state !== "running", null, { timeout: 60000 });
  await page.fill("input[placeholder^=\"Find and focus\"]", name);
  await wait(300);
  await page.keyboard.press("Enter");
  await page.waitForSelector(".dossier .name");
  await wait(800);
}

// ---- cg160: Briefing (project "Larch", invented names; ?briefing=<scenario>, mocks/briefing.ts) ----
/** Nothing overlaps or paints outside its box; every clipped text carries its full text in a title. */
async function briefingLayout(page) {
  const bad = await page.evaluate(() => {
    const out = [];
    const scroller = document.querySelector(".briefing");
    if (scroller && scroller.scrollWidth > scroller.clientWidth + 1) out.push("the page scrolls sideways");
    for (const box of document.querySelectorAll(".briefing .lines, .briefing .head, .briefing .quiet, .briefing .settled")) {
      const c = box.getBoundingClientRect();
      for (const el of box.querySelectorAll("*")) {
        if (el.closest(".menu")) continue;
        const r = el.getBoundingClientRect();
        if (r.width > 0 && (r.right > c.right + 1 || r.left < c.left - 1)) out.push(`${el.className || el.tagName} runs out of ${box.className}`);
      }
    }
    for (const line of document.querySelectorAll(".briefing .bl")) {
      const top = line.querySelector(".top");
      const kids = [...top.children].map((k) => k.getBoundingClientRect()).filter((r) => r.width > 0);
      for (let i = 1; i < kids.length; i++) if (kids[i].left < kids[i - 1].right - 1) out.push(`parts of a line overlap: ${line.dataset.bline}`);
      for (const el of line.querySelectorAll(".q, .val, .doc")) {
        const clipped = el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1;
        if (clipped && !(el.title || el.closest("[title]"))) out.push(`clipped without a title: ${el.className}`);
      }
    }
    return out;
  });
  if (bad.length) throw new Error(`briefing layout: ${[...new Set(bad)].slice(0, 6).join("; ")}`);
}
const BRIEF_SCENARIOS = ["new", "nothing-new", "up-to-date", "importing", "preparing", "busy", "caught-up", "longtext"];
const BRIEF_WAIT = {
  new: "[data-testid=caught-up]", "nothing-new": "[data-testid=nothing-new]", "up-to-date": "[data-testid=up-to-date]",
  importing: "[data-testid=working-line]", preparing: "[data-testid=briefing-preparing]", busy: ".quiet-note",
  "caught-up": "[data-testid=earlier-toggle]", longtext: "[data-testid=briefing-line]",
};
// cg164b: the judge's line, the first-briefing Arrived line, a "Project …" name, "(and 2 other
// values)", rules only (additive: the scenarios above are unchanged)
const BRIEF_SCENARIOS_164 = ["judging", "none-confirmed", "first-arrived", "project-name", "other-values", "rules-only"];
const BRIEF_WAIT_164 = {
  judging: "[data-testid=judge-line]", "none-confirmed": "[data-testid=judge-line]", "first-arrived": "[data-testid=briefing-line]",
  "project-name": "[data-testid=briefing-line]", "other-values": "[data-testid=briefing-line]", "rules-only": "[data-testid=possible]",
};
const BRIEFING_SHOTS = [
  ...[1280].flatMap((width) => BRIEF_SCENARIOS_164.map((sc) => ({
    name: `80-briefing-${sc}-${width}`,
    url: `/?briefing=${sc}#/briefing`,
    viewport: { width, height: 900 },
    async run(page) {
      await page.waitForSelector(BRIEF_WAIT_164[sc]);
      await wait(700);
      await briefingLayout(page);
    },
  }))),
  ...[1280, 1728].flatMap((width) => BRIEF_SCENARIOS.map((sc) => ({
    name: `80-briefing-${sc}-${width}`,
    url: `/?briefing=${sc}#/briefing`,
    viewport: { width, height: 900 },
    async run(page) {
      await page.waitForSelector(BRIEF_WAIT[sc]);
      await wait(700);
      await briefingLayout(page);
    },
  }))),
  ...["forerunner", "matrix", "westeros", "beach"].flatMap((world) => [1280, 1728].flatMap((width) => ["new", "longtext"].map((sc) => ({
    name: `80-briefing-${sc}-${world}-${width}`,
    url: `/?briefing=${sc}#/briefing`,
    viewport: { width, height: 900 },
    prefs: { world },
    async run(page) {
      await page.waitForSelector(BRIEF_WAIT[sc]);
      await wait(1200);
      await briefingLayout(page);
    },
  })))),
  ...[1100, 2000].map((width) => ({
    name: `80-briefing-longtext-${width}`,
    url: "/?briefing=longtext#/briefing",
    viewport: { width, height: 900 },
    async run(page) {
      await page.waitForSelector("[data-testid=briefing-line]");
      await wait(600);
      await briefingLayout(page);
    },
  })),
  {
    // after "I'm caught up": the new sections fold into Earlier, with Undo for a few seconds
    name: "80-briefing-caught-up-undo",
    url: "/?briefing=new#/briefing",
    async run(page) {
      await page.click("[data-testid=caught-up]");
      await page.waitForSelector("[data-testid=caught-up-undo]");
      await page.waitForSelector("[data-testid=earlier-toggle]");
      if (await page.$("[data-testid=briefing-count]")) throw new Error("the rail still counts new lines after caught up");
      await wait(400);
    },
  },
  {
    name: "80-briefing-caught-up-shown",
    url: "/?briefing=caught-up#/briefing",
    async run(page) {
      await page.click("[data-testid=earlier-toggle]");
      await page.waitForSelector("[data-testid=earlier-body]");
      await wait(400);
      await briefingLayout(page);
    },
  },
  {
    // while an import runs, newer lines wait behind the bar; nothing moves
    name: "80-briefing-importing-bar",
    url: "/?briefing=importing#/briefing",
    async run(page) {
      await page.waitForSelector("[data-testid=working-line]");
      const before = await page.$$eval("[data-bline]", (els) => els.map((e) => e.dataset.bline).join(","));
      await page.waitForSelector("[data-testid=pending-bar]", { timeout: 25000 });
      const after = await page.$$eval("[data-bline]", (els) => els.map((e) => e.dataset.bline).join(","));
      if (before !== after) throw new Error("lines moved before (show) was pressed");
      if (!/3 new lines/.test(await page.textContent("[data-testid=pending-bar]"))) throw new Error("the bar does not say 3 new lines");
      await wait(400);
    },
  },
  {
    name: "80-briefing-menu",
    url: "/?briefing=new#/briefing",
    async run(page) {
      await page.waitForSelector("[data-testid=briefing-line]");
      // keyboard: focus the first line, arrow to the third, Tab to its Settle, Tab to its menu
      await page.focus("[data-bline]");
      await page.keyboard.press("ArrowDown");
      await page.keyboard.press("ArrowDown");
      const at = await page.evaluate(() => document.activeElement?.dataset?.bline);
      if (at !== "transition") throw new Error(`arrows landed on ${at}`);
      await page.keyboard.press("Tab");
      await page.keyboard.press("Tab");
      await page.keyboard.press("Enter");
      await page.waitForSelector("[role=menu]");
      await wait(300);
    },
  },
  {
    name: "80-briefing-settle",
    url: "/?briefing=new#/briefing",
    async run(page) {
      await page.waitForSelector("[data-testid=settle]");
      await page.click("[data-bline=transition] [data-testid=settle]");
      await page.waitForSelector("[data-testid=settle-panel]");
      await page.check("[data-testid=settle-panel] input[value=a]");
      await page.fill("[data-testid=settle-panel] .reason", "The signed TSA term sheet says 12 months");
      await wait(300);
    },
  },
  {
    name: "80-briefing-settled-undo",
    url: "/?briefing=new#/briefing",
    async run(page) {
      await page.click("[data-bline=transition] [data-testid=settle]");
      await page.check("[data-testid=settle-panel] input[value=a]");
      await page.click("[data-testid=settle-save]");
      await page.waitForSelector("[data-testid=settled-undo]");
      if (await page.$("[data-bline=transition]")) throw new Error("the settled line is still listed");
      await wait(300);
    },
  },
  {
    // the opening screen: a project with documents opens on Briefing, an empty one on Documents
    name: "80-briefing-opening",
    url: "/?briefing=new",
    async run(page) {
      await page.waitForSelector("[data-testid=briefing-header]");
      const h = await page.evaluate(() => location.hash);
      if (h !== "#/briefing") throw new Error(`opened on ${h}`);
      const n = await page.textContent("[data-testid=briefing-count]");
      if (n.trim() !== "4") throw new Error(`the rail counts ${n}, not 4 new lines`);
    },
  },
  {
    name: "80-briefing-opening-empty",
    url: "/?scenario=empty&briefing=new",
    async run(page) {
      await page.waitForFunction(() => location.hash === "#/library", null, { timeout: 15000 });
      await wait(800);
    },
  },
];


// ---- cg171: Overview (project "Larch", invented; ?overview=<scenario>, mocks/overview.ts) ----
/** Nothing paints outside its box; the page and the tables do not scroll sideways; clipped text has a title. */
async function overviewLayout(page, { tables = true } = {}) {
  const bad = await page.evaluate((tables) => {
    const out = [];
    const sc = document.querySelector(".ov");
    if (sc && sc.scrollWidth > sc.clientWidth + 1) out.push("the page scrolls sideways");
    const grid = document.querySelector(".ov .grid");
    if (grid) {
      const g = grid.getBoundingClientRect();
      for (const el of grid.querySelectorAll("*")) {
        if (el.closest(".wrap, .list, svg, .menu")) continue;
        const r = el.getBoundingClientRect();
        if (r.width > 0 && (r.right > g.right + 1 || r.left < g.left - 1)) out.push(`${el.className || el.tagName} runs out of the page`);
      }
    }
    if (tables) for (const w of document.querySelectorAll(".ov .wrap")) if (w.scrollWidth > w.clientWidth + 1) out.push("a table scrolls sideways");
    for (const el of document.querySelectorAll(".ov .nm, .ov .cv, .ov .what, .ov .l2, .ov .src")) {
      const clipped = el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1;
      if (clipped && !(el.title || el.closest("[title]"))) out.push(`clipped without a title: ${el.className}`);
    }
    for (const t of document.querySelectorAll(".ov .tile")) {
      const r = t.getBoundingClientRect();
      for (const k of t.querySelectorAll("*")) { const b = k.getBoundingClientRect(); if (b.width && (b.right > r.right + 1 || b.bottom > r.bottom + 1)) out.push("a tile paints outside itself"); }
    }
    return out;
  }, tables);
  if (bad.length) throw new Error(`overview layout: ${[...new Set(bad)].slice(0, 6).join("; ")}`);
}
const TAB_IDS = ["glance", "financials", "technology", "locations", "customers", "people", "vendors"];
async function gotoTab(page, id) {
  await page.waitForSelector("[data-testid=tab-panel]");
  if (id && id !== "glance") { await page.click(`[id="ovt-${id}"]`); await page.waitForSelector(`[data-testid=tab-panel][data-tab="${id}"]`); }
  await wait(900);
}
const OV = (name, scenario, tab, extra = {}) => ({
  name: `90-overview-${name}`,
  url: `/?overview=${scenario}#/overview`,
  viewport: { width: extra.width ?? 1280, height: extra.height ?? 900 },
  prefs: extra.world ? { world: extra.world } : undefined,
  async run(page) {
    await gotoTab(page, tab);
    if (extra.before) await extra.before(page);
    await overviewLayout(page, { tables: extra.tables ?? true });
  },
});
// cg380: the calmer page, wide to narrow, light and dark, an account, an empty account, and what the keyboard does
const focused = (page) => page.evaluate(() => document.activeElement?.getAttribute("aria-label") ?? document.activeElement?.textContent?.trim() ?? "");
const must = (ok, what) => { if (!ok) throw new Error(what); };
const CALM_SHOTS = [
  ...["dark", "light"].flatMap((theme) => [
    ...[["full", 1728], ["full", 1280], ["full", 900], ["full", 700], ["account", 1280], ["account", 1728], ["account", 700], ["account-empty", 1280], ["attention", 1280], ["longtext", 700]].map(([sc, w]) => ({ ...OV(`calm-${sc}-${w}-${theme}`, sc, "glance", { width: w, height: 1500 }), theme })),
  ]),
  {
    name: "90-overview-calm-keys", url: "/?overview=full#/overview", viewport: { width: 1280, height: 1500 },
    async run(page) {
      await gotoTab(page, "glance");
      const doc = page.locator("[data-testid=key-doc] [data-testid=row-menu]").first();
      await doc.focus();
      await page.keyboard.press("ArrowDown");
      must((await focused(page)) === "About another company", "the menu opens on its first item");
      await page.keyboard.press("Escape");
      must((await focused(page)) === "More for Information Memorandum", "Escape gives the focus back");
      await page.keyboard.press("Enter"); await page.keyboard.press("Enter");
      await page.waitForSelector("[data-testid=about-other-form]");
      must(await page.evaluate(() => document.activeElement?.tagName === "INPUT"), "the company field has the focus");
      await page.keyboard.press("Escape"); await wait(100);
      must((await focused(page)) === "More for Information Memorandum", "cancel gives the focus back to the menu");
      await page.click("[data-testid=add-date-open]"); await wait(100);
      must(await page.evaluate(() => document.activeElement?.closest("[data-testid=add-date]") && document.activeElement.tagName === "INPUT"), "the date field has the focus");
      await page.click("[data-testid=add-date] button:has-text('Cancel')"); await wait(100);
      must((await focused(page)) === "Add a date", "cancel gives the focus back to Add a date");
      const row = page.locator("[data-testid=key-date] [data-testid=row-menu]").first();
      const name = await row.getAttribute("aria-label");
      await row.focus(); await page.keyboard.press("Enter"); await page.keyboard.press("End"); await page.keyboard.press("Enter"); await wait(100);
      must((await focused(page)) === "Keep", "Remove asks first, on Keep");
      await page.keyboard.press("Enter"); await wait(100);
      must((await focused(page)) === name, "Keep gives the focus back");
      await page.keyboard.press("Enter"); await page.keyboard.press("Enter"); await wait(100);
      must(await page.evaluate(() => document.activeElement?.closest("form.edit") !== null), "Edit opens on the date");
      await page.keyboard.press("Escape"); await wait(100);
      must((await focused(page)) === name, "leaving the edit gives the focus back");
      const n = await page.locator("[data-testid=key-date]").count();
      await page.click("[data-testid=add-date-open]");
      await page.keyboard.type("2027-05"); await page.keyboard.press("Tab"); await page.keyboard.type("Closing"); await page.keyboard.press("Enter"); await wait(900);
      must((await page.locator("[data-testid=key-date]").count()) === n + 1, "the date was added");
      must((await focused(page)) === "Add a date", "after adding, the focus is on Add a date");
      await row.focus(); await page.keyboard.press("Enter"); await wait(300);
    },
  },
  // the top bar: nothing overlaps or leaves the window, and the name and search stay
  ...[1280, 1080, 1000, 900, 820, 760, 700, 600].map((w) => ({
    name: `90-overview-topbar-${w}`, url: "/?overview=full#/overview", viewport: { width: w, height: 500 },
    async run(page) {
      await gotoTab(page, "glance");
      const bad = await page.evaluate(() => {
        const out = [];
        const q = [".mem", ".map-btn", ".crumb", ".palette-btn", ".mock", ".imp", ".chip"].map((s) => [s, document.querySelector(`.topbar ${s}`)?.getBoundingClientRect()]).filter(([, r]) => r && r.width);
        for (const [s, r] of q) if (r.left < 0 || r.right > innerWidth + 0.5) out.push(`${s} leaves the window`);
        for (let i = 0; i < q.length; i++) for (let j = i + 1; j < q.length; j++) if (q[i][1].right > q[j][1].left + 0.5 && q[j][1].right > q[i][1].left + 0.5) out.push(`${q[i][0]} covers ${q[j][0]}`);
        const n = document.querySelector(".mem-name");
        if (!n || n.getBoundingClientRect().width < 24) out.push("the project's name is hidden");
        if (!q.some(([s, r]) => s === ".palette-btn" && r.width >= 90)) out.push("search is hidden");
        return out;
      });
      if (bad.length) throw new Error(`top bar: ${bad.join("; ")}`);
    },
  })),
];
// cg380: the README's pictures. `OUT=<folder> node scripts/screenshots.mjs readme-` — ?picture hides the preview tag and
// puts one invented project ("larch") in a healthy state on every screen (src/mocks/picture.ts).
const PIC_TUTORIAL = { toured: true, checklistRetired: true, tipsSeen: { schema: true, packs: true, tables: true, worlds: true, sources: true } };
const README = (name, url, run, extra = {}) => ({
  name: `readme-${name}`, url, tutorial: PIC_TUTORIAL, storage: { "cg.overview.hint": "hidden" }, ...extra,
  async run(page) {
    await run(page);
    // this machine's timings are not the app's: no speed figure in a picture
    await page.evaluate(() => { for (const el of document.querySelectorAll("span, li, p, div")) if (!el.children.length && /^(\d+ ms|Took .+)$/.test(el.textContent.trim())) { if (el.previousElementSibling?.className.includes("dotsep")) el.previousElementSibling.style.display = "none"; el.style.display = "none"; } });
    await page.mouse.move(1439, 899);
    await wait(600);
    const t = await page.evaluate(() => document.body.innerText);
    for (const w of ["mock engine", "Mock engine", "MOCK ENGINE", "Needs attention", "Northwind", "beacon"]) if (t.includes(w)) throw new Error(`the picture says “${w}”`);
    if ((await page.textContent(".topbar .mem-name")).trim() !== "larch") throw new Error("another project's name is shown");
  },
});
const overviewPic = async (p) => { await gotoTab(p, "glance"); await p.waitForSelector("[data-testid=add-date-open]"); };
const README_SHOTS = [
  README("overview-dark", "/?picture&overview=full&briefing=up-to-date#/overview", overviewPic),
  README("overview-light", "/?picture&overview=full&briefing=up-to-date#/overview", overviewPic, { theme: "light" }),
  ...["dark", "light"].map((theme) => README(`templates-${theme}`, "/?picture&overview=full&briefing=up-to-date#/templates", async (p) => {
    await chooseSample(p);
    // from "What will be filled" to the button that creates it
    await p.evaluate(() => { const v = document.querySelector(".tpl .view"), s = document.querySelector("[data-testid=look-summary]"); v.scrollTop += s.getBoundingClientRect().top - v.getBoundingClientRect().top - 68; });
  }, { theme })),
  README("calls-dark", "/?picture&overview=full&briefing=up-to-date#/calls", async (p) => {
    await p.waitForSelector(".calls .list .rows .row");
    await p.click(".calls .list .rows .row");
    await p.waitForSelector("[data-testid=summary-controls] select");
    await p.selectOption("[data-testid=summary-controls] select", { index: 0 });
    await wait(1200);
  }),
  README("ask-dark", "/?picture&overview=full&briefing=up-to-date#/ask", async (p) => {
    await p.waitForSelector("textarea");
    await p.evaluate(() => window.__cgMock.llmReady());
    await wait(1200);
    await p.fill("textarea", "How long do the transition services run, and what do they cover?");
    await p.keyboard.press("Enter");
    await p.waitForSelector(".synth");
    await wait(2200);
  }),
  README("library-dark", "/?picture&overview=full&briefing=up-to-date#/library", async (p) => {
    await p.waitForSelector(".doc-row");
    await p.evaluate(() => window.__cgMock.drop(["Supplier Contracts.pdf", "Site Visit Notes.docx", "Cost Baseline.xlsx"].map((n) => `/Users/demo/Larch/${n}`)));
    await wait(9000);
  }),
];
const OVERVIEW_SHOTS = [
  ...README_SHOTS,
  ...[1280, 1728].flatMap((w) => TAB_IDS.map((t) => OV(`full-${t}-${w}`, "full", t, { width: w }))),
  ...["forerunner", "matrix", "westeros", "beach"].flatMap((world) => ["glance", "locations"].map((t) => OV(`full-${t}-${world}-1280`, "full", t, { world }))),
  OV("partial-financials-1280", "partial", "financials"),
  OV("partial-glance-1280", "partial", "glance"),
  OV("building-glance-1280", "building", "glance"),
  OV("reading-off-glance-1280", "reading-off", "glance"),
  OV("general-glance-1280", "general", "glance"),
  OV("two-values-financials-1280", "two-values", "financials"),
  OV("longtext-locations-1280", "longtext", "locations"),
  OV("longtext-technology-1280", "longtext", "technology"),
  OV("longtext-glance-1280", "longtext", "glance"),
  OV("longtext-locations-1100", "longtext", "locations", { width: 1100, tables: false }),
  OV("longtext-locations-2000", "longtext", "locations", { width: 2000 }),
  OV("longtext-technology-1100", "longtext", "technology", { width: 1100, tables: false }),
  OV("corrected-financials-1280", "corrected", "financials"),
  OV("opportunities-glance-1280", "opportunities", "glance", { before: async (p) => { await p.locator("[data-testid=analysis-block]").scrollIntoViewIfNeeded(); await p.evaluate(() => document.querySelector(".ov").scrollBy(0, 200)); await wait(300); } }),
  OV("decisions-glance-1280", "full", "glance", { before: async (p) => { await p.locator("[data-testid=decisions]").scrollIntoViewIfNeeded(); await p.evaluate(() => document.querySelector(".ov").scrollBy(0, 300)); await wait(300); } }),
  OV("edit-glance-1280", "edit", "glance"),
  OV("add-block-glance-1280", "add-block", "glance"),
  OV("question-t1-1280", "question", "t:1"),
  OV("custom-t1-1280", "custom", "t:1"),
  OV("custom-glance-1280", "custom", "glance"),
  OV("proposal-glance-1280", "proposal", "glance"),
  ...CALM_SHOTS,
  {
    name: "90-overview-source-popover-1280", url: "/?overview=full#/overview", viewport: { width: 1280, height: 900 },
    async run(page) { await gotoTab(page, "financials"); await page.click("[data-row=m-ebitda] .fv"); await page.waitForSelector("[data-testid=fact-pop]"); await wait(500); },
  },
  {
    name: "90-overview-correct-1280", url: "/?overview=full#/overview", viewport: { width: 1280, height: 900 },
    async run(page) {
      await gotoTab(page, "financials");
      await page.click("[data-row=m-rev] td:nth-child(3) .fv");
      await page.click("[data-testid=fact-pop] button:has-text('Correct')");
      await page.fill("[data-testid=fact-pop] input", "394.1");
      await page.click("[data-testid=fact-pop] button:has-text('Save')");
      await page.waitForSelector("[data-row=m-rev] .yours");
      await wait(600);
    },
  },
  {
    name: "90-overview-analysis-asked-1280", url: "/?overview=full#/overview", viewport: { width: 1280, height: 900 },
    async run(page) { await gotoTab(page, "glance"); await page.click("[data-testid=ai-cta] button"); await page.waitForSelector("[data-testid=analysis-block]"); await wait(500); },
  },
  {
    name: "90-overview-opening", url: "/?overview=full", viewport: { width: 1280, height: 900 },
    async run(page) {
      await page.waitForSelector("[data-testid=tab-panel]");
      const h = await page.evaluate(() => location.hash);
      if (h !== "#/overview") throw new Error(`opened on ${h}`);
      await wait(500);
    },
  },
];

const SHOTS = [
  ...OVERVIEW_SHOTS,
  ...BRIEFING_SHOTS,
  ...[[1280, "72-topbar-recording-1280"], [1440, "72-topbar-recording-1440"], [2000, "72-topbar-recording-2000"]].map(([width, name]) => ({
    // cg77: while a call records the top bar carries a compact pill that never overlaps or cuts the
    // search box, is hidden on Calls (its own badge shows there) and jumps back to the call
    name,
    url: "/#/calls",
    viewport: { width, height: 900 },
    async run(page) {
      await page.waitForSelector("[data-testid=open-record]");
      await page.click("[data-testid=open-record]");
      await page.waitForSelector("[data-testid=record-start]");
      await wait(1200);
      const readIt = await page.$("button:has-text('Read it')");
      if (readIt) { await readIt.click(); await page.click("[data-testid=consent] button.btn--primary"); await wait(500); }
      const told = await page.$(".rec input[type=checkbox]");
      if (told && !(await told.isChecked())) await told.check();
      await page.click("[data-testid=record-start]");
      await page.waitForFunction(() => /Recording/.test(document.querySelector("[data-testid=open-record]")?.textContent || ""), null, { timeout: 8000 });
      if (await page.$("[data-testid=rec-indicator]")) throw new Error("the top-bar pill shows on the Calls screen");
      await page.evaluate(() => { location.hash = "#/ask"; });
      await page.waitForSelector("[data-testid=rec-indicator]");
      await wait(1500);
      const bad = await page.evaluate(() => {
        const out = [];
        const rect = (q) => document.querySelector(q)?.getBoundingClientRect();
        const pill = rect("[data-testid=rec-indicator]"), search = rect(".palette-btn"), left = rect(".topbar .left");
        const txt = document.querySelector("[data-testid=rec-indicator]");
        if (txt.scrollWidth > txt.clientWidth + 1) out.push("the pill text is cut off");
        if (pill.left < search.right - 1 && search.left < pill.right - 1) out.push("the pill overlaps the search box");
        if (pill.right > left.right + 1) out.push("the pill runs out of its column");
        if (pill.height > 30) out.push("the pill wraps");
        return out;
      });
      if (bad.length) throw new Error(`top bar at ${width}px: ${bad.join("; ")}`);
    },
  })),
  {
    name: "71-calls",
    url: "/#/calls",
    async run(page) {
      await page.waitForSelector(".calls .list");
      await wait(1200);
      const row = await page.$(".calls .list .rows .row");
      if (row) { await row.click(); await wait(1200); }
    },
  },
  {
    // cg155: calls recorded with "Decide later" wait in To sort (one with a suggestion, one
    // without); a sorted call is filed in two projects; the rail's Calls entry counts the waiting
    name: "73-calls-to-sort",
    url: "/#/calls",
    async run(page) {
      await page.waitForSelector("[data-testid=call-sorting] [data-testid=to-sort]");
      await page.waitForSelector("[data-testid=calls-to-sort-count]");
      await page.waitForSelector("[data-testid=filed]");
      const n = await page.$$eval("[data-testid=to-sort] > li", (els) => els.length);
      if (n !== 2) throw new Error(`expected 2 calls to sort, saw ${n}`);
      if (!(await page.$("[data-testid=suggestion]"))) throw new Error("the suggestion row is missing");
      // open the project choice on the call without a suggestion
      const choose = await page.$$("[data-testid=to-sort] > li [data-testid=choose]");
      await choose[choose.length - 1].click();
      await page.waitForSelector("[data-testid=project-picker]");
      await wait(600);
    },
  },
  {
    name: "70-since-last-here",
    url: "/#/ask",
    async run(page) {
      await page.evaluate(() => localStorage.setItem("cg.lastSeen.project-beacon", "50"));
      await page.reload();
      await page.waitForSelector(".since");
      await page.waitForSelector(".suggestion");
      await wait(2000);
    },
  },
  {
    name: "70-templates",
    url: "/#/templates",
    viewport: { width: 1440, height: 1500 },
    async run(page) {
      await chooseSample(page);
    },
  },
  {
    name: "70-templates-light",
    url: "/#/templates",
    theme: "light",
    async run(page) {
      await chooseSample(page);
    },
  },
  {
    name: "70-templates-narrow",
    url: "/#/templates",
    viewport: { width: 700, height: 1900 },
    async run(page) {
      await chooseSample(page);
      const wide = await page.evaluate(() => document.querySelector(".tpl").scrollWidth - document.querySelector(".tpl").clientWidth);
      if (wide > 0) throw new Error(`scrolls sideways by ${wide}px`);
    },
  },
  {
    // the page as it opens: nothing chosen yet
    name: "70-templates-start",
    url: "/#/templates",
    async run(page) {
      await page.waitForSelector("[data-testid=pick-hint]");
      await wait(500);
    },
  },
  {
    // by keyboard only, with less motion: choose, leave a part out, write a note, send
    name: "70-templates-sent",
    url: "/#/templates",
    viewport: { width: 1440, height: 1500 },
    async run(page) {
      await page.emulateMedia({ reducedMotion: "reduce" });
      await page.waitForSelector("[data-testid=sample-row]");
      await tabTo(page, "[data-testid=sample-row]");
      await page.keyboard.press("Enter");
      await page.waitForSelector("[data-testid=look-summary]");
      await tabTo(page, "[data-testid=group-none] input");
      await page.keyboard.press("Space");
      await tabTo(page, "[data-testid=make-note]");
      await page.keyboard.type("For the steering committee, keep it to 5 slides");
      await page.waitForSelector("[data-testid^=send-]");
      await tabTo(page, "[data-testid^=send-]");
      await page.keyboard.press("Enter");
      await page.waitForSelector("[data-testid=sent-line]");
      await wait(400);
    },
  },
  {
    name: "70-templates-look-error",
    url: "/?look=error#/templates",
    async run(page) {
      await page.waitForSelector("[data-testid=sample-row]");
      await page.click("[data-testid=sample-row]");
      await page.waitForSelector(".part .err");
      await wait(400);
    },
  },
  {
    // 150 parts, long names, all shown
    name: "70-templates-many",
    url: "/?look=many#/templates",
    viewport: { width: 1000, height: 1400 },
    async run(page) {
      await chooseSample(page);
      await page.click("[data-testid=group-found] .link");
      await wait(300);
    },
  },
  {
    name: "70-templates-outputs",
    url: "/#/templates/outputs",
    async run(page) {
      await page.waitForSelector(".tpl .out");
      await page.click("[data-testid=earlier] summary");
      await wait(500);
    },
  },
  {
    // cg158: three files chosen at once appear as rows at once, each with its own state
    name: "158-templates-adding",
    url: "/?scenario=empty#/templates",
    async run(page) {
      await page.waitForSelector(".tpl .empty, .tpl .notice, .tpl");
      await wait(600);
      await page.evaluate(() =>
        window.__cgMock.drop([
          "/Users/demo/Templates/Board update (slow).pptx",
          "/Users/demo/Templates/Monthly memo.docx",
          "/Users/demo/Templates/Fee model.zip",
        ]),
      );
      await page.waitForSelector("[data-testid=add-queue] .add-row.failed");
      await wait(2200);
      const states = await page.$$eval(".add-row", (els) => els.map((e) => e.dataset.state));
      if (states.length !== 3) throw new Error(`expected 3 add rows, saw ${states.join(",")}`);
      if (await page.$(".tpl .empty")) throw new Error("still says there is nothing");
    },
  },
  {
    name: "70-templates-empty",
    url: "/?scenario=empty#/templates",
    async run(page) {
      await page.waitForSelector(".tpl .empty");
      await wait(500);
    },
  },
  {
    name: "49-activity-what-changed",
    url: "/#/activity",
    async run(page) {
      await page.waitForSelector(".wc .lines li");
      await wait(600);
    },
  },
  {
    name: "01-ask-empty",
    url: "/#/ask",
    async run(page) {
      await page.waitForSelector(".suggestion");
      await wait(600);
    },
  },
  {
    name: "02-ask-answer",
    url: "/#/ask",
    async run(page) {
      await page.waitForSelector(".suggestion");
      await wait(1500);
      await page.fill("textarea", "What risks affect Northwind Gate and who owns them?");
      await page.keyboard.press("Enter");
      await page.waitForSelector(".card .n");
      await wait(2200);
      await page.hover(".cards .card:nth-child(1)");
      await wait(450);
    },
  },
  {
    name: "03-ask-dossier",
    url: "/#/ask",
    async run(page) {
      await page.waitForSelector(".suggestion");
      await wait(1200);
      await page.fill("textarea", "Who is Dana Whitfield?");
      await page.keyboard.press("Enter");
      await page.waitForSelector(".card .n");
      await wait(1600);
      await page.click(".cards .card:nth-child(1) .mention");
      await wait(1400);
    },
  },
  ...[1280, 1728].map((width) => ({
    // cg158: a document that came from inside another file shows a 150-character path and both chips;
    // no cell may paint outside its column at any width
    name: `158-library-long-path-${width}`,
    url: "/?scenario=longpath#/library",
    viewport: { width, height: 900 },
    async run(page) {
      await page.waitForSelector(".doc-row");
      await wait(900);
      const bad = await page.evaluate(() => {
        const out = [];
        for (const row of document.querySelectorAll(".doc-row")) {
          const cells = [...row.children];
          for (const cell of cells) {
            const c = cell.getBoundingClientRect();
            for (const el of cell.querySelectorAll("*")) {
              const r = el.getBoundingClientRect();
              if (!r.width) continue;
              if (r.right > c.right + 1 || r.left < c.left - 1) out.push(`${el.className || el.tagName} paints outside its cell`);
            }
          }
        }
        return out.slice(0, 5);
      });
      if (bad.length) throw new Error(`documents list at ${width}px: ${bad.join("; ")}`);
    },
  })),
  ...["default", "forerunner", "matrix", "westeros", "beach"].map((world) => ({
    // cg158: no rail label is cut in any skin
    name: `158-rail-${world}`,
    url: "/#/library",
    prefs: { world },
    async run(page) {
      await page.waitForSelector(".rail .item .name");
      await wait(900);
      const bad = await page.evaluate(() => {
        const rail = document.querySelector(".rail").getBoundingClientRect();
        return [...document.querySelectorAll(".rail .item .name")]
          .filter((n) => n.scrollWidth > n.clientWidth || n.getBoundingClientRect().right > rail.right - 2 || n.getBoundingClientRect().left < rail.left + 2)
          .map((n) => n.textContent);
      });
      if (bad.length) throw new Error(`rail labels cut in ${world}: ${bad.join(", ")}`);
    },
  })),
  {
    name: "04-library",
    url: "/#/library",
    async run(page) {
      await page.waitForSelector(".doc-row");
      await wait(500);
    },
  },
  {
    name: "05-library-import",
    url: "/#/library",
    async run(page) {
      await page.waitForSelector(".doc-row");
      await page.evaluate(() =>
        window.__cgMock.drop([
          "/Users/demo/Diligence/Project Beacon/Customer call — Crestline.md",
          "/Users/demo/Diligence/Project Beacon/Pricing appendix.pdf",
          "/Users/demo/Diligence/Project Beacon/Northwind CIM 2026.pdf",
          "/Users/demo/Diligence/Project Beacon/Interview notes — O. Castellanos.docx",
        ]),
      );
      await wait(3600);
    },
  },
  {
    name: "06-library-drop-overlay",
    url: "/#/library",
    async run(page) {
      await page.waitForSelector(".doc-row");
      await page.evaluate(() => window.__cgMock.hover(true));
      await wait(400);
    },
  },
  {
    name: "07-document",
    url: "/#/library",
    async run(page) {
      await page.waitForSelector(".doc-row");
      await page.click(".doc-row:nth-child(1) .doc-open");
      await page.waitForSelector(".doc-text");
      await wait(900);
    },
  },
  {
    name: "08-document-cited",
    url: "/#/ask",
    async run(page) {
      await page.waitForSelector(".suggestion");
      await page.fill("textarea", "customer concentration Aldermoor");
      await page.keyboard.press("Enter");
      await page.waitForSelector(".card .n");
      await wait(800);
      await page.click(".cards .card:nth-child(1) .src");
      await page.waitForSelector(".doc-text mark");
      await wait(1000);
    },
  },
  {
    name: "09-graph",
    url: "/#/graph",
    async run(page) {
      await page.waitForSelector(".toolbar");
      await wait(5200);
    },
  },
  {
    name: "10-graph-focus",
    url: "/#/graph",
    async run(page) {
      await page.waitForSelector(".toolbar");
      await wait(4800);
      await page.fill(".search input", "Priya");
      await wait(200);
      await page.keyboard.press("Enter");
      await wait(1800);
    },
  },
  {
    name: "15-schema",
    url: "/#/schema",
    async run(page) {
      await page.waitForSelector(".type-card");
      await wait(700);
    },
  },
  {
    name: "16-settings-memories",
    url: "/#/settings/memories",
    async run(page) {
      await page.waitForSelector(".settings");
      await wait(600);
    },
  },
  {
    name: "17-settings-models",
    url: "/#/settings/models",
    async run(page) {
      await page.waitForSelector(".settings");
      await wait(600);
    },
  },
  {
    name: "18-settings-connections",
    url: "/#/settings/connections",
    async run(page) {
      await page.waitForSelector(".settings");
      await wait(600);
    },
  },
  {
    name: "19-settings-diagnostics",
    url: "/#/settings/diagnostics",
    async run(page) {
      await page.waitForSelector(".settings");
      await wait(600);
    },
  },
  {
    name: "20-command-palette",
    url: "/#/graph",
    async run(page) {
      await page.waitForSelector(".toolbar");
      await wait(1500);
      await page.keyboard.press("Meta+k");
      await wait(150);
      await page.keyboard.type("north");
      await wait(400);
    },
  },
  {
    name: "21-memory-busy",
    url: "/?scenario=busy#/library",
    async run(page) {
      await page.waitForSelector(".overlay");
      await wait(500);
    },
  },
  {
    name: "22-engine-down",
    url: "/?scenario=down#/ask",
    async run(page) {
      await page.waitForSelector(".overlay");
      await wait(500);
    },
  },
  {
    name: "23-welcome",
    url: "/?scenario=empty#/ask",
    async run(page) {
      await page.waitForSelector(".welcome .drop");
      await wait(700);
    },
  },
  {
    name: "42-welcome-shape-chosen",
    url: "/?scenario=empty#/ask",
    async run(page) {
      await page.waitForSelector(".welcome .more");
      await page.click(".welcome .more summary");
      await page.waitForSelector(".welcome .core");
      await page.click(".welcome .shape .linkbtn");
      await page.waitForSelector(".welcome .tpl");
      await page.click(".welcome .tpl >> nth=1");
      await page.fill(".welcome .name input", "project-atlas");
      await page.click(".welcome .llm button:has-text('Download')");
      await wait(1600);
    },
  },
  {
    name: "43-welcome-dragging",
    url: "/?scenario=empty#/ask",
    async run(page) {
      await page.waitForSelector(".welcome .drop");
      await page.evaluate(() => window.__cgMock.hover(true));
      await wait(400);
    },
  },
  {
    name: "24-ask-light",
    url: "/#/ask",
    theme: "light",
    async run(page) {
      await page.waitForSelector(".suggestion");
      await wait(1200);
      await page.fill("textarea", "What risks affect Northwind Gate and who owns them?");
      await page.keyboard.press("Enter");
      await page.waitForSelector(".card .n");
      await wait(2200);
    },
  },
  {
    name: "25-graph-light",
    url: "/#/graph",
    theme: "light",
    async run(page) {
      await page.waitForSelector(".toolbar");
      await wait(5000);
    },
  },
  {
    name: "27-models-downloading",
    url: "/#/settings/models",
    async run(page) {
      await page.waitForSelector(".mcard");
      await page.click(".mcard:has-text('Resume download') button:has-text('Resume')");
      await wait(1400);
    },
  },
  {
    name: "28-models-running",
    url: "/#/settings/models",
    async run(page) {
      await page.waitForSelector(".mcard");
      await page.click(".mcard:has-text('2B') button:has-text('Use this model')");
      await page.waitForSelector(".llm.on");
      await wait(3200);
      await page.click(".logbtn");
      await wait(300);
    },
  },
  {
    name: "29-models-backoff",
    url: "/#/settings/models",
    async run(page) {
      await page.waitForSelector(".mcard");
      await page.click(".mcard:has-text('2B') button:has-text('Use this model')");
      await wait(3000);
      await page.evaluate(() => window.__cgMock.crashLlm(false));
      await wait(500);
    },
  },
  {
    name: "30-models-refused-ram",
    url: "/?models=refuse#/settings/models",
    async run(page) {
      await page.waitForSelector(".mcard");
      await page.click(".mcard:has-text('2B') button:has-text('Use this model')");
      await wait(900);
    },
  },
  {
    name: "31-models-import-unverified",
    url: "/?models=fresh#/settings/models",
    async run(page) {
      await page.waitForSelector(".mcard");
      await page.click(".import button:has-text('Choose a file')");
      await page.waitForSelector(".consent");
      await page.click(".consent input[type=checkbox]");
      await wait(300);
    },
  },
  {
    name: "32-ask-written-answer",
    url: "/#/ask",
    async run(page) {
      await page.waitForSelector(".suggestion");
      await page.evaluate(() => window.__cgMock.llmReady());
      await wait(1200);
      await page.fill("textarea", "What risks affect Northwind Gate and who owns them?");
      await page.keyboard.press("Enter");
      await page.waitForSelector(".synth");
      await wait(2200);
      await page.hover(".synth .cite-inline >> nth=0");
      await wait(500);
    },
  },
  {
    name: "33-import-extracting",
    url: "/#/library",
    async run(page) {
      await page.waitForSelector(".doc-row");
      await page.evaluate(() =>
        window.__cgMock.drop([
          "/Users/demo/Diligence/Project Beacon/Customer call — Crestline.md",
          "/Users/demo/Diligence/Project Beacon/Pricing appendix.pdf",
          "/Users/demo/Diligence/Project Beacon/Interview notes — O. Castellanos.docx",
          "/Users/demo/Diligence/Project Beacon/Renewal terms.pdf",
        ]),
      );
      await page.waitForFunction(() => document.querySelectorAll(".tray .row.extracting").length >= 2, null, { timeout: 15000 });
      await wait(400);
    },
  },
  {
    name: "34-schema-editor",
    url: "/#/schema",
    async run(page) {
      await page.waitForSelector(".type-card:not(.sk)");
      await wait(700);
    },
  },
  {
    name: "35-schema-preview",
    url: "/#/schema",
    async run(page) {
      await page.waitForSelector(".type-card:not(.sk)");
      await page.click(".type-card:has-text('Person') .key");
      await page.fill(".type-card .inline input", "individual");
      await page.keyboard.press("Enter");
      await page.waitForSelector(".sheet .impact");
      await wait(500);
    },
  },
  {
    name: "36-schema-stale",
    url: "/#/schema",
    async run(page) {
      await page.waitForSelector(".type-card:not(.sk)");
      await page.click(".type-card:has-text('Risk') .tc-actions button:has-text('Retire')");
      await page.waitForSelector(".sheet .impact");
      await page.evaluate(() => window.__cgMock.bump());
      await page.click(".sheet button:has-text('Apply')");
      await page.waitForSelector(".sheet .stale");
      await wait(400);
    },
  },
  {
    name: "37-schema-history",
    url: "/#/schema",
    async run(page) {
      await page.waitForSelector(".type-card:not(.sk)");
      await page.click(".type-card:has-text('Metric') .prop:has-text('value')");
      await page.selectOption(".prop-ed select", "FLOAT");
      await page.click(".prop-ed .pe-row:has(select) button");
      await page.waitForSelector(".sheet .impact");
      await wait(300);
      await page.click(".sheet button:has-text('Apply')");
      await wait(900);
      await page.click(".type-card:has-text('Deal') .desc");
      await page.fill(".desc-form textarea", "A transaction, contract or financing event — including customer renewals and credit lines.");
      await page.click(".desc-form button[type=submit]");
      await page.waitForSelector(".sheet .impact");
      await page.click(".sheet button:has-text('Apply')");
      await wait(1000);
      await page.hover(".history li >> nth=0");
      await wait(300);
    },
  },
  {
    name: "40-settings-memory-delete",
    url: "/#/settings/memories",
    async run(page) {
      await page.waitForSelector(".mem");
      await page.click(".mem:has-text('aldermoor-rfp') button:has-text('Delete')");
      await page.waitForSelector(".mem-del .dl-c");
      await page.fill(".mem-del input", "aldermoor-rfp");
      await wait(300);
    },
  },
  {
    // Track C: this project's measured machine (36 GB M5 Max, on battery) — hardware, the
    // recommended tier and why, "paused — on battery", and the Experimental (Colibri) disclosure.
    name: "42-models-tiers",
    url: "/?hw=36#/settings/models",
    async run(page) {
      await page.waitForSelector(".tiers .tcard");
      await page.waitForSelector(".tiers .hw-t b");
      await page.click(".tiers details.exp summary");
      await page.click(".tiers .exp .check input");
      await wait(300);
      await page.evaluate(() => document.querySelector(".tiers")?.scrollIntoView({ block: "start" }));
      await wait(400);
    },
  },
  {
    name: "41-models-upgrade-search",
    url: "/#/settings/models",
    async run(page) {
      await page.waitForSelector(".upgrade");
      await page.click(".upgrade button:has-text('Upgrade')");
      await wait(1500);
    },
  },
  // ---- CanonGraph 2.1 — Autopilot ---------------------------------------------------------------
  {
    name: "50-activity",
    url: "/#/activity",
    async run(page) {
      await page.waitForSelector(".list .row");
      await wait(700);
    },
  },
  {
    name: "51-activity-undo-confirm",
    url: "/#/activity",
    async run(page) {
      await page.waitForSelector(".list .row");
      await wait(400);
      await page.click(".list .row:has(.undo) .undo >> nth=0");
      await wait(500);
    },
  },
  {
    name: "54-dossier-history",
    url: "/#/graph",
    async run(page) {
      await page.waitForSelector(".toolbar");
      await page.waitForFunction(() => window.__cgLayout && window.__cgLayout.state !== "running", null, { timeout: 60000 });
      await page.fill("input[placeholder^=\"Find and focus\"]", "Dana Whitfield");
      await wait(300);
      await page.keyboard.press("Enter");
      await page.waitForSelector(".dossier .hwrap");
      await page.click(".dossier .hwrap summary");
      await wait(1200);
    },
  },
  {
    name: "55-dossier-extra-details",
    url: "/#/graph",
    async run(page) {
      await page.waitForSelector(".toolbar");
      await page.waitForFunction(() => window.__cgLayout && window.__cgLayout.state !== "running", null, { timeout: 60000 });
      await page.fill("input[placeholder^=\"Find and focus\"]", "Halvard Capital");
      await wait(300);
      await page.keyboard.press("Enter");
      await page.waitForSelector(".dossier .extra");
      await wait(1200);
    },
  },
  {
    name: "59-schema-packs",
    url: "/#/schema",
    async run(page) {
      await page.waitForSelector(".packs .pk");
      await wait(900);
    },
  },
  {
    name: "60-schema-pack-confirm",
    url: "/#/schema",
    async run(page) {
      await page.waitForSelector(".packs .pk");
      await page.click(".pk--suggested .sw");
      await page.waitForSelector(".pk .confirm");
      await wait(500);
    },
  },
  {
    name: "61-schema-auto-type",
    url: "/#/schema",
    async run(page) {
      await page.waitForSelector(".auto-t");
      await page.evaluate(() => document.querySelector(".auto-t")?.closest("article")?.scrollIntoView({ block: "center" }));
      await wait(600);
    },
  },
  {
    name: "62-library-tables",
    url: "/#/library/Commercial%20DD%20%E2%80%94%20Ostrander.pdf",
    async run(page) {
      await page.waitForSelector(".tcard");
      await wait(700);
    },
  },
  {
    name: "63-table-viewer",
    url: "/#/library/Commercial%20DD%20%E2%80%94%20Ostrander.pdf",
    async run(page) {
      await page.waitForSelector(".tcard");
      await page.click(".tcard");
      await page.waitForSelector(".tv tbody tr");
      await page.click(".tv th:nth-child(4) button");
      await wait(200);
      await page.click(".tv th:nth-child(4) button");
      await page.click(".tv tbody tr:nth-child(2) td:nth-child(4) button");
      await wait(600);
    },
  },
  {
    name: "64-ask-table-answer",
    url: "/#/ask",
    async run(page) {
      await page.waitForSelector(".suggestion");
      await wait(600);
      await page.fill("textarea", "What is the total ARR by segment?");
      await page.keyboard.press("Enter");
      await page.waitForSelector(".tres");
      await wait(1800);
    },
  },
  {
    name: "65-connect-your-ai",
    url: "/#/settings/connections",
    async run(page) {
      await page.waitForSelector(".cai .card");
      await wait(700);
    },
  },
  {
    name: "66-context-pack",
    url: "/#/ask",
    async run(page) {
      await page.waitForSelector(".suggestion");
      await wait(600);
      await page.fill("textarea", "What risks affect Northwind Gate and who owns them?");
      await page.keyboard.press("Enter");
      await page.waitForSelector(".packbtn");
      await wait(600);
      await page.click(".packbtn");
      await page.waitForSelector(".cp .brief2");
      await wait(600);
    },
  },
  {
    name: "68-context-pack-cut",
    url: "/#/ask",
    async run(page) {
      await page.waitForSelector(".suggestion");
      await wait(600);
      await page.fill("textarea", "What risks affect Northwind Gate and who owns them?");
      await page.keyboard.press("Enter");
      await page.waitForSelector(".packbtn");
      await page.click(".packbtn");
      await page.waitForSelector(".cp .brief2");
      await page.selectOption(".cp .bsel", "1000");
      await page.click(".cp .q button[type=submit]");
      await page.waitForSelector(".cp .cut");
      await wait(600);
    },
  },
  {
    name: "69-connect-done",
    url: "/#/settings/connections",
    async run(page) {
      await page.waitForSelector(".cai .card .btn--primary");
      await page.click(".cai .card:has-text('Claude Desktop') .btn--primary");
      await page.waitForSelector(".cai .card:has-text('Claude Desktop').wired");
      await wait(700);
    },
  },
  {
    name: "70-connect-cli-missing",
    url: "/?cli=missing#/settings/connections",
    async run(page) {
      await page.waitForSelector(".cai .missing");
      await wait(600);
    },
  },
  {
    name: "w1-default-overview",
    url: "/#/graph",
    prefs: { world: "default" },
    async run(page) {
      await page.waitForSelector(".toolbar");
      await page.waitForFunction(() => window.__cgLayout && window.__cgLayout.state !== "running", null, { timeout: 60000 });
      await wait(1400);
    },
  },
  {
    name: "w1-default-focused",
    url: "/#/graph",
    prefs: { world: "default" },
    async run(page) {
      await page.waitForSelector(".toolbar");
      await page.waitForFunction(() => window.__cgLayout && window.__cgLayout.state !== "running", null, { timeout: 60000 });
      await page.fill("input[aria-label='Find a node']", "Dana Whitfield");
      await wait(300);
      await page.keyboard.press("Enter");
      await page.waitForSelector(".dossier");
      await wait(1500);
    },
  },
  {
    name: "w2-forerunner-overview",
    url: "/#/graph",
    prefs: { world: "forerunner" },
    async run(page) {
      await page.waitForSelector(".toolbar");
      await page.waitForFunction(() => window.__cgLayout && window.__cgLayout.state !== "running", null, { timeout: 60000 });
      await wait(1400);
    },
  },
  {
    name: "w2-forerunner-focused",
    url: "/#/graph",
    prefs: { world: "forerunner" },
    async run(page) {
      await page.waitForSelector(".toolbar");
      await page.waitForFunction(() => window.__cgLayout && window.__cgLayout.state !== "running", null, { timeout: 60000 });
      await page.fill("input[aria-label='Find a node']", "Dana Whitfield");
      await wait(300);
      await page.keyboard.press("Enter");
      await page.waitForSelector(".dossier");
      await wait(1500);
    },
  },
  {
    name: "w3-matrix-overview",
    url: "/#/graph",
    prefs: { world: "matrix" },
    async run(page) {
      await page.waitForSelector(".toolbar");
      await page.waitForFunction(() => window.__cgLayout && window.__cgLayout.state !== "running", null, { timeout: 60000 });
      await wait(1400);
    },
  },
  {
    name: "w3-matrix-focused",
    url: "/#/graph",
    prefs: { world: "matrix" },
    async run(page) {
      await page.waitForSelector(".toolbar");
      await page.waitForFunction(() => window.__cgLayout && window.__cgLayout.state !== "running", null, { timeout: 60000 });
      await page.fill("input[aria-label='Find a node']", "Dana Whitfield");
      await wait(300);
      await page.keyboard.press("Enter");
      await page.waitForSelector(".dossier");
      await wait(1500);
    },
  },
  {
    name: "w4-westeros-overview",
    url: "/#/graph",
    prefs: { world: "westeros" },
    async run(page) {
      await page.waitForSelector(".toolbar");
      await page.waitForFunction(() => window.__cgLayout && window.__cgLayout.state !== "running", null, { timeout: 60000 });
      await wait(1400);
    },
  },
  {
    name: "w4-westeros-focused",
    url: "/#/graph",
    prefs: { world: "westeros" },
    async run(page) {
      await page.waitForSelector(".toolbar");
      await page.waitForFunction(() => window.__cgLayout && window.__cgLayout.state !== "running", null, { timeout: 60000 });
      await page.fill("input[aria-label='Find a node']", "Dana Whitfield");
      await wait(300);
      await page.keyboard.press("Enter");
      await page.waitForSelector(".dossier");
      await wait(1500);
    },
  },
  {
    name: "w5-beach-overview",
    url: "/#/graph",
    prefs: { world: "beach" },
    async run(page) {
      await page.waitForSelector(".toolbar");
      await page.waitForFunction(() => window.__cgLayout && window.__cgLayout.state !== "running", null, { timeout: 60000 });
      await wait(1400);
    },
  },
  {
    name: "w5-beach-focused",
    url: "/#/graph",
    prefs: { world: "beach" },
    async run(page) {
      await page.waitForSelector(".toolbar");
      await page.waitForFunction(() => window.__cgLayout && window.__cgLayout.state !== "running", null, { timeout: 60000 });
      await page.fill("input[aria-label='Find a node']", "Dana Whitfield");
      await wait(300);
      await page.keyboard.press("Enter");
      await page.waitForSelector(".dossier");
      await wait(1500);
    },
  },
  {
    name: "l1-layout-force",
    url: "/#/graph",
    prefs: { world: "forerunner", layout: "force" },
    async run(page) {
      await page.waitForSelector(".toolbar");
      await page.waitForFunction(() => (window.__cgLayout && window.__cgLayout.state !== "running") || (window.__cgLayoutMode && window.__cgLayoutMode.settled), null, { timeout: 60000 });
      await wait(1600);
    },
  },
  {
    name: "l2-layout-clusters",
    url: "/#/graph",
    prefs: { world: "forerunner", layout: "clusters" },
    async run(page) {
      await page.waitForSelector(".toolbar");
      await page.waitForFunction(() => (window.__cgLayout && window.__cgLayout.state !== "running") || (window.__cgLayoutMode && window.__cgLayoutMode.settled), null, { timeout: 60000 });
      await wait(1600);
    },
  },
  {
    name: "l3-layout-radial",
    url: "/#/graph",
    prefs: { world: "forerunner", layout: "radial" },
    async run(page) {
      await page.waitForSelector(".toolbar");
      await page.waitForFunction(() => (window.__cgLayout && window.__cgLayout.state !== "running") || (window.__cgLayoutMode && window.__cgLayoutMode.settled), null, { timeout: 60000 });
      await wait(1600);
    },
  },
  {
    name: "l4-layout-timeline",
    url: "/#/graph",
    prefs: { world: "forerunner", layout: "timeline" },
    async run(page) {
      await page.waitForSelector(".toolbar");
      await page.waitForFunction(() => (window.__cgLayout && window.__cgLayout.state !== "running") || (window.__cgLayoutMode && window.__cgLayoutMode.settled), null, { timeout: 60000 });
      await wait(1600);
    },
  },
  {
    name: "w6-hud",
    url: "/#/graph",
    prefs: { world: "matrix" },
    async run(page) {
      await page.waitForSelector(".toolbar");
      await page.waitForFunction(() => window.__cgLayout && window.__cgLayout.state !== "running", null, { timeout: 60000 });
      await page.click(".hud-wrap .trigger");
      await page.waitForSelector(".hud .pv");
      await wait(900);
    },
  },
  {
    name: "w7-world-app-chrome",
    url: "/#/ask",
    prefs: { world: "westeros" },
    async run(page) {
      await page.waitForSelector(".suggestion");
      await wait(1600);
    },
  },
  {
    name: "b1-first-bloom-reading",
    url: "/?scenario=empty#/ask",
    async run(page) {
      await page.waitForSelector(".welcome");
      await wait(600);
      await page.evaluate(() => window.__cgMock.drop(["/Users/demo/Deal/Northwind CIM 2026.pdf", "/Users/demo/Deal/Q2 board deck.pdf", "/Users/demo/Deal/Tech DD findings.docx", "/Users/demo/Deal/Customer call — Brightwater.md", "/Users/demo/Deal/Org chart.xlsx"]));
      await page.waitForSelector(".fb[data-phase='reading']", { timeout: 30000 });
      await wait(2600);
    },
  },
  {
    name: "b2-first-bloom-ready",
    url: "/?scenario=empty#/ask",
    async run(page) {
      await page.waitForSelector(".welcome");
      await wait(600);
      await page.evaluate(() => window.__cgMock.drop(["/Users/demo/Deal/Northwind CIM 2026.pdf", "/Users/demo/Deal/Q2 board deck.pdf", "/Users/demo/Deal/Tech DD findings.docx", "/Users/demo/Deal/Customer call — Brightwater.md", "/Users/demo/Deal/Org chart.xlsx"]));
      await page.waitForSelector(".fb[data-phase='ready']", { timeout: 60000 });
      await wait(1400);
    },
  },
  {
    name: "b3-shortcuts",
    url: "/#/ask",
    async run(page) {
      await page.waitForSelector(".suggestion");
      await page.evaluate(() => (document.activeElement)?.blur?.());
      await page.keyboard.press("?");
      await page.waitForSelector("#sc-t");
      await wait(500);
    },
  },
  {
    name: "b4-palette-recent-worlds",
    url: "/#/ask",
    async run(page) {
      await page.waitForSelector(".suggestion");
      await page.keyboard.press("Meta+k");
      await page.waitForSelector(".palette input");
      await page.keyboard.type("matrix");
      await wait(500);
    },
  },
  // ---- 2.3 feature-completeness: fact actions, export / import, diagnostics ----
  {
    name: "80-dossier-actions",
    url: "/#/graph",
    async run(page) {
      await openDossier(page, "Dana Whitfield");
      await page.waitForSelector(".dossier .fa .bar");
      await page.click(".dossier .fa button:has-text('Confirm')");
      await page.waitForSelector(".dossier .fa button:has-text('Confirmed')");
      await wait(600);
    },
  },
  {
    name: "81-dossier-merge",
    url: "/#/graph",
    async run(page) {
      await openDossier(page, "Halvard Capital");
      await page.click(".dossier .fa button:has-text('Merge')");
      await page.waitForSelector(".dossier .fa .picks button");
      await page.click(".dossier .fa .picks button >> nth=0");
      await page.waitForSelector(".dossier .fa .panel button:has-text('Merge')");
      await wait(400);
    },
  },
  {
    name: "82-dossier-retract",
    url: "/#/graph",
    async run(page) {
      await openDossier(page, "Dana Whitfield");
      await page.click(".dossier .fa button:has-text('Retract')");
      await page.waitForSelector(".dossier .fa .panel button:has-text('Remove for good')");
      await wait(400);
    },
  },
  {
    name: "83-settings-export",
    url: "/#/settings/memories",
    async run(page) {
      await page.waitForSelector(".mem.active");
      await page.click(".mem.active button:has-text('Export')");
      await page.click(".mem.active button:has-text('Export archive')");
      await page.waitForSelector(".mem.active .exp-done");
      await wait(400);
    },
  },
  {
    name: "84-settings-import",
    url: "/#/settings/memories",
    async run(page) {
      await page.waitForSelector(".mem.active");
      await page.evaluate(() => window.__cgMock.drop(["/Users/demo/Downloads/atlas-2026-09-20.canongraph"]));
      await page.waitForSelector(".imp-card form");
      await page.evaluate(() => document.querySelector(".imp")?.scrollIntoView());
      await wait(500);
    },
  },
  {
    name: "85-settings-import-newer",
    url: "/#/settings/memories",
    async run(page) {
      await page.waitForSelector(".mem.active");
      await page.evaluate(() => window.__cgMock.drop(["/Users/demo/Downloads/future-2027-01-01.canongraph"]));
      await page.waitForSelector(".imp-card .err");
      await page.evaluate(() => document.querySelector(".imp")?.scrollIntoView());
      await wait(500);
    },
  },
  {
    name: "86-diagnostics-bundle",
    url: "/#/settings/diagnostics",
    async run(page) {
      await page.click("button:has-text('Copy diagnostics')");
      await page.waitForSelector(".diag-bundle textarea");
      await wait(500);
    },
  },
  {
    name: "87-import-menu",
    url: "/#/ask",
    async run(page) {
      await page.waitForSelector(".suggestion");
      await page.click("[data-drop=import] button");
      await page.waitForSelector(".imp-menu");
      await wait(300);
    },
  },
  {
    name: "88-import-folder-summary",
    url: "/#/library",
    async run(page) {
      await page.waitForSelector(".doc-row");
      await page.keyboard.press("Meta+o");
      await page.waitForSelector(".fid .sync");
      await page.click(".fid .sync input");
      await wait(400);
    },
  },
  // ---- cg83: Conflicts as a call-out list ----
  {
    name: "conflicts",
    url: "/#/conflicts",
    async run(page) {
      await page.waitForSelector(".conflicts [data-testid=issue]");
      await wait(500);
      if (!(await page.textContent("[data-testid=conflicts-headline]")).includes("6 disagreements worth checking")) throw new Error("the headline is not the engine's");
      for (const gone of [".qcard", ".vf", ".kinds"]) if (await page.$(".conflicts " + gone)) throw new Error(`the old ${gone} is still on the page`);
      if ((await page.textContent(".rail")).match(/needs you/i)) throw new Error("the rail still says Needs you");
    },
  },
  {
    // cg163: while the engine builds the conflicts base the page waits calmly — never "agree"
    name: "conflicts-building",
    url: "/?scenario=conflicts-building#/conflicts",
    async run(page) {
      await page.waitForSelector(".conflicts .wait");
      if ((await page.textContent(".conflicts")).includes("Your documents agree")) throw new Error("a building answer reads as 'your documents agree'");
      await wait(300);
    },
  },
  {
    // nothing runs off an issue card in a narrow window
    name: "conflicts-narrow",
    url: "/#/conflicts",
    viewport: { width: 760, height: 900 },
    async run(page) {
      await page.waitForSelector(".conflicts [data-testid=issue]");
      await wait(400);
      const over = await page.evaluate(() => [...document.querySelectorAll(".issue, .issue *")]
        .filter((el) => { const r = el.getBoundingClientRect(); const c = el.closest(".issue").getBoundingClientRect();
          return r.width > 0 && (r.right > c.right + 1 || r.left < c.left - 1); })
        .map((el) => el.className || el.tagName));
      if (over.length) throw new Error(`content runs off an issue card: ${over.slice(0, 5).join(", ")}`);
    },
  },
  {
    name: "conflicts-checked-undo",
    url: "/#/conflicts",
    async run(page) {
      await page.waitForSelector(".conflicts [data-testid=issue]");
      await page.fill("[data-testid=issue] >> nth=0 >> input.note", "Matches the audited accounts");
      await page.click("[data-testid=issue] >> nth=0 >> .choices button >> nth=0");
      await page.waitForSelector("[data-testid=checked-toggle]");
      await page.click("[data-testid=checked-toggle]");
      await page.click("[data-testid=explained-toggle]");
      await page.waitForSelector("[data-testid=checked-list] .chk");
      await wait(500);
    },
  },
  {
    name: "entity-panel",
    url: "/#/graph",
    async run(page) {
      await openDossier(page, "Northwind Mobility");
      await page.waitForSelector("[data-testid=possible-same-note]");
      await wait(400);
    },
  },
  {
    name: "93-ask-sources-disagree",
    url: "/#/ask",
    async run(page) {
      await page.waitForSelector(".suggestion");
      await wait(600);
      await page.fill("textarea", "Who is Dana Whitfield?");
      await page.keyboard.press("Enter");
      await page.waitForSelector(".card .disputed", { timeout: 15000 });
      await wait(1200);
    },
  },
  {
    name: "94-graph-conflict-rings",
    url: "/#/graph",
    async run(page) {
      await page.waitForSelector(".toolbar");
      await page.waitForFunction(() => window.__cgLayout && window.__cgLayout.state !== "running", null, { timeout: 60000 });
      await page.click("button.filt");
      await page.click("label:has-text('Show conflicts') .switch");
      await wait(2500);
    },
  },
  {
    name: "95-library-reliability",
    url: "/#/library/Customer%20call%20%E2%80%94%20Brightwater.md",
    async run(page) {
      await page.waitForSelector(".doc-text");
      await page.waitForSelector(".cons");
      await wait(600);
    },
  },
  {
    name: "26-graph-3000-nodes",
    url: "/?perf=3000#/graph",
    async run(page) {
      await page.waitForSelector(".toolbar");
      await page.waitForFunction(() => window.__cgLayout && window.__cgLayout.state !== "running", null, { timeout: 60000 });
      await wait(800);
    },
  },

  // ---- 2.3 tutorial ----------------------------------------------------------------------------
  {
    name: "t0-welcome-try-sample",
    url: "/?scenario=empty#/ask",
    tutorial: {},
    async run(page) {
      await page.waitForSelector(".welcome [data-tour='try-sample']");
      await wait(600);
    },
  },
  {
    name: "t1-tour",
    url: "/?scenario=empty#/ask",
    tutorial: {},
    async run(page) {
      const snap = (n) => page.screenshot({ path: join(OUT, n + ".png") });
      await page.waitForSelector(".welcome [data-tour='try-sample'] button");
      await page.click(".welcome [data-tour='try-sample'] button");
      await page.waitForSelector(".fb[data-phase='reading']", { timeout: 30000 });
      await wait(2200);
      await snap("t1a-sample-bloom");
      await page.waitForSelector(".fb[data-phase='ready']", { timeout: 60000 });
      await page.keyboard.press("Escape");
      await page.waitForSelector(".coach[data-beat='ask'][data-anchor='ask-input']", { timeout: 15000 });
      await wait(700);
      await snap("t2-coach-ask");
      await page.click(".coach .linkbtn:has-text('Type it for me')");
      await page.keyboard.press("Enter");
      await page.waitForSelector(".coach[data-beat='hover']", { timeout: 20000 });
      await page.waitForSelector(".cards .card");
      await wait(1400);
      await snap("t3-coach-citation");
      await page.hover(".cards .card:nth-child(1)");
      await page.waitForSelector(".coach[data-beat='open-fact']", { timeout: 10000 });
      await wait(700);
      await snap("t4-coach-open-fact");
      if (await page.$("[data-tour='entity-chip']")) await page.click("[data-tour='entity-chip']");
      else {
        // the preview's passages carry no entity links: open a fact from the Graph's search instead
        await page.evaluate(() => { location.hash = "#/graph"; }); // cg153: Graph is the Links tab of Findings
        await page.waitForSelector(".toolbar .search input");
        await page.fill(".toolbar .search input", "Harbor");
        await wait(300);
        await page.keyboard.press("Enter");
      }
      await page.waitForSelector(".coach[data-beat='undo']", { timeout: 15000 });
      await wait(1200);
      await snap("t5-coach-undo");
      if (await page.$("[data-tour='activity-undo']")) {
        await page.click("[data-tour='activity-undo']");
        await wait(400);
        await page.click(".confirm [data-tour='activity-undo']");
      } else {
        await page.waitForSelector(".coach .btn--primary", { timeout: 10000 });
        await snap("t5b-coach-undo-nothing-yet");
        await page.click(".coach .btn--primary");
      }
      await page.waitForSelector(".coach[data-beat='decide']", { timeout: 15000 });
      await wait(3200);
      await snap("t7-coach-conflicts");
      if (await page.$("[data-tour='conflict-check']")) await page.click("[data-tour='conflict-check']");
      else await page.click(".coach .btn--primary");
      await page.waitForSelector(".coach[data-beat='connect']", { timeout: 15000 });
      await wait(1400);
      await snap("t8-coach-connect");
      await page.click(".cai .card .btn--primary");
      await page.waitForSelector(".done-toast", { timeout: 15000 });
      await wait(500);
    },
  },
  {
    name: "t9-checklist",
    url: "/#/ask",
    tutorial: { done: { doc: true, ask: true }, tipsSeen: { schema: true, packs: true, tables: true, worlds: true, sources: true } },
    async run(page) {
      await page.waitForSelector("[data-tour='checklist']");
      await page.click("[data-tour='checklist']");
      await wait(600);
    },
  },
  {
    name: "t10-help-menu",
    url: "/#/ask",
    tutorial: { beat: 3, tipsSeen: { schema: true, packs: true, tables: true, worlds: true, sources: true } },
    async run(page) {
      await page.waitForSelector("[data-tour='help']");
      await page.click("[data-tour='help']");
      await wait(600);
    },
  },
  {
    name: "t11-tip-schema",
    url: "/#/schema",
    tutorial: {},
    async run(page) {
      await page.waitForSelector(".tip[data-tip='schema']", { timeout: 15000 });
      await wait(500);
    },
  },
  {
    name: "t12-tip-worlds",
    url: "/#/graph",
    tutorial: { tipsSeen: { schema: true } },
    async run(page) {
      await page.waitForSelector(".toolbar");
      await page.click(".hud-wrap .trigger");
      await page.waitForSelector(".tip[data-tip='worlds']", { timeout: 15000 });
      await wait(500);
    },
  },
];

const server = await createServer({ root: ROOT, server: { port: 5198, strictPort: false }, logLevel: "error" });
await server.listen();
const base = server.resolvedUrls.local[0].replace(/\/$/, "");
const browser = await chromium.launch({ args: ["--use-angle=metal", "--ignore-gpu-blocklist"] });
let failures = 0;
try {
  for (const shot of SHOTS) {
    if (only.length && !only.some((o) => (process.env.EXACT ? shot.name === o : shot.name.includes(o)))) continue;
    const context = await browser.newContext({ viewport: shot.viewport ?? { width: 1440, height: 900 }, deviceScaleFactor: 2, colorScheme: "dark" });
    await context.addInitScript(({ theme, prefs, tutorial, storage }) => {
      if (sessionStorage.getItem("cg.shot.init")) return; // once per shot: a reload keeps progress
      sessionStorage.setItem("cg.shot.init", "1");
      localStorage.clear();
      if (theme) localStorage.setItem("cg.theme", theme);
      for (const [k, v] of Object.entries(storage ?? {})) localStorage.setItem(k, v);
      if (prefs) localStorage.setItem("cg.graph.prefs.project-beacon", JSON.stringify(prefs));
      // the world is app-wide (cg24): the skin reads cg.world before the first paint
      if (prefs?.world) localStorage.setItem("cg.world", prefs.world);
      // screens are shot without first-visit tips unless a shot is ABOUT the tutorial
      localStorage.setItem("cg.tutorial.v1", JSON.stringify(tutorial ?? { tipsSeen: { schema: true, packs: true, tables: true, worlds: true, sources: true } }));
    }, { theme: shot.theme ?? "dark", prefs: shot.prefs ?? null, tutorial: shot.tutorial ?? null, storage: shot.storage ?? null });
    if (process.env.CLEAN) {
      // README shots: hide the "Preview · mock engine" badge
      await context.addInitScript(() => {
        document.addEventListener("DOMContentLoaded", () => {
          const st = document.createElement("style");
          st.textContent = 'span.mock[title^="No Tauri shell"]{visibility:hidden}';
          document.head.appendChild(st);
        });
      });
    }
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(String(e)));
    page.on("console", (m) => {
      if (m.type() === "error" && !/409|memory_in_use|not running/.test(m.text())) errors.push(m.text());
    });
    try {
      await page.goto(base + shot.url);
      await shot.run(page);
      await page.screenshot({ path: join(OUT, shot.name + ".png") });
      console.log(`✓ ${shot.name}${errors.length ? "  ⚠ " + errors.join(" | ") : ""}`);
      if (errors.length) failures++;
    } catch (e) {
      failures++;
      console.log(`✗ ${shot.name}: ${e.message.split("\n")[0]}${errors.length ? "  ⚠ " + errors.join(" | ") : ""}`);
      await page.screenshot({ path: join(OUT, shot.name + ".FAILED.png") }).catch(() => {});
    }
    await context.close();
  }
} finally {
  await browser.close();
  await server.close();
}
if (failures) {
  console.log(`${failures} shot(s) had problems`);
  process.exitCode = 1;
}
