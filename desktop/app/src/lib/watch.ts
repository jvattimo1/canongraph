// Watched folders + the CanonGraph Inbox (2.1 Track B): typed wrappers and presentation helpers.
//
// Two halves, mirroring where the work happens:
//   * Rust commands (desktop/src-tauri/src/watch_cmds.rs) — the folder list, the native folder
//     picker, pause/resume, the Inbox, and the `watch://activity` event stream. The webview names
//     a folder (or asks for the picker); Rust validates it and watches it. No capability was added.
//   * One engine route — GET /api/v1/sources — for where each DOCUMENT lives on this Mac (the
//     Library's "watched from …" badge) and whether its file is still there.
//
// Tauri maps Rust snake_case parameters to camelCase keys: `over_cap_ok` is sent as `overCapOk`.

import { call } from "./api";
import { relativeTime } from "./format";
import { transport } from "./transport";

export const WATCH_ACTIVITY_EVENT = "watch://activity";

// ── shapes (mirror the Rust serde structs in src-tauri/src/watch.rs) ────────────────────────

export type WatchKind = "folder" | "inbox";
export type WatchState = "watching" | "scanning" | "paused" | "over_cap" | "no_access" | "missing_root" | "error";

export interface WatchSpec {
  id: string;
  path: string;
  memory: string;
  kind: WatchKind;
  paused: boolean;
  added_at_ms: number;
  max_files: number;
  max_file_mb: number;
  over_cap_ok: boolean;
  /** Where this folder used to be, oldest first (set when it was reconnected after moving). */
  previous_paths?: string[];
}

/** A file the engine did not add, with its reason (cg33f). */
export interface FailedFile {
  path: string;
  reason: string;
  detail?: string | null;
}

export interface WatchStatus {
  state: WatchState;
  detail?: string | null;
  tracked: number;
  missing: number;
  waiting_download: number;
  pending: number;
  found: number;
  too_large: string[];
  last_activity_ms: number | null;
  /** cg33f: when the folder was last walked (initial, periodic safety net, after a wake). */
  last_scan_ms?: number | null;
  /** cg33f: files the engine declined or kept failing on, and the first 50 with reasons. */
  failed?: number;
  failures?: FailedFile[];
  /** cg33f: an FSEvents stream is armed. False = only the periodic rescan sees changes. */
  live?: boolean;
}

/** The spec's fields flattened in, plus `status`. */
export interface WatchView extends WatchSpec {
  status: WatchStatus;
}

export type ActivityKind =
  | "queued" | "ingested" | "unchanged" | "moved" | "skipped" | "missing" | "waiting_download"
  | "cap_exceeded" | "no_access" | "scanned" | "reconnected" | "error";

export interface WatchActivity {
  at_ms: number;
  watch_id: string;
  memory: string;
  kind: ActivityKind;
  path: string;
  doc_id?: string;
  reason?: string;
  detail?: string;
}

/** Somewhere a folder that vanished may have gone: how many of the files it had indexed are there. */
export interface MovedCandidate {
  path: string;
  matched: number;
  sampled: number;
}

/** A folder picked by hand that holds too few of the watch's files: ask before reconnecting. */
export interface NeedsConfirm {
  needs_confirm: true;
  path: string;
  matched: number;
  sampled: number;
}

export type ReconnectResult = WatchView | NeedsConfirm;

export const needsConfirm = (r: ReconnectResult | null): r is NeedsConfirm => !!r && "needs_confirm" in r && r.needs_confirm === true;

/** The question for a folder below the bar. Plain words. */
export const confirmSentence = (c: { matched: number; sampled: number }) =>
  `Only ${c.matched} of ${c.sampled} of this folder's files are in the folder you chose. Reconnect anyway?`;

export interface InboxView {
  state: "unasked" | "accepted" | "declined";
  root: string;
  exists: boolean;
}

export interface WatchListing {
  watches: WatchView[];
  inbox: InboxView;
}

export interface InboxPath {
  path: string;
  enabled: boolean;
  exists: boolean;
  watch_id: string | null;
}

/** GET /api/v1/sources — one row per document fed from a watched file. */
export interface DocumentSource {
  doc_id: string;
  path: string;
  root: string | null;
  state: "present" | "missing";
  sha256: string | null;
  watch_id: string | null;
  updated_at: number;
}

// ── calls ───────────────────────────────────────────────────────────────────────────────────

const inv = <T>(cmd: string, args?: Record<string, unknown>) => transport().invoke<T>(cmd, args);

