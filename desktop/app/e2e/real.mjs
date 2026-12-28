// REAL-ENGINE end-to-end harness: the built app (dist/) against a real CanonGraph sidecar.
//
//   npm run build && npm run e2e:real
//
// Env:
//   CG_SIDECAR_BIN   path to a frozen `cg-sidecar` (default: the integration worktree's bundle)
//   CG_REPO          repo root used for the from-source fallback (default: ../../ from here)
//   CG_PYTHON        python for the fallback (default: ~/context-graph-poc/.venv/bin/python)
//   E2E_OUT          screenshot dir (default: screenshots/real)
//   E2E_KEEP=1       keep the temp CANONGRAPH_HOME for inspection
//
// What is REAL: the engine, its storage, ingest + extraction (CG_SPOTTER=on), search.
// What is SHIMMED: only the Tauri shell. `window.__TAURI__.core.invoke("cg_call")` reproduces the
// Rust command in desktop/src-tauri/src/main.rs (`cg_call` + `resolve_api_url`): same path
// validation, GET without a body / POST JSON with one, "<status>: <body>" string rejections,
// "malformed JSON from sidecar" on a non-JSON 2xx. The bearer token is injected by the local
// proxy exactly as Rust attaches it — the page never sees it.
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { createServer as netServer } from "node:net";
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync } from "node:fs";
import { tmpdir, homedir } from "node:os";
import { dirname, extname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { randomBytes } from "node:crypto";
import { chromium } from "playwright";

const HERE = dirname(fileURLToPath(import.meta.url));
const APP = resolve(HERE, "..");
const DIST = join(APP, "dist");
const REPO = process.env.CG_REPO ? resolve(process.env.CG_REPO) : resolve(APP, "..", "..");
const OUT = process.env.E2E_OUT ? resolve(process.env.E2E_OUT) : join(APP, "screenshots", "real");
const DEFAULT_BIN = resolve(REPO, "..", "cg2", "desktop/src-tauri/target/release/bundle/macos/CanonGraph.app/Contents/Resources/engine/cg-sidecar");
// The frozen bundle only when asked for: it lags the engine source, and this harness is how the UI
// is checked against the CURRENT engine routes. CG_SIDECAR_BIN=default uses the cg2 bundle.
const BIN = process.env.CG_SIDECAR_BIN === "default" ? DEFAULT_BIN : process.env.CG_SIDECAR_BIN || "";
const PY = process.env.CG_PYTHON || join(homedir(), "context-graph-poc", ".venv", "bin", "python");
const CSP = JSON.parse(readFileSync(join(APP, "..", "src-tauri", "tauri.conf.json"), "utf8")).app.security.csp;
const MEMORY = "harbor-e2e";
// Opt-in: a REAL local model. Starts llama-server exactly as desktop/src-tauri/src/llm_server.rs
// does (same argv, key in LLAMA_API_KEY, never on the argv) and registers it with the engine.
const LLM = process.env.CG_E2E_LLM === "1";
const LLAMA_DIR = process.env.CG_LLAMA_DIR || resolve(REPO, "..", "cg2", "desktop/src-tauri/llama");
const LLM_MODEL_ID = process.env.CG_LLM_MODEL_ID || "qwen3.5-4b-q4km";
const LLM_MODEL = process.env.CG_LLM_MODEL || join(homedir(), "Library", "Application Support", "com.canongraph.desktop", "models", `${LLM_MODEL_ID}.gguf`);
const CATALOG = JSON.parse(readFileSync(join(APP, "..", "src-tauri", "src", "model_catalog.json"), "utf8")).models;
const TEMPLATE = "tech-diligence";

if (!existsSync(join(DIST, "index.html"))) {
  console.error("dist/ is missing — run `npm run build` first");
  process.exit(2);
}
mkdirSync(OUT, { recursive: true });

// ---- temp world -----------------------------------------------------------------------------
const TMP = mkdtempSync(join(tmpdir(), "cg-e2e-"));
const HOME = join(TMP, "home");
// the app's bundled sample corpus, copied where cg_sample_path puts it in the installed app: a
// folder inside the ingest roots (here DOCS, as CG_INGEST_ROOTS is for this run)
const SAMPLE_DIR = join(TMP, "docs", "Sample");
mkdirSync(SAMPLE_DIR, { recursive: true });
for (const f of readdirSync(join(HERE, "..", "src", "lib", "tutorial", "sample"))) copyFileSync(join(HERE, "..", "src", "lib", "tutorial", "sample", f), join(SAMPLE_DIR, f));
const DOCS = join(TMP, "docs");
mkdirSync(HOME, { recursive: true });
mkdirSync(DOCS, { recursive: true });
const corpus = readdirSync(join(HERE, "corpus")).filter((f) => !f.startsWith("."));
for (const f of corpus) copyFileSync(join(HERE, "corpus", f), join(DOCS, f));
const DOC_PATHS = corpus.map((f) => join(DOCS, f));
const FAKE_HOME = join(TMP, "user-home");
mkdirSync(FAKE_HOME, { recursive: true });

const freePort = () =>
  new Promise((res, rej) => {
    const s = netServer();
    s.listen(0, "127.0.0.1", () => {
      const p = s.address().port;
      s.close(() => res(p));
    });
    s.on("error", rej);
  });

// ---- the engine ----------------------------------------------------------------------------------
const PORT = await freePort();
const TOKEN = randomBytes(24).toString("hex");
const env = {
  ...process.env,
  CANONGRAPH_HOME: HOME,
  CG_AUTH_TOKEN: TOKEN,
  CG_SPOTTER: "on",
  CG_INGEST_ROOTS: DOCS,
  HF_HUB_OFFLINE: "1",
  // One-click client wiring writes the clients' own config files under $HOME: give the engine a
  // throwaway HOME so the e2e can press Connect for real without touching this machine's configs.
  // Model caches keep pointing at the real ones.
  HOME: FAKE_HOME,
  HF_HOME: process.env.HF_HOME || join(homedir(), ".cache", "huggingface"),
  CG_CONNECT_COMMAND: process.env.CG_CONNECT_COMMAND || join(homedir(), ".local", "bin", "canongraph"),
};
let engine;
let engineKind;
if (BIN && existsSync(BIN)) {
  engineKind = `frozen ${BIN}`;
  engine = spawn(BIN, ["--port", String(PORT)], { env, stdio: ["ignore", "pipe", "pipe"] });
} else {
  engineKind = `source ${join(REPO, "desktop", "sidecar.py")} via ${PY}`;
  engine = spawn(PY, [join(REPO, "desktop", "sidecar.py"), "--port", String(PORT)], { env: { ...env, PYTHONPATH: REPO }, stdio: ["ignore", "pipe", "pipe"] });
}
const engineLog = [];
engine.stdout.on("data", (d) => engineLog.push(...String(d).split("\n").filter(Boolean)));
engine.stderr.on("data", (d) => engineLog.push(...String(d).split("\n").filter(Boolean)));
let engineExited = null;
engine.on("exit", (code, sig) => (engineExited = `exited ${code ?? sig}`));
console.log(`engine: ${engineKind} on :${PORT}\nhome:   ${HOME}`);

let llama = null;
let llamaExited = null;
const llamaLog = [];
const LLAMA_KEY = randomBytes(24).toString("hex");
let LLAMA_PORT = 0;
if (LLM) {
  if (!existsSync(join(LLAMA_DIR, "llama-server")) || !existsSync(LLM_MODEL)) {
    console.error(`CG_E2E_LLM=1 needs ${join(LLAMA_DIR, "llama-server")} and ${LLM_MODEL}`);
    process.exit(2);
  }
  LLAMA_PORT = await freePort();
  llama = spawn(
    join(LLAMA_DIR, "llama-server"),
    ["--model", LLM_MODEL, "--host", "127.0.0.1", "--port", String(LLAMA_PORT), "--alias", LLM_MODEL_ID, "--ctx-size", "8192", "--n-gpu-layers", "999", "--parallel", "1", "--reasoning", "off", "--no-webui"],
    { cwd: LLAMA_DIR, env: { ...process.env, LLAMA_API_KEY: LLAMA_KEY }, stdio: ["ignore", "pipe", "pipe"] },
  );
  llama.stdout.on("data", (d) => llamaLog.push(...String(d).split("\n").filter(Boolean)));
  llama.stderr.on("data", (d) => llamaLog.push(...String(d).split("\n").filter(Boolean)));
  llama.on("exit", (code, sig) => (llamaExited = `exited ${code ?? sig}`));
  console.log(`llama:  ${LLM_MODEL_ID} on :${LLAMA_PORT}`);
}

async function waitLlama(ms) {
  const t0 = Date.now();
  while (Date.now() - t0 < ms) {
    if (llamaExited) throw new Error(`llama-server ${llamaExited}\n${llamaLog.slice(-20).join("\n")}`);
    try {
      const r = await fetch(`http://127.0.0.1:${LLAMA_PORT}/health`);
      if (r.ok) return Date.now() - t0;
    } catch {
      /* loading */
    }
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error("llama-server did not become healthy");
}

async function waitReady(ms) {
  const t0 = Date.now();
  while (Date.now() - t0 < ms) {
    if (engineExited) throw new Error(`engine ${engineExited}\n${engineLog.slice(-20).join("\n")}`);
    try {
      const r = await fetch(`http://127.0.0.1:${PORT}/ready`);
      if (r.ok) return Date.now() - t0;
    } catch {
      /* not bound yet */
    }
    await new Promise((r) => setTimeout(r, 400));
  }
  throw new Error("engine did not become ready");
}

// ---- same-origin server: dist/ + a proxy that attaches the token ------------------------------
const MIME = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2", ".png": "image/png", ".json": "application/json", ".svg": "image/svg+xml" };
const failedApi = [];
const proxyErrors = [];
const WEB_PORT = await freePort();
const web = createServer(async (req, res) => {
  const url = new URL(req.url, "http://x");
  if (url.pathname.startsWith("/api/") || url.pathname === "/ready" || url.pathname === "/health") {
    const chunks = [];
    for await (const c of req) chunks.push(c);
    try {
      const up = await fetch(`http://127.0.0.1:${PORT}${url.pathname}${url.search}`, {
        method: req.method,
        headers: { Authorization: `Bearer ${TOKEN}`, ...(chunks.length ? { "Content-Type": "application/json" } : {}) },
        body: chunks.length ? Buffer.concat(chunks) : undefined,
      });
      const body = Buffer.from(await up.arrayBuffer());
      res.writeHead(up.status, { "Content-Type": up.headers.get("content-type") || "application/json" });
      res.end(body);
    } catch (e) {
      // Why the engine gave no response — recorded, so a 502 in a report names its cause.
      proxyErrors.push(`${req.method} ${url.pathname}: ${e.message}${e.cause ? ` (${e.cause.code || e.cause.message || e.cause})` : ""}`);
      res.writeHead(502, { "Content-Type": "text/plain" });
      res.end(`proxy: ${e.message}`);
    }
    return;
  }
  let p = join(DIST, url.pathname === "/" ? "index.html" : decodeURIComponent(url.pathname));
  if (!p.startsWith(DIST) || !existsSync(p) || statSync(p).isDirectory()) p = join(DIST, "index.html");
  res.writeHead(200, { "Content-Type": MIME[extname(p)] || "application/octet-stream", "Content-Security-Policy": CSP });
  res.end(readFileSync(p));
});
await new Promise((r) => web.listen(WEB_PORT, "127.0.0.1", r));
const BASE = `http://127.0.0.1:${WEB_PORT}`;

// ---- the Tauri shim (runs before any app script) ---------------------------------------------------
function tauriShim({ docPaths, docsDir, catalog, llm, sampleDir }) {
  // ---- the usage switch: a stand-in for desktop/src-tauri/src/usage.rs ------------------------------
  const listeners = {};
  const emit = (ev, payload) => (listeners[ev] || []).forEach((cb) => cb({ payload }));
  let usageEnabled = true;
  function usageInvoke(cmd, args) {
    if (cmd === "cg_usage_set") usageEnabled = !!args.enabled;
    return { enabled: usageEnabled, configured: true, notice_seen: true };
  }

  const refuse = (path) => `refusing to call ${JSON.stringify(path)}: only /api/v1/ paths are allowed`;
  // resolve_api_url: a PATH and nothing more, normalised, pinned to our origin and /api/v1/.
  function resolveApiUrl(path) {
    if (typeof path !== "string" || !path.startsWith("/") || path.startsWith("//")) throw refuse(path);
    let url;
    try {
      url = new URL(path, location.origin);
    } catch {
      throw refuse(path);
    }
    if (url.origin !== location.origin || url.username || url.password || url.hash) throw refuse(path);
    if (!url.pathname.startsWith("/api/v1/")) throw refuse(path);
    const p = url.pathname;
    if (p.toLowerCase().includes("%2e") || p.split("/").some((s) => s === ".." || s === ".")) throw refuse(path);
    return url;
  }
  async function cgCall({ path, body }) {
    const url = resolveApiUrl(path);
    const hasBody = body !== undefined && body !== null; // Option<Value>: null deserialises to None
    let res;
    try {
      res = await fetch(url, hasBody ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : { method: "GET" });
    } catch (e) {
      throw `sidecar unreachable: ${e && e.message}`;
    }
    const text = await res.text();
    if (!res.ok) throw `${res.status}: ${text}`;
    try {
      return JSON.parse(text);
    } catch (e) {
      throw `malformed JSON from sidecar: ${e && e.message}`;
    }
  }
  const expansion = (files) => ({ files, folders_walked: 0, hidden_skipped: 0, symlinks_skipped: 0, unreadable: 0, hit_file_cap: false, hit_depth_cap: false, hit_entry_cap: false, cancelled: false });
  window.__e2e = { drop: null, invokes: [] };
  window.__TAURI__ = {
    core: {
      invoke(cmd, args) {
        window.__e2e.invokes.push(cmd);
        if (cmd === "cg_usage_status" || cmd === "cg_usage_set" || cmd === "cg_usage_notice_done") return Promise.resolve(usageInvoke(cmd, args || {}));
        switch (cmd) {
          case "cg_call":
            return cgCall(args || {});
          case "cg_engine_status":
            return Promise.resolve({ status: "running", detail: "", log: ["e2e harness: engine started by e2e/real.mjs"] });
          case "cg_expand_paths":
            return Promise.resolve(expansion((args && args.paths) || []));
          case "cg_pick_files":
            // 2.3: a step can hand the next "Choose…" a different file (the import of an archive)
            return Promise.resolve(expansion(window.__e2e.pick || docPaths));
          // 2.3: import a whole folder — the chooser "picks" the corpus folder; the walk is Rust's
          // (tested in files.rs), stubbed here as the corpus files
          case "cg_pick_folder":
          case "cg_scan_folders":
            return Promise.resolve({ cancelled: false, refused: [], folders: [{ path: docsDir, display: "~/e2e-docs", expansion: { ...expansion(docPaths), folders_walked: 1, ignored_skipped: 0 } }] });
          case "cg_watch_add":
            window.__e2e.watched = { ...(args || {}) };
            return Promise.resolve({ id: "w-e2e", root: args && args.path, memory: args && args.memory, kind: "folder", state: "watching" });
          // the bundled sample corpus (src-tauri/src/sample.rs): the app's own copy on disk
          case "cg_sample_path":
            return sampleDir ? Promise.resolve(`${sampleDir}/${args && args.name}`) : Promise.reject("no sample dir");
          case "cg_restart_engine":
            return Promise.resolve({ status: "running", detail: "", log: [] });
          // Settings → Models: the Rust model manager is not in this harness. Stubbed as a machine
          // with nothing downloaded and the local model off; every mutating command refuses.
          case "cg_models_list":
            return Promise.resolve({
              dir: "/e2e/models",
              memory: { total_bytes: 16 * 2 ** 30, available_bytes: 8 * 2 ** 30 },
              recommended_id: (catalog.find((m) => m.default) || catalog[0]).id,
              models: catalog.map((e) => ({ ...e, state: "not_installed", partial_bytes: 0, verified: null, path: null, recommended: !!e.default, fits: true })),
            });
          case "cg_llm_status":
            return Promise.resolve(
              llm
                ? { status: "ready", detail: `${llm} is running (started by the e2e harness).`, model_id: llm, enabled: true, restarts: 0, memory: null, log: [] }
                : { status: "stopped", detail: "The local model is off.", model_id: null, enabled: false, restarts: 0, memory: null, log: [] },
            );
          case "cg_models_download":
          case "cg_models_cancel":
          case "cg_models_delete":
          case "cg_models_import_file":
          case "cg_llm_start":
          case "cg_llm_stop":
            return Promise.reject(`${cmd} is not available in the e2e harness`);
          case "cg_launch_agent":
            return Promise.reject({ reason: "unsupported_platform", message: "the e2e harness does not launch agents" });
          default:
            return Promise.reject(`e2e shim: unknown command ${cmd}`);
        }
      },
    },
    event: {
      listen(ev, cb) {
        (listeners[ev] = listeners[ev] || []).push(cb);
        return Promise.resolve(() => {});
      },
    },
    webview: {
      getCurrentWebview: () => ({
        onDragDropEvent(cb) {
          window.__e2e.drop = cb;
          return Promise.resolve(() => {});
        },
      }),
    },
  };
}

// ---- 2.1 Autopilot ------------------------------------------------------------------------------------
async function autopilot21(page, shot, api) {
  const need = (cond, msg) => {
    if (!cond) problems.push(`2.1: ${msg}`);
  };
  // the routes, real shapes
  const feed = await api("/api/v1/activity?limit=80");
  need(Array.isArray(feed.entries) && typeof feed.head === "number", "activity: shape");
  const e0 = feed.entries?.find((e) => e.kind === "extract");
  need(e0 && e0.undo && Array.isArray(e0.undo.proposal_ids) && typeof e0.title === "string", "activity: no extract entry with an undo block");
  const auto0 = await api("/api/v1/autonomy");
  need(Array.isArray(auto0.strata) && typeof auto0.bar === "number", "autonomy: shape");
  const vd = await api("/api/v1/viewdata");
  if (!(vd.graph?.nodes ?? []).some((n) => n.trust)) {
    // with a local model running, tentative writes wait for its check — the graph can be empty of
    // engine-written facts at this point; without one it must not be
    if (LLM) console.log("  · no engine-written facts yet (tentative writes wait for the model's check)");
    else need(false, "viewdata: no trust on nodes");
  }
  const packs = await api("/api/v1/schema/packs");
  need(Array.isArray(packs.packs) && packs.packs.length > 0, "schema/packs: shape");
  const tabs = await api("/api/v1/tables");
  need((tabs.tables ?? []).length > 0, "tables: the CSV produced no table");
  console.log(`  2.1: ${feed.entries?.length} activity entries · ${auto0.strata?.length} strata · ${packs.packs?.length} packs · ${tabs.tables?.length} tables`);

  // the engine's pending findings still carry a reason (agents read them over the REST route)
  {
    const pr = await api("/api/v1/proposals?status=pending&limit=200");
    const rows = pr.proposals ?? [];
    need(rows.length === 0 || rows.every((p) => p.needs_you && p.needs_you.category && p.needs_you.reason), "proposals: a pending row without needs_you");
    const cats = [...new Set(rows.map((p) => p.needs_you?.category))];
    console.log(`  needs_you categories: ${cats.join(", ")}`);
  }

  // Activity
  await page.goto(`${BASE}/#/activity`);
  await page.waitForSelector(".list .row", { timeout: 30000 });
  await page.waitForTimeout(900);
  await shot("30-activity", `${feed.entries?.length} entries from the real engine`);
  let undoBtns = await page.$$(".list .row[data-kind='extract'] .undo");
  if (!undoBtns.length) undoBtns = await page.$$(".list .row .undo");
  const undoBtn = undoBtns[undoBtns.length - 1] ?? null;
  if (undoBtn) {
    await undoBtn.click();
    await page.waitForSelector(".confirm");
    await page.waitForTimeout(400);
    await shot("31-activity-undo-confirm", "says exactly what reverts");
    await page.click(".confirm .btn--danger");
    await page.evaluate(() => document.querySelector(".list .row[data-kind='undo']")?.scrollIntoView({ block: "center" }));
    await page.waitForFunction(() => document.querySelector(".list .row[data-kind='undo']"), null, { timeout: 60000 }).catch(() => need(false, "activity: no undo entry appeared after Undo"));
    await page.waitForTimeout(900);
    await shot("32-activity-undone");
    const after = await api("/api/v1/activity?limit=80");
    need(after.entries?.some((e) => e.kind === "undo"), "activity/undo: no undo marker in the feed");
  } else need(false, "activity: no undoable row");

  // Trust in the dossier (Daniel Ferreira: CFO, then COO since July 2026)
  await page.goto(`${BASE}/#/graph`);
  await page.waitForSelector(".toolbar");
  await page.waitForFunction(() => window.__cgLayout && window.__cgLayout.state !== "running", null, { timeout: 60000 }).catch(() => {});
  await page.fill("input[placeholder^='Find and focus']", "Daniel Ferreira");
  await page.waitForTimeout(300);
  await page.keyboard.press("Enter");
  await page.waitForSelector(".dossier", { timeout: 15000 }).catch(() => {});
  await page.waitForTimeout(1500);
  {
    const shown = await page.evaluate(() => (window.__cgLayout?.order ?? 0));
    const vdAll = await api("/api/v1/viewdata");
    const nonDoc = (vdAll.graph?.nodes ?? []).filter((n) => n.type !== "document").length;
    need(shown >= Math.min(nonDoc, 5), `graph: drew ${shown} nodes but the memory has ${nonDoc} non-document nodes (types filter?)`);
  }
  if (await page.$(".dossier .hwrap summary")) await page.click(".dossier .hwrap summary");
  await page.waitForTimeout(300);
  {
    const dan = await api("/api/v1/entity/Daniel%20Ferreira").catch(() => null);
    const cur = dan?.current_by_date?.role ?? (dan?.property_history?.role ?? []).find((h) => h.current)?.value ?? dan?.properties?.role;
    console.log(`  Daniel Ferreira role: written=${dan?.properties?.role} · current=${cur} · history=${(dan?.property_history?.role ?? []).map((h) => h.value).join(" → ")}`);
    const shownRole = await page.textContent(".dossier .props").catch(() => "");
    if (cur) need((shownRole ?? "").includes(String(cur)), `dossier shows the written role, not the current one (${cur})`);
  }
  await shot("37-graph-trust-dossier", (await page.$(".dossier .hwrap")) ? "with a value history" : (await page.$(".dossier .tb")) ? "trust + sources" : "");

  // Packs
  await page.goto(`${BASE}/#/schema`);
  await page.waitForSelector(".packs .pk", { timeout: 30000 }).catch(() => need(false, "schema: no pack gallery"));
  await page.waitForTimeout(1500);
  await shot("38-schema-packs");

  // Tables
  const csv = tabs.tables?.[0];
  if (csv) {
    await page.goto(`${BASE}/#/library/${encodeURIComponent(csv.doc_id)}`);
    await page.waitForSelector(".tcard", { timeout: 30000 });
    await page.waitForTimeout(600);
    await shot("39-library-tables");
    await page.click(".tcard");
    await page.waitForSelector(".tv tbody tr");
    await page.click(".tv tbody tr:nth-child(1) td:nth-child(4) button");
    await page.waitForTimeout(600);
    await shot("40-table-viewer", "a cell and its source");
    need(!!(await page.$(".tv footer.open")), "table viewer: clicking a cell showed no citation");
    await page.click(".tv footer .btn--primary");
    await page.waitForSelector(".doc-text mark.cited", { timeout: 15000 }).catch(() => need(false, "table viewer: 'Show in the source' did not highlight the cell"));
    await page.waitForTimeout(700);
    await shot("41-table-cell-in-source");
  }
  await page.goto(`${BASE}/#/ask`);
  await page.waitForSelector("textarea");
  await page.fill("textarea", "What is the total ARR by segment?");
  await page.keyboard.press("Enter");
  await page.waitForSelector(".tres", { timeout: 120000 }).catch(() => need(false, "ask: no table_result rendered"));
  await page.waitForTimeout(1500);
  await shot("42-ask-table-answer");
  if (await page.$(".packbtn")) {
    await page.click(".packbtn");
    await page.waitForSelector(".cp .brief2, .cp .err", { timeout: 120000 });
    await page.waitForTimeout(600);
    await shot("43-context-pack");
    await page.click(".cp .tabs2 button:has-text('Markdown')");
    const md = await page.textContent(".cp .md");
    need(/## Sources/.test(md ?? "") && /\[1\]/.test(md ?? ""), "context pack: no numbered sources");
    await page.keyboard.press("Escape");
  }
  // gaps + contradictions (brief + dossier read them)
  const gp = await api("/api/v1/gaps");
  need(Array.isArray(gp.gaps) && typeof gp.gaps_total === "number", "gaps: shape");
  const ct = await api("/api/v1/contradictions");
  need(Array.isArray(ct.contradictions), "contradictions: shape");
  console.log(`  gaps: ${gp.gaps_total} · contradictions: ${ct.total}`);

  // Connect your AI — for real, against a throwaway HOME
  const cs = await api("/api/v1/clients/connect");
  need(Array.isArray(cs.clients) && cs.clients.length === 4, "clients/connect: shape");
  await page.goto(`${BASE}/#/settings/connections`);
  await page.waitForSelector(".cai .card", { timeout: 30000 });
  await page.waitForTimeout(900);
  await shot("45-connect-your-ai", cs.command_found ? "the installed CLI was found" : "no CLI: the install line");
  if (cs.command_found) {
    await page.click(".cai .card:has-text('Claude Desktop') .btn--primary");
    await page.waitForSelector(".cai .card:has-text('Claude Desktop').wired", { timeout: 30000 }).catch(() => need(false, "connect: Claude Desktop did not show connected"));
    await page.waitForTimeout(600);
    await shot("46-connect-done", "Claude Desktop wired to this memory");
    const cfg = join(FAKE_HOME, "Library", "Application Support", "Claude", "claude_desktop_config.json");
    need(existsSync(cfg) && readFileSync(cfg, "utf8").includes(`"${MEMORY}"`), "connect: claude_desktop_config.json was not written with this memory");
  }

  // context pack with a tight budget: what got cut
  await page.goto(`${BASE}/#/ask`);
  await page.waitForSelector("textarea");
  await page.fill("textarea", "Who is Daniel Ferreira and what changed in the leadership team?");
  await page.keyboard.press("Enter");
  await page.waitForSelector(".packbtn", { timeout: 120000 });
  await page.click(".packbtn");
  await page.waitForSelector(".cp .brief2", { timeout: 120000 });
  await page.selectOption(".cp .bsel", "1000");
  await page.click(".cp .q button[type=submit]");
  await page.waitForTimeout(2500);
  await shot("47-context-pack-budget", (await page.$(".cp .cut")) ? "the budget cut shown" : "nothing cut");
  await page.click(".cp header button[aria-label=Close]");

  // a passage from the CSV renders as a table
  await page.fill("textarea", "Which customers have high renewal risk?");
  await page.keyboard.press("Enter");
  await page.waitForSelector(".cards .card", { timeout: 120000 });
  await page.waitForTimeout(1500);
  if (await page.$(".tchunk")) {
    await page.evaluate(() => document.querySelector(".tchunk")?.scrollIntoView({ block: "center" }));
    await page.waitForTimeout(400);
    await shot("48-ask-table-passage", "CSV rows as a table");
  } else need(false, "ask: the CSV passage did not render as a table");

  await page.goto(`${BASE}/#/ask`);
  await page.reload();
  await page.waitForSelector(".hero, .welcome");
  await page.waitForTimeout(1500);
  await shot("44-ask-brief", (await page.$(".brief")) ? "since you were last here" : "no brief");
}

// ---- 2.2 worlds + layout modes ---------------------------------------------------------------------

// 2.3 — the guided tour, end to end on the real engine. "Try it with sample data" creates a fresh
// Sample memory and imports the bundled corpus through the engine's text route; then each of the six
// steps is DONE (not clicked past) and the harness asserts the coach moved on — which it only does on
// the real event (see src/lib/tutorial/signals.ts). A step's fallback button is never used here.
async function tour23(page, shot, api) {
  const need = (cond, msg) => {
    if (!cond) problems.push(`tour: ${msg}`);
  };
  const beatIs = (id, ms = 30000) =>
    page.waitForSelector(`.coach[data-beat='${id}']`, { timeout: ms }).then(() => true).catch(() => {
      need(false, `the tour did not reach "${id}"`);
      return false;
    });
  const before = (await api("/api/v1/profiles")).active;
  await page.goto(`${BASE}/#/ask`);
  await page.waitForSelector("[data-tour='help']", { timeout: 30000 });
  await page.click("[data-tour='help']");
  await page.click(".mi:has-text('Try it with sample data')");
  // the Sample memory is created, switched to, and the corpus imported: the first bloom plays
  const bloomed = await page.waitForSelector(".fb", { timeout: 60000 }).then(() => true).catch(() => false);
  need(bloomed, "the sample import did not play the first bloom");
  const prof = await api("/api/v1/profiles");
  need(/^Sample-Harbor-Analytics/.test(prof.active ?? ""), `the sample memory is not active (${prof.active})`);
  const sampleName = prof.active;
  if (bloomed) {
    await page.waitForTimeout(3000);
    await shot("60-tour-sample-bloom", "Try it with sample data → the first bloom");
    await page.waitForSelector(".fb[data-phase='ready']", { timeout: 180000 }).catch(() => need(false, "sample bloom never ready"));
    await page.waitForTimeout(800);
    await page.keyboard.press("Escape");
  }
  const docs = await api("/api/v1/documents?limit=50");
  need((docs.documents ?? []).length >= 7, `sample memory has ${(docs.documents ?? []).length} documents, expected 7`);
  // the CSV came in through the file route: a real table, queryable
  const tbl = await api("/api/v1/tables");
  need((tbl.tables ?? []).length >= 1, "the sample CSV did not become a table");
  console.log(`  sample tables: ${(tbl.tables ?? []).map((t) => `${t.title ?? t.sql_name} (${t.rows ?? t.row_count ?? "?"} rows)`).join(", ")}`);
  // step 1 advanced on the real ingest; step 2: ask
  if (await beatIs("ask")) {
    await page.waitForTimeout(600);
    await shot("61-tour-ask", "coach on the real Ask input");
    await page.click(".coach .linkbtn:has-text('Type it for me')");
    await page.focus("[data-tour='ask-input']");
    await page.keyboard.press("Enter");
  }
  if (await beatIs("hover", 60000)) {
    await page.waitForSelector(".cards .card", { timeout: 30000 });
    await page.waitForTimeout(1200);
    await shot("62-tour-citation", "after a real /answer or /search");
    await page.hover(".cards .card:nth-child(1)");
  }
  if (await beatIs("open-fact")) {
    await page.waitForTimeout(700);
    await shot("63-tour-open-fact", "the first entity chip is spotlit");
    const chip = await page.$("[data-tour='entity-chip']");
    need(!!chip, "no entity chip on the first citation");
    if (chip) await chip.click();
  }
  // background extraction has to have written something for Activity to have an Undo
  {
    const tx = Date.now();
    while (Date.now() - tx < 180000) {
      const st = await api("/api/v1/extraction/status");
      if (st && st.idle) break;
      await new Promise((r) => setTimeout(r, 1000));
    }
  }
  if (await beatIs("undo")) {
    const undo = await page.waitForSelector("[data-tour='activity-undo']", { timeout: 60000 }).catch(() => null);
    need(!!undo, "Activity showed no Undo for the sample");
    await page.waitForTimeout(800);
    await shot("64-tour-undo", "a real pass, with its Undo spotlit");
    if (undo) {
      await undo.click();
      await page.click(".confirm [data-tour='activity-undo']");
    }
  }
  if (await beatIs("decide")) {
    // the tour step now points at Conflicts: a disagreement with its quotes, or "your documents agree"
    await page.waitForSelector("[data-tour='conflict-item'], .coach .btn--primary", { timeout: 60000 }).catch(() => need(false, "Conflicts showed neither a disagreement nor the coach"));
    await page.waitForTimeout(1200);
    await shot("66-tour-conflicts", "Conflicts, spotlit");
    if (await page.$("[data-tour='conflict-check']")) await page.click("[data-tour='conflict-check']");
    else await page.click(".coach .btn--primary");
    console.log("  tour step 5: conflicts");
  }
  if (await beatIs("connect")) {
    await page.waitForSelector(".cai .card", { timeout: 30000 });
    await page.waitForTimeout(900);
    await shot("67-tour-connect", "Connect your AI, spotlit");
    const cs = await api("/api/v1/clients/connect");
    const btn = cs.command_found ? await page.$(".cai .card:has-text('Claude Desktop') .btn--primary") : null;
    if (btn) await btn.click();
    else {
      console.log("  tour step 6: no CLI on this machine — finished without connecting (the card says what would happen)");
      await page.click(".coach button:has-text('Finish')");
    }
  }
  const finished = await page.waitForSelector(".done-toast", { timeout: 20000 }).then(() => true).catch(() => false);
  need(finished, "the tour did not finish");
  if (finished) await shot("68-tour-done");
  const st = await page.evaluate(() => JSON.parse(localStorage.getItem("cg.tutorial.v1") || "{}"));
  need(st.toured === true && st.beat == null, "tour progress not recorded as finished");
  const ticked = Object.keys(st.done ?? {}).filter((k) => st.done[k]);
  console.log(`  checklist ticked from real events: ${ticked.join(", ")}`);
  need(["doc", "ask", "fact", "decide"].every((k) => ticked.includes(k)), `checklist missing ticks (${ticked.join(",")})`);
  // Help + the checklist (if not yet retired) + a first-visit tip
  await page.click("[data-tour='help']");
  await page.waitForTimeout(500);
  await shot("69-help-menu");
  await page.click(".mi:has-text('Show tips again')");
  await page.goto(`${BASE}/#/schema`);
  const tip = await page.waitForSelector(".tip[data-tip='schema']", { timeout: 20000 }).then(() => true).catch(() => false);
  need(tip, "the Schema tip did not show on a first visit");
  if (tip) {
    await page.waitForTimeout(500);
    await shot("70-tip-schema");
    await page.click(".tip button:has-text('Got it')");
  }
  // "Tables stay tables" in the sample: open the CSV's table — its first-visit tip shows
  const st2 = await api("/api/v1/tables");
  const sc = (st2.tables ?? [])[0];
  if (sc) {
    await page.goto(`${BASE}/#/library/${encodeURIComponent(sc.doc_id)}`);
    await page.waitForSelector(".tcard", { timeout: 30000 }).catch(() => need(false, "the sample CSV shows no table card"));
    await page.click(".tcard").catch(() => {});
    await page.waitForSelector(".tv tbody tr", { timeout: 30000 }).catch(() => need(false, "the sample table did not open"));
    const tt = await page.waitForSelector(".tip[data-tip='tables']", { timeout: 20000 }).then(() => true).catch(() => false);
    need(tt, "the Tables tip did not show on a first visit");
    await page.waitForTimeout(600);
    await shot("70b-sample-table-tip", `${sc.title ?? sc.sql_name} — a real table from the sample CSV`);
    if (tt) await page.click(".tip button:has-text('Got it')");
    await page.keyboard.press("Escape");
    await page.waitForTimeout(400);
  }
  // Sample: labelled, and deletable in one click — back to the memory the person came from
  await page.goto(`${BASE}/#/ask`);
  await page.waitForSelector("[data-tour='sample-badge']", { timeout: 20000 }).catch(() => need(false, "no Sample badge"));
  await shot("71-sample-badge");
  await page.click("[data-tour='sample-badge'] .del");
  await page.waitForFunction((n) => !document.querySelector("[data-tour='sample-badge']") && document.querySelector(".mem-name")?.textContent?.trim() === n, before, { timeout: 60000 }).catch(() => need(false, "deleting the sample did not return to the previous memory"));
  // the switch lands first, the delete right after it: poll until the sample is gone
  let after = await api("/api/v1/profiles");
  for (let i = 0; i < 60 && (after.profiles ?? []).some((p) => p.name === sampleName); i++) {
    await new Promise((r) => setTimeout(r, 500));
    after = await api("/api/v1/profiles");
  }
  need(after.active === before, `after deleting the sample the active memory is ${after.active}, expected ${before}`);
  need(!(after.profiles ?? []).some((p) => p.name === sampleName), "the sample memory still exists");
  await page.waitForTimeout(600);
  await shot("72-sample-deleted", `back in ${before}`);
}

async function worlds22(page, shot, api) {
  const need = (cond, msg) => {
    if (!cond) problems.push(`worlds: ${msg}`);
  };
  await page.goto(`${BASE}/#/graph`);
  await page.waitForSelector(".toolbar", { timeout: 30000 });
  await page.waitForFunction(() => window.__cgLayout && window.__cgLayout.state !== "running", null, { timeout: 60000 }).catch(() => {});
  // the best-connected entity: each world is also shown focused on it
  const vd = api ? await api("/api/v1/viewdata").catch(() => null) : null;
  const top = (vd?.graph?.nodes ?? []).filter((n) => n.type !== "document").sort((a, b) => (b.degree || 0) - (a.degree || 0))[0];
  const rels = (vd?.graph?.edges ?? []).filter((e) => e.kind !== "mention").length;
  await page.click(".hud-wrap .trigger");
  await page.waitForSelector(".hud .pv");
  await page.waitForTimeout(500);
  await shot("50-graph-hud", `world + layout settings · ${rels} relations on screen`);
  for (const [i, w] of ["forerunner", "matrix", "westeros", "beach"].entries()) {
    await page.click(`.hud .world:nth-child(${i + 2})`);
    await page.waitForTimeout(1400);
    const drawn = await page.evaluate(() => window.__cgWorldDraw);
    need(drawn && drawn.world === w, `${w}: the node layer did not switch (${JSON.stringify(drawn)})`);
    const amb = await page.evaluate(() => (window.__cgAmbient ? window.__cgAmbient() : null));
    need(amb && amb.world === w, `${w}: the atmosphere did not switch`);
    if (amb && amb.ms > 4) need(false, `${w}: atmosphere ${amb.ms} ms/frame (budget ~2)`);
    await page.click(".hud .x");
    await page.waitForTimeout(300);
    const edges = await page.evaluate(() => window.__cgEdgeDraw ?? null);
    await shot(`51-world-${w}`, `${drawn?.drawn ?? 0} nodes styled · atmosphere ${amb?.ms ?? "?"} ms/frame${edges && edges.world === w ? ` · edge layer ${edges.ms} ms${edges.pulses ? `, ${edges.pulses} pulses` : ""}` : ""}`);
    if (top && (await page.$(".toolbar .search input"))) {
      await page.fill(".toolbar .search input", top.label);
      await page.waitForTimeout(300);
      await page.keyboard.press("Enter");
      await page.waitForSelector(".dossier", { timeout: 15000 }).catch(() => need(false, `${w}: focusing ${top.label} opened no dossier`));
      await page.waitForTimeout(1200);
      await shot(`51-world-${w}-focused`, top.label);
      await page.keyboard.press("Escape");
      await page.click('.zoom button[aria-label="Fit to screen"]').catch(() => {});
      await page.waitForTimeout(800);
    }
    await page.click(".hud-wrap .trigger");
    await page.waitForSelector(".hud .pv");
  }
  for (const l of ["clusters", "radial", "timeline", "force"]) {
    await page.click(`.hud .lay:has-text('${l[0].toUpperCase() + l.slice(1)}')`);
    await page.waitForFunction((m) => (m === "force" ? true : window.__cgLayoutMode && window.__cgLayoutMode.mode === m && window.__cgLayoutMode.settled), l, { timeout: 30000 }).catch(() => need(false, `layout ${l} did not settle`));
    await page.waitForTimeout(1200);
    if (l !== "force") await shot(`52-layout-${l}`, "Beach world");
  }
  // back to the default world so the rest of the run looks as before
  await page.click(".hud .world:nth-child(1)");
  await page.click(".hud .x");
  await page.waitForTimeout(400);
}

// ---- cg24 app skins: a world skins the WHOLE app ----------------------------------------------
// Per world: pick it in Settings → Appearance, prove it persisted and applies BEFORE first paint
// (a reload, observed at the moment <body> is inserted — before any app script runs), then shoot the
// key views in that skin. Also measures the ambient layer (ms/frame, CPU over an idle window) and
// proves it stops under reduced motion, a hidden window, and the Graph screen.
const SKIN_WORLDS = ["default", "matrix", "forerunner", "westeros", "beach"];
const skinReport = [];
async function skins24(page, shot, api) {
  const need = (cond, msg) => {
    if (!cond) problems.push(`skins: ${msg}`);
  };
  const tabs = api ? await api("/api/v1/tables").catch(() => null) : null;
  const csv = tabs?.tables?.[0];
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Performance.enable");
  const taskMs = async () => {
    const { metrics } = await cdp.send("Performance.getMetrics");
    return (metrics.find((m) => m.name === "TaskDuration")?.value ?? 0) * 1000;
  };
  // observe the skin at the instant <body> exists: before main.ts, before any component mounts
  await page.context().addInitScript(() => {
    const mo = new MutationObserver(() => {
      if (!document.body) return;
      mo.disconnect();
      const root = document.documentElement;
      window.__skinAtBody = { world: root.dataset.world, theme: root.dataset.theme, app: !!document.querySelector(".shell") };
      // the first frame: the render-blocking stylesheet is in by then — the tokens it paints with
      requestAnimationFrame(() => (window.__skinAtBody.bg0 = getComputedStyle(root).getPropertyValue("--bg-0").trim()));
    });
    mo.observe(document, { childList: true, subtree: true });
  });
  for (const w of SKIN_WORLDS) {
    const row = { world: w };
    await page.goto(`${BASE}/#/settings/appearance`);
    await page.waitForSelector(`[data-world-card="${w}"]`, { timeout: 30000 });
    await page.click(`[data-world-card="${w}"]`);
    await page.waitForFunction((x) => document.documentElement.dataset.world === x, w, { timeout: 5000 }).catch(() => need(false, `${w}: <html data-world> did not switch`));
    need((await page.evaluate(() => localStorage.getItem("cg.world"))) === w, `${w}: not persisted as cg.world`);
    const bg0 = await page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue("--bg-0").trim());
    // reload: the skin must already be there when <body> is inserted (no flash of the default skin)
    await page.reload();
    await page.waitForSelector(".shell", { timeout: 30000 });
    const atBody = await page.evaluate(() => window.__skinAtBody);
    need(atBody && atBody.world === w && !atBody.app, `${w}: not applied before first paint (${JSON.stringify(atBody)})`);
    need(atBody && atBody.bg0 === bg0, `${w}: the first frame's --bg-0 (${atBody?.bg0}) is not the skin's (${bg0})`);
    row.firstPaint = atBody?.world === w ? "ok" : "FLASH";
    await page.waitForTimeout(900);
    await shot(`80-skin-${w}-settings`, "Settings → Appearance, the world picker");

    // the key views, in this skin
    for (const [name, url, sel] of [
      ["ask", "/#/ask", "textarea"],
      ["activity", "/#/activity", ".activity"],
      ["conflicts", "/#/conflicts", ".conflicts, .empty, main"],
      ["library", "/#/library", ".library, main"],
    ]) {
      await page.goto(`${BASE}${url}`);
      await page.waitForSelector(sel, { timeout: 30000 }).catch(() => need(false, `${w}: ${name} did not render`));
      await page.waitForTimeout(1200);
      await shot(`81-skin-${w}-${name}`);
    }

    // the ambient layer: cost while idle on Library, measured over a window
    await page.waitForTimeout(1500);
    const t0 = await taskMs();
    const wall0 = Date.now();
    await page.waitForTimeout(4000);
    const cpu = ((await taskMs()) - t0) / (Date.now() - wall0);
    const fx = await page.evaluate(() => (window.__cgSkinFx ? window.__cgSkinFx() : null));
    row.fx = fx?.kind ?? "?";
    row.fxMsPerFrame = fx?.ms ?? null;
    row.fxMaxMs = fx?.maxMs ?? null;
    row.fps = fx?.fps ?? 0;
    row.idleMainThreadPct = Math.round(cpu * 1000) / 10;
    if (fx && fx.kind !== "none") {
      need(fx.running, `${w}: the ambient layer is not running on Library`);
      if (fx.ms > 2) need(false, `${w}: ambient ${fx.ms} ms/frame (budget 2)`);
    }
    // stops when the window is hidden
    await page.evaluate(() => {
      Object.defineProperty(document, "hidden", { configurable: true, get: () => true });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await page.waitForTimeout(300);
    const hid = await page.evaluate(() => window.__cgSkinFx?.());
    need(!hid?.running, `${w}: the ambient layer kept running while hidden`);
    await page.evaluate(() => {
      Object.defineProperty(document, "hidden", { configurable: true, get: () => false });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    // stops under reduced motion (the system setting), and the sweep band is gone
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.reload();
    await page.waitForSelector(".shell");
    await page.waitForTimeout(800);
    const red = await page.evaluate(() => ({ fx: window.__cgSkinFx?.(), sweep: getComputedStyle(document.querySelector(".skin-bg .sweep")).display }));
    need(!red.fx?.running, `${w}: the ambient layer ran under reduced motion`);
    need(red.sweep === "none", `${w}: the sweep band showed under reduced motion`);
    row.reducedMotion = !red.fx?.running && red.sweep === "none" ? "still" : "MOVING";
    await page.emulateMedia({ reducedMotion: "no-preference" });

    // a table in the tables viewer, the command palette (a modal), the shortcuts overlay
    if (csv) {
      await page.goto(`${BASE}/#/library/${encodeURIComponent(csv.doc_id)}`);
      await page.waitForSelector(".tcard", { timeout: 30000 }).catch(() => {});
      if (await page.$(".tcard")) {
        await page.click(".tcard");
        await page.waitForSelector(".tv tbody tr", { timeout: 15000 }).catch(() => need(false, `${w}: table viewer did not open`));
        await page.waitForTimeout(600);
        await shot(`82-skin-${w}-table`);
        await page.keyboard.press("Escape");
      }
    }
    await page.goto(`${BASE}/#/ask`);
    await page.waitForSelector("textarea");
    await page.keyboard.press("Meta+k");
    await page.waitForTimeout(500);
    await page.keyboard.type("world");
    await page.waitForTimeout(500);
    await shot(`83-skin-${w}-palette`, "command palette (modal)");
    await page.keyboard.press("Escape");

    // the graph in the same skin; the app's ambient layer stands down under it
    await page.goto(`${BASE}/#/graph`);
    await page.waitForSelector(".toolbar", { timeout: 30000 });
    await page.waitForFunction(() => window.__cgLayout && window.__cgLayout.state !== "running", null, { timeout: 60000 }).catch(() => {});
    await page.waitForTimeout(1200);
    const under = await page.evaluate(() => window.__cgSkinFx?.());
    need(!under?.running, `${w}: the app's ambient layer kept running under the Graph screen`);
    // the tutorial overlay: the graph's first-visit tip, on the world HUD
    await page.evaluate(() => {
      const k = "cg.tutorial.v1";
      const v = JSON.parse(localStorage.getItem(k) || "{}");
      v.tipsSeen = { ...(v.tipsSeen || {}), worlds: false };
      delete v.tipsSeen.worlds;
      localStorage.setItem(k, JSON.stringify(v));
    });
    await page.reload();
    await page.waitForSelector(".toolbar", { timeout: 30000 });
    await page.waitForTimeout(1200);
    await page.click(".hud-wrap .trigger");
    const tip = await page.waitForSelector(".tip[data-tip='worlds']", { timeout: 8000 }).catch(() => null);
    await page.waitForTimeout(600);
    await shot(`84-skin-${w}-graph-hud${tip ? "-tip" : ""}`, tip ? "graph + HUD + the tutorial tip" : "graph + HUD");
    await page.keyboard.press("Escape");
    skinReport.push(row);
  }
  // leave the run in the default skin, as it found it
  await page.goto(`${BASE}/#/settings/appearance`);
  await page.waitForSelector(`[data-world-card="default"]`);
  await page.click(`[data-world-card="default"]`);
  await cdp.detach().catch(() => {});
  console.table(skinReport);
}

// ---- 2.3 the Conflicts view, on the conflicts engine ----------------------------------------------
async function conflicts23(page, shot, api) {
  const need = (cond, msg) => {
    if (!cond) problems.push(`2.3 conflicts: ${msg}`);
  };
  const open0 = await api("/api/v1/conflicts?limit=500");
  need(open0.total >= 1, `the corpus should hold an open conflict (Daniel Ferreira's role), got ${open0.total}`);
  if (!open0.total) return;
  await page.goto(`${BASE}/#/conflicts`);
  await page.waitForSelector(".conflicts .item", { timeout: 60000 });
  // cg164b: Conflicts is off the rail — no badge there at all
  const badge = await page.$(".rail [data-testid='conflicts-badge']");
  need(badge === null, "the rail should carry no conflicts badge");
  const quotes = await page.$$eval(".conflicts .item >> nth=0 >> mark.amber", (m) => m.length).catch(() => 0);
  need(quotes >= 1, "the first conflict shows no quote with its value marked");
  await shot("80-conflicts", `${open0.total} open`);
  // resolve the most material one — keep the right side — then undo it
  const first = open0.groups[0].conflicts[0];
  await page.click(".conflicts .item >> nth=0 >> .acts button:has-text('Keep right')");
  await page.waitForSelector(".conflicts .recent .rrow", { timeout: 60000 });
  const open1 = await api("/api/v1/conflicts?limit=500");
  need(open1.total === open0.total - 1, `resolve: ${open0.total} → ${open1.total} open`);
  const rel = await api("/api/v1/reliability");
  const loser = rel.documents?.find((d) => d.doc_id === first.sides[0].doc_id);
  need(loser && loser.contradicted === 1, "resolve: the dropped side's source did not lose reliability");
  await shot("81-conflict-resolved", "Keep right — with Undo");
  await page.click(".conflicts .recent .rrow >> nth=0 >> button:has-text('Undo')");
  await page.waitForSelector(".conflicts .recent", { state: "detached", timeout: 60000 });
  const open2 = await api("/api/v1/conflicts?limit=500");
  need(open2.total === open0.total, `undo: ${open2.total} open, expected ${open0.total}`);
  // the other verdicts are one click away
  await page.click(".vf:has-text('Changes over time')");
  await page.waitForTimeout(1200);
  await shot("82-conflicts-changes-over-time");
  // Ask: a passage that states one side says so, with the other side
  await page.goto(`${BASE}/#/ask`);
  await page.waitForSelector("textarea");
  await page.fill("textarea", "What is Daniel Ferreira's role at Harbor Analytics?");
  await page.keyboard.press("Enter");
  await page.waitForSelector(".cards .card", { timeout: 120000 });
  const disputed = await page.waitForSelector(".card .disputed", { timeout: 20000 }).then(() => true, () => false);
  need(disputed, "Ask: no 'Sources disagree' on a passage stating one side");
  await page.waitForTimeout(800);
  await shot("83-ask-sources-disagree");
  // Graph: the conflict rings and the Show conflicts filter
  await page.goto(`${BASE}/#/graph`);
  await page.waitForSelector(".toolbar", { timeout: 60000 });
  await page.waitForFunction(() => !window.__cgLayout || window.__cgLayout.state !== "running", null, { timeout: 60000 }).catch(() => {});
  await page.click("button.filt");
  await page.click("label:has-text('Show conflicts') .switch");
  await page.waitForTimeout(2500);
  need(await page.$eval("label:has-text('Show conflicts') input", (i) => i.checked).catch(() => false), "graph: Show conflicts did not turn on");
  await shot("84-graph-conflicts");
  await page.click("label:has-text('Show conflicts') .switch");
  // Library: a document's consistency and its source reliability
  const doc = first.sides[1].doc_id;
  await page.goto(`${BASE}/#/library/${encodeURIComponent(doc)}`);
  await page.waitForSelector("[data-tour=doc-reliability]", { timeout: 60000 });
  await page.waitForTimeout(800);
  await shot("85-library-reliability", doc);
  // Activity: an import that disagreed with the memory links to the filtered Conflicts view
  const feed = await api("/api/v1/activity?limit=200");
  if ((feed.entries ?? []).some((e) => e.kind === "consistency")) {
    await page.goto(`${BASE}/#/activity`);
    await page.waitForSelector(".row[data-kind=consistency] button:has-text('Review the conflicts')", { timeout: 30000 });
    await page.click(".row[data-kind=consistency] button:has-text('Review the conflicts') >> nth=0");
    await page.waitForSelector(".conflicts .narrow", { timeout: 30000 });
    await shot("86-conflicts-from-activity");
  } else steps.push("86-conflicts-from-activity — NOT PRODUCED: no consistency entry in the feed");
}

// ---- 2.3 feature-completeness: fact actions, export/import, diagnostics, forget ---------------------
async function complete23(page, shot, api) {
  const need = (cond, msg) => {
    if (!cond) problems.push(`2.3: ${msg}`);
  };
  const vd = await api("/api/v1/viewdata");
  const byType = new Map();
  for (const n of vd.graph?.nodes ?? []) if (n.type !== "document") byType.set(n.type, [...(byType.get(n.type) ?? []), n]);
  const pool = [...byType.values()].sort((a, b) => b.length - a.length)[0] ?? [];
  const labels = new Set();
  const uniq = pool.filter((n) => !labels.has(n.label) && labels.add(n.label)).sort((a, b) => (a.degree ?? 0) - (b.degree ?? 0));
  if (uniq.length < 4) {
    problems.push(`2.3: need 4 entities of one type for the fact actions, have ${uniq.length}`);
    return;
  }
  const [mergeLoser, mergeWinner, retractMe] = uniq;
  const trustMe = uniq[uniq.length - 1];
  const focus = async (label) => {
    await page.goto(`${BASE}/#/graph`);
    await page.waitForSelector(".toolbar .search input", { timeout: 60000 });
    await page.waitForFunction(() => !window.__cgLayout || window.__cgLayout.state !== "running", null, { timeout: 60000 }).catch(() => {});
    await page.fill(".toolbar .search input", label);
    await page.waitForTimeout(300);
    await page.keyboard.press("Enter");
    await page.waitForSelector(".dossier .fa .bar", { timeout: 30000 });
    await page.waitForTimeout(800);
  };
  const impact = (id) => api(`/api/v1/facts/impact?entity_id=${encodeURIComponent(id)}`);

  // Confirm → Distrust → Trust again, on the best-connected entity
  await focus(trustMe.label);
  await page.click(".dossier .fa button:has-text('Confirm')");
  await page.waitForSelector(".dossier .fa button:has-text('Confirmed')", { timeout: 20000 }).catch(() => need(false, "confirm did not show Confirmed"));
  need((await impact(trustMe.id)).verified === true, "confirm: engine does not report verified");
  await page.click(".dossier .fa button:has-text('Distrust')");
  await page.waitForSelector(".dossier .fa button:has-text('Trust again')", { timeout: 20000 }).catch(() => need(false, "distrust did not offer Trust again"));
  need((await impact(trustMe.id)).demoted === true, "distrust: engine does not report demoted");
  await shot("70-dossier-confirmed-distrusted", trustMe.label);
  await page.click(".dossier .fa button:has-text('Trust again')");
  await page.waitForSelector(".dossier .fa button:has-text('Distrust')", { timeout: 20000 }).catch(() => need(false, "Trust again did not return to Distrust"));
  need((await impact(trustMe.id)).demoted === false, "trust again: still demoted");

  // Alias
  await page.click(".dossier .fa button:has-text('Alias')");
  await page.fill(".dossier .fa .panel input", `${trustMe.label} (e2e alias)`);
  await page.click(".dossier .fa .panel button[type=submit]");
  await page.waitForSelector(".dossier .fa .panel", { state: "detached", timeout: 20000 }).catch(() => need(false, "alias panel did not close"));
  need(!(await page.$(".dossier .fa .err")), `alias: ${(await page.$eval(".dossier .fa .err", (e) => e.textContent).catch(() => ""))}`);
  const aliased = await api(`/api/v1/entity/${encodeURIComponent(`${trustMe.label} (e2e alias)`)}`).catch(() => null);
  need(aliased && aliased.entity_id === trustMe.id, "alias: the alternate name does not resolve to the entity");

  // Merge: keep mergeWinner, fold mergeLoser in
  await focus(mergeWinner.label);
  await page.click(".dossier .fa button:has-text('Merge')");
  await page.fill(".dossier .fa .panel input", mergeLoser.label);
  await page.waitForSelector(".dossier .fa .picks button", { timeout: 20000 });
  await page.locator(".dossier .fa .picks button", { hasText: mergeLoser.label }).first().click();
  await shot("71-dossier-merge-confirm", `${mergeLoser.label} → ${mergeWinner.label}`);
  await page.click(".dossier .fa .panel button:has-text('Merge')");
  await page.waitForSelector(".dossier .fa .panel", { state: "detached", timeout: 60000 }).catch(() => need(false, "merge panel did not close"));
  const loserNow = await impact(mergeLoser.id).catch(() => null);
  need(loserNow && loserNow.entity_id === mergeWinner.id, "merge: the loser id does not lead to the winner");
  const vd2 = await api("/api/v1/viewdata");
  need(!(vd2.graph?.nodes ?? []).some((n) => n.id === mergeLoser.id), "merge: the loser is still in the graph");

  // Retract
  await focus(retractMe.label);
  await page.click(".dossier .fa button:has-text('Retract')");
  await page.waitForSelector(".dossier .fa .panel button:has-text('Remove for good')");
  await shot("72-dossier-retract-preview", retractMe.label);
  await page.click(".dossier .fa .panel button:has-text('Remove for good')");
  await page.waitForSelector(".dossier", { state: "detached", timeout: 60000 }).catch(() => need(false, "retract: dossier did not close"));
  // checked through viewdata, not an expected-404 call (which the console would count as a problem)
  const vd3 = await api("/api/v1/viewdata");
  need(!(vd3.graph?.nodes ?? []).some((n) => n.id === retractMe.id), "retract: the entity is still there");

  // Export (archive + readable copies) → import the archive as a new memory
  const before = (await api("/api/v1/memory_status")).memories?.find((m) => m.name === MEMORY);
  await page.goto(`${BASE}/#/settings/memories`);
  await page.waitForSelector(".mem.active");
  await page.click(".mem.active button:has-text('Export')");
  await page.click(".mem.active button:has-text('Export archive')");
  await page.waitForSelector(".mem.active .exp-done", { timeout: 120000 });
  const archive = (await page.$eval(".mem.active .exp-done .mono", (e) => e.textContent.trim())) || "";
  need(archive.endsWith(".canongraph") && existsSync(archive), `export: no archive at ${archive}`);
  for (const f of ["Markdown", "JSON"]) {
    await page.click(`.mem.active .exp-row button:has-text('${f}')`);
    await page.waitForFunction((ext) => (document.querySelector(".mem.active .exp-done .mono")?.textContent ?? "").trim().endsWith(ext), f === "JSON" ? ".json" : ".md", { timeout: 60000 }).catch(() => need(false, `export ${f}: no file`));
  }
  const mdPath = (await page.$eval(".mem.active .exp-done .mono", (e) => e.textContent.trim())) || "";
  if (mdPath.endsWith(".json") && existsSync(mdPath)) {
    const dump = JSON.parse(readFileSync(mdPath, "utf8"));
    need(dump.entities?.length && dump.entities.some((e) => e.citations?.some((c) => c.quote)), "export JSON: no cited facts");
  }
  await shot("73-memory-exported", archive.split("/").pop());
  await page.evaluate((p) => (window.__e2e.pick = [p]), archive);
  await page.click("button:has-text('Choose an archive')");
  await page.waitForSelector(".imp-card form", { timeout: 30000 });
  await page.fill(".imp-card input", "harbor-e2e-copy");
  await shot("74-import-inspected");
  await page.click(".imp-card button[type=submit]");
  await page.waitForSelector(".imp-card .okline", { timeout: 10 * 60 * 1000 });
  await page.evaluate(() => (window.__e2e.pick = null));
  await shot("75-imported");
  const copy = (await api("/api/v1/memory_status")).memories?.find((m) => m.name === "harbor-e2e-copy");
  need(copy && before, "import: the copy is not listed");
  if (copy && before) {
    for (const k of ["entities", "relationships", "documents"]) need(copy[k] === before[k], `import: ${k} ${copy[k]} ≠ ${before[k]}`);
  }

  // Copy diagnostics: built, shown, copied — and nothing identifying in it
  await page.goto(`${BASE}/#/settings/diagnostics`);
  await page.click("button:has-text('Copy diagnostics')");
  await page.waitForSelector(".diag-bundle textarea", { timeout: 60000 });
  const text = await page.$eval(".diag-bundle textarea", (e) => e.value);
  need(/## versions/.test(text) && /## memory/.test(text), "diagnostics: sections missing");
  for (const leak of [MEMORY, TMP, trustMe.label, ...corpus.map((f) => f.replace(/\.[^.]+$/, ""))]) {
    if (leak && leak.length > 3 && text.toLowerCase().includes(leak.toLowerCase())) problems.push(`2.3: diagnostics leaked ${JSON.stringify(leak)}`);
  }
  await page.click(".diag-bundle button:has-text('Copy to clipboard')");
  await page.waitForSelector(".toast:has-text('Diagnostics copied'), [role=status]:has-text('Diagnostics copied')", { timeout: 5000 }).catch(() => need(false, "diagnostics: no copied confirmation"));
  await shot("76-diagnostics");

  // Forget a document, with its preview
  await page.goto(`${BASE}/#/library`);
  await page.waitForSelector(".doc-row");
  const docsBefore = (await api("/api/v1/documents?limit=200")).documents ?? [];
  await page.hover(".doc-row >> nth=-1");
  await page.click(".doc-row >> nth=-1 >> button[title='Remove…']");
  await page.waitForSelector(".dialog[role=alertdialog] .btn--danger:not([disabled])", { timeout: 30000 });
  await shot("77-forget-preview");
  await page.click(".dialog[role=alertdialog] .btn--danger");
  await page.waitForSelector(".dialog[role=alertdialog]", { state: "detached", timeout: 60000 });
  const docsAfter = (await api("/api/v1/documents?limit=200")).documents ?? [];
  need(docsAfter.length === docsBefore.length - 1, `forget: ${docsBefore.length} → ${docsAfter.length} documents`);

  // Import a whole folder (⌘O): summary first, keep-in-sync registers a watch, the tray imports —
  // and the document forgotten above comes back
  await page.keyboard.press("Meta+o");
  await page.waitForSelector(".fid .sync", { timeout: 30000 });
  const headline = await page.$eval(".fid h2", (e) => e.textContent.trim());
  need(/^Import \d+ files? from ~\/e2e-docs/.test(headline), `folder import: headline ${JSON.stringify(headline)}`);
  await page.click(".fid .sync input");
  await shot("78-import-folder-summary", headline);
  await page.click(".fid .btn--primary");
  await page.waitForSelector(".fid", { state: "detached", timeout: 30000 });
  const watched = await page.evaluate(() => window.__e2e.watched);
  need(watched && watched.path === DOCS && watched.memory === MEMORY, `folder import: keep-in-sync did not register the watch (${JSON.stringify(watched)})`);
  await page.waitForFunction(() => document.querySelector(".tray") && !document.querySelector(".tray .spinner"), null, { timeout: 10 * 60 * 1000 });
  const docsBack = (await api("/api/v1/documents?limit=200")).documents ?? [];
  need(docsBack.length === docsBefore.length, `folder import: ${docsBack.length} documents, expected ${docsBefore.length}`);
  await shot("79-import-folder-done");
}

// ---- the flow --------------------------------------------------------------------------------------
const steps = [];
const problems = [];
let browser;
try {
  const readyMs = await waitReady(120000);
  console.log(`engine ready in ${readyMs} ms`);
  if (LLM) console.log(`llama-server healthy in ${await waitLlama(240000)} ms`);

  browser = await chromium.launch({ args: ["--use-angle=metal", "--ignore-gpu-blocklist"] });
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
  await ctx.grantPermissions(["clipboard-read", "clipboard-write"], { origin: BASE });
  await ctx.addInitScript(tauriShim, { docPaths: DOC_PATHS, docsDir: DOCS, catalog: CATALOG, llm: LLM ? LLM_MODEL_ID : null, sampleDir: SAMPLE_DIR });
  // 2.3: first-visit tips stay out of the way of the screens below (the tour group turns them back on)
  await ctx.addInitScript(() => {
    if (!localStorage.getItem("cg.tutorial.v1")) localStorage.setItem("cg.tutorial.v1", JSON.stringify({ tipsSeen: { schema: true, packs: true, tables: true, worlds: true, sources: true } }));
  });
  const page = await ctx.newPage();
  globalThis.__page = page;
  page.setDefaultTimeout(30000);
  // Phase 5b routes may 404 on an engine without them — the UI degrades and the harness says NOT YET.
  const tolerated = (u) => /\/api\/v1\/(answer|conductor\/)/.test(u);
  page.on("console", (m) => {
    if (m.type() === "error" && !(m.text().includes("404") && tolerated(m.location()?.url ?? ""))) problems.push(`console: ${m.text()}`);
  });
  page.on("pageerror", (e) => problems.push(`pageerror: ${e}`));
  page.on("requestfailed", (r) => problems.push(`requestfailed: ${r.url()} ${r.failure()?.errorText}`));
  page.on("response", (r) => {
    if (r.url().includes("/api/") && r.status() >= 400 && !(r.status() === 404 && tolerated(r.url()))) failedApi.push(`${r.status()} ${r.request().method()} ${new URL(r.url()).pathname}${new URL(r.url()).search}`);
  });

  const shot = async (name, note = "") => {
    await page.screenshot({ path: join(OUT, `${name}.png`) });
    steps.push(`${name}${note ? " — " + note : ""}`);
    console.log(`  ✓ ${name}${note ? " — " + note : ""}`);
  };
  const api = (path, body) =>
    page.evaluate(({ path, body }) => window.__TAURI__.core.invoke("cg_call", body === undefined ? { path } : { path, body }), { path, body });

  // 1. boot on the default memory
  await page.goto(`${BASE}/#/ask`);
  await page.waitForSelector(".welcome, .hero", { timeout: 60000 });
  await page.waitForTimeout(900);
  await shot("01-first-boot", (await page.$(".welcome")) ? "first-run welcome" : "fresh CANONGRAPH_HOME, default memory");

  // 2. create a memory from a template and switch to it
  await page.goto(`${BASE}/#/settings/memories`);
  await page.waitForSelector(".tpl");
  await page.fill(".create input.input", MEMORY);
  await page.locator(".tpl", { hasText: TEMPLATE }).first().click();
  await shot("02-create-memory", `template ${TEMPLATE}`);
  await page.click(".create button[type=submit]");
  await page.waitForSelector(`.mem:has-text("${MEMORY}")`);
  await page.locator(`.mem:has-text("${MEMORY}") button`, { hasText: "Switch" }).click();
  await page.waitForSelector(`.mem.active:has-text("${MEMORY}")`, { timeout: 60000 });
  await page.waitForTimeout(600);
  await shot("03-memory-switched");
  if (LLM) {
    const ep = await api("/api/v1/llm/endpoint", { url: `http://127.0.0.1:${LLAMA_PORT}`, key: LLAMA_KEY, model_id: LLM_MODEL_ID });
    console.log(`  llm endpoint: configured=${ep.configured} model=${ep.model_id}`);
  }

  // 3. drop the corpus onto the window (the real Tauri event shape)
  await page.goto(`${BASE}/#/library`);
  await page.waitForFunction(() => typeof window.__e2e.drop === "function");
  await page.evaluate(() => window.__e2e.drop({ payload: { type: "over", position: { x: 700, y: 400 } } }));
  await page.waitForTimeout(300);
  await shot("04-drag-over");
  await page.evaluate((paths) => window.__e2e.drop({ payload: { type: "drop", paths, position: { x: 700, y: 400 } } }), DOC_PATHS);
  await page.waitForSelector(".tray");
  await page.waitForTimeout(1500);
  await shot("05-importing");
  // 2.2: the first drop into an empty memory plays the "first bloom" overlay over the app
  const bloomed = !!(await page.$(".fb"));
  if (bloomed) {
    await page.waitForTimeout(2500);
    await shot("05b-first-bloom", "documents arrive, entities bloom as extraction writes them");
  }
  const t0 = Date.now();
  await page.waitForFunction(() => document.querySelector(".tray") && !document.querySelector(".tray .spinner"), null, { timeout: 15 * 60 * 1000 });
  console.log(`  ingest of ${DOC_PATHS.length} docs: ${Math.round((Date.now() - t0) / 1000)} s`);
  // Extraction runs in the BACKGROUND (engine Phase 3a): ingest returns after parse/chunk/index and
  // the spotter's findings land later. Wait for the engine to report it idle before reviewing.
  {
    const tx = Date.now();
    let st = null;
    while (Date.now() - tx < 15 * 60 * 1000) {
      st = await api("/api/v1/extraction/status");
      if (st && st.idle) break;
      await new Promise((r) => setTimeout(r, 1000));
    }
    console.log(`  background extraction: ${Math.round((Date.now() - tx) / 1000)} s — ${JSON.stringify(st && st.counts)}`);
    if (LLM) {
      // with the model on, the conductor keeps filling/adjudicating after extraction reports idle;
      // screens read a moving target (and schema previews go stale) until it is done
      const tc = Date.now();
      let jobs = null;
      while (Date.now() - tc < 20 * 60 * 1000) {
        jobs = await api("/api/v1/conductor/jobs").catch(() => null);
        const busy = (jobs?.jobs ?? []).some((j) => j.state === "queued" || j.state === "running");
        if (!busy && (jobs?.idle ?? true)) break;
        await new Promise((r) => setTimeout(r, 2000));
      }
      console.log(`  conductor settled: ${Math.round((Date.now() - tc) / 1000)} s — ${(jobs?.jobs ?? []).map((j) => `${j.kind}:${j.state}`).join(", ")}`);
    }
    if (!st || !st.idle) problems.push("background extraction did not finish");
  }
  if (bloomed) {
    await page.waitForSelector(".fb[data-phase='ready']", { timeout: 150000 }).catch(() => problems.push("first bloom never reached ready"));
    await page.waitForTimeout(1200);
    await shot("05c-first-bloom-ready", (await page.$eval(".fb .line", (e) => e.textContent?.trim()).catch(() => "")) || "");
  }
  // dismissed with Esc (the overlay is one-time per memory); later steps drive the app beneath it
  if (await page.$(".fb")) await page.keyboard.press("Escape");
  await page.waitForSelector(".fb", { state: "detached", timeout: 5000 }).catch(() => problems.push("first bloom did not close on Esc"));
  await page.waitForTimeout(1500);
  await shot("06-imported", "tray outcomes from the real ingest_file responses");

  // 4. library + a document
  await page.click(".tray button[aria-label=Close]").catch(() => {});
  await page.waitForSelector(".doc-row");
  await page.waitForTimeout(600);
  await shot("07-library");
  await page.click(".doc-row:nth-child(1) .doc-open");
  await page.waitForSelector(".doc-text");
  await page.waitForTimeout(900);
  await shot("08-document");

  // 5. the engine's findings (agents read them over REST; the app has no queue screen for them)
  const facets = await api("/api/v1/proposals?status=all&facets=1&limit=1");
  console.log(`  proposals: ${JSON.stringify(facets.facets?.status)}`);

  // ---- 2.1 Autopilot: write → show → undo, earned trust, packs, tables, context pack ----------
  await autopilot21(page, shot, api);
  await worlds22(page, shot, api);
  await conflicts23(page, shot, api);
  await complete23(page, shot, api);
  await skins24(page, shot, api);

  // 6. ask
  await page.goto(`${BASE}/#/ask`);
  await page.waitForSelector("textarea");
  await page.waitForTimeout(1500);
  await shot("12-ask-empty", "example questions from the real graph");
  await page.fill("textarea", "Who is the Chief Financial Officer of Harbor Analytics?");
  await page.keyboard.press("Enter");
  await page.waitForSelector(".cards .card, .results .empty, .banner.danger", { timeout: 120000 });
  await page.waitForTimeout(2500);
  if (LLM) {
    // Passages land first; the model's answer replaces the "writing" placeholder when generation ends.
    if (await page.$(".synth.writing")) await shot("13a-ask-writing", "passages shown while the local model writes");
    await page.waitForSelector(".synth:not(.writing)", { timeout: 6 * 60 * 1000 }).catch(() => problems.push("LLM: no written answer rendered"));
  }
  await page.waitForTimeout(800);
  if (LLM && (await page.$(".synth .cite-inline"))) await page.hover(".synth .cite-inline >> nth=0");
  await page.waitForTimeout(600);
  await shot("13-ask-answer", (await page.$(".synth:not(.writing)")) ? "written answer from the local model" : "");
  const mention = await page.$(".cards .card .mention");
  if (mention) {
    await mention.click();
    await page.waitForTimeout(1500);
    await shot("14-ask-dossier");
  }

  // 7. graph + a dossier
  await page.goto(`${BASE}/#/graph`);
  await page.waitForSelector(".toolbar, .empty-wrap", { timeout: 60000 });
  await page.waitForFunction(() => !window.__cgLayout || window.__cgLayout.state !== "running", null, { timeout: 60000 }).catch(() => {});
  await page.waitForTimeout(2000);
  await shot("15-graph");
  const vd = await api("/api/v1/viewdata");
  const top = (vd.graph?.nodes || []).filter((n) => n.type !== "document").sort((a, b) => (b.degree || 0) - (a.degree || 0))[0];
  if (top && (await page.$(".toolbar .search input"))) {
    await page.fill(".toolbar .search input", top.label);
    await page.waitForTimeout(300);
    await page.keyboard.press("Enter");
    await page.waitForTimeout(2000);
    await shot("16-graph-dossier", top.label);
  }

  // 8. schema + settings
  await page.goto(`${BASE}/#/schema`);
  await page.waitForSelector(".type-card");
  await page.waitForTimeout(700);
  await shot("17-schema");
  // 8b. Phase 3a/4/5b routes against the real engine
  const notYet = [];
  const probe = async (label, path, body) => {
    try {
      return await api(path, body);
    } catch (e) {
      if (/\b404\b/.test(String(e))) {
        notYet.push(label);
        return null;
      }
      problems.push(`${label}: ${e}`);
      return null;
    }
  };
  const ch = await probe("changes", "/api/v1/changes?since=0");
  if (ch && !("head" in ch && "full_refresh" in ch)) problems.push("changes: shape");
  const ex = await probe("extraction/status", "/api/v1/extraction/status");
  if (ex && !(ex.counts && Array.isArray(ex.documents))) problems.push("extraction/status: shape");
  const docsPage = await probe("documents paging", "/api/v1/documents?limit=2");
  if (docsPage && !(docsPage.truncated && docsPage.cursor && docsPage.documents?.[0]?.findings)) problems.push("documents: paging/findings shape");
  const vd2 = await probe("viewdata filters", "/api/v1/viewdata?types=person&limit=3");
  if (vd2 && !vd2.graph?.counts?.by_type) problems.push("viewdata: counts missing");
  // Ask with /answer: the UI must degrade to plain search when the route 404s
  await page.goto(`${BASE}/#/ask`);
  await page.waitForSelector("textarea");
  await page.fill("textarea", "Who owns remediation of single-region hosting?");
  await page.keyboard.press("Enter");
  await page.waitForSelector(".cards .card, .results .empty", { timeout: 120000 });
  if (LLM) await page.waitForSelector(".synth:not(.writing)", { timeout: 6 * 60 * 1000 }).catch(() => problems.push("LLM: no written answer on the second question"));
  await page.waitForTimeout(1500);
  await shot("19-ask-answer-route", (await page.$(".synth:not(.writing)")) ? "written answer" : (await page.$(".llm-hint")) ? "no local model: hint shown" : "answer route NOT YET — plain search");
  const ans = await probe("answer", "/api/v1/answer", { query: "CFO?", top_k: 3 });
  if (ans && !("answer" in ans && Array.isArray(ans.passages))) problems.push("answer: shape");
  const jobs = await probe("conductor/jobs", "/api/v1/conductor/jobs");
  void jobs;

  // Schema editor: describe a type through preview → apply, then undo it from History
  await page.goto(`${BASE}/#/schema`);
  await page.waitForSelector(".type-card:not(.sk)", { timeout: 30000 });
  await page.waitForTimeout(600);
  await shot("20-schema-editor");
  await page.click(".type-card:has-text('Theme') .desc");
  await page.fill(".desc-form textarea", "A recurring subject the diligence keeps returning to — a lens on the deal, not a thing in it.");
  await page.click(".desc-form button[type=submit]");
  await page.waitForSelector(".sheet .impact");
  await page.waitForTimeout(400);
  await shot("21-schema-preview");
  await page.click(".sheet button:has-text('Apply')");
  await page.waitForSelector(".sheet", { state: "detached" });
  await page.waitForTimeout(800);
  await page.hover(".history li >> nth=0");
  await shot("22-schema-applied");
  await page.click(".history li >> nth=0 >> button:has-text('Undo')");
  await page.waitForTimeout(1200);
  await shot("23-schema-undone");
  await page.click(".type-card:has-text('Person') .key");
  await page.fill(".type-card .inline input", "individual");
  await page.keyboard.press("Enter");
  await page.waitForSelector(".sheet .impact");
  await page.waitForTimeout(400);
  await shot("24-schema-rename-preview", "real impact counts");
  await page.click(".sheet button:has-text('Cancel')");

  // Memories: rename + delete-with-preview on a scratch memory
  await api("/api/v1/profiles", { name: "scratch-e2e", template: TEMPLATE });
  await page.goto(`${BASE}/#/settings/memories`);
  await page.reload();
  await page.waitForSelector(".mem:has-text('scratch-e2e')");
  await page.click(".mem:has-text('scratch-e2e') button:has-text('Rename')");
  await page.fill(".mem-edit input", "scratch-renamed");
  await page.click(".mem-edit button[type=submit]");
  await page.waitForSelector(".mem:has-text('scratch-renamed')");
  await page.click(".mem:has-text('scratch-renamed') button:has-text('Delete')");
  await page.waitForSelector(".mem-del .dl-c");
  await page.fill(".mem-del input", "scratch-renamed");
  await shot("27-memory-delete-preview");
  await page.click(".mem-del button:has-text('Delete forever')");
  await page.waitForSelector(".mem:has-text('scratch-renamed')", { state: "detached" });

  // Models: upgrade search (embeddings migrate) with progress
  await page.goto(`${BASE}/#/settings/models`);
  await page.waitForSelector(".grid3 .ecard");
  if (await page.$(".upgrade button:has-text('Upgrade')")) {
    await page.click(".upgrade button:has-text('Upgrade')");
    await page.waitForSelector(".upgrade.done", { timeout: 120000 }).catch(() => {});
    await page.waitForTimeout(800);
    await shot("28-models-search-upgraded");
  }
  console.log(`  NOT YET on this engine: ${notYet.length ? notYet.join(", ") : "none"}`);

  // 9. the engine's own model status — real route, real shape
  const ms = await api("/api/v1/models/status");
  const shape = {
    embedder: ["name", "loaded"],
    reranker: ["model", "loaded", "backend", "onnx_available"],
    extractor: ["enabled", "model", "loaded", "backend", "requested_backend"],
    llm: ["configured", "url", "model_id", "calls", "failures", "reachable"],
  };
  for (const [k, keys] of Object.entries(shape)) {
    if (!ms[k]) problems.push(`models/status: missing ${k}`);
    else for (const key of keys) if (!(key in ms[k])) problems.push(`models/status: ${k}.${key} missing`);
  }
  console.log(`  models/status: embedder ${ms.embedder?.loaded ? "loaded" : "idle"} · reranker ${ms.reranker?.backend} · extractor ${ms.extractor?.backend}/${ms.extractor?.loaded ? "loaded" : "idle"} · llm configured=${ms.llm?.configured}`);
  // No account: Settings → Privacy holds the one switch for the anonymous count
  await page.goto(`${BASE}/#/settings/account`);
  await page.waitForSelector('[data-testid="usage-switch"]');
  await shot("18-settings-privacy");
  for (const s of ["models", "connections", "diagnostics"]) {
    await page.goto(`${BASE}/#/settings/${s}`);
    await page.waitForSelector(".settings");
    await page.waitForTimeout(900);
    await shot(`18-settings-${s}`);
  }

  // ---- 2.3 the in-app tutorial: a full tour on real events ------------------------------------
  if (process.env.E2E_SKIP_TOUR !== "1") await tour23(page, shot, api);
} catch (e) {
  problems.push(`harness: ${e.stack || e}`);
  await globalThis.__page?.screenshot({ path: join(OUT, "FAILED.png") }).catch(() => {});
} finally {
  await browser?.close();
  web.close();
  engine.kill("SIGTERM");
  if (llama) llama.kill("SIGTERM");
  if (process.env.E2E_KEEP !== "1") rmSync(TMP, { recursive: true, force: true });
}

console.log(`\n${steps.length} steps · ${failedApi.length} failed API responses · ${problems.length} problems`);
for (const f of failedApi) console.log(`  API ${f}`);
for (const f of proxyErrors) console.log(`  proxy: ${f}`);
for (const p of problems) console.log(`  ✗ ${p}`);
if (process.env.E2E_ENGINE_LOG) console.log(engineLog.filter((l) => /Error|Traceback|error|500|502|File "/.test(l)).slice(-80).join("\n"));
if (engineExited && !/SIGTERM|null/.test(engineExited)) console.log(`engine ${engineExited}\n${engineLog.slice(-30).join("\n")}`);
process.exitCode = failedApi.length || problems.length ? 1 : 0;
