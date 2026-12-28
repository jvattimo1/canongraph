// Worlds perf: per world, at N nodes — the ambient layer's mean/max ms per frame and the node
// treatment's draw time per render. `node scripts/perf-worlds.mjs [N]`
import { createServer } from "vite";
import { chromium } from "playwright";
const N = Number(process.argv[2] || 2000);
const server = await createServer({ root: process.cwd(), server: { port: 5197 }, logLevel: "error" });
await server.listen();
const base = server.resolvedUrls.local[0].replace(/\/$/, "");
const b = await chromium.launch({ args: ["--use-angle=metal", "--ignore-gpu-blocklist"] });
const rows = [];
for (const world of ["forerunner", "matrix", "westeros", "beach"]) {
  const c = await b.newContext({ viewport: { width: 1440, height: 900 } });
  await c.addInitScript((w) => localStorage.setItem("cg.world", w), world);
  const p = await c.newPage();
  await p.goto(`${base}/?perf=${N}#/graph`);
  await p.waitForFunction(() => window.__cgLayout && window.__cgLayout.state !== "running", null, { timeout: 120000 });
  await p.waitForTimeout(4000);
  const draws = [];
  const edges = [];
  for (let i = 0; i < 12; i++) {
    await p.mouse.wheel(0, i % 2 ? 120 : -120);
    await p.waitForTimeout(250);
    draws.push(await p.evaluate(() => window.__cgWorldDraw?.ms ?? 0));
    edges.push(await p.evaluate(() => window.__cgEdgeDraw?.ms ?? 0));
  }
  const amb = await p.evaluate(() => window.__cgAmbient?.());
  rows.push({ world, nodes: N, ambientMeanMs: amb?.ms, ambientMaxMs: amb?.maxMs, nodeLayerMeanMs: +(draws.reduce((a, x) => a + x, 0) / draws.length).toFixed(2), nodeLayerMaxMs: Math.max(...draws), edgeLayerMeanMs: +(edges.reduce((a, x) => a + x, 0) / edges.length).toFixed(2), edgeLayerMaxMs: Math.max(...edges) });
  await c.close();
}
console.table(rows);
await b.close();
await server.close();
