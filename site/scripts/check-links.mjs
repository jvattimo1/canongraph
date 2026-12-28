// Check every internal link, image, video source and anchor in dist/ resolves. External links are
// listed (not fetched). Exit code 1 on any broken internal reference.
import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import { join, resolve } from "node:path";
import { base } from "../src/lib/config.mjs";

const DIST = resolve("dist");
const files = [];
const walk = (d) => readdirSync(d).forEach((f) => (statSync(join(d, f)).isDirectory() ? walk(join(d, f)) : f.endsWith(".html") && files.push(join(d, f))));
walk(DIST);

const pageOf = (file) => "/" + file.slice(DIST.length + 1).replace(/index\.html$/, "");
const ids = new Map(files.map((f) => [pageOf(f), new Set([...readFileSync(f, "utf8").matchAll(/\sid="([^"]+)"/g)].map((m) => m[1]))]));
const broken = [];
const external = new Set();

for (const f of files) {
  const html = readFileSync(f, "utf8");
  const from = base.replace(/\/$/, "") + pageOf(f);
  const refs = [...html.matchAll(/\s(?:href|src|poster|data-webm|data-mp4|data-then)="([^"]+)"/g)].map((m) => m[1]);
  for (const srcset of html.matchAll(/\ssrcset="([^"]+)"/g)) refs.push(...srcset[1].split(",").map((s) => s.trim().split(/\s+/)[0]));
  for (const ref of refs) {
    if (/^(mailto:|data:|javascript:)/.test(ref)) continue;
    if (/^https?:/.test(ref)) {
      external.add(ref);
      continue;
    }
    const url = new URL(ref, `http://x${from}`);
    if (!url.pathname.startsWith(base)) {
      broken.push(`${pageOf(f)} → ${ref} (outside base ${base})`);
      continue;
    }
    const rel = decodeURIComponent(url.pathname.slice(base.length));
    const target = join(DIST, rel);
    const ok = existsSync(target) && (statSync(target).isFile() || existsSync(join(target, "index.html")));
    if (!ok) broken.push(`${pageOf(f)} → ${ref}`);
    else if (url.hash && url.hash.length > 1) {
      const page = "/" + rel.replace(/index\.html$/, "");
      const set = ids.get(page.endsWith("/") || page.endsWith(".html") ? page : page + "/");
      if (set && !set.has(decodeURIComponent(url.hash.slice(1)))) broken.push(`${pageOf(f)} → ${ref} (no #${url.hash.slice(1)})`);
    }
  }
}
console.log(`${files.length} pages checked.`);
console.log(`external links (${external.size}):\n  ${[...external].sort().join("\n  ")}`);
if (broken.length) {
  console.log(`\nBROKEN (${broken.length}):\n  ${broken.join("\n  ")}`);
  process.exit(1);
}
console.log("no broken internal links");
