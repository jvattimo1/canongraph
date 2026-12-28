// Generate public/og.png (1200×630), the OpenGraph/Twitter card, from an HTML template + a real
// screenshot. Run once after changing the look: `npm run og`. Output is committed.
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

async function loadPlaywright() {
  try {
    return await import("playwright");
  } catch {
    return await import(pathToFileURL(resolve(process.cwd(), "..", "desktop", "app", "node_modules", "playwright", "index.mjs")).href);
  }
}
const { chromium } = await loadPlaywright();
const b64 = (p, type) => `data:${type};base64,${readFileSync(resolve(p)).toString("base64")}`;
const shot = b64("src/assets/shots/overview.png", "image/png");
const mark = b64("src/assets/mark.png", "image/png");
const font = b64("src/assets/fonts/Geist-Variable.woff2", "font/woff2");
const mono = b64("src/assets/fonts/GeistMono-Variable.woff2", "font/woff2");

const html = `<!doctype html><html><head><style>
@font-face{font-family:G;src:url(${font}) format("woff2");font-weight:100 900}
@font-face{font-family:M;src:url(${mono}) format("woff2");font-weight:100 900}
*{margin:0;box-sizing:border-box}
body{width:1200px;height:630px;overflow:hidden;background:#07090d;font-family:G;color:#e8ecf3;position:relative}
.glow{position:absolute;inset:0;background:radial-gradient(55% 70% at 78% 40%,rgba(77,226,255,.16),transparent 70%),
 linear-gradient(rgba(255,255,255,.035) 1px,transparent 1px) 0 0/40px 40px,linear-gradient(90deg,rgba(255,255,255,.035) 1px,transparent 1px) 0 0/40px 40px}
.shot{position:absolute;left:560px;top:92px;width:860px;border-radius:14px;box-shadow:0 0 0 1px rgba(255,255,255,.1),0 40px 100px rgba(0,0,0,.7);
 transform:perspective(1600px) rotateY(-14deg) rotateX(4deg);transform-origin:left center}
.fade{position:absolute;inset:0;background:linear-gradient(90deg,#07090d 38%,rgba(7,9,13,.55) 56%,transparent 75%)}
.text{position:absolute;left:72px;top:0;bottom:0;width:560px;display:flex;flex-direction:column;justify-content:center;gap:26px}
.brand{display:flex;align-items:center;gap:14px;font-weight:600;font-size:28px;letter-spacing:-.01em}
.brand img{width:44px;height:44px}
h1{font-size:56px;line-height:1.02;letter-spacing:-.045em;font-weight:600}
p{font-size:23px;line-height:1.45;color:#a7b0c0;max-width:470px}
.meta{font-family:M;font-size:16px;letter-spacing:.06em;color:#4de2ff;text-transform:uppercase}
</style></head><body><div class="glow"></div><img class="shot" src="${shot}"><div class="fade"></div>
<div class="text"><div class="brand"><img src="${mark}">CanonGraph</div>
<h1>One memory for your work and every AI app.</h1>
<p>Documents, spreadsheets and calls in one knowledge graph on your Mac.</p>
<div class="meta">Free and open source, for Mac</div></div></body></html>`;

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1200, height: 630 }, deviceScaleFactor: 1 });
await page.setContent(html, { waitUntil: "load" });
await page.waitForTimeout(300);
writeFileSync(resolve("public/og.png"), await page.screenshot({ type: "png" }));
await browser.close();
console.log("wrote public/og.png");