export const watch = {
  list: () => inv<WatchListing>("cg_watch_list"),
  /** Validated in Rust: never the home folder, nothing hidden, ~/Library only for cloud drives. */
  add: (path: string, memory: string) => inv<WatchView>("cg_watch_add", { path, memory }),
  /** The native folder picker (the macOS-blessed way to grant access). null = cancelled. */
  pick: (memory: string) => inv<WatchView | null>("cg_watch_pick", { memory }),
  /** Where a folder that vanished may have gone (stats only; nothing is read or downloaded). */
  candidates: (id: string) => inv<MovedCandidate[]>("cg_watch_candidates", { id }),
  /** Same watch, same documents, pointed at where the folder is now. A folder that holds too few of the
   *  watch's files is not taken without `force`: the answer is a NeedsConfirm and nothing changed. */
  reconnect: (id: string, path: string, force = false) => inv<ReconnectResult>("cg_watch_reconnect", { id, path, force }),
  /** The native folder picker, then reconnect to the folder picked. null = cancelled. */
  reconnectPick: (id: string) => inv<ReconnectResult | null>("cg_watch_reconnect_pick", { id }),
  /** Stops watching. Documents already added stay in the memory. */
  remove: (id: string) => inv<void>("cg_watch_remove", { id }),
  pause: (id: string) => inv<void>("cg_watch_pause", { id }),
  resume: (id: string) => inv<void>("cg_watch_resume", { id }),
  /** The answer to the over-cap prompt (`overCapOk`) or the too-large one (`maxFileMb`). */
  setLimits: (id: string, limits: { overCapOk?: boolean; maxFileMb?: number }) =>
    inv<void>("cg_watch_set_limits", { id, ...limits }),
  activity: (limit = 50) => inv<WatchActivity[]>("cg_watch_activity", { limit }),
  /** Opens a watched folder (by id) or a memory's Inbox folder in Finder. */
  reveal: (target: { id: string } | { memory: string } | Record<string, never> = {}) =>
    inv<void>("cg_watch_reveal", target),
  onActivity: (cb: (a: WatchActivity) => void) =>
    transport().listen(WATCH_ACTIVITY_EVENT, (p) => cb(p as WatchActivity)),
};

export const inbox = {
  status: () => inv<InboxView>("cg_inbox_status"),
  /** The first-run card's answer. `accept` creates and watches one folder per memory named. */
  setup: (accept: boolean, memories: string[]) => inv<InboxView>("cg_inbox_setup", { accept, memories }),
  /** When the Inbox is on this also creates + watches the memory's folder. */
  path: (memory: string) => inv<InboxPath>("cg_inbox_path", { memory }),
};

export const sources = {
  list: (docId?: string) =>
    call<{ sources: Record<string, DocumentSource> }>(
      "/api/v1/sources" + (docId ? `?doc_id=${encodeURIComponent(docId)}` : ""),
    ),
};

// ── presentation (pure — unit-tested) ───────────────────────────────────────────────────────

/** The home folder, derived from the Inbox root (`<home>/CanonGraph Inbox`). */
export function homeFromInboxRoot(root: string | null | undefined): string | null {
  if (!root) return null;
  const i = root.lastIndexOf("/");
  return i > 0 ? root.slice(0, i) : null;
}

/** "/Users/alex/Projects/X" → "~/Projects/X" (only when `home` is known and is a real prefix). */
export function tildify(path: string, home: string | null | undefined): string {
  if (!home) return path;
  if (path === home) return "~";
  return path.startsWith(home + "/") ? "~" + path.slice(home.length) : path;
}

function dirname(p: string): string {
  const i = p.lastIndexOf("/");
  return i > 0 ? p.slice(0, i) : p;
}

/** The Library badge: "watched from ~/Projects/X", or "source missing" once the file is gone. */
export function sourceBadge(src: DocumentSource | undefined, home: string | null): { text: string; tone: "info" | "warn"; title: string } | null {
  if (!src) return null;
  const folder = tildify(src.root ?? dirname(src.path), home);
  if (src.state === "missing") {
    return {
      text: "source missing",
      tone: "warn",
      title: `The file ${tildify(src.path, home)} was deleted or moved out of ${folder}. The document and its facts are kept.`,
    };
  }
  return { text: `watched from ${folder}`, tone: "info", title: tildify(src.path, home) };
}

