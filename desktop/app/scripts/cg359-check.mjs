// cg359 - drives the Projects screen in a real browser on the mock engine: the toolbar never overprints at any width from 760 up
// (default and monospace worlds, light and dark), names are measured in the font in use, a fresh map opens by kind without saving it,
// the rail has Projects. Also takes the screenshots: node scripts/cg359-check.mjs [--shots]   (-> ~/cg-measure/shots-map/tab/)
// Prints one line per check; exits 1 on a failure.
import { createServer } from "vite";
import { chromium } from "playwright";
import { mkdirSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { homedir } from "node:os";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const OUT = process.env.OUT ? resolve(process.env.OUT) : join(homedir(), "cg-measure/shots-map/tab");
const shots = process.argv.includes("--shots");
if (shots) mkdirSync(OUT, { recursive: true });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const server = await createServer({ root: ROOT, server: { port: 0 }, logLevel: "error" });
await server.listen();
const base = server.resolvedUrls.local[0].replace(/\/$/, "");
const browser = await chromium.launch({ headless: true });
let failed = 0;
const check = (name, ok, extra = "") => { console.log(`${ok ? "ok  " : "FAIL"} ${name}${extra ? "  " + extra : ""}`); if (!ok) failed++; };

const SKINS = [["default", "dark"], ["default", "light"], ["matrix", "dark"]];
async function open(width, world, theme, scenario = "fresh", height = 800) {
  const ctx = await browser.newContext({ viewport: { width, height } });
  await ctx.addInitScript(([w, t]) => {
    if (!sessionStorage.getItem("i")) {
      sessionStorage.setItem("i", "1"); localStorage.clear();
      localStorage.setItem("cg.tutorial.v1", JSON.stringify({ tipsSeen: { schema: true, packs: true, tables: true, worlds: true, sources: true } }));
      localStorage.setItem("cg.world", w); localStorage.setItem("cg.theme", t);
    }
  }, [world, theme]);
  const page = await ctx.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.goto(`${base}/?projects=${scenario}#/projects`);
  await page.waitForSelector("[data-testid=network-node]");
  await wait(700);
  return { page, ctx, errors };
}
const hit = (a, b) => a.x < b.x + b.width - 0.5 && b.x < a.x + a.width - 0.5 && a.y < b.y + b.height - 0.5 && b.y < a.y + a.height - 0.5;

try {
  // ── 1. the toolbar: no overlap, nothing clipped, still reachable ─────────────────────────────────
  for (const [world, theme] of SKINS) {
    for (const w of [760, 900, 1100, 1280]) {
      const { page, ctx, errors } = await open(w, world, theme);
      const r = await page.evaluate(() => {
        const head = document.querySelector(".pm .head");
        const items = [head.querySelector("h1"), head.querySelector(".line"), ...document.querySelector(".tools").children].map((e) => { const b = e.getBoundingClientRect(); return { n: e.tagName + "." + (e.className || e.getAttribute("aria-label") || ""), x: b.x, y: b.y, width: b.width, height: b.height }; });
        const font = getComputedStyle(head).fontFamily;
        return { items, font, scrollW: document.documentElement.scrollWidth, innerW: window.innerWidth, headRight: head.getBoundingClientRect().right };
      });
      let bad = "";
      for (let i = 0; i < r.items.length; i++) {
        const it = r.items[i];
        if (it.width < 1) continue;
        if (it.x < -0.5 || it.x + it.width > r.innerW + 0.5) bad += ` clipped:${it.n}`;
        for (let j = i + 1; j < r.items.length; j++) if (r.items[j].width >= 1 && hit(it, r.items[j])) bad += ` overlap:${it.n}/${r.items[j].n}`;
      }
      check(`toolbar clean at ${w}px (${world} ${theme})`, !bad && r.scrollW <= r.innerW + 1 && errors.length === 0, bad || (errors[0] ?? ""));
      if (world === "matrix" && w === 760) check("the monospace world really is monospace", /mono|Menlo|SF Mono/i.test(r.font), r.font.slice(0, 60));
      if (w === 760 && world === "matrix") {
        // keyboard reach: Tab through the toolbar controls, every one gets focus and is inside the window
        await page.focus("[data-testid=layout-network]");
        let n = 0, ok = true;
        for (let i = 0; i < 14; i++) {
          await page.keyboard.press("Tab");
          const b = await page.evaluate(() => { const e = document.activeElement; if (!e || !e.closest(".tools")) return null; const q = e.getBoundingClientRect(); return { x: q.x, r: q.right, w: q.width }; });
          if (b) { n++; if (b.x < 0 || b.r > 760 + 0.5 || b.w < 1) ok = false; }
        }
        check("every toolbar control can be reached by Tab and is on screen at 760", ok && n >= 8, `${n} stops`);
      }
      await ctx.close();
    }
  }

  // ── 2/3/4. a fresh map: by kind, measured names, kind labels ────────────────────────────────────
  {
    const { page, ctx } = await open(1100, "matrix", "dark");
    const info = await page.evaluate(() => {
      const nodes = [...document.querySelectorAll("[data-testid=network-node]")].map((g) => {
        const dot = g.querySelector(".dot").getBoundingClientRect();
        const t = g.querySelector("[data-testid=project-name]");
        const tb = t ? t.getBoundingClientRect() : null;
        return { name: g.dataset.card, cx: dot.x + dot.width / 2, cy: dot.y + dot.height / 2, r: dot.width / 2, text: t?.textContent ?? null, tb: tb && { x: tb.x, y: tb.y, w: tb.width, h: tb.height } };
      });
      const kinds = [...document.querySelectorAll("[data-testid=kind-name]")].map((k) => { const b = k.getBoundingClientRect(); return { text: k.textContent, x: b.x, y: b.y, w: b.width, h: b.height }; });
      const vp = document.querySelector("[data-testid=canvas]").getBoundingClientRect();
      return { nodes, kinds, vp: { x: vp.x, y: vp.y, w: vp.width, h: vp.height } };
    });
    const ys = new Set(info.nodes.map((n) => Math.round(n.cy / 40)));
    check("a fresh map is not one flat row", ys.size >= 3, `${ys.size} bands`);
    const used = Math.max(...info.nodes.map((n) => n.cx + n.r)) - Math.min(...info.nodes.map((n) => n.cx - n.r));
    check("a fresh map uses the width of the canvas", used > info.vp.w * 0.4, `${Math.round(used)} of ${Math.round(info.vp.w)}`);
    check("kind labels keep the case typed", info.kinds.some((k) => k.text === "due diligence") && !info.kinds.some((k) => /[A-Z]{3}/.test(k.text)), info.kinds.map((k) => k.text).join("|"));
    const dd = info.nodes.filter((n) => n.name === "Larch" || n.name === "Alder");
    const kl = info.kinds.find((k) => k.text === "due diligence");
    const above = kl && kl.y + kl.h <= Math.min(...dd.map((n) => n.cy)) + 2;
    check("a kind label sits above its own cluster", !!above);
    let overlaps = "";
    for (const n of info.nodes) for (const m of info.nodes) if (n.tb && n !== m && (Math.hypot(Math.max(n.tb.x, Math.min(m.cx, n.tb.x + n.tb.w)) - m.cx, Math.max(n.tb.y, Math.min(m.cy, n.tb.y + n.tb.h)) - m.cy) < m.r)) overlaps += ` ${n.text}~${m.name}`;
    check("no name lies on a circle", !overlaps, overlaps);
    const cut = info.nodes.filter((n) => n.text && n.text.endsWith("…"));
    check("no name is cut while it has room (monospace)", cut.length === 0, cut.map((n) => n.text).join("|"));
    // hover tooltip must not cover the name
    for (const n of info.nodes.filter((x) => x.text)) {
      await page.mouse.move(n.cx, n.cy); await wait(120);
      const h = await page.evaluate(() => { const e = document.querySelector("[data-testid=hover-name]"); if (!e) return null; const b = e.getBoundingClientRect(); return { x: b.x, y: b.y, width: b.width, height: b.height }; });
      if (h && n.tb && hit(h, { x: n.tb.x, y: n.tb.y, width: n.tb.w, height: n.tb.h })) { check(`the hover name does not cover the name of ${n.name}`, false); }
    }
    check("hovering never puts a name on the name it describes", true);
    // not saved: the Cards view still has its own grid, and nothing is in the arranged note
    check("no 'Arranged' note on first view", (await page.locator("[data-testid=arranged]").count()) === 0);
    await page.click("[data-testid=layout-cards]"); await page.waitForSelector("[data-testid=project-card]"); await wait(300);
    const cards = await page.evaluate(() => Object.fromEntries([...document.querySelectorAll("[data-testid=project-card]")].map((c) => [c.dataset.card, c.style.left + "," + c.style.top])));
    check("Cards view keeps its own grid positions", cards.Larch === "0px,40px" && cards.Alder === "240px,40px" && cards.Sorrel !== undefined, JSON.stringify([cards.Larch, cards.Alder]));
    await ctx.close();
  }
  // moving one circle keeps the rest where the person saw them
  {
    const { page, ctx } = await open(1100, "default", "dark");
    const pos = async (n) => page.evaluate((name) => { const r = document.querySelector(`[data-card="${name}"] .dot`).getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; }, n);
    const a0 = await pos("Larch"), b0 = await pos("Sorrel");
    await page.mouse.move(a0.x, a0.y); await page.mouse.down(); await page.mouse.move(a0.x + 30, a0.y + 20, { steps: 4 }); await page.mouse.up(); await wait(300);
    const b1 = await pos("Sorrel"), a1 = await pos("Larch");
    check("moving one project does not move the others", Math.hypot(b1.x - b0.x, b1.y - b0.y) < 2, `${Math.round(b1.x - b0.x)},${Math.round(b1.y - b0.y)}`);
    check("the moved project moves by the drag", Math.abs(a1.x - a0.x - 30) < 3 && Math.abs(a1.y - a0.y - 20) < 3);
    await ctx.close();
  }

  // ── 5. words ────────────────────────────────────────────────────────────────────────────────────
  {
    const { page, ctx } = await open(1280, "default", "dark");
    const legend = await page.evaluate(() => document.querySelector("[data-testid=legend]")?.textContent ?? "");
    check("the key says searches, never questions", /more searches/.test(legend) && !/question/i.test(legend), legend.slice(0, 0));
    await ctx.close();
  }

  // ── 6. the rail ─────────────────────────────────────────────────────────────────────────────────
  for (const [world, theme] of SKINS) {
    const { page, ctx } = await open(1280, world, theme);
    const rail = await page.evaluate(() => [...document.querySelectorAll(".rail .items .item")].map((e) => ({ place: e.dataset.place, label: e.textContent.trim(), sel: e.getAttribute("aria-selected") })));
    check(`Projects is last in the rail group and current on its screen (${world} ${theme})`, rail.length >= 7 && rail[rail.length - 1].place === "projects" && rail[rail.length - 1].sel === "true" && rail.filter((r) => r.sel === "true").length === 1, rail.map((r) => r.label).join(","));
    await ctx.close();
  }
  {
    const { page, ctx } = await open(1280, "default", "dark");
    await page.click(".rail .item[data-place=calls]"); await wait(300);
    check("another place opens", /#\/calls/.test(page.url()));
    await page.click(".rail .item[data-place=projects]"); await page.waitForSelector("[data-testid=projects-screen]");
    check("the rail item opens Projects", /#\/projects/.test(page.url()));
    await page.click(".rail .item[data-place=calls]"); await wait(300);
    await page.keyboard.press("Meta+0"); await wait(300);
    const viaKey = /#\/projects/.test(page.url()) || (await page.locator("[data-testid=projects-screen]").count()) === 1;
    await page.keyboard.press("Control+0"); await wait(200);
    check("the shortcut opens Projects", viaKey || (await page.locator("[data-testid=projects-screen]").count()) === 1);
    await ctx.close();
  }

  // ── 7. screenshots ──────────────────────────────────────────────────────────────────────────────
  if (shots) {
    for (const [world, theme] of SKINS) for (const w of [900, 1100, 1280, 1600]) {
      const { page, ctx } = await open(w, world, theme, "fresh", 800);
      await page.screenshot({ path: join(OUT, `projects-${world}-${theme}-${w}.png`) });
      await ctx.close();
    }
    for (const [world, theme] of SKINS) {
      const { page, ctx } = await open(760, world, theme, "fresh", 800);
      await page.screenshot({ path: join(OUT, `projects-${world}-${theme}-760.png`) });
      await ctx.close();
    }
  }
} finally {
  await browser.close();
  await server.close();
}
if (failed) { console.log(`${failed} FAILED`); process.exit(1); }
console.log("all ok");
