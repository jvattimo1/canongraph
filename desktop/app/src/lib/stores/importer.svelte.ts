// The global import queue behind drag-and-drop-anywhere and the import tray.
//
// Tauri hands the webview REAL FILESYSTEM PATHS; this posts the path to /ingest_file and lets the
// engine read and hash the bytes where they sit. The page never reads file contents itself.

import { portableStore, splitArchives } from "./portable.svelte";
import { pollTimeout } from "../visibleTimer";
import { parseDropPaths } from "../dropPaths";
import { callsApi, isRecordingName } from "../calls";
import { conflictsApi } from "../conflicts";
import { conflictsShown } from "../features";
import { ui } from "./ui.svelte";
import { memory as memoryStore } from "./memory.svelte";
import { api, shell } from "../api";
import { bus, EVENTS } from "../bus";
import { flushQuiet, setImportProbe } from "../quiet";
import { errorMessage, errorReason, parseCallError, refusalMessage } from "../errors";
import { baseName, plural } from "../format";
import { usageEvent } from "../usageEvent";
import { absorbRow, newRun, summarise, unabsorbRow, type ImportSummary, type RunTally } from "../importSummary";
import type { EngineImportItem, ExtractionDoc, Expansion, ImportInside, ImportSnapshot, IngestResult } from "../types";

export type ImportStatus = "queued" | "reading" | "done" | "failed";

export interface ImportItem {
  id: string;
  path: string;
  name: string;
  status: ImportStatus;
  result: IngestResult | null;
  error: string | null;
  startedAt: number | null;
  finishedAt: number | null;
  /** live background-extraction job (Phase 3a), polled from /extraction/status */
  extraction?: Pick<ExtractionDoc, "state" | "reason" | "proposals" | "auto_accepted"> | null;
  /** 2.3: once extracted — what this document disagrees with among what the memory knew */
  consistency?: { disagrees: number; changes: number; updated?: number; summary: string } | null;
  /** cg29: the row's id in the ENGINE's import queue (absent on an engine without one) */
  engineId?: number;
  /** the engine's reason code for a failed row (`GET /api/v1/imports`), when it sent one */
  reasonCode?: string | null;
  /** cg189: the project this row was dropped into. Every request about the row names it, so a
   * project switch redirects nothing (null/absent: the active project, as before) */
  memory?: string | null;
  /** cg194: how far a zip (a container) is, or how it ended — from the engine's row */
  inside?: ImportInside | null;
  /** failed for a passing reason: the engine reads the file again by itself, so it is not a final failure yet */
  retrying?: boolean;
}

/** cg223: the tray's line for a project that is not on screen */
export function backgroundText(b: { memory: string; settled: number; total: number; waitingFor?: { project: string; files: number } }): string {
  if (b.waitingFor) return `Waiting for ${b.waitingFor.project} to finish · ${plural(b.waitingFor.files, "file")}`;
  return `Adding to ${b.memory} · ${b.settled.toLocaleString()} of ${b.total.toLocaleString()}`;
}

/** cg291: what the tray says of a file that read like an agenda, and its one button. */
export const CALL_REFUSED_LINE = "This looks like an agenda or a schedule (its speakers are times of day), so it was not read as a call.";
export const IMPORT_ANYWAY_LABEL = "It is a call: import it anyway";
export const IMPORTED_ANYWAY_LINE = "Imported as a call, at your word.";

/** PURE. Was this row refused as a call (an agenda), so the person may say it is one? */
export function callRefused(it: Pick<ImportItem, "result">): boolean {
  return it.result?.call_refused === true;
}

/** PURE. "Read, except: ..." for a file that was added although a part of it could not be read. */
export function notReadText(it: Pick<ImportItem, "result">): string | null {
  const w = it.result?.warnings ?? [];
  return it.result?.extracted && w.length ? `Added, but not all of it was read: ${w.join("; ")}.` : null;
}

/** cg189: finished rows evicted from the queue, remembered so a project's "N of M" stays true */
interface Gone { settled: number; added: number; failed: number }
const KEY = (m: string | null | undefined) => m ?? "";

export type Outcome =
  | { kind: "queued" | "reading" }
  | { kind: "extracting"; chunks: number | null; state: "queued" | "running" }
  | { kind: "indexed"; chunks: number | null; findings: number | null; autoAccepted: number | null; sameAs?: string }
  | { kind: "skipped"; chunks: number | null; reason: string }
  | { kind: "unchanged" }
  | { kind: "not-added"; reason: string };

/** PURE. What one row says — the four endings the brief names, never softer than the truth:
 * `extracted: false` means NOTHING was kept, and is never rendered as a partial success. */
export function outcomeOf(item: Pick<ImportItem, "status" | "result" | "error"> & { extraction?: ImportItem["extraction"]; retrying?: boolean }): Outcome {
  if (item.status === "queued" || item.status === "reading") return { kind: item.status };
  const r = item.result;
  if (item.status === "failed" && (item.error || !r)) {
    return { kind: "not-added", reason: item.retrying ? `Will be tried again automatically: ${item.error || "not added"}` : item.error || "not added" };
  }
  if (!r) return { kind: "not-added", reason: "the engine returned nothing" };
  if (!r.extracted) {
    return { kind: "not-added", reason: r.install ? `${r.reason ?? "unsupported"} — install the optional extractor` : r.reason || "not added" };
  }
  if (r.unchanged) return { kind: "unchanged" };
  const chunks = typeof r.chunks_indexed === "number" ? r.chunks_indexed : null;
  // Background extraction: the ingest answered at once; the job's live state decides the row.
  if (r.extraction) {
    const x = item.extraction ?? { state: (r.extraction.status as ExtractionDoc["state"]) ?? "queued", reason: r.extraction.reason ?? null };
    if (x.state === "queued" || x.state === "running") return { kind: "extracting", chunks, state: x.state };
    if (x.state === "skipped" || x.state === "failed") return { kind: "skipped", chunks, reason: x.reason || (x.state === "failed" ? "extraction failed" : "extraction was skipped") };
    const same = r.same_content_as ? { sameAs: r.same_content_as } : {};
    if (x.state === "none") return { kind: "indexed", chunks, findings: null, autoAccepted: null, ...same };
    return { kind: "indexed", chunks, findings: typeof x.proposals === "number" ? x.proposals : null, autoAccepted: typeof x.auto_accepted === "number" ? x.auto_accepted : null, ...same };
  }
  if (r.spotted && r.spotted.ran === false) return { kind: "skipped", chunks, reason: r.spotted.reason || "no reason given" };
  return {
    kind: "indexed",
    chunks,
    findings: typeof r.spotted?.proposals === "number" ? r.spotted.proposals : null,
    autoAccepted: typeof r.spotted?.auto_accepted === "number" ? r.spotted.auto_accepted : null,
    ...(r.same_content_as ? { sameAs: r.same_content_as } : {}),
  };
}

