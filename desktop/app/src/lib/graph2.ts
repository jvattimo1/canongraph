// Graph 2.0 E2 — moving an existing data room onto the Graph 2.0 (diligence) topology. The engine
// side is canongraph/graph2.py (REST GET/POST /api/v1/graph2). The typed client and PURE helpers
// live here (tested in tests/graph2.test.ts); the store polls.

import { call } from "./api";

export type Graph2State = "offered" | "not_data_room" | "ready" | "migrated";

export interface Graph2Run {
  run_id: string;
  state: string;
  started_at?: string;
  finished_at?: string | null;
  backup?: string;
  change_id?: number;
  error?: string;
  undone?: boolean;
}

export interface BackfillProgress {
  state?: string;
  documents?: number;
  done?: number;
  errors?: number;
}

export interface Graph2Status {
  offer: boolean;
  state: Graph2State;
  reason: string;
  documents: number;
  data_room_documents: number;
  migrated: boolean;
  change_id?: number | null;
  can_undo: boolean;
  /** null while the engine's first count after a start is "building" (cg165) */
  decisions_at_risk?: number | null;
  decisions_at_risk_state?: "building";
  /** seconds: ask again after this while the count is building */
  retry_after?: number;
  run?: Graph2Run | null;
  task_pending?: boolean;
  backfill?: BackfillProgress | null;
  backfill_pending?: boolean;
}

export interface Graph2Preview extends Graph2Status {
  retire: { type: string; entities: number }[];
  kept_as_mentions: number;
  add_types: string[];
  add_relationships: string[];
  documents_with_tables: number;
}

export const graph2Api = {
  status: () => call<Graph2Status>("/api/v1/graph2"),
  preview: () => call<Graph2Preview>("/api/v1/graph2?preview=1"),
  start: (op: "migrate" | "undo") =>
    call<{ started: boolean; reason?: string; state?: string }>("/api/v1/graph2", { op }),
};

// ── pure helpers ──────────────────────────────────────────────────────────────────────────

/** Is a migration or its undo working right now (in the worker or a thread)? */
export function g2Busy(st: Graph2Status | null | undefined): boolean {
  if (!st) return false;
  if (st.task_pending) return true;
  const s = st.run?.state;
  return !!s && ["starting", "backing_up", "switching", "backfilling"].includes(s);
}

/** Is the table-links backfill that follows the switch still going? */
export function backfillBusy(st: Graph2Status | null | undefined): boolean {
  if (!st || !st.migrated) return false;
  const s = st.backfill?.state;
  return !!st.backfill_pending || (!!s && !["done", "nothing_to_do", "skipped", "busy"].includes(s));
}

/** One line for where the upgrade stands, in the person's words. */
export function g2ProgressText(st: Graph2Status | null | undefined): string {
  if (!st) return "";
  const s = st.run?.state;
  if (st.task_pending && !st.migrated && (!s || s === "done" || s === "failed")) return "Starting the upgrade…";
  switch (s) {
    case "starting":
    case "backing_up":
      return "Saving a copy of this project first…";
    case "switching":
      return "Switching to the Graph 2.0 schema…";
    case "backfilling":
      return backfillText(st.backfill);
  }
  if (backfillBusy(st)) return backfillText(st.backfill);
  return "";
}

export function backfillText(b: BackfillProgress | null | undefined): string {
  if (!b || !b.documents) return "Reading the tables this project already holds…";
  return `Reading the tables this project already holds — ${Math.min(b.done ?? 0, b.documents)}/${b.documents} documents`;
}

/** What the switch changes, from the preview — for the offer's detail line. */
export function previewText(p: Graph2Preview | null | undefined): string {
  if (!p) return "";
  const parts: string[] = [];
  if (p.documents_with_tables) parts.push(`${p.documents_with_tables} documents' tables become queryable records with cited figures`);
  if (p.kept_as_mentions) parts.push(`${p.kept_as_mentions.toLocaleString("en-US")} names of retired kinds (metrics, topics, events…) stay searchable as mentions`);
  return parts.join("; ");
}

/** Keep the "on Graph 2.0 · Undo migration" line on Home for a few days after the upgrade. */
export const RECENT_DAYS = 3;

export function recentlyUpgraded(st: Graph2Status | null | undefined, now: number): boolean {
  if (!st?.migrated || !st.run || st.run.undone || st.run.state !== "done") return false;
  const at = Date.parse(st.run.finished_at ?? st.run.started_at ?? "");
  return Number.isFinite(at) && now - at < RECENT_DAYS * 86400_000;
}

/** The Undo row shows only while an upgrade needs attention: it failed, was interrupted or is still
 * going (that is when Undo is wanted). A finished upgrade says nothing on Home; it is just how the
 * memory works now, and announcing it confused people. (Undo of a finished upgrade is then reached
 * through the engine's `graph2` undo route only, not from Home.) */
export function showUndoRow(st: Graph2Status | null | undefined): boolean {
  return !!st?.migrated && !!st.run && !st.run.undone && st.run.state !== "done";
}

/** The warning before Undo when the person has decided things since the upgrade that Undo removes. */
export function undoWarning(st: Graph2Status | null | undefined): string {
  const n = st?.decisions_at_risk ?? 0;
  if (!n) return countBuilding(st) ? "Still counting the decisions Undo would also remove; this takes a moment." : "";
  return `Undo also removes ${n} ${n === 1 ? "decision" : "decisions"} you made on findings since the upgrade.`;
}

/** cg165: the engine answers `decisions_at_risk_state: "building"` (count null) while its first
 * count after a start is made behind the answer. */
export function countBuilding(st: Graph2Status | null | undefined): boolean {
  return st?.decisions_at_risk_state === "building" || (!!st?.can_undo && st?.decisions_at_risk === null);
}

/** PURE. The status to show: a "building" answer keeps the count the card already showed for this
 * memory (the Undo warning is never dropped because the engine is still counting). */
export function mergeStatus(prev: Graph2Status | null | undefined, next: Graph2Status): Graph2Status {
  if (!countBuilding(next)) return next;
  const known = prev?.decisions_at_risk;
  return typeof known === "number" ? { ...next, decisions_at_risk: known } : next;
}

/** PURE. When to ask again (ms), or null for no poll: the engine's `retry_after` while the count is
 * building (at least 1 s), 3 s while the upgrade works. */
export function pollDelay(st: Graph2Status | null | undefined, working: boolean): number | null {
  if (working) return 3000;
  if (countBuilding(st)) return Math.max(1, st?.retry_after ?? 5) * 1000;
  return null;
}
