// cg35 — the engine's health monitor in the app: the status dot and Settings → Advanced → Health.
//
// The engine computes its signals on a timer (canongraph/health.py); GET /api/v1/health only returns
// the last snapshot, so polling it is cheap (a light-lane route). The app adds what only the Rust
// shell knows — watched folders that are not being watched (no access, root gone, error) — and maps
// each problem to ONE safe fix button. Everything here except the two calls is PURE (tested in
// tests/health.test.ts).

import { call } from "./api";
import type { WatchView } from "./watch";

export type HealthLevel = "ok" | "warn" | "alert";
export type HealthStatus = HealthLevel | "starting";
export type EngineFix = "retry_failed" | "restart_worker" | "compact_database" | "pause_extraction";
export type HealthFix = EngineFix | "reconnect_source";

export interface HealthSignal {
  key: string;
  level: HealthLevel;
  title: string;
  detail: string;
  value?: unknown;
  fix?: HealthFix;
}

export interface HealthSnapshot {
  status: HealthStatus;
  checked_at?: string;
  took_ms?: number;
  signals: HealthSignal[];
  problems: HealthSignal[];
  detail?: string;
}

export interface HealthFixResult {
  action: EngineFix;
  retried?: number;
  paused?: boolean;
  restarted?: number;
  queued?: boolean;
  note?: string;
}

export const ENGINE_FIXES: EngineFix[] = ["retry_failed", "restart_worker", "compact_database", "pause_extraction"];

/** GET /api/v1/health (no `graph=0`): the graph-health counts the panel shows. */
/** The report has its counts (the engine may answer the first poll before the report exists). */
export function reportReady(r: HealthReport | null | undefined): boolean {
  return !!r && typeof r.nodes === "number";
}

export interface HealthReport {
  nodes?: number | null;
  edges?: number | null;
  isolated_share?: number | null;
  /** lone = no entity edge AND no document naming it (isolated_share is the entity-only number) */
  lone_share?: number | null;
  edges_per_node?: number | null;
  components?: number | null;
  largest_component_share?: number | null;
  property_fill?: number | null;
  by_type?: Record<string, { nodes: number; isolated: number; isolated_share: number | null }>;
  set_aside?: number;
  conflicts?: { open: number; by_verdict: Record<string, number> } | null;
}

// ── calls ───────────────────────────────────────────────────────────────────────────────────

export const healthApi = {
  get: () => call<HealthSnapshot>("/api/v1/health?graph=0"),
  report: () => call<HealthReport>("/api/v1/health"),
  fix: (action: EngineFix) => call<HealthFixResult>("/api/v1/health/fix", { action }),
};

// ── presentation (pure) ─────────────────────────────────────────────────────────────────────

/** The dot's tone: the app's existing status tokens. `null` = no dot (still starting, or unknown). */
export function healthTone(status: HealthStatus | null | undefined): "ok" | "warn" | "danger" | null {
  if (status === "ok") return "ok";
  if (status === "warn") return "warn";
  if (status === "alert") return "danger";
  return null;
}

export function healthLabel(status: HealthStatus | null | undefined, problems = 0): string {
  if (status === "ok") return "Health: all clear";
  if (status === "warn" || status === "alert") {
    return `Health: ${problems} thing${problems === 1 ? "" : "s"} to look at`;
  }
  return "Health: checking…";
}

export const FIX_LABEL: Record<HealthFix, string> = {
  retry_failed: "Retry failed",
  restart_worker: "Restart worker",
  compact_database: "Compact database",
  pause_extraction: "Pause extraction",
  reconnect_source: "Reconnect source",
};

/** A fix that needs a confirmation first (it can take a while, and the engine is busier meanwhile). */
export function needsConfirm(fix: HealthFix): boolean {
  return fix === "compact_database";
}

/** Which button a problem gets: the engine's own suggestion when it is one we know, else none. */
export function fixFor(sig: HealthSignal): HealthFix | null {
  if (!sig.fix || sig.level === "ok") return null;
  return sig.fix in FIX_LABEL ? sig.fix : null;
}

const UNWATCHED = new Set(["no_access", "missing_root", "error"]);

/** The watched folders the shell is NOT watching (and could be asked to resume). */
export function unwatched(watches: WatchView[] | null | undefined): WatchView[] {
  return (watches ?? []).filter((w) => !w.paused && UNWATCHED.has(w.status?.state));
}

function watchProblem(ws: WatchView[]): HealthSignal {
  const why = ws.some((w) => w.status.state === "no_access")
    ? "CanonGraph lost permission to read it"
    : ws.some((w) => w.status.state === "missing_root")
      ? "the folder cannot be found — a drive or cloud folder may be disconnected, or it moved (you can reconnect it in Settings › Project)"
      : "watching it stopped with an error";
  return {
    key: "sources",
    level: "warn",
    title: ws.length === 1 ? "A watched folder is not being watched" : `${ws.length} watched folders are not being watched`,
    detail: `New and changed files there are not being added: ${why}.`,
    fix: "reconnect_source",
  };
}

