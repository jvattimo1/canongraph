// cg70 — "Since you were last here": one digest of everything that arrived after the last event the
// person saw in this memory (GET /api/v1/what-changed?since=<event id>), plus the built files whose
// sources moved. The baseline (the newest event seen) is remembered per memory in this browser; it
// only moves when the person says "Got it", so closing the app does not hide what they have not read.

import { call } from "./api";
import { plural } from "./format";
import { conflictsShown } from "./features";
import type { ChangeSet } from "./whatChanged";

export interface StaleOutput {
  file: string;
  template: string;
  built_at?: string | null;
  changed: number;
  removed: number;
}

export interface SinceDigest extends Partial<ChangeSet> {
  head_event_id?: number;
  since_event_id?: number | null;
  nothing_new?: boolean;
  stale_outputs?: StaleOutput[];
}

export const sinceApi = {
  // with Conflicts switched off the engine's first lines may all be hidden ones: ask for the most the route gives
  digest: (since: number) => call<SinceDigest>(`/api/v1/what-changed?since=${Math.max(0, Math.floor(since))}&limit=${conflictsShown() ? 6 : 200}`),
  head: () => call<{ head: number }>("/api/v1/changes?since=999999999999"),
};

const key = (memory: string) => `cg.lastSeen.${memory}`;

export function readSeen(memory: string): number | null {
  try {
    const v = localStorage.getItem(key(memory));
    const n = v == null ? NaN : Number(v);
    return Number.isFinite(n) ? n : null;
  } catch {
    return null;
  }
}

export function writeSeen(memory: string, head: number): void {
  try {
    localStorage.setItem(key(memory), String(head));
  } catch {
    /* a remembered position only */
  }
}

export interface SinceTotals {
  documents: number;
  figures: number;
  conflicts: number;
  stale: number;
}

/** PURE. The four numbers the card leads with. */
export function sinceTotals(d: SinceDigest | null): SinceTotals {
  const c = d?.counts ?? {};
  return {
    documents: d?.documents?.length ?? c.documents ?? 0,
    figures: (c.changed ?? 0) + (c.new_figures ?? 0),
    conflicts: conflictsShown() ? (c.conflicts ?? 0) : 0,
    stale: d?.stale_outputs?.length ?? 0,
  };
}

/** PURE. Is there anything worth a card? */
export function sinceHasNews(d: SinceDigest | null): boolean {
  const t = sinceTotals(d);
  return t.documents + t.figures + t.conflicts + t.stale > 0;
}

/** PURE. "2 new documents · 3 figures changed or new · 1 conflict · 1 file out of date". */
export function sinceHeadline(d: SinceDigest | null): string {
  const t = sinceTotals(d);
  const bits: string[] = [];
  if (t.documents) bits.push(plural(t.documents, "new document"));
  if (t.figures) bits.push(`${plural(t.figures, "figure")} changed or new`);
  if (t.conflicts) bits.push(plural(t.conflicts, "conflict"));
  if (t.stale) bits.push(`${plural(t.stale, "built file")} out of date`);
  return bits.join(" · ");
}
