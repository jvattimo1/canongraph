// The download, resolved at BUILD time from the public releases repo.
//
// 1. The GitHub API's latest release: the .dmg asset (Apple Silicon preferred), its size, and its
//    SHA-256 — from the asset's `digest` field, or a `<dmg>.sha256` / `SHA256SUMS` asset.
// 2. The `latest.json` feed attached to that release (the app's update feed): version, date and
//    notes; a custom `dmg: { url, sha256 }` block in it is honoured when the API is unavailable.
//
// Anything missing degrades, never fails the build: `found` is then false, and the pages say the
// download is on its way instead of linking an old release. No version number is shown to visitors.
// The workflow rebuilds the site on every published release, so the direct link stays current.
import { config, releasesUrl, latestUrl } from "./config.mjs";

const TIMEOUT = 10000;
const headers = { Accept: "application/vnd.github+json", "User-Agent": "canongraph-site-build" };
if (process.env.GITHUB_TOKEN) headers.Authorization = `Bearer ${process.env.GITHUB_TOKEN}`;

async function get(url, as = "json", h = headers) {
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), TIMEOUT);
  try {
    const r = await fetch(url, { headers: h, signal: ctl.signal, redirect: "follow" });
    if (!r.ok) return null;
    return as === "json" ? await r.json() : await r.text();
  } catch {
    return null;
  } finally {
    clearTimeout(t);
  }
}

const hex64 = (s) => (typeof s === "string" && /^[a-f0-9]{64}$/i.test(s.trim()) ? s.trim().toLowerCase() : null);

async function resolve() {
  const out = {
    found: false,
    version: config.fallbackVersion || null,
    tag: null,
    date: null,
    dmgUrl: latestUrl,
    winUrl: null, // the Windows installer, once a release carries one
    dmgName: null,
    size: null,
    sha256: null,
    notesUrl: latestUrl,
    releasesUrl,
    source: "fallback",
  };
  if (process.env.SITE_OFFLINE === "1") return out;

  const rel = await get(`https://api.github.com/repos/${config.owner}/${config.repo}/releases/latest`);
  const dmgs = Array.isArray(rel?.assets) ? rel.assets.filter((a) => /\.dmg$/i.test(a.name)) : [];
  const dmg = dmgs.find((a) => /aarch64|arm64|apple|universal/i.test(a.name)) || dmgs[0];
  const win = Array.isArray(rel?.assets) ? rel.assets.find((a) => /(setup|installer|x64).*\.(exe|msi)$/i.test(a.name)) : null;
  if (win) out.winUrl = win.browser_download_url;
  // a release without the Mac app (the old Python packages) is not a download: ignore it whole
  if (dmg) {
    out.tag = rel.tag_name || null;
    out.version = (rel.tag_name || "").replace(/^v/i, "") || out.version;
    out.date = rel.published_at || null;
    out.notesUrl = rel.html_url || latestUrl;
    {
      out.found = true;
      out.source = "github-api";
      out.dmgUrl = dmg.browser_download_url;
      out.dmgName = dmg.name;
      out.size = dmg.size || null;
      if (typeof dmg.digest === "string" && dmg.digest.startsWith("sha256:")) out.sha256 = hex64(dmg.digest.slice(7));
      if (!out.sha256) {
        const side = rel.assets.find((a) => a.name === `${dmg.name}.sha256`) || rel.assets.find((a) => /^sha256sums/i.test(a.name));
        const text = side ? await get(side.browser_download_url, "text", { "User-Agent": headers["User-Agent"] }) : null;
        if (text) {
          const line = text.split("\n").find((l) => l.includes(dmg.name)) || text.split("\n")[0];
          out.sha256 = hex64((line || "").split(/\s+/)[0]);
        }
      }
    }
  }

  const feed = await get(`${latestUrl}/download/${config.feed}`, "json", { "User-Agent": headers["User-Agent"] });
  if (feed && typeof feed === "object") {
    if (feed.version) out.version = String(feed.version).replace(/^v/i, "");
    if (feed.pub_date && !out.date) out.date = feed.pub_date;
    if (!out.found && feed.dmg && typeof feed.dmg.url === "string" && feed.dmg.url.startsWith("https://")) {
      out.found = true;
      out.source = "latest.json";
      out.dmgUrl = feed.dmg.url;
      out.dmgName = feed.dmg.url.split("/").pop();
      out.sha256 = hex64(feed.dmg.sha256);
      out.size = Number(feed.dmg.size) || null;
    }
  }
  return out;
}

let cached;
/** @returns {Promise<{found:boolean,version:string|null,tag:string|null,date:string|null,dmgUrl:string,dmgName:string|null,size:number|null,sha256:string|null,notesUrl:string,releasesUrl:string,source:string}>} */
export function getRelease() {
  if (!cached) {
    cached = resolve().then((r) => {
      console.log(`[release] ${r.source}: ${r.found ? `${r.dmgName} (${r.version})` : `no asset found — linking ${r.dmgUrl}`}`);
      return r;
    });
  }
  return cached;
}