export function outcomeText(o: Outcome): string {
  switch (o.kind) {
    case "queued":
      return "Queued";
    case "reading":
      return "Reading…";
    case "extracting":
      return `${o.chunks != null ? plural(o.chunks, "passage") + " indexed · " : ""}${o.state === "running" ? "finding items…" : "waiting to extract"}`;
    case "unchanged":
      return "Already in this project";
    case "not-added":
      return o.reason;
    case "skipped":
      return `${o.chunks != null ? plural(o.chunks, "passage") + " indexed · " : ""}extraction skipped: ${o.reason}`;
    case "indexed": {
      const bits: string[] = [];
      if (o.chunks != null) bits.push(`${plural(o.chunks, "passage")} indexed`);
      if (o.findings != null) bits.push(o.findings ? plural(o.findings, "finding") : "no findings");
      if (o.autoAccepted) bits.push(`${o.autoAccepted} accepted automatically`);
      if (o.sameAs) bits.push(`same content as ${o.sameAs}`);
      return bits.join(" · ") || "Indexed";
    }
  }
}

/** Reasons a file can never import, however often it is tried (the same bytes fail the same way). A
 * code that is not listed — a busy engine, a missing extractor the person can install, an unknown
 * code — keeps its Retry. */
const NEVER_IMPORTS = new Set([
  "unsupported_type", "no_text", "too_large", "empty_file", "encrypted", "damaged", "unreadable_content",
  "archive_limit", "unsafe_path", "is_directory", "not_found", "hidden_path", "outside_ingest_roots",
]);

/** PURE. Whether pressing Retry on this row could ever help. */
export function canRetry(it: Pick<ImportItem, "status" | "engineId" | "reasonCode">): boolean {
  return it.status === "failed" && it.engineId != null && !(it.reasonCode && NEVER_IMPORTS.has(it.reasonCode));
}

/** PURE (cg29). An engine import-queue row -> the tray row's fields, in the shapes `outcomeOf`
 * already reads: a file still waiting or being read stays "queued"/"reading"; one in the memory is
 * "done" with an ingest result whose `extraction` is the job's live state; "failed" carries the
 * engine's real reason. */
export function fromEngineItem(x: EngineImportItem): Pick<ImportItem, "status" | "result" | "error" | "extraction" | "reasonCode" | "inside" | "retrying"> {
  return { ...engineFields(x), retrying: x.state === "failed" && x.retrying === true };
}

function engineFields(x: EngineImportItem): Pick<ImportItem, "status" | "result" | "error" | "extraction" | "reasonCode" | "inside"> {
  const inside = x.inside ?? null;
  if (x.state === "queued" || x.state === "reading") return { status: x.state, result: null, error: null, extraction: null, reasonCode: null, inside };
  if (x.state === "failed") {
    const result: IngestResult = { extracted: false, reason: x.reason ?? "not added", ...(x.install ? { install: true } : {}), ...(x.doc_id ? { doc_id: x.doc_id } : {}), ...(x.call_refused ? { call_refused: true } : {}) };
    return { status: "failed", result, error: x.reason || "not added", extraction: null, reasonCode: x.reason_code ?? null, inside };
  }
  const result: IngestResult = { extracted: true, doc_id: x.doc_id ?? undefined, ...(x.call_refused ? { call_refused: true } : {}), ...(x.state === "unchanged" ? { unchanged: true } : {}), ...(x.same_content_as ? { same_content_as: x.same_content_as } : {}), ...(x.warnings?.length ? { warnings: x.warnings } : {}), ...(typeof x.chunks === "number" ? { chunks_indexed: x.chunks } : {}) };
  const ex = x.extraction;
  if (!ex || ex.state === "off") return { status: "done", result, error: null, extraction: null, reasonCode: null, inside };
  const state = (x.state === "extracting" ? "running" : ex.state) as ExtractionDoc["state"];
  result.extraction = { status: state, reason: ex.reason };
  return {
    status: "done",
    result,
    error: null,
    extraction: { state, reason: ex.reason, proposals: ex.proposals ?? undefined, auto_accepted: ex.auto_accepted ?? undefined },
    reasonCode: null,
    inside,
  };
}

const fmt = (v: number) => v.toLocaleString("en-US");

/** PURE (cg194). The line under a container's name: while it is read, how far; when it is done, how
 * it ended. Null for a row that is not a container (or has not started on its files yet). */
export function insideText(it: Pick<ImportItem, "name" | "status" | "inside">): string | null {
  const x = it.inside;
  if (!x || !x.total) return null;
  if (!x.finished) {
    const what = /\.zip$/i.test(it.name) ? "the zip" : "the file";
    const base = `Reading ${what} · ${fmt(x.done)} of ${fmt(x.total)} ${x.total === 1 ? "file" : "files"} inside`;
    // cg259: a zip inside the zip: its own files, as they are read (the total above has grown by them)
    return x.inner && x.inner.total ? `${base} · inside ${x.inner.name}: ${fmt(x.inner.done)} of ${fmt(x.inner.total)}` : base;
  }
  const parts: string[] = [];
  if (x.imported) parts.push(`${fmt(x.imported)} added`);
  if (x.unchanged) parts.push(`${fmt(x.unchanged)} already there`);
  if (x.not_added) parts.push(`${fmt(x.not_added)} not opened`);
  return `${fmt(x.total)} ${x.total === 1 ? "file" : "files"} inside: ${parts.join(", ") || "none added"}`;
}

/** PURE (cg194). 0..1 for a container's own thin progress line (null: no line). */
export function insideFraction(it: Pick<ImportItem, "status" | "inside">): number | null {
  const x = it.inside;
  if (!x || !x.total || x.finished || it.status === "done" || it.status === "failed") return null;
  return Math.min(1, x.done / x.total);
}

const REASON_WORDS: Record<string, string> = {
  unsupported_type: "a kind of file CanonGraph cannot read yet",
  encrypted: "password-protected",
  damaged: "damaged inside the zip",
  unsafe_path: "its path inside the zip is not safe to open",
  archive_limit: "over the limits for what one zip may hold",
  no_text: "no text could be read from it",
  empty_file: "empty",
  unreadable_content: "it could not be read",
};

/** PURE (cg194). One not-opened file, in plain words. */
export function notOpenedText(f: { name: string; reason: string | null; reason_code?: string | null }): string {
  const why = (f.reason_code && REASON_WORDS[f.reason_code]) || f.reason || "not opened";
  return `${f.name}: ${why}`;
}

/** PURE (cg194). Documents that have landed so far, from loose files and from inside zips and other container files:
 * a container counts what it has added as it goes, so the number moves while one zip is read. */
export function documentsAdded(rows: Pick<ImportItem, "status" | "result" | "inside">[]): number {
  let total = 0;
  for (const it of rows) {
    const x = it.inside;
    // cg200: while read, the engine's own count of NEW documents (`done - not_added` also counted
    // the files already there, which the finished count and a loose file never do)
    if (x && x.total) total += x.finished ? (x.imported ?? 0) : (x.added ?? Math.max(0, x.done - x.not_added));
    else if (it.status === "done" && !it.result?.unchanged) total += 1;
  }
  return total;
}

