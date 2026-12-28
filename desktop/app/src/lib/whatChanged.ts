// cg49 — "What changed" (engine: canongraph/changes.py, docs/cg2/DIGEST_R1.md). One card per
// import on Activity, the latest on Home: what the documents brought — figures that changed
// against what the memory held, conflicts (with the reason when they are explained), new figures
// and new things — each figure with its citation. The engine writes the sentences; this module
// types them, splits each line into text and clickable citations, and says the card's headline.

import { call } from "./api";
import { conflictsShown } from "./features";

export interface ChangeCitation {
  doc_id: string;
  document: string;
  date?: string | null;
  locator?: string | null;
  chunk_id?: string;
  char_start?: number;
  char_end?: number;
  cell?: string;
  quote?: string;
}

export type ChangeKind =
  | "changed" | "conflict" | "explained" | "new_figure" | "new_things" | "agree"
  | "new_document" | "updated_document"
  | "call" | "call_difference" | "call_decision" | "call_action";

export interface ChangeLine {
  kind: ChangeKind;
  score: number;
  text: string;
  citations?: ChangeCitation[];
  doc_id?: string;
  class?: string;
  measure?: string;
  old?: number;
  new?: number;
  replaces?: string;
  things?: { entity_id: string; type: string; name: string }[];
}

export interface ChangeCounts {
  documents?: number;
  changed?: number;
  conflicts?: number;
  explained?: number;
  new_figures?: number;
  new_things?: number;
  agree?: number;
  different_scope?: number;
  calls?: number;
  call_differences?: number;
}

export interface ChangeSet {
  import_id: string;
  at?: string | null;
  first_event_id: number;
  last_event_id?: number;
  documents: { doc_id: string; name: string; date?: string | null; version?: number | null }[];
  counts: ChangeCounts;
  lines: ChangeLine[];
  more: number;
  conflicts_checked: boolean;
  /** cg50: the calls among the documents, with their digests */
  calls?: { doc_id: string; title: string; date?: string | null }[];
}

export interface ImportsResponse {
  imports: ChangeSet[];
  head_event_id: number;
  conflicts_checked: boolean;
}

export const whatChangedApi = {
  imports: (limit = 5) =>
    call<ImportsResponse>(`/api/v1/what-changed/imports?limit=${Math.max(1, Math.floor(limit))}`),
};

const FIGURE_KINDS: ChangeKind[] = ["changed", "conflict", "explained", "new_figure"];

/** PURE. A line that states a figure (and so must carry citations). */
export function isFigureLine(l: ChangeLine): boolean {
  return FIGURE_KINDS.includes(l.kind);
}

/** PURE. "(IT cost plan v2, Mar 2026, p.4)" — the same string the engine put in the sentence. */
export function citeText(c: ChangeCitation): string {
  const parts = [c.document, c.date, c.locator].filter((x): x is string => !!x);
  return parts.length ? `(${parts.join(", ")})` : "";
}

export type Segment = { text: string } | { cite: ChangeCitation; text: string };

/** PURE. The line split into plain text and its citations, in order, so each citation renders as
 *  a button that opens the document — never markup from the engine. A citation the sentence does
 *  not contain is appended at the end (it is never dropped). */
export function segments(l: ChangeLine): Segment[] {
  const out: Segment[] = [];
  let rest = l.text;
  const missing: ChangeCitation[] = [];
  for (const c of l.citations ?? []) {
    const t = citeText(c);
    const i = t ? rest.indexOf(t) : -1;
    if (i < 0) {
      missing.push(c);
      continue;
    }
    if (i > 0) out.push({ text: rest.slice(0, i) });
    out.push({ cite: c, text: t });
    rest = rest.slice(i + t.length);
  }
  if (rest) out.push({ text: rest });
  for (const c of missing) out.push({ text: " " }, { cite: c, text: citeText(c) || c.document });
  return out;
}