// ── plain wording (cg158) ───────────────────────────────────────────────────────────────────
// The engine writes its health sentences for developers ("136 file(s) waiting", "the oldest for 27.2 h",
// "write-ahead journal"). The page says them in everyday words. Anything it does not recognise passes
// through unchanged, so a new engine sentence is never lost.

const count = (n: string, one: string, many: string) => (Number(n.replace(/,/g, "")) === 1 ? `${n} ${one}` : `${n} ${many}`);

/** "27.2 h" -> "27 hours", "42 min" -> "42 minutes", "1 min" -> "1 minute" (and only those exact shapes). */
function plainSpan(t: string): string {
  return t
    .replace(/(\d+(?:\.\d+)?) h\b/g, (_, h) => {
      const n = Math.round(Number(h));
      return `${n} ${n === 1 ? "hour" : "hours"}`;
    })
    .replace(/(\d+) min\b/g, (_, m) => `${m} ${Number(m) === 1 ? "minute" : "minutes"}`);
}

export function plainHealthText(text: string): string {
  return plainSpan(
    text
      .replace(/(\d[\d,]*) file\(s\)/g, (_, n) => count(n, "file", "files"))
      .replace(/(\d[\d,]*) document\(s\)/g, (_, n) => count(n, "document", "documents"))
      .replace(/\bthe oldest for\b/g, "the oldest has been waiting")
      .replace(/Its write-ahead journal is ([\d.,]+ ?[KMGT]?B)\. Compacting checkpoints it\./, "Unsaved changes have piled up in a side file ($1). Compacting tidies it and gives the space back.")
      .replace(/\bwrite-ahead journal\b/gi, "side file of recent changes"),
  )
    .replace(/The database's journal is not being emptied/, "The database has a pile of recent changes it has not tidied up");
}

export function plainSignal<T extends { title: string; detail: string }>(s: T): T {
  return { ...s, title: plainHealthText(s.title), detail: plainHealthText(s.detail) };
}

/** Settings → Advanced: "Backend: embedded" and "Project ready: no" in everyday words. */
export function plainBackend(backend: string | null | undefined): string {
  if (!backend) return "—";
  return backend === "embedded" ? "Inside CanonGraph, on this Mac" : "A separate service";
}
export function plainReady(ready: boolean | null | undefined, known: boolean): string {
  if (!known) return "—";
  return ready ? "Yes" : "Not yet — still opening";
}

const RANK: Record<HealthLevel, number> = { ok: 0, warn: 1, alert: 2 };

/** The engine's problems plus the shell's unwatched folders — one `sources` problem at most.
 * Worst first, then in the engine's order. */
export function mergeProblems(snap: HealthSnapshot | null | undefined, watches?: WatchView[] | null): HealthSignal[] {
  const out = [...(snap?.problems ?? [])].filter((p) => p.level !== "ok").map(plainSignal);
  const ws = unwatched(watches);
  if (ws.length && !out.some((p) => p.key === "sources")) out.push(watchProblem(ws));
  return out
    .map((p, i) => ({ p, i }))
    .sort((a, b) => RANK[b.p.level] - RANK[a.p.level] || a.i - b.i)
    .map(({ p }) => p);
}

/** The overall status once the shell's watch states are merged in. */
export function mergedStatus(snap: HealthSnapshot | null | undefined, watches?: WatchView[] | null): HealthStatus | null {
  if (!snap) return null;
  const probs = mergeProblems(snap, watches);
  if (snap.status === "starting" && !probs.length) return "starting";
  if (!probs.length) return "ok";
  return probs.some((p) => p.level === "alert") ? "alert" : "warn";
}

/** One sentence for what a fix did (shown beside its button). */
export function fixResultText(fix: HealthFix, r: HealthFixResult | { resumed: number } | null): string {
  if (!r) return "Done.";
  if (fix === "reconnect_source") {
    const n = (r as { resumed: number }).resumed ?? 0;
    return n ? `Asked ${n} folder${n === 1 ? "" : "s"} to reconnect.` : "No folder needed reconnecting.";
  }
  const e = r as HealthFixResult;
  switch (fix) {
    case "retry_failed":
      return e.retried ? `${e.retried} file${e.retried === 1 ? "" : "s"} queued again.` : "Nothing to retry.";
    case "restart_worker":
      return e.note ? "Nothing to restart in this engine." : "Worker restarted — it resumes where it was.";
    case "compact_database":
      return e.note ? plainHealthText(e.note.replace(" (VACUUM)", "")) : "Compacting in the background — this can take a few minutes.";
    case "pause_extraction":
      return "Extraction paused. Imports and search keep working.";
  }
  return "Done.";
}