/** PURE (cg29). The tray header's two stages, from the engine's counts (null: no engine queue). */
export function stageText(s: ImportSnapshot["stages"] | null, added = 0): string | null {
  if (!s) return null;
  // cg194: files still being read inside a zip are documents in the memory already
  const parts = [`Searchable ${s.searchable.done}/${s.searchable.total}${added > s.searchable.done ? ` (${fmt(added)} documents in)` : ""}`];
  if (s.extracted.total) parts.push(`extracted ${s.extracted.done}/${s.extracted.total}`);
  return parts.join(" · ");
}

/** PURE. The one plain line when some of the files about to be read are not on this Mac yet (so
 * reading each one makes the cloud provider download it), or null. Only files in `files` count. */
export function cloudLine(files: string[], cloudOnly: string[] | undefined): string | null {
  if (!cloudOnly?.length) return null;
  const mine = new Set(files);
  return cloudText(cloudOnly.filter((p) => mine.has(p)).length, files.length);
}

/** PURE. The line for `n` of `total` files still in the cloud (null when none are). */
export function cloudText(n: number, total: number): string | null {
  if (!n) return null;
  return total === 1
    ? "1 of 1 file is still in the cloud and will be downloaded when it is read"
    : `${n.toLocaleString("en-US")} of ${total.toLocaleString("en-US")} files are still in the cloud and will be downloaded as they are read`;
}

export interface ExpansionNote {
  filesAdded: number;
  foldersWalked: number;
  hiddenSkipped: number;
  symlinksSkipped: number;
  unreadable: number;
  capped: string[];
}

/** PURE. A note is worth showing only when a folder was involved or something was left out. */
export function expansionNote(x: Expansion): ExpansionNote | null {
  const informative = !!(x.folders_walked || x.hidden_skipped || x.symlinks_skipped || x.unreadable || x.hit_file_cap || x.hit_depth_cap || x.hit_entry_cap);
  if (!informative) return null;
  const capped: string[] = [];
  if (x.hit_file_cap) {
    const over = x.files_over_cap ?? 0;
    const taken = x.files?.length ?? 0;
    capped.push(over > 0
      ? `Found ${(taken + over).toLocaleString()} files, importing ${taken.toLocaleString()}; ${over.toLocaleString()} were left out of this drop. Use Add a folder to import the rest.`
      : "Stopped at the file limit for one drop.");
  }
  if (x.hit_entry_cap) capped.push("That folder was too large to scan all of.");
  if (x.hit_depth_cap) capped.push("Folders nested deeper than the scan limit were not opened.");
  return {
    filesAdded: x.files?.length ?? 0,
    foldersWalked: x.folders_walked || 0,
    hiddenSkipped: x.hidden_skipped || 0,
    symlinksSkipped: x.symlinks_skipped || 0,
    unreadable: x.unreadable || 0,
    capped,
  };
}

/** Did the drop land on the Import button (`[data-drop="import"]`)? Tauri reports the position in
 * PHYSICAL pixels; the DOM works in CSS pixels. */
export function droppedOnImport(payload: unknown, doc: Document | null = typeof document !== "undefined" ? document : null): boolean {
  const pos = payload && typeof payload === "object" ? (payload as { position?: { x?: number; y?: number } }).position : null;
  if (!doc || !pos || typeof pos.x !== "number" || typeof pos.y !== "number") return false;
  const el = doc.querySelector('[data-drop="import"]');
  if (!el) return false;
  const dpr = (typeof window !== "undefined" && window.devicePixelRatio) || 1;
  const r = el.getBoundingClientRect();
  const x = pos.x / dpr;
  const y = pos.y / dpr;
  return x >= r.left && x <= r.right && y >= r.top && y <= r.bottom;
}

/** PURE. Tolerant path extraction from a Tauri drag-drop payload (doc-vs-reality drift guard):
 * plain paths, `file://` URLs (percent-decoded), URL lists and `{path|url|uri}` entries
 * (lib/dropPaths.ts). */
export function extractDropPaths(payload: unknown): string[] {
  return parseDropPaths(payload);
}

export type DropKind = "hover" | "leave" | "drop" | "drop-empty";

export function classifyDrop(payload: unknown): DropKind {
  const type = payload && typeof payload === "object" && typeof (payload as { type?: unknown }).type === "string"
    ? (payload as { type: string }).type
    : null;
  if (type === "leave" || type === "cancel" || type === "cancelled") return "leave";
  const paths = extractDropPaths(payload);
  if (type === "drop" || (type === null && paths.length)) return paths.length ? "drop" : "drop-empty";
  return "hover";
}

export const EMPTY_DROP_TEXT =
  "That drop carried no file CanonGraph can open (an Outlook attachment or a file still in the cloud is only a promise until it is saved). Save it to a folder, or use Choose files.";
export const STAGE_MAX_BYTES = 150 * 1024 * 1024;

/** PURE. Bytes -> base64 without building one giant string of char codes. */
export function bytesToBase64(bytes: Uint8Array): string {
  let bin = "";
  const CH = 0x8000;
  for (let i = 0; i < bytes.length; i += CH) bin += String.fromCharCode(...bytes.subarray(i, i + CH));
  return btoa(bin);
}

const MAX_CONCURRENCY = 4;
/** cg147: paths per `POST /imports` (the engine accepts 5,000 and holds its queue lock per request) */
export const ENQUEUE_CHUNK = 500;
/** cg147: a drop of at least this many files shows the summary (and its "takes a while" line) first */
export const LARGE_DROP = 1000;
const MAX_FINISHED = 100;

export class ImporterStore {
  queue = $state<ImportItem[]>([]);
  dragging = $state(false);
  dropError = $state<string | null>(null);
  note = $state<ExpansionNote | null>(null);
  /** per project: how many of the files in the import running now are still in the cloud, of how many */
  private cloudCounts = $state<Record<string, { n: number; total: number }>>({});
  /** the one line about files still in the cloud, for the project on screen, while its import runs */
  get cloudNote(): string | null {
    const c = this.cloudCounts[KEY(this.activeMemory())];
    return c ? cloudText(c.n, c.total) : null;
  }
  choosing = $state(false);
  trayOpen = $state(false);
  /** cg70: folders imported together, so the tray can show one progress line per folder */
  folders = $state<{ path: string; display: string }[]>([]);
  /** the finished imports' summaries, one per project, kept until the person dismisses them */
  summaries = $state<Record<string, ImportSummary>>({});
  /** an import run being tallied, per project: rows are counted as they settle, before the tray drops old ones */
  private runs = new Map<string, RunTally>();
  private active = 0;
  private refreshTimer: ReturnType<typeof setTimeout> | null = null;
  /** cg29: the engine's two-stage progress and the background-extraction pause, while it has a queue */
  stages = $state<ImportSnapshot["stages"] | null>(null);
  extractionPaused = $state(false);
  pausing = $state(false);
  /** "queue": the engine reads the files (its own durable queue); "legacy": one POST per file */
  private mode: "queue" | "legacy" | null = null;
  private pollTimer: ReturnType<typeof setTimeout> | null = null;

