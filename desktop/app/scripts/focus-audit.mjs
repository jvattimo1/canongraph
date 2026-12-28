// Tab through every screen against the mock transport and report each stop that shows NO visible
// focus indicator (no outline and no box-shadow once focused by keyboard).
//
//   node scripts/focus-audit.mjs [screen ...]        default: every screen, dark and light
//   THEMES=dark,light,matrix node scripts/focus-audit.mjs
import { createServer } from "vite";
import { chromium } from "playwright";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const SCREENS = process.argv.length > 2 ? process.argv.slice(2) : ["ask", "activity", "library", "calls", "templates", "graph", "conflicts", "schema", "settings"];
const THEMES = (process.env.THEMES || "dark,light").split(",");
const MAX = Number(process.env.MAX || 90);

const server = await createServer({ root: ROOT, logLevel: "error", server: { port: 0 } });
await server.listen();
const base = server.resolvedUrls.local[0].replace(/\/$/, "");
const browser = await chromium.launch();
let bad = 0;
for (const theme of THEMES) {
  for (const screen of SCREENS) {
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const page = await ctx.newPage();
    await page.addInitScript((t) => { try { localStorage.setItem("cg.theme", t); } catch {} }, theme);
    await page.goto(`${base}/#/${screen}`);
    await page.waitForTimeout(1500);
    await page.evaluate((t) => { if (t === "dark" || t === "light") document.documentElement.dataset.theme = t; else document.documentElement.dataset.world = t; }, theme);
    // a transition would report the ring as it is at frame zero
    await page.addStyleTag({ content: "*,*::before,*::after{transition:none!important;animation:none!important}" });
    await page.evaluate(() => document.body.focus());
    const seen = new Set();
    for (let i = 0; i < MAX; i++) {
      await page.keyboard.press("Tab");
      const r = await page.evaluate(() => {
        const e = document.activeElement;
        if (!e || e === document.body) return null;
        const cs = getComputedStyle(e);
        // a bare field may be ringed by a wrapper that uses :focus-within (up to 4 levels out)
        let wcs = null;
        for (let a = e.parentElement, n = 0; a && n < 4 && !wcs; a = a.parentElement, n++) {
          const ws = getComputedStyle(a);
          if ((ws.boxShadow && ws.boxShadow !== "none") || (ws.outlineStyle !== "none" && parseFloat(ws.outlineWidth) > 0)) wcs = ws;
        }
        const has = (s) => (s.outlineStyle !== "none" && parseFloat(s.outlineWidth) > 0 && s.outlineColor !== "rgba(0, 0, 0, 0)") || (s.boxShadow && s.boxShadow !== "none");
        const rect = e.getBoundingClientRect();
        const name = e.tagName.toLowerCase() + (e.id ? "#" + e.id : "") + (e.className && typeof e.className === "string" ? "." + e.className.trim().split(/\s+/).slice(0, 2).join(".") : "") + " " + (e.getAttribute("aria-label") || e.textContent || e.getAttribute("placeholder") || "").trim().slice(0, 28);
        return { key: name + "@" + Math.round(rect.x) + "," + Math.round(rect.y), name, ring: has(cs) || (wcs && has(wcs)) || false, visible: rect.width > 0 && rect.height > 0, tab: e.tabIndex };
      });
      if (!r) continue;
      if (seen.has(r.key)) break;
      seen.add(r.key);
      if (!r.ring) { bad++; console.log(`NO RING  [${theme}] #/${screen}: ${r.name}`); }
      if (!r.visible) console.log(`HIDDEN   [${theme}] #/${screen}: ${r.name} (focusable but zero size)`);
    }
    console.log(`[${theme}] #/${screen}: ${seen.size} tab stops`);
    await ctx.close();
  }
}
await browser.close();
await server.close();
console.log(bad ? `${bad} stop(s) without a visible focus indicator` : "every tab stop shows a focus indicator");
process.exit(bad ? 1 : 0);
