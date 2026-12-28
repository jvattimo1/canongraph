// What a finished import says: how many files were read, how many were already there, how many
// failed and why (grouped by reason, with the file names), how many have the same content as a
// file already in the project, and how long it took. PURE: the import store feeds it each row as
// the row settles (so the tray's habit of keeping only the last 100 rows loses nothing) and asks
// for the summary when nothing is left waiting. File names are user data: show them as text only.

import type { ImportItem } from "./stores/importer.svelte";

/** A named group of files that failed for the same reason. `count` can exceed `files.length`
 * (the engine lists at most 200 unopened files inside one zip and counts the rest). */
export interface FailureGroup {
  label: string;
  count: number;
  files: string[];
}

export interface ImportSummary {
  /** files read and added as documents (files read from inside zips included) */
  read: number;
  /** skipped because the same file, unchanged, was already in the project */
  alreadyThere: number;
  /** failed, in total */
  failed: number;
  failures: FailureGroup[];
  /** failed for a passing reason: the engine will read them again by itself (not counted as failed) */
  retrying: number;
  /** read, but with the same bytes as a document already in the project (still kept, under its name) */
  sameContent: number;
  /** how many files were handed to this import (settled rows; a zip counts as one) */
  files: number;
  durationMs: number;
}

/** A failure group, keyed by the engine's reason CODE (or by the text, for a failure with no code). */
interface Group {
  code: string | null;
  text: string;
  count: number;
  files: string[];
}

/** What one settled row added to the tally, so it can be taken out again (a Retry). */
interface Contribution {
  read: number;
  alreadyThere: number;
  sameContent: number;
  parts: { key: string; n: number; file?: string }[];
}

export interface RunTally {
  startedAt: number;
  /** the rows that belong to this run (rows from an earlier run still in the tray do not) */
  members: Set<string>;
  counted: Map<string, Contribution>;
  read: number;
  alreadyThere: number;
  sameContent: number;
  files: number;
  groups: Map<string, Group>;
  /** set when no row of the run is waiting or being read; a Retry opens it again */
  closed: boolean;
  /** what was last published, so a poll that changes nothing republishes nothing */
  sig: string;
}

export function newRun(now: number): RunTally {
  return { startedAt: now, members: new Set(), counted: new Map(), read: 0, alreadyThere: 0, sameContent: 0, files: 0, groups: new Map(), closed: false, sig: "" };
}

/** Plain words for every reason code the engine can send; a code not listed shows the engine's own text. */
const WORDS: Record<string, string> = {
  unsupported_type: "a kind of file CanonGraph cannot read yet",
  no_text: "no text could be read from it",
  empty_file: "empty",
  too_large: "too large",
  encrypted: "password-protected",
  damaged: "damaged",
  unreadable_content: "it could not be read",
  unreadable: "CanonGraph was not allowed to open it",
  not_found: "no longer there (moved or deleted)",
  is_directory: "a folder, not a file",
  hidden_path: "in a hidden folder",
  outside_ingest_roots: "outside the folders CanonGraph may read",
  unsafe_path: "its path inside the zip is not safe to open",
  archive_limit: "over the limits for what one zip may hold",
  extractor_missing: "a reader it needs is not installed",
  ocr_unavailable: "a scan, and no scan reader is available",
  ocr_failed: "a scan that could not be read",
  call_refused: "it looks like an agenda or a schedule, not a call",
  not_added: "it could not be added",
  refused: "the project did not accept it",
  unknown_memory: "the project is no longer there",
  engine_busy: "the engine was busy",
  engine_error: "the engine hit a problem reading it",
  file_busy: "the file was busy",
  locked: "the file was locked by another app",
  io_error: "the disk could not be read",
  disk_full: "the disk is full",
};

/** PURE. One failure reason in plain words. */
export function failureLabel(code: string | null | undefined, reason: string | null | undefined): string {
  return (code && WORDS[code]) || (reason && reason.trim()) || "it could not be added";
}

function group(run: RunTally, code: string | null, text: string): [string, Group] {
  const key = code ? `code:${code}` : `text:${text}`;
  let g = run.groups.get(key);
  if (!g) run.groups.set(key, (g = { code, text, count: 0, files: [] }));
  else if (!g.text && text) g.text = text;
  return [key, g];
}

type Row = Pick<ImportItem, "id" | "name" | "status" | "result" | "error" | "reasonCode" | "inside"> & { retrying?: boolean };