  /** cg189: the project on screen (the page's own record of it) */
  activeMemory: () => string | null = () => memoryStore.active ?? null;
  private gone: Record<string, Gone> = {};
  /** cg223: projects whose reading waits behind another project (the engine says so in its status) */
  private waiting = $state<Record<string, { project: string; files: number } | null>>({});

  /** cg189: does this row belong to the project on screen? (an unbound row always does) */
  isCurrent(it: Pick<ImportItem, "memory">): boolean {
    return it.memory == null || it.memory === this.activeMemory();
  }

  /** cg189: the rows of the project on screen — what the tray, the rail and the first-import
   * overlay count */
  get current(): ImportItem[] {
    return this.queue.filter((it) => this.isCurrent(it));
  }

  /** cg189: projects other than the one on screen that are still being added to */
  get background(): { memory: string; settled: number; total: number; waitingFor?: { project: string; files: number } }[] {
    const by = new Map<string, { settled: number; total: number; open: boolean }>();
    for (const it of this.queue) {
      if (this.isCurrent(it)) continue;
      const k = it.memory as string;
      const e = by.get(k) ?? { settled: this.gone[k]?.settled ?? 0, total: this.gone[k]?.settled ?? 0, open: false };
      e.total++;
      if (it.status === "done" || it.status === "failed") e.settled++;
      else e.open = true;
      by.set(k, e);
    }
    return [...by].filter(([, e]) => e.open).map(([memory, e]) => {
      const w = this.waiting[memory];
      return w ? { memory, settled: e.settled, total: e.total, waitingFor: w } : { memory, settled: e.settled, total: e.total };
    });
  }

  /** cg151: an import is still going IN THE PROJECT ON SCREEN — a file waiting or being read, or its background reading running */
  get importing(): boolean {
    return this.current.some((i) => i.status === "queued" || i.status === "reading" || outcomeOf(i).kind === "extracting");
  }

  /** an import is going in any project (the quiet-refresh probe and the finished event) */
  get importingAny(): boolean {
    return this.queue.some((i) => i.status === "queued" || i.status === "reading" || outcomeOf(i).kind === "extracting");
  }

  /** The summary of the last finished import in the project on screen, or null. */
  get summary(): ImportSummary | null {
    return this.summaries[KEY(this.activeMemory())] ?? null;
  }

  dismissSummary() {
    const k = KEY(this.activeMemory());
    this.runs.delete(k);
    if (!(k in this.summaries)) return;
    const { [k]: _gone, ...rest } = this.summaries;
    this.summaries = rest;
  }

  private forget(k: string) {
    if (k in this.summaries) {
      const { [k]: _gone, ...rest } = this.summaries;
      this.summaries = rest;
    }
    if (k in this.cloudCounts) {
      const { [k]: _c, ...more } = this.cloudCounts;
      this.cloudCounts = more;
    }
  }

  private retryingIn(k: string, run: RunTally): number {
    return this.queue.filter((it) => KEY(it.memory) === k && it.retrying && run.members.has(it.id)).length;
  }

  /** A run starts with the first file added while none is open. Files added while one is open join it
   * (the time runs from the first drop). "new" after a finished run replaces its summary; "reopen" (Retry)
   * keeps the finished run's tally and takes the retried files out of it. */
  private startRun(memory: string | null, mode: "new" | "reopen" = "new"): RunTally {
    const k = KEY(memory);
    const old = this.runs.get(k);
    if (old && (mode === "reopen" || !old.closed || this.retryingIn(k, old) > 0)) {
      old.closed = false;
      return old;
    }
    const run = newRun(Date.now());
    this.runs.set(k, run);
    this.forget(k);
    return run;
  }

  /** Count every settled row once. Called before rows can be dropped from the queue. */
  private absorb(rows: ImportItem[] = this.queue) {
    for (const it of rows) {
      const run = this.runs.get(KEY(it.memory));
      if (run) absorbRow(run, it);
    }
  }

  /** A run is over when none of its rows is waiting or being read: publish its summary. Files the
   * engine will retry by itself are said so, followed until they settle, and the summary is updated then. */
  private finishRuns() {
    this.absorb();
    for (const [k, run] of this.runs) {
      if (this.queue.some((it) => KEY(it.memory) === k && (it.status === "queued" || it.status === "reading"))) continue;
      const retrying = this.retryingIn(k, run);
      const wasClosed = run.closed;
      run.closed = true;
      if (retrying === 0 && k in this.cloudCounts) {
        const { [k]: _c, ...more } = this.cloudCounts;
        this.cloudCounts = more;          // nothing is left to download as it is read
      }
      if (!run.files && !retrying) {
        this.runs.delete(k);
        continue;
      }
      const sig = `${run.files}/${retrying}`;
      if (wasClosed && run.sig === sig) continue;
      run.sig = sig;
      this.summaries = { ...this.summaries, [k]: summarise(run, Date.now(), retrying) };
    }
  }

  private trim(q: ImportItem[]): ImportItem[] {
    this.absorb(q);
    const out = trimFinished(q, MAX_FINISHED, (it) => !this.isCurrent(it) || !!it.retrying);
    if (out.length === q.length) return out;
    const kept = new Set(out.map((i) => i.id));
    for (const it of q) {
      if (kept.has(it.id) || it.memory == null) continue;
      const g = (this.gone[it.memory] ??= { settled: 0, added: 0, failed: 0 });
      g.settled++;
      if (it.status === "failed") g.failed++;
      else if (!it.result?.unchanged) g.added++;
    }
    return out;
  }

  /** cg189: a project other than the one on screen whose rows have all settled: say so once, forget its rows */
  private settleBackground() {
    const open = new Set(this.background.map((b) => b.memory));
    const names = new Set(this.queue.filter((it) => !this.isCurrent(it)).map((it) => it.memory as string));
    for (const name of names) {
      if (open.has(name)) continue;
      const rows = this.queue.filter((it) => it.memory === name);
      const g = this.gone[name] ?? { settled: 0, added: 0, failed: 0 };
      const added = g.added + rows.filter((it) => it.status === "done" && !it.result?.unchanged).length;
      const failed = g.failed + rows.filter((it) => it.status === "failed").length;
      this.queue = this.queue.filter((it) => it.memory !== name);
      delete this.gone[name];
      if (added) ui.toast("ok", `${added === 1 ? "1 document was" : `${added.toLocaleString()} documents were`} added to ${name}`, failed ? `${plural(failed, "file")} could not be added.` : undefined);
      else if (failed) ui.toast("warn", `Nothing new was added to ${name}`, `${plural(failed, "file")} could not be added.`);
    }
  }