export function watchPill(v: WatchView): { text: string; tone: "ok" | "warn" | "off" | "info" } {
  switch (v.status.state) {
    case "watching":
      return v.status.pending > 0 ? { text: `adding ${v.status.pending}`, tone: "info" } : { text: "watching", tone: "ok" };
    case "scanning":
      return { text: "scanning", tone: "info" };
    case "paused":
      return { text: "paused", tone: "off" };
    case "over_cap":
      return { text: "waiting", tone: "warn" };
    case "no_access":
      return { text: "no access", tone: "warn" };
    case "missing_root":
      return { text: "folder missing", tone: "warn" };
    default:
      return { text: "stopped", tone: "warn" };
  }
}

const REASONS: Record<string, string> = {
  too_large: "too large",
  damaged: "the file is damaged",
  unreadable_content: "the file could not be read",
  unsupported_type: "not a format CanonGraph reads",
  no_text: "no text found (a scan?)",
  engine_failed: "the engine kept failing on it",
  engine_busy: "the project stayed busy",
  file_busy: "another app kept it locked",
  io_error: "a disk error",
  disk_full: "the disk is full",
  not_readable: "no readable text",
  ocr_unavailable: "a scan, and OCR is not available here",
  ocr_failed: "OCR could not read it",
  extractor_missing: "this build cannot read that format",
  permission_denied: "no permission to read it",
  outside_ingest_roots: "outside the folders CanonGraph may read",
  hidden_path: "inside a hidden folder",
  not_downloaded: "in the cloud only",
  unknown_memory: "its project no longer exists",
  too_many_files: "too many files",
  missing_root: "the folder is gone",
};

export function reasonText(reason: string | undefined): string {
  return reason ? REASONS[reason] ?? reason.replace(/_/g, " ") : "";
}

function base(p: string): string {
  return p.slice(p.lastIndexOf("/") + 1) || p;
}

/** One line for the activity list. */
export function activitySentence(a: WatchActivity): string {
  const f = base(a.path);
  switch (a.kind) {
    case "queued":
      return `${f} — queued`;
    case "ingested":
      return `${f} — added to ${a.memory}`;
    case "unchanged":
      return `${f} — already up to date`;
    case "moved":
      return `${f} — moved; same document`;
    case "reconnected":
      return `${f} — reconnected after the folder moved`;
    case "skipped":
      return `${f} — skipped: ${reasonText(a.reason)}`;
    case "missing":
      return `${f} — file gone; document kept`;
    case "waiting_download":
      return `${f} — waiting for it to download`;
    case "cap_exceeded":
      return `${f} — ${a.detail ?? "more files than the limit"}`;
    case "no_access":
      return `${f} — CanonGraph lost access to this folder`;
    case "scanned":
      return `${f} — ${a.detail ?? "scanned"}`;
    default:
      return `${f} — ${reasonText(a.reason) || a.detail || "error"}`;
  }
}

/** The status line under a watched folder: "12 documents · 1 missing · 2 in the cloud only". */
export function watchSummary(v: WatchView): string {
  const s = v.status;
  const parts = [`${s.tracked} document${s.tracked === 1 ? "" : "s"}`];
  if (s.missing) parts.push(`${s.missing} missing`);
  if (s.waiting_download) parts.push(`${s.waiting_download} in the cloud only`);
  if (s.too_large.length) parts.push(`${s.too_large.length} too large`);
  return parts.join(" · ");
}


// ── cg33f: is this folder actually being watched? (pure — unit-tested) ─────────────────────

export type WatchAction = "resume" | "add_all" | null;

export interface WatchHealth {
  /** False when changes in the folder are NOT reaching the memory right now. */
  watching: boolean;
  tone: "ok" | "info" | "warn" | "off";
  /** The short badge. */
  badge: string;
  /** One line: why it is not (fully) watched. Null when all is well. */
  why: string | null;
  /** One line: what fixes it. */
  fix: string | null;
  /** The one button that fixes it, when there is one. */
  action: WatchAction;
}

