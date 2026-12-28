// Performance + CSP check against the PRODUCTION bundle (vite preview), in headless chromium.
//
//   npm run build && npm run perf
//
// 1. Serves dist/ with the exact CSP from src-tauri/tauri.conf.json, and fails on any violation —
//    the layout worker in particular must load from 'self'.
// 2. Opens the Graph screen at 150 mock nodes and at N synthetic nodes (?perf=N, default 3000),
//    records: whether layout ran in a Worker, main-thread long tasks (>50 ms) while it ran, the
//    main-thread frame rate during layout, and time until the layout settled.
import { preview } from "vite";
import { chromium } from "playwright";
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const CSP = JSON.parse(readFileSync(join(ROOT, "..", "src-tauri", "tauri.conf.json"), "utf8")).app.security.csp;
const N = Number(process.argv[2] || 3000);

const server = await preview({ root: ROOT, preview: { port: 5197, strictPort: false, headers: { "Content-Security-Policy": CSP } }, logLevel: "error" });
const base = server.resolvedUrls.local[0].replace(/\/$/, "");
const browser = await chromium.launch({ args: (process.env.GPU ?? "1") === "1" ? ["--use-angle=metal", "--enable-gpu-rasterization", "--ignore-gpu-blocklist"] : [] });

async function run(label, url) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
  await ctx.addInitScript(() => {
    localStorage.clear();
    window.__perf = { long: [], frames: 0 };
    new PerformanceObserver((l) => l.getEntries().forEach((e) => window.__perf.long.push(Math.round(e.duration)))).observe({ type: "longtask", buffered: true });
    const tick = () => {
      window.__perf.frames++;
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  });
  const page = await ctx.newPage();
  const violations = [];
  const errors = [];
  let workers = 0;
  page.on("worker", () => workers++);
  page.on("console", (m) => {
    if (/Content Security Policy|Refused to/.test(m.text())) violations.push(m.text());
    else if (m.type() === "error") errors.push(m.text());
  });
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.goto(base + url);
  await page.waitForSelector(".toolbar", { timeout: 20000 });
  const t0 = Date.now();
  const f0 = await page.evaluate(() => window.__perf.frames);
  await page.waitForSelector(".layout-chip", { timeout: 5000 }).catch(() => {});
  await page.waitForSelector(".layout-chip", { state: "detached", timeout: 30000 });
  const ms = Date.now() - t0;
  const { frames, long } = await page.evaluate(() => ({ frames: window.__perf.frames, long: window.__perf.long }));
  // interaction while idle: hover + zoom should not produce long tasks
  const before = long.length;
  await page.mouse.move(900, 450);
  await page.mouse.wheel(0, -400);
  await page.waitForTimeout(600);
  const after = await page.evaluate(() => window.__perf.long.length);
  const fps = Math.round(((frames - f0) / ms) * 1000);
  console.log(
    `${label}: layout in worker=${workers > 0} · settled in ${ms} ms · main-thread ~${fps} fps during layout · ` +
      `long tasks ${long.length} (max ${Math.max(0, ...long)} ms) · long tasks on zoom/hover ${after - before} · ` +
      `CSP violations ${violations.length} · errors ${errors.length}`,
  );
  if (violations.length) console.log("  " + violations.join("\n  "));
  if (errors.length) console.log("  " + errors.slice(0, 3).join("\n  "));
  await ctx.close();
  return violations.length + errors.length;
}

let bad = 0;
try {
  bad += await run("150 nodes (mock)", "/#/graph");
  bad += await run(`${N} nodes (synthetic)`, `/?perf=${N}#/graph`);
} finally {
  await browser.close();
  server.httpServer.close();
}
process.exitCode = bad ? 1 : 0;