  private wasImporting = false;
  /** Tell the app, once, when an import has just finished: stores that slowed their refetching
   * while it ran refresh one last time. */
  private noteImportState() {
    const now = this.importingAny;
    const was = this.wasImporting;
    this.wasImporting = now;
    if (was && !now) {
      flushQuiet();
      bus.emit(EVENTS.IMPORT_FINISHED);
    }
  }

  /** cg194: documents that have landed so far in the project on screen (loose files and files inside zips) */
  get documentsAdded(): number {
    return documentsAdded(this.current);
  }

  get running(): number {
    return this.current.filter((i) => i.status === "queued" || i.status === "reading").length;
  }

  /** rows whose text is indexed but whose background extraction has not finished */
  get extracting(): number {
    return this.current.filter((i) => outcomeOf(i).kind === "extracting").length;
  }

  private watchTimer: ReturnType<typeof setTimeout> | null = null;

  /** Poll /extraction/status while any row is still extracting; publish when a job finishes. */
  private watchExtraction() {
    if (this.watchTimer) return;
    const tick = async () => {
      this.watchTimer = null;
      const pending = this.current.filter((i) => outcomeOf(i).kind === "extracting" && i.result?.doc_id);
      if (!pending.length) return;
      try {
        const st = await api.extractionStatus();
        const byDoc = new Map((st?.documents ?? []).map((d) => [d.doc_id, d]));
        let finished = false;
        this.queue = this.queue.map((it) => {
          const d = it.result?.doc_id && this.isCurrent(it) ? byDoc.get(it.result.doc_id) : undefined;
          if (!d || !it.result?.extraction) return it;
          const was = it.extraction?.state ?? it.result.extraction.status;
          if (was !== d.state && (d.state === "done" || d.state === "failed" || d.state === "skipped")) finished = true;
          return { ...it, extraction: { state: d.state, reason: d.reason, proposals: d.proposals, auto_accepted: d.auto_accepted } };
        });
        if (finished) {
          for (const it of this.current) {
            if (it.extraction?.state === "done" && it.result?.doc_id && it.consistency === undefined) void this.checkConsistency(it.id, it.result.doc_id);
          }
          bus.emit(EVENTS.DOCUMENTS_CHANGED);
          bus.emit(EVENTS.PROPOSALS_CHANGED);
          bus.emit(EVENTS.GRAPH_CHANGED);
        }
      } catch {
        /* an engine without the route: the rows keep their ingest-time state */
      }
      this.noteImportState();
      if (this.queue.some((i) => outcomeOf(i).kind === "extracting")) this.watchTimer = pollTimeout(tick, 1200);
    };
    this.watchTimer = pollTimeout(tick, 800);
  }

  /** 2.3: "X disagrees with N things you know" on the tray row (an older engine: nothing) */
  private async checkConsistency(id: string, docId: string) {
    this.update(id, { consistency: null });
    if (!conflictsShown()) return; // Conflicts is switched off: nothing is asked and nothing shown
    try {
      const c = await conflictsApi.consistency(docId);
      this.update(id, { consistency: c.disagrees || c.changes ? { disagrees: c.disagrees, changes: c.changes, summary: c.summary } : null });
    } catch {
      /* no conflicts route */
    }
  }

  get finished(): ImportItem[] {
    return this.current.filter((i) => i.status === "done" || i.status === "failed");
  }

  get progress(): { done: number; total: number } {
    return { done: this.finished.length, total: this.current.length };
  }

  handleDragPayload(payload: unknown, canImport: boolean) {
    const kind = classifyDrop(payload);
    if (kind === "leave") {
      this.dragging = false;
      return;
    }
    if (kind === "hover") {
      this.dragging = true;
      return;
    }
    this.dragging = false;
    if (!canImport) return;
    if (kind === "drop-empty") {
      this.dropError = EMPTY_DROP_TEXT;
      // an Outlook attachment or a cloud placeholder carries no path — the browser layer may still
      // hold the bytes (App.svelte hands them to stageFiles when it does)
      this.lastEmptyDropAt = Date.now();
      this.lastEmptyDropMemory = this.activeMemory();
      return;
    }
    const paths = extractDropPaths(payload);
    this.dropMemory = this.activeMemory();
    // cg155: on the Calls screen a dropped recording asks where it goes ("Decide later" first);
    // anything else in the same drop is imported as usual
    if (this.onRecordingDrop && ui.route.screen === "calls") {
      const recs = paths.filter(isRecordingName);
      if (recs.length) {
        this.onRecordingDrop(recs);
        const rest = paths.filter((p) => !isRecordingName(p));
        if (!rest.length) return;
        void this.expandAndEnqueue(rest, this.dropMemory);
        return;
      }
    }
    // cg70: on the Templates tab a drop is a template, not a document
    if (this.onTemplateDrop && ui.route.screen === "templates") {
      this.onTemplateDrop(paths);
      return;
    }
    // 2.3: a drop ON the Import button means "import these folders" — summary first
    if (droppedOnImport(payload) && this.onFolderDrop) {
      this.onFolderDrop(paths);
      return;
    }
    void this.expandAndEnqueue(paths, this.dropMemory);
  }

  /** cg189: the project on screen at the moment of the last drop */
  private dropMemory: string | null = null;

  /** when the last native drop arrived with nothing we could read (see stageFiles) */
  lastEmptyDropAt = 0;
  /** cg189: the project on screen when that drop arrived (the staged bytes belong to it) */
  lastEmptyDropMemory: string | null = null;

  /** cg48: files the page holds as BYTES (HTML5 `dataTransfer.files` of a promised drop): saved by
   * Rust into the import area, then imported like any other path. Returns how many were staged. */
  async stageFiles(files: File[], stage: (name: string, b64: string) => Promise<string> = shell.stageImport, memory: string | null = this.lastEmptyDropMemory ?? this.activeMemory()): Promise<number> {
    const paths: string[] = [];
    let failed = 0;
    for (const f of files) {
      if (!f.name || f.size === 0) continue;
      if (f.size > STAGE_MAX_BYTES) {
        failed++;
        this.dropError = `${f.name} is larger than a drop can carry in (${Math.round(STAGE_MAX_BYTES / 1048576)} MB). Save it to a folder and use Choose files.`;
        continue;
      }
      try {
        paths.push(await stage(f.name, bytesToBase64(new Uint8Array(await f.arrayBuffer()))));
      } catch (e) {
        failed++;
        this.dropError = `CanonGraph could not take in ${f.name} — ${errorMessage(e)}`;
      }
    }
    if (paths.length) {
      if (!failed) this.dropError = null;
      for (const p of paths) this.stagedPaths.add(p);
      this.enqueue(paths, memory);
    }
    return paths.length;
  }

  /** cg48 fix round (M11): the staged copies of promised drops still on disk (plaintext outside
   * the memory). Each is removed as soon as its import is done — the engine then holds the bytes
   * in the memory's vault; a failed one stays for a retry and is swept by Rust within a day. */
  stagedPaths = new Set<string>();
  unstage: (path: string) => Promise<unknown> = (path) => shell.unstageImport(path);