/** Every state a watched folder can be in, as a person needs to read it. */
export function watchHealth(v: WatchView): WatchHealth {
  const s = v.status;
  switch (s.state) {
    case "watching":
      if (s.live === false) {
        return {
          watching: true, tone: "warn", badge: "not live",
          why: "Live updates stopped — changes are only picked up by the check every 5 minutes.",
          fix: "CanonGraph keeps reconnecting on its own; Pause and Resume to reconnect now.",
          action: "resume",
        };
      }
      return s.pending > 0
        ? { watching: true, tone: "info", badge: `adding ${s.pending}`, why: null, fix: null, action: null }
        : { watching: true, tone: "ok", badge: "watching", why: null, fix: null, action: null };
    case "scanning":
      return { watching: true, tone: "info", badge: "scanning", why: null, fix: null, action: null };
    case "paused":
      return {
        watching: false, tone: "off", badge: "paused",
        why: "Paused — new and changed files here are not being added.",
        fix: "Resume to catch up on everything that changed meanwhile.",
        action: "resume",
      };
    case "over_cap":
      return {
        watching: false, tone: "warn", badge: "waiting",
        why: `Not watched yet: ${s.found.toLocaleString()} documents is more than a folder may add without asking.`,
        fix: "Add them all, or stop watching and choose a smaller folder.",
        action: "add_all",
      };
    case "no_access":
      return {
        watching: false, tone: "warn", badge: "no access",
        why: "Not watched: macOS no longer lets CanonGraph read this folder.",
        fix: "Allow it in System Settings → Privacy & Security → Files and Folders; watching resumes on its own.",
        action: null,
      };
    case "missing_root":
      return {
        watching: false, tone: "warn", badge: "folder missing",
        why: "Not watched: the folder is gone — moved, renamed, deleted, or on a drive that is not connected.",
        fix: "Put it back or reconnect the drive and watching resumes on its own; if it moved, reconnect it in Settings › Project.",
        action: null,
      };
    default:
      return {
        watching: false, tone: "warn", badge: "stopped",
        why: `Not watched: ${s.detail ?? "the watcher stopped on an error."}`,
        fix: /no longer exists/.test(s.detail ?? "")
          ? "Stop watching this folder, or watch it again for another project."
          : "Resume to try again.",
        action: /no longer exists/.test(s.detail ?? "") ? null : "resume",
      };
  }
}

/** How many of these folders are NOT being watched right now. */
export function unwatchedCount(views: WatchView[]): number {
  return views.filter((v) => !watchHealth(v).watching).length;
}

/** "12 documents · 3 pending · 2 failed · last scan 4m ago" — the second line of a folder row. */
export function watchStatusLine(v: WatchView, now: number = Date.now()): string {
  const s = v.status;
  const parts = [watchSummary(v)];
  if (s.pending > 0 && s.state === "watching") parts.push(`${s.pending} pending`);
  if (s.failed) parts.push(`${s.failed} not added`);
  parts.push(s.last_scan_ms ? `last scan ${relativeTime(new Date(s.last_scan_ms).toISOString(), now)}` : "not scanned yet");
  return parts.join(" · ");
}

export interface FailureGroup {
  reason: string;
  text: string;
  count: number;
  /** File names (not paths), as many as the status carried. */
  files: string[];
}

/** The status's failures grouped by reason, largest group first. `failed` may exceed the files
 *  listed (the status carries the first 50); the remainder is one last "more" group, so the
 *  counts always add up to `failed`. */
export function failureGroups(v: WatchView): FailureGroup[] {
  const by = new Map<string, FailureGroup>();
  for (const f of v.status.failures ?? []) {
    const g = by.get(f.reason) ?? { reason: f.reason, text: reasonText(f.reason), count: 0, files: [] };
    g.count += 1;
    g.files.push(base(f.path));
    by.set(f.reason, g);
  }
  const groups = [...by.values()].sort((a, b) => b.count - a.count || a.text.localeCompare(b.text));
  const listed = groups.reduce((n, g) => n + g.count, 0);
  const total = v.status.failed ?? listed;
  if (total > listed) {
    if (groups.length) groups.push({ reason: "more", text: "more not listed here", count: total - listed, files: [] });
    else groups.push({ reason: "unknown", text: "not added", count: total, files: [] });
  }
  return groups;
}

// ── a watched folder that moved (cg360) ─────────────────────────────────────────────────────

export interface MovedOffer {
  /** one: a single place found; several: more than one; none: nothing found. */
  mode: "one" | "several" | "none";
  sentence: string;
  /** The places found, home shown as ~ (the real path stays in `path`). */
  places: { path: string; shown: string; found: string }[];
}

/** What the page says about a folder that vanished, from the places the shell found. Plain words. */
export function movedOffer(found: MovedCandidate[], home: string | null | undefined): MovedOffer {
  const places = found.map((c) => ({
    path: c.path,
    shown: tildify(c.path, home),
    found: `${c.matched} of ${c.sampled} files found there`,
  }));
  if (places.length === 0) return { mode: "none", sentence: "This folder moved or was deleted.", places };
  if (places.length === 1) return { mode: "one", sentence: `This folder moved. Found it at ${places[0].shown}`, places };
  return { mode: "several", sentence: `This folder moved. Found it in ${places.length} places`, places };
}
