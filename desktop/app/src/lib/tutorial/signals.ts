// Tutorial signals: what the person actually DID, observed at the one door every write goes through.
//
// The tour never fakes a step — each one advances on a real event. Rather than threading hooks
// through every screen, the tutorial wraps the transport once: after a `cg_call` SUCCEEDS, the
// engine path it hit is mapped to a signal ("asked", "fact-opened", "undone", …). Nothing is
// changed about the call itself; a failed call raises no signal.
//
// One more job lives here, for "Try it with sample data": a sample document is enqueued in the
// normal import tray under a `cg-sample:` path. The shell resolves it to the bundled resource on disk
// (`cg_sample_path`) and it goes through the engine's normal ingest_file route — so the CSV becomes
// a real table. A shell without that command falls back to the text route,
// POST /api/v1/ingest_document, with the bundled text. Everything downstream (the tray, background
// extraction, the first bloom) is the real pipeline.

import { setTransport, transport, type Transport } from "../transport";

export type Signal =
  | "doc-added"
  | "asked"
  | "fact-opened"
  | "undone"
  | "decided"
  | "history-recorded"
  | "conflict-checked"
  | "connected"
  | "citation-hovered"
  | "graph-opened"
  | "bloom-done";

type Listener = (s: Signal, detail?: unknown) => void;
const listeners = new Set<Listener>();

export function onSignal(fn: Listener): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function emitSignal(s: Signal, detail?: unknown) {
  for (const fn of [...listeners]) {
    try {
      fn(s, detail);
    } catch (e) {
      console.error("tutorial signal listener failed", e);
    }
  }
}

/** PURE. The signal a successful engine call stands for (null = none). */
export function signalFor(path: string, body: unknown, result: unknown): Signal | null {
  const p = String(path || "").split("?")[0];
  const b = (body ?? {}) as Record<string, unknown>;
  const r = (result ?? {}) as Record<string, unknown>;
  if (p === "/api/v1/ingest_file" || p === "/api/v1/ingest_document") return r.extracted === false ? null : "doc-added";
  // cg48: the app imports through the engine's queue (POST /imports), not file by file
  if (p === "/api/v1/imports" && body !== undefined) return Number(r.queued ?? 0) > 0 ? "doc-added" : null;
  if (p === "/api/v1/answer" || p === "/api/v1/search") return body !== undefined ? "asked" : null;
  if (p.startsWith("/api/v1/entity/")) return "fact-opened";
  if (p === "/api/v1/activity/undo") return "undone";
  if (p === "/api/v1/proposals/accept" && b.mode === "record_history") return "history-recorded";
  if (p === "/api/v1/proposals/accept" || p === "/api/v1/proposals/reject") return "decided";
  if (p === "/api/v1/conflicts/check") return "conflict-checked";
  if (p === "/api/v1/clients/connect" && body !== undefined) return "connected";
  return null;
}

export const SAMPLE_SCHEME = "cg-sample:";

/** PURE. The import path for a bundled sample document (the tray shows the part after the last /). */
export function samplePath(name: string): string {
  return `${SAMPLE_SCHEME}/Sample/${name}`;
}

/** the bundled sample corpus, loaded lazily (a separate chunk — never in the main bundle) */
const SAMPLE_FILES = import.meta.glob("./sample/*", { query: "?raw", import: "default" }) as Record<string, () => Promise<string>>;

export function sampleNames(): string[] {
  return Object.keys(SAMPLE_FILES).map((k) => k.replace("./sample/", "")).sort();
}

export async function sampleText(name: string): Promise<string | null> {
  const load = SAMPLE_FILES[`./sample/${name}`];
  return load ? await load() : null;
}

let wired = false;
let raw: Transport | null = null;
let inflight = 0;
let gate: Promise<void> | null = null;

/** Run one engine call ALONE: wait for in-flight calls to drain, hold new ones until it is done.
 * Deleting a memory resets the engine's open stores; a read landing mid-reset fails with a 500. */
export async function exclusiveCall<T>(path: string, body?: unknown): Promise<T> {
  if (!raw) throw new Error("transport not ready");
  let release: () => void = () => {};
  while (gate) await gate;
  gate = new Promise<void>((r) => (release = r));
  try {
    for (let i = 0; i < 400 && inflight > 0; i++) await new Promise((r) => setTimeout(r, 25));
    return await raw.invoke<T>("cg_call", body === undefined ? { path } : { path, body });
  } finally {
    gate = null;
    release();
  }
}

/** Wrap the transport once. Idempotent; safe to call from any component's mount. */
export async function wireSignals(): Promise<void> {
  if (wired) return;
  wired = true;
  // the app shell creates the transport (App.svelte's onMount); wrap it once it exists — creating
  // one here too would race it and leave two
  let base: Transport | null = null;
  for (let i = 0; i < 400 && !base; i++) {
    try {
      base = transport();
    } catch {
      await new Promise((r) => setTimeout(r, 25));
    }
  }
  if (!base) {
    wired = false;
    return;
  }
  const b0 = base;
  raw = base;
  async function run<T>(command: string, args?: Record<string, unknown>): Promise<T> {
    let a = args;
    if (command === "cg_call" && a && a.path === "/api/v1/ingest_file") {
      const body = (a.body ?? {}) as Record<string, unknown>;
      const path = String(body.path ?? "");
      if (path.startsWith(SAMPLE_SCHEME)) {
        const name = path.slice(path.lastIndexOf("/") + 1);
        if (b0.kind === "mock") {
          // the preview's fixture engine reads file NAMES; give it the plain name
          a = { ...a, body: { ...body, path: `/Sample/${name}` } };
        } else {
          // the bundled resource on disk (the shell resolves it): the normal file route — structure,
          // stored bytes, and a CSV that becomes a real table
          const onDisk = await b0.invoke<string>("cg_sample_path", { name }).catch(() => null);
          const viaFile = onDisk ? await b0.invoke<T>("cg_call", { path: "/api/v1/ingest_file", body: { path: onDisk } }).catch(() => null) : null;
          if (viaFile) {
            const s0 = signalFor("/api/v1/ingest_file", { path: onDisk }, viaFile);
            if (s0) emitSignal(s0, { sample: name });
            return viaFile;
          }
          // an older shell without the command (or a file route refusal): the text route — no table for the CSV
          const text = await sampleText(name);
          if (text == null) throw new Error(`no bundled sample named ${name}`);
          const res = (await b0.invoke<Record<string, unknown>>("cg_call", {
            path: "/api/v1/ingest_document",
            body: { doc_id: name, text, source: name },
          })) as Record<string, unknown>;
          // the tray reads ingest_file's shape: a text ingest is always "extracted"
          const out = { parser: "sample", ...res, extracted: true, stored: false } as unknown as T;
          emitSignal("doc-added", { sample: name });
          return out;
        }
      }
    }
    const res = await b0.invoke<T>(command, a);
    if (command === "cg_call" && a && typeof a.path === "string") {
      const s = signalFor(a.path, a.body, res);
      if (s) emitSignal(s, { path: a.path });
    }
    return res;
  }
  const wrapped: Transport = {
    kind: b0.kind,
    listen: (e, cb) => b0.listen(e, cb),
    onDragDrop: (cb) => b0.onDragDrop(cb),
    async invoke<T>(command: string, args?: Record<string, unknown>): Promise<T> {
      while (gate) await gate;
      inflight++;
      try {
        return await run<T>(command, args);
      } finally {
        inflight--;
      }
    },
  };
  setTransport(wrapped);
}