  releaseStaged() {
    if (!this.stagedPaths.size) return;
    for (const it of this.queue) {
      if (it.status !== "done" || !this.stagedPaths.has(it.path)) continue;
      this.stagedPaths.delete(it.path);
      void Promise.resolve()
        .then(() => this.unstage(it.path))
        .catch(() => {
          /* best effort: Rust sweeps staged copies older than a day; a redaction scrubs them */
        });
    }
  }

  /** set by the templates store (avoids an import cycle): a drop while the Templates tab is open */
  onTemplateDrop: ((paths: string[]) => void) | null = null;
  /** cg155: set by the Calls screen while it is open — recordings dropped there */
  onRecordingDrop: ((paths: string[]) => void) | null = null;

  /** set by the folder-import store (avoids an import cycle) */
  onFolderDrop: ((paths: string[], memory?: string | null) => void) | null = null;

  async expandAndEnqueue(paths: string[], memory: string | null = this.activeMemory()) {
    try {
      const x = await shell.expandPaths(paths);
      // cg147: a LARGE drop is never started silently: it goes to the summary dialog, which says
      // how many files there are, that it will take a while, and what (if anything) is left out.
      if (this.onFolderDrop && !x.cancelled && ((x.files?.length ?? 0) >= LARGE_DROP || x.hit_file_cap)) {
        this.onFolderDrop(paths, memory); // cg190: the project of the drop, not the one on screen after the walk
        return;
      }
      this.apply(x, memory);
    } catch (e) {
      this.note = null;
      this.dropError = `CanonGraph could not read that folder — ${errorMessage(e)}`;
    }
  }

  async chooseFiles() {
    if (this.choosing) return;
    this.choosing = true;
    this.dropError = null;
    const memory = this.activeMemory();
    try {
      this.apply(await shell.pickFiles(), memory);
    } catch (e) {
      this.note = null;
      this.dropError = `The file chooser could not be opened — ${errorMessage(e)}`;
    } finally {
      this.choosing = false;
    }
  }

  apply(x: Expansion | null | undefined, memory: string | null = this.activeMemory()) {
    if (!x || x.cancelled) return;
    this.dropError = null;
    this.note = expansionNote(x);
    // 2.3: a `.canongraph` file is a whole memory, not a document — it goes to Import (Settings →
    // Memories), where it is inspected before anything is created.
    const { archives, documents } = splitArchives(x.files ?? []);
    if (archives.length) {
      ui.go("settings", "memories");
      void portableStore.inspect(archives[0]);
    }
    if (documents.length) this.enqueue(documents, memory, x.cloud_only_files);
  }

  /** `memory` (cg189): the project the files were dropped into; defaults to the one on screen NOW */
  enqueue(paths: string[], memory: string | null = this.activeMemory(), cloudOnly?: string[]) {
    let added = false;
    const fresh: string[] = [];
    const freshPaths: string[] = [];
    const next = this.queue.slice();
    for (const raw of paths) {
      const path = raw == null ? "" : String(raw);
      if (!path) continue;
      if (next.some((it) => it.path === path && (it.memory ?? null) === memory && (it.status === "queued" || it.status === "reading"))) continue;
      const id = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
      fresh.push(id);
      freshPaths.push(path);
      next.push({ id, path, name: baseName(path), status: "queued", result: null, error: null, startedAt: null, finishedAt: null, memory });
      added = true;
    }
    if (!added) return;
    usageEvent("import_started");
    const run = this.startRun(memory);
    for (const id of fresh) run.members.add(id);
    // how many of the files in this import are still in the cloud: drops while it runs add up
    const k = KEY(memory);
    const cloud = cloudOnly?.length ? new Set(cloudOnly) : null;
    const was = this.cloudCounts[k] ?? { n: 0, total: 0 };
    this.cloudCounts = { ...this.cloudCounts, [k]: { n: was.n + (cloud ? freshPaths.filter((p) => cloud.has(p)).length : 0), total: was.total + freshPaths.length } };
    this.queue = this.trim(next);
    this.trayOpen = true;
    this.celebrated = false;
    this.pump();
  }

  private pump() {
    if (this.mode !== "legacy") {
      void this.pumpQueue();
      return;
    }
    while (this.active < MAX_CONCURRENCY) {
      const item = this.queue.find((it) => it.status === "queued");
      if (!item) break;
      this.update(item.id, { status: "reading", startedAt: Date.now() });
      this.active++;
      void this.run(item.id, item.path, item.memory ?? null);
    }
  }

  /** cg29: hand every not-yet-sent row to the engine's queue in one request, then poll it. An
   * engine without the queue (404) falls back to one POST per file. */
  private sending = false;
  /** s2: a pass is running (it loops until nothing unsent is left) / a row was added while it ran */
  private pumping = false;
  private sendAgain = false;
  private async pumpQueue() {
    if (this.pumping) {
      this.sendAgain = true; // dropped while a batch is out: the running pass sends it when the batch finishes
      return;
    }
    this.pumping = true;
    try {
      for (;;) {
        this.sendAgain = false;
        await this.sendFresh();
        if (this.mode === "legacy" || !this.sendAgain) return;
      }
    } finally {
      this.pumping = false;
    }
  }

  private async sendFresh() {
    if (this.sending) return;
    const fresh = this.queue.filter((it) => it.status === "queued" && it.engineId == null);
    if (!fresh.length) {
      this.poll();
      return;
    }
    this.sending = true;
    try {
      // cg147: at most ENQUEUE_CHUNK paths a request. The engine takes 5,000 per request and holds
      // its job store for the whole batch; a data room of thousands goes in as several short ones,
      // each recorded on its rows as it lands (a failure fails only the rows not yet sent).
      // cg189: grouped by the project each row was dropped into; every request names it.
      const groups = new Map<string, ImportItem[]>();
      for (const it of fresh) {
        const k = KEY(it.memory);
        groups.set(k, [...(groups.get(k) ?? []), it]);
      }
      for (const [key, rows] of groups) {
        try {
          for (let at = 0; at < rows.length; at += ENQUEUE_CHUNK) {
            const part = rows.slice(at, at + ENQUEUE_CHUNK);
            const res = await api.importPaths(part.map((it) => it.path), key || null);
            this.mode = "queue";
            const ids = res?.ids ?? [];
            const byRow = new Map(part.map((it, i) => [it.id, ids[i]]));
            this.queue = this.queue.map((it) => (byRow.has(it.id) && it.engineId == null && it.status === "queued" ? { ...it, engineId: byRow.get(it.id) } : it));
            if (at + ENQUEUE_CHUNK < rows.length) this.poll();
          }
        } catch (e) {
          // cg190: a project that is gone fails ITS rows only; the other projects' rows still go
          if (!key || errorReason(e) !== "unknown_memory") throw e;
          const msg = refusalMessage("unknown_memory");
          for (const it of rows) {
            if (this.queue.find((q) => q.id === it.id)?.engineId == null) this.update(it.id, { status: "failed", error: msg, finishedAt: Date.now() });
          }
        }
      }
    } catch (e) {
      if (this.mode === null && parseCallError(e).status === 404 && errorReason(e) !== "unknown_memory") {
        this.mode = "legacy";
        this.sending = false;
        this.pump();
        return;
      }
      const msg = refusalMessage(errorReason(e)) || errorMessage(e);
      // only the rows the engine never got (an earlier chunk's rows are already in its queue)
      for (const it of fresh) {
        if (this.queue.find((q) => q.id === it.id)?.engineId == null) this.update(it.id, { status: "failed", error: msg, finishedAt: Date.now() });
      }
    } finally {
      this.sending = false;
    }
    this.finishRuns();
    this.poll();
    this.settleBackground();
  }

