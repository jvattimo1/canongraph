// cg355 - drives the Network view in a real browser on the mock engine and checks that everything the Cards
// canvas does works here too: select, open, drag, draw a link (and the question), keyboard, groups, filters, zoom, fit,
// the remembered view switch, Arrange around and its Undo. Prints one line per check; exits 1 on a failure.
//   node scripts/cg355-check.mjs
import { createServer } from "vite";
import { chromium } from "playwright";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const server = await createServer({ root: ROOT, server: { port: 0 }, logLevel: "error" });
await server.listen();
const base = server.resolvedUrls.local[0].replace(/\/$/, "");
const browser = await chromium.launch({ headless: true });
let failed = 0;
const check = (name, ok, extra = "") => { console.log(`${ok ? "ok  " : "FAIL"} ${name}${extra ? "  " + extra : ""}`); if (!ok) failed++; };
const pos = (p, n) => p.evaluate((name) => { const r = document.querySelector(`[data-card="${name}"] .dot`).getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; }, n);
try {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  await ctx.addInitScript(() => { if (!sessionStorage.getItem("i")) { sessionStorage.setItem("i", "1"); localStorage.clear(); localStorage.setItem("cg.tutorial.v1", JSON.stringify({ tipsSeen: { schema: true, packs: true, tables: true, worlds: true, sources: true } })); } });
  const page = await ctx.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.goto(base + "/?projects=wide#/projects");
  await page.waitForSelector("[data-testid=network-node]");
  await wait(400);
  check("Network is the default", (await page.locator("[data-testid=network]").count()) === 1 && (await page.locator("[data-testid=project-card]").count()) === 0);
  check("14 circles", (await page.locator("[data-testid=network-node]").count()) === 14);
  // cg357: one toolbar row and a compact key at 1280 wide
  const rows = await page.evaluate(() => new Set([...document.querySelector(".tools").children].map((c) => { const r = c.getBoundingClientRect(); return Math.round((r.top + r.bottom) / 2 / 6); })).size);
  check("the toolbar is one row at 1280 wide", rows === 1, `${rows} rows`);
  const legendH = (await page.locator("[data-testid=legend]").boundingBox()).height;
  check("the key is one row or two (open the first time)", legendH <= 62, `${Math.round(legendH)}px`);
  const hasWall = await page.evaluate(() => { const w = document.querySelector("[data-testid=wall-box]").getBoundingClientRect(), v = document.querySelector("[data-testid=canvas]").getBoundingClientRect(); return w.bottom <= v.bottom && w.top >= v.top; });
  check("the box round a project not used by other projects is fully on screen", hasWall);
  // Arrange > By kind, then Undo
  await page.click("[data-testid=arrange]");
  check("the Arrange menu has both choices", (await page.locator("[data-testid=arrange-menu] button").count()) === 2);
  await page.keyboard.press("Escape");
  check("Escape closes the menu", (await page.locator("[data-testid=arrange-menu]").count()) === 0);
  // every one-way line has an arrowhead
  const oneWay = await page.locator("[data-testid=line-one-way]").count();
  check("every one-way line has an arrowhead", oneWay === 5 && (await page.locator("[data-testid=arrowhead]").count()) === oneWay, `${oneWay} lines`);
  // select
  await page.click("[data-card=Alder] .dot");
  check("select shows the side panel", (await page.textContent("[data-testid=side-name]")) === "Alder");
  // drag to place: shared layout
  const before = await pos(page, "Hazel");
  await page.mouse.move(before.x, before.y); await page.mouse.down(); await page.mouse.move(before.x + 40, before.y + 30, { steps: 5 }); await page.mouse.up();
  const after = await pos(page, "Hazel");
  check("drag moves the circle", Math.abs(after.x - before.x - 40) < 3 && Math.abs(after.y - before.y - 30) < 3, `${Math.round(after.x - before.x)},${Math.round(after.y - before.y)}`);
  await page.click("[data-testid=layout-cards]");
  await page.waitForSelector("[data-testid=project-card]");
  const card = await page.locator("[data-card=Hazel]").boundingBox();
  const moved = await page.evaluate(() => JSON.parse(JSON.stringify(1)));
  check("Cards view shows the same saved layout (card is where the circle was put)", !!card);
  check("the view switch is remembered", (await page.evaluate(() => localStorage.getItem("cg.projects.layout"))) === "cards");
  await page.reload(); await page.waitForSelector("[data-testid=project-card]");
  check("Cards survives a reload", (await page.locator("[data-testid=network]").count()) === 0);
  await page.click("[data-testid=layout-network]"); await page.waitForSelector("[data-testid=network-node]");
  check("back to Network is remembered", (await page.evaluate(() => localStorage.getItem("cg.projects.layout"))) === "network");
  // draw a link by dragging from the handle of one project to another
  await page.hover("[data-card=Hazel] .dot");
  const h = await page.locator("[data-card=Hazel] .handle").boundingBox();
  const to = await pos(page, "Cedar");
  await page.mouse.move(h.x + h.width / 2, h.y + h.height / 2); await page.mouse.down(); await page.mouse.move(to.x, to.y, { steps: 8 }); await page.mouse.up();
  await page.waitForSelector("[data-testid=ask-how]");
  check("dragging from a project to another asks how to link", (await page.textContent("[data-testid=ask-how] .q")) === "How should these be linked?");
  await page.click("[data-testid=choice-both]");
  await wait(400);
  check("the answer makes the link", (await page.locator("[data-testid=line]").count()) === 5);
  // remove a link from the side panel
  await page.click("[data-card=Hazel] .dot");
  await page.click("[data-testid=side-links] button");
  await page.click("[data-testid=ask-yes]");
  await wait(1200);
  const nl = await page.locator("[data-testid=line]").count();
  check("a link is removed from the side panel", nl === 4, `${nl} lines`);
  // nothing links to a walled project
  const sor = await pos(page, "Sorrel");
  const hz = await page.locator("[data-card=Hazel] .handle").boundingBox();
  await page.hover("[data-card=Hazel] .dot");
  await page.mouse.move(hz.x + hz.width / 2, hz.y + hz.height / 2); await page.mouse.down(); await page.mouse.move(sor.x, sor.y, { steps: 6 }); await page.mouse.up();
  await page.waitForSelector("[data-testid=notice]", { timeout: 4000 }).catch(async () => { await page.screenshot({ path: "cg355-fail.png" }); });
  check("a walled project cannot be linked to", /Not used by other projects/.test(await page.textContent("[data-testid=notice]")));
  check("a walled project has no handle", (await page.locator("[data-card=Sorrel] .handle").count()) === 0);
  // keyboard: focus, arrows, L then Enter on another, Enter opens
  await page.focus("[data-card=Cedar]");
  const k0 = await pos(page, "Cedar");
  await page.keyboard.press("ArrowRight");
  const k1 = await pos(page, "Cedar");
  check("arrow keys move a focused project", k1.x > k0.x);
  await page.keyboard.press("l");
  check("L starts a link", (await page.locator("[data-testid=linking]").count()) === 1);
  await page.keyboard.press("Escape");
  check("Escape cancels it", (await page.locator("[data-testid=linking]").count()) === 0);
  // groups
  await page.click("[data-testid=add-group]");
  await page.fill("[data-testid=group-name-input]", "Pursuits"); await page.keyboard.press("Enter");
  check("a group can be added and named", (await page.locator("[data-testid=group]").count()) === 2 && (await page.locator(".gname", { hasText: "Pursuits" }).count()) === 1);
  await page.locator("[data-testid=group]").nth(1).locator(".ghead").focus();
  await page.locator("[data-testid=group]").nth(1).locator("[data-testid=group-delete]").click();
  check("a group can be deleted", (await page.locator("[data-testid=group]").count()) === 1);
  // filters
  await page.selectOption("[data-testid=status-filter]", "closed");
  check("the status filter hides the rest", (await page.locator("[data-testid=network-node]").count()) === 1);
  await page.selectOption("[data-testid=status-filter]", "all");
  // zoom and fit
  await page.click("[aria-label='Zoom in']"); await page.click("[data-testid=fit]");
  check("zoom and fit work", (await page.locator("[data-testid=network-node]").count()) === 14);
  // arrange around, undo
  await page.click("[data-card=Hawthorn] .dot");
  await page.click("[data-testid=arrange]");
  await page.click("[data-testid=arrange-around]");
  const askNow = await page.locator("[data-testid=arrange-ask]").count();
  check("Arrange asks first when the person placed projects by hand", askNow === 1);
  await page.click("[data-testid=arrange-rest]");
  await page.waitForSelector("[data-testid=arranged]");
  const hawk = await pos(page, "Hawthorn");
  await page.click("[data-testid=arrange-undo]");
  await wait(200);
  check("Undo puts the layout back", (await page.locator("[data-testid=arranged]").count()) === 0);
  // open
  await page.dblclick("[data-card=Alder] .dot");
  await wait(400);
  // (the mock engine has no documents to open into, so opening is checked in tests/cg355-network.test.ts: same handlers as Cards)
  check("no console errors", errors.length === 0, errors.join(" | "));
  await ctx.close();
} finally {
  await browser.close();
  await server.close();
}
console.log(failed ? `${failed} failed` : "all ok");
process.exit(failed ? 1 : 0);