const plural = (n: number, one: string, many = one + "s") => `${n} ${n === 1 ? one : many}`;

/** PURE. The change set as a person may see it: with Conflicts switched off (lib/features.ts) the
 *  conflict and "explained difference" lines and their counts are left out, and the "still checking
 *  for conflicts" note never shows. The set is returned as it is when Conflicts is shown. */
export function visibleChanges<T extends Pick<ChangeSet, "lines" | "counts" | "conflicts_checked">>(cs: T): T {
  if (conflictsShown()) return cs;
  return {
    ...cs,
    lines: (cs.lines ?? []).filter((l) => l.kind !== "conflict" && l.kind !== "explained"),
    counts: { ...(cs.counts ?? {}), conflicts: 0, explained: 0 },
    conflicts_checked: true,
    // the engine cuts its list with conflicts first, so what it left out cannot be counted for the person
    more: 0,
  };
}

/** PURE. The card's headline: what arrived and the most important counts, in words. */
export function headline(cs: ChangeSet): string {
  cs = visibleChanges(cs);
  const docs = cs.documents ?? [];
  const what = docs.length === 1 ? docs[0].name : plural(docs.length, "document");
  const c = cs.counts ?? {};
  const bits: string[] = [];
  if (c.changed) bits.push(plural(c.changed, "figure changed", "figures changed"));
  if (c.conflicts) bits.push(plural(c.conflicts, "conflict"));
  if (c.explained) bits.push(plural(c.explained, "difference explained", "differences explained"));
  if (c.new_figures) bits.push(plural(c.new_figures, "new figure"));
  if (c.new_things) bits.push(plural(c.new_things, "new thing"));
  if (c.call_differences) bits.push(plural(c.call_differences, "difference from a call", "differences from a call"));
  return bits.length ? `${what}: ${bits.join(" · ")}` : `${what}: nothing changed in what the project held`;
}

/** PURE. The lines worth showing (documents are in the headline), at most `n`. */
export function shownLines(cs: ChangeSet, n: number): ChangeLine[] {
  cs = visibleChanges(cs);
  return (cs.lines ?? []).filter((l) => l.kind !== "new_document" && l.kind !== "updated_document").slice(0, Math.max(0, n));
}

/** PURE. How many lines a card does not show (its own cap plus the engine's `more`). */
export function hiddenCount(cs: ChangeSet, n: number): number {
  cs = visibleChanges(cs);
  const all = (cs.lines ?? []).filter((l) => l.kind !== "new_document" && l.kind !== "updated_document").length;
  return Math.max(0, all - n) + (cs.more ?? 0);
}

export const KIND_ICON: Record<ChangeKind, string> = {
  changed: "history", conflict: "alert", explained: "split", new_figure: "sparkle", new_things: "plus",
  agree: "check", new_document: "file", updated_document: "file",
  call: "call", call_difference: "split", call_decision: "check", call_action: "arrow-right",
};
export const KIND_TONE: Record<ChangeKind, "danger" | "warn" | "accent" | "ok" | "neutral"> = {
  changed: "accent", conflict: "danger", explained: "warn", new_figure: "neutral", new_things: "neutral",
  agree: "ok", new_document: "neutral", updated_document: "neutral",
  call: "neutral", call_difference: "warn", call_decision: "ok", call_action: "accent",
};

/** PURE. Has this import arrived after the person last looked (the Activity seen head)? */
export function isNew(cs: ChangeSet, seenHead: number | null | undefined): boolean {
  return seenHead == null || (cs.last_event_id ?? cs.first_event_id) > seenHead;
}

/** PURE. The document the "Review the conflicts" button opens: the first one a conflict cites. */
export function conflictDoc(cs: ChangeSet): string | null {
  const l = (visibleChanges(cs).lines ?? []).find((x) => x.kind === "conflict");
  return l?.citations?.[0]?.doc_id ?? l?.doc_id ?? null;
}