  /** Poll the engine's queue while any row is unsettled (waiting, reading or extracting). */
  private polling = false;
  private poll() {
    // s2: one chain only. `polling` is true from the tick's first line to its last, so a poll() asked for
    // while a status request is out (the engine can take a minute) does not start a second chain.
    if (this.pollTimer || this.polling) return;
    this.pollTimer = pollTimeout(this.tick, 400);
  }

  private tick = async () => {
    this.pollTimer = null;
    this.polling = true;
    try {
      await this.pollOnce();
    } finally {
      this.polling = false;
    }
  };

  private async pollOnce() {
    {
      // cg189: one question per project, to THAT project (import ids are numbered per project)
      const moving = (it: ImportItem) => it.engineId != null && (it.status === "queued" || it.status === "reading" || !!it.retrying || outcomeOf(it).kind === "extracting");
      const keys = new Set(this.queue.filter(moving).map((it) => KEY(it.memory)));
      const here = this.activeMemory();
      keys.add(KEY(here)); // the project on screen is always asked (its stages and pause flag)
      for (const key of keys) {
        let snap: ImportSnapshot | null = null;
        try {
          // the rows still moving (waiting, reading, extracting) — oldest first, bounded so the URL stays small
          const tracked = this.queue.filter((it) => moving(it) && KEY(it.memory) === key).map((it) => it.engineId as number);
          if (key !== KEY(here) && !tracked.length) continue;
          snap = await api.importStatus(tracked.length ? tracked.slice(0, 1500) : undefined, key || null);
        } catch (e) {
          // cg190: the project was deleted or renamed while its rows waited: they will never be
          // read into it — settle them as failed (never re-sent anywhere else) and stop asking
          if (key && errorReason(e) === "unknown_memory") {
            const msg = refusalMessage("unknown_memory");
            this.queue = this.queue.map((it) => {
              if (KEY(it.memory) !== key) return it;
              if (it.status === "queued" || it.status === "reading") return { ...it, status: "failed", error: msg, finishedAt: Date.now() };
              if (outcomeOf(it).kind === "extracting") return { ...it, extraction: { state: "skipped", reason: msg } };
              return it;
            });
          }
          /* otherwise the engine is restarting: keep the rows, try again */
        }
        if (snap) this.applySnapshot(snap, key || null);
      }
      this.finishRuns();
      this.settleBackground();
      this.noteImportState();
      const unsettled = this.queue.some((it) => it.engineId != null && (it.status === "queued" || it.status === "reading" || !!it.retrying || outcomeOf(it).kind === "extracting"));
      // s2: rows still waiting to be sent keep the poll only while a pass is sending them
      if (unsettled || (this.pumping && this.queue.some((it) => it.status === "queued" && it.engineId == null))) this.pollTimer = pollTimeout(this.tick, 1000);
    }
  }

  private applySnapshot(snap: ImportSnapshot, memory: string | null = null) {
    const onScreen = memory == null || memory === this.activeMemory();
    if (memory != null) this.waiting[memory] = onScreen ? null : snap.waiting_for ?? null;
    // the tray header's stages and the pause flag are the project on screen's
    if (onScreen) {
      this.stages = snap.stages ?? null;
      this.extractionPaused = !!snap.extraction?.paused;
    }
    const byId = new Map(snap.items.map((x) => [x.id, x]));
    let landed = false;
    let extracted = false;
    this.queue = this.queue.map((it) => {
      if (KEY(it.memory) !== KEY(memory)) return it;
      const x = it.engineId != null ? byId.get(it.engineId) : undefined;
      if (!x) return it;
      const next = fromEngineItem(x);
      const was = outcomeOf(it).kind;
      const row: ImportItem = { ...it, ...next, startedAt: it.startedAt ?? (next.status !== "queued" ? Date.now() : null), finishedAt: next.status === "done" || next.status === "failed" ? it.finishedAt ?? Date.now() : null };
      const now = outcomeOf(row).kind;
      if ((it.status === "queued" || it.status === "reading" || it.retrying) && row.status === "done" && !row.result?.unchanged) landed = true;
      if (was === "extracting" && now !== "extracting") extracted = true;
      return row;
    });
    this.releaseStaged();
    if (landed && onScreen) this.scheduleRefresh();
    if (extracted && onScreen) {
      for (const it of this.current) {
        if (it.extraction?.state === "done" && it.result?.doc_id && it.consistency === undefined) void this.checkConsistency(it.id, it.result.doc_id);
      }
      bus.emit(EVENTS.DOCUMENTS_CHANGED);
      bus.emit(EVENTS.PROPOSALS_CHANGED);
      bus.emit(EVENTS.GRAPH_CHANGED);
    }
    this.finishRuns();
    this.maybeCelebrate();
  }

  private maybeCelebrate() {
    const cur = this.current;
    if (cur.some((it) => it.status === "queued" || it.status === "reading")) return;
    const ok = cur.filter((it) => it.status === "done" && !it.result?.unchanged).length;
    if (ok && !this.celebrated) {
      this.celebrated = true;
      ui.celebrate(ok === 1 ? "Added 1 document" : `Added ${ok} documents`, "Searchable now — CanonGraph is reading them for people, companies and facts.", "check");
    }
  }

  /** cg29: pause / resume the engine's background extraction (the owner's control). */
  async setExtractionPaused(paused: boolean) {
    if (this.pausing) return;
    this.pausing = true;
    try {
      const r = await api.pauseExtraction(paused);
      this.extractionPaused = !!r?.paused;
      this.poll();
    } catch (e) {
      this.dropError = `Could not ${paused ? "pause" : "resume"} extraction — ${errorMessage(e)}`;
    } finally {
      this.pausing = false;
    }
  }

  /** cg291: the person's own word that a refused file IS a call. Only this click does it. */
  anyway = $state<Record<string, "busy" | "done" | { error: string }>>({});