/** Count one settled row (once: a row already counted, still moving, or waiting for the engine's own retry changes nothing). */
export function absorbRow(run: RunTally, it: Row): void {
  if (it.status !== "done" && it.status !== "failed") return;
  if (it.retrying) return;
  if (!run.members.has(it.id) || run.counted.has(it.id)) return;
  const c: Contribution = { read: 0, alreadyThere: 0, sameContent: 0, parts: [] };
  const add = (code: string | null, text: string, n: number, file?: string) => {
    const [key, g] = group(run, code, text);
    g.count += n;
    if (file !== undefined) g.files.push(file);
    c.parts.push({ key, n, file });
  };
  if (it.status === "failed") {
    add(it.reasonCode ?? null, it.error ?? "", 1, it.name);
  } else if (it.inside?.finished) {
    // a zip or an email with files inside: what happened to each of them, counted once
    const x = it.inside;
    c.read = x.imported ?? 0;
    c.alreadyThere = x.unchanged ?? 0;
    const listed = new Map<string, number>();
    for (const f of x.not_opened ?? []) {
      const code = f.reason_code || "not_added";
      add(code, f.reason ?? "", 1, `${it.name}: ${f.name}`);
      listed.set(code, (listed.get(code) ?? 0) + 1);
    }
    // the engine lists at most 200 unopened files and counts every one by its reason code
    for (const [code, count] of Object.entries(x.by_reason ?? {})) {
      const more = count - (listed.get(code) ?? 0);
      if (more > 0) add(code, "", more);
    }
  } else if (it.result?.unchanged) {
    c.alreadyThere = 1;
  } else {
    c.read = 1;
    if (it.result?.same_content_as) c.sameContent = 1;
  }
  run.counted.set(it.id, c);
  run.files++;
  run.read += c.read;
  run.alreadyThere += c.alreadyThere;
  run.sameContent += c.sameContent;
}

/** Take a counted row out of the tally again (the person pressed Retry on it). */
export function unabsorbRow(run: RunTally, id: string): void {
  const c = run.counted.get(id);
  if (!c) return;
  run.counted.delete(id);
  run.files--;
  run.read -= c.read;
  run.alreadyThere -= c.alreadyThere;
  run.sameContent -= c.sameContent;
  for (const p of c.parts) {
    const g = run.groups.get(p.key);
    if (!g) continue;
    g.count -= p.n;
    if (p.file !== undefined) {
      const at = g.files.indexOf(p.file);
      if (at >= 0) g.files.splice(at, 1);
    }
    if (g.count <= 0) run.groups.delete(p.key);
  }
}

/** The summary so far (a pure read of the tally). `retrying`: rows the engine will read again by itself. */
export function summarise(run: RunTally, now: number, retrying = 0): ImportSummary {
  const failures = [...run.groups.values()]
    .map((g) => ({ label: failureLabel(g.code, g.text), count: g.count, files: g.files.slice() }))
    .sort((a, b) => b.count - a.count || a.label.localeCompare(b.label));
  return {
    read: run.read,
    alreadyThere: run.alreadyThere,
    failed: failures.reduce((t, g) => t + g.count, 0),
    failures,
    retrying,
    sameContent: run.sameContent,
    files: run.files,
    durationMs: Math.max(0, now - run.startedAt),
  };
}

const n = (v: number) => v.toLocaleString("en-US");

/** PURE. "3 min 12 s", "45 s", "under a second". */
export function durationText(ms: number): string {
  const s = Math.round(ms / 1000);
  if (s < 1) return "under a second";
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min${s % 60 ? ` ${s % 60} s` : ""}`;
  return `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ""}`;
}

/** PURE. The lines the summary card shows, in order; only lines that have something to say. */
export function summaryLines(s: ImportSummary): { key: string; text: string }[] {
  const out: { key: string; text: string }[] = [];
  out.push({ key: "read", text: `${n(s.read)} ${s.read === 1 ? "file" : "files"} read and added` });
  if (s.alreadyThere) out.push({ key: "already", text: `${n(s.alreadyThere)} skipped, already in the project` });
  if (s.failed) out.push({ key: "failed", text: `${n(s.failed)} could not be added` });
  if (s.retrying) out.push({ key: "retrying", text: `${n(s.retrying)} will be tried again automatically` });
  if (s.sameContent) {
    out.push({
      key: "same",
      text: s.sameContent === 1
        ? "1 file has the same content as a file already in the project"
        : `${n(s.sameContent)} files have the same content as a file already in the project`,
    });
  }
  out.push({ key: "time", text: `Took ${durationText(s.durationMs)}` });
  return out;
}