  async importAnyway(it: ImportItem) {
    if (!callRefused(it) || this.anyway[it.id] === "busy") return;
    this.anyway = { ...this.anyway, [it.id]: "busy" };
    try {
      await callsApi.importAnyway(it.path, it.result?.doc_id ?? null, it.memory ?? null);
      this.anyway = { ...this.anyway, [it.id]: "done" };
      bus.emit(EVENTS.DOCUMENTS_CHANGED);
    } catch (e) {
      this.anyway = { ...this.anyway, [it.id]: { error: errorMessage(e) } };
    }
  }

  /** cg29: failed files back into the engine's queue. */
  async retryFailed() {
    const rows = this.current.filter(canRetry);
    if (!rows.length) return;
    try {
      const keys = new Set(rows.map((it) => KEY(it.memory)));
      for (const key of keys) {
        await api.retryImports(rows.filter((it) => KEY(it.memory) === key).map((it) => it.engineId as number), key || null);
      }
      for (const key of keys) this.startRun(key || null, "reopen");
      for (const it of rows) {
        const run = this.runs.get(KEY(it.memory));
        if (!run) continue;
        unabsorbRow(run, it.id);       // no longer a failure: it is being read again
        run.members.add(it.id);
      }
      const back = new Set(rows.map((it) => it.id));
      this.queue = this.queue.map((it) => (back.has(it.id) ? { ...it, status: "queued", error: null, result: null, finishedAt: null, retrying: false } : it));
      this.celebrated = false;
      this.poll();
    } catch (e) {
      this.dropError = `Could not retry — ${errorMessage(e)}`;
    }
  }

  get retryable(): number {
    return this.current.filter(canRetry).length;
  }

  private update(id: string, patch: Partial<ImportItem>) {
    this.queue = this.queue.map((it) => (it.id === id ? { ...it, ...patch } : it));
  }

  private async run(id: string, path: string, memory: string | null = null) {
    try {
      const result = await api.ingestFile(path, memory);
      this.update(id, { status: result?.extracted ? "done" : "failed", result, error: null, finishedAt: Date.now() });
      this.releaseStaged();
      if (result?.extracted && !result.unchanged) this.scheduleRefresh();
      if (result?.extraction) this.watchExtraction();
    } catch (e) {
      this.update(id, { status: "failed", error: refusalMessage(errorReason(e)) || errorMessage(e), finishedAt: Date.now() });
    } finally {
      this.active--;
      this.queue = this.trim(this.queue);
      this.finishRuns();
      this.pump();
      this.noteImportState();
      this.settleBackground();
      // the whole drop landed: a small moment (only for real batches, and only once)
      if (!this.active && !this.current.some((it) => it.status === "queued" || it.status === "reading")) {
        const ok = this.current.filter((it) => it.status === "done" && !it.result?.unchanged).length;
        if (ok && !this.celebrated) {
          this.celebrated = true;
          ui.celebrate(ok === 1 ? "Added 1 document" : `Added ${ok} documents`, "Searchable now — CanonGraph is reading them for people, companies and facts.", "check");
        }
      }
    }
  }
  private celebrated = false;

  /** Debounced: four imports landing together publish once, not four times. An ingest changes the
   * register, the review queue AND the graph (the spotter auto-accepts span-verified findings). */
  private scheduleRefresh() {
    if (this.refreshTimer) return;
    this.refreshTimer = setTimeout(() => {
      this.refreshTimer = null;
      bus.emit(EVENTS.DOCUMENTS_CHANGED);
      bus.emit(EVENTS.PROPOSALS_CHANGED);
      bus.emit(EVENTS.GRAPH_CHANGED);
    }, 300);
  }

  /** cg70: remember folders handed to the queue (one progress line each in the tray) */
  noteFolders(list: { path: string; display: string }[]) {
    const have = new Set(this.folders.map((f) => f.path));
    this.folders = [...this.folders, ...list.filter((f) => !have.has(f.path))];
  }

  clearFinished() {
    const keys = new Set(this.current.filter((it) => it.status === "done" || it.status === "failed").map((it) => KEY(it.memory)));
    this.queue = this.queue.filter((it) => !this.isCurrent(it) || it.status === "queued" || it.status === "reading");
    if (!this.current.length) {
      this.trayOpen = this.queue.length > 0;
      this.folders = [];
    }
    // cg29: the engine forgets its settled rows too (never one still queued or being read)
    if (this.mode === "queue") {
      for (const key of keys.size ? keys : [KEY(this.activeMemory())]) void api.clearImports(key || null).catch(() => undefined);
    }
  }

  /** A memory switch makes finished rows' results describe the old memory; in-flight files still land
   * (cg189: in the project they were dropped into). A project still being added to keeps its finished
   * rows, so its "N of M" and its closing notice stay true. */
  dropFinished() {
    const open = new Set(this.queue.filter((it) => it.status === "queued" || it.status === "reading").map((it) => KEY(it.memory)));
    this.queue = this.queue.filter((it) => it.status === "queued" || it.status === "reading" || open.has(KEY(it.memory)));
    for (const k of Object.keys(this.gone)) if (!open.has(k)) delete this.gone[k];
    this.note = null;
    if (!this.queue.length) this.trayOpen = false;
  }
}

export interface FolderProgress {
  path: string;
  display: string;
  total: number;
  done: number;
  failed: number;
}

/** PURE (cg70). One line per imported folder: how many of its files are settled. A file belongs to the
 * LONGEST folder that contains it (a folder picked inside another is counted once, by the inner one);
 * a file in none of them is left out. Folders with no files in the queue are not listed. */
export function folderProgress(queue: Pick<ImportItem, "path" | "status">[], folders: { path: string; display: string }[]): FolderProgress[] {
  const rows = new Map<string, FolderProgress>(folders.map((f) => [f.path, { path: f.path, display: f.display, total: 0, done: 0, failed: 0 }]));
  const byLen = [...folders].sort((a, b) => b.path.length - a.path.length);
  for (const it of queue) {
    const f = byLen.find((x) => it.path.startsWith(x.path.endsWith("/") ? x.path : x.path + "/"));
    if (!f) continue;
    const r = rows.get(f.path)!;
    r.total++;
    if (it.status === "done" || it.status === "failed") r.done++;
    if (it.status === "failed") r.failed++;
  }
  return folders.map((f) => rows.get(f.path)!).filter((r) => r.total > 0);
}

/** PURE. Keep the settled tail bounded; never evict work in flight. */
export function trimFinished(queue: ImportItem[], max: number, protect?: (it: ImportItem) => boolean): ImportItem[] {
  const finished = queue.filter((it) => (it.status === "done" || it.status === "failed") && !(protect && protect(it)));
  const excess = finished.length - max;
  if (excess <= 0) return queue;
  const drop = new Set(finished.slice(0, excess).map((it) => it.id));
  return queue.filter((it) => !drop.has(it.id));
}

export const importer = new ImporterStore();
bus.on(EVENTS.MEMORY_SWITCHED, () => importer.dropFinished());
setImportProbe(() => importer.importingAny);
