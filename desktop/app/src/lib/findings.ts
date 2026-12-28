// cg321 — Findings: the ONE list of things worth a look. PURE helpers (tests/cg321-findings.test.ts).
// The engine reads six sources into one item shape (no model); the screen groups, filters, marks and opens.

import { call } from "./api";
import { conflictsShown } from "./features";

export type FindingKind = "action_open" | "open_question" | "said_vs_documents" | "request_outstanding" | "one_source_row" | "needs_your_approval";
export type FindingState = "open" | "done" | "dismissed";

export interface FindingWhere {
  label: string;
  doc_id?: string;
  call?: string;
  ts?: string;
  locator?: string;
  screen?: string;
  char_start?: number;
  char_end?: number;
  row?: { table: string; id: string };
  proposal?: string | number;
  request?: string;
  from?: string;
}

export interface Finding {
  id: string;
  kind: FindingKind;
  title: string;
  detail?: string | null;
  where: FindingWhere[];
  since: string;
  people: string[];
  state: FindingState;
  owner?: string | null;
  due?: string | null;
  due_date?: string | null;
  overdue?: boolean;
  /** Another AI app (or this one) said it is on this item; advice only. */
  claimed_by?: { app: string; since: string; you: boolean } | null;
}

export interface FindingsView {
  items: Finding[];
  counts: { open: number; done: number; dismissed: number; by_kind: Partial<Record<FindingKind, number>> };
  line: string;
  as_of: string;
  skipped: string[];
  /** the last answer: the engine is reading the project again behind it */
  updating?: boolean;
}

export const KINDS: FindingKind[] = ["action_open", "open_question", "said_vs_documents", "request_outstanding", "one_source_row", "needs_your_approval"];

export const KIND_HEAD: Record<FindingKind, string> = {
  action_open: "Open actions",
  open_question: "Open questions",
  said_vs_documents: "Said on a call, different in the documents",
  request_outstanding: "Outstanding requests",
  one_source_row: "Overview rows on one source",
  needs_your_approval: "Waiting for your approval",
};

const WORDS: Record<FindingKind, [string, string]> = {
  action_open: ["open action", "open actions"],
  open_question: ["open question", "open questions"],
  said_vs_documents: ["figure said differently", "figures said differently"],
  request_outstanding: ["outstanding request", "outstanding requests"],
  one_source_row: ["row on one source", "rows on one source"],
  needs_your_approval: ["change to approve", "changes to approve"],
};

export interface Filters {
  kind: FindingKind | "all";
  person: string | "all";
  /** show the ones already marked done or dismissed (to undo them) */
  marked: boolean;
}

export const NO_FILTER: Filters = { kind: "all", person: "all", marked: false };

/** "12 things to look at: 4 open actions, 3 open questions, ..." (one quiet line); the empty state otherwise. */
export function countLine(items: Finding[]): string {
  const open = items.filter((i) => i.state === "open");
  if (!open.length) return "Nothing to look at.";
  const bits = KINDS.map((k) => [k, open.filter((i) => i.kind === k).length] as const)
    .filter(([, n]) => n > 0)
    .map(([k, n]) => `${n} ${WORDS[k][n === 1 ? 0 : 1]}`);
  return `${open.length} ${open.length === 1 ? "thing" : "things"} to look at: ${bits.join(", ")}`;
}

/** The empty state in plain words; says why the list may be incomplete when a source could not be read. */
export function emptyText(view: Pick<FindingsView, "items" | "skipped">, f: Filters): string {
  if (view.items.length && (f.kind !== "all" || f.person !== "all")) return "Nothing matches that filter.";
  if (view.items.some((i) => i.state !== "open") && !f.marked) return "Nothing left to look at. What you marked is kept; show it to undo.";
  const base = "Nothing to look at yet. Open questions, actions from calls, outstanding requests and changes waiting for your approval show up here as they appear.";
  return view.skipped.length ? `${base} (Could not read: ${view.skipped.join(", ")}.)` : base;
}

/** The people named on the items, most items first. */
export function peopleOf(items: Finding[]): string[] {
  const n = new Map<string, number>();
  for (const i of items) for (const p of i.people ?? []) n.set(p, (n.get(p) ?? 0) + 1);
  return [...n.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([p]) => p);
}

/** PURE. The items a filter leaves; marked ones only when asked for. Newest first (the engine's order is kept). */
export function filterItems(items: Finding[], f: Filters): Finding[] {
  const who = f.person === "all" ? "" : f.person.toLowerCase();
  return items.filter(
    (i) =>
      (f.marked ? true : i.state === "open") &&
      (f.kind === "all" || i.kind === f.kind) &&
      (!who || (i.people ?? []).some((p) => p.toLowerCase() === who)),
  );
}

export interface Group {
  kind: FindingKind;
  head: string;
  open: number;
  items: Finding[];
}

/** Grouped by kind (the engine's kind order), each with its count of OPEN items; empty groups are left out. */
export function groupItems(items: Finding[]): Group[] {
  return KINDS.map((k) => {
    const mine = items.filter((i) => i.kind === k);
    return { kind: k, head: KIND_HEAD[k], open: mine.filter((i) => i.state === "open").length, items: mine };
  }).filter((g) => g.items.length > 0);
}

/** The item after a mark, as the list shows it at once (the engine confirms by its own read). */
export function withState(items: Finding[], id: string, state: FindingState): Finding[] {
  return items.map((i) => (i.id === id ? { ...i, state } : i));
}

export type Target =
  | { kind: "call"; id: string; ts?: string }
  | { kind: "document"; id: string; start?: number; end?: number }
  | { kind: "screen"; screen: string };

/** Where an item opens: the call at its minute, the document at its locator, the Overview row, the request's list, the approval. */
export function targetOf(w: FindingWhere | undefined): Target | null {
  if (!w) return null;
  if (w.call) return { kind: "call", id: w.call, ts: w.ts };
  if (w.doc_id && !w.screen) return { kind: "document", id: w.doc_id, start: w.char_start, end: w.char_end };
  if (w.screen) return { kind: "screen", screen: w.screen };
  if (w.doc_id) return { kind: "document", id: w.doc_id };
  return null;
}

/** One line of the item's small print: owner, due date, how long it has been there. */
export function metaLine(i: Finding): string {
  const bits: string[] = [];
  if (i.owner) bits.push(i.owner);
  if (i.due_date || i.due) bits.push(`due ${i.due_date ?? i.due}`);
  if (i.overdue) bits.push("overdue");
  if (!i.owner && i.people?.length) bits.push(i.people.slice(0, 3).join(", "));
  if (i.since) bits.push(`since ${i.since}`);
  return bits.join(" · ");
}

/** The quiet tag for an item an AI app said it is on, or "" when nobody is. */
export function claimText(i: Finding): string {
  const app = i.claimed_by?.app?.trim();
  return i.state === "open" && app ? `${app} is on this` : "";
}

/** The kinds a person may see: with Conflicts switched off (lib/features.ts), not "said on a call, different in the documents". */
export function visibleKinds(): FindingKind[] {
  return conflictsShown() ? KINDS : KINDS.filter((k) => k !== "said_vs_documents");
}

/** PURE. The list without the hidden kind: its items, its counts, the line and the name of its source. */
function visibleFindings(v: FindingsView): FindingsView {
  if (conflictsShown() || !Array.isArray(v?.items)) return v;
  const items = v.items.filter((i) => i.kind !== "said_vs_documents");
  const counts = { ...v.counts, by_kind: { ...v.counts?.by_kind } };
  delete counts.by_kind.said_vs_documents;
  for (const i of v.items) if (i.kind === "said_vs_documents") counts[i.state] = Math.max(0, (counts[i.state] ?? 0) - 1);
  return { ...v, items, counts, line: countLine(items), skipped: (v.skipped ?? []).filter((s) => s !== "figures said on calls") };
}

export const findingsApi = {
  get: () => call<FindingsView>("/api/v1/findings?state=all").then(visibleFindings),
  mark: (id: string, state: FindingState) => call<{ id: string; state: FindingState }>("/api/v1/findings/mark", { id, state }),
};

/** s8: how many items of one kind are drawn at first (a long request list is not drawn all at once). */
export const FINDINGS_PAGE = 200;

/** PURE. The first `limit` items of a group in the engine's order, and how many wait behind "Show more". */
export function pageItems<T>(items: T[], limit: number = FINDINGS_PAGE): { shown: T[]; hidden: number } {
  const n = Math.max(0, Math.floor(limit));
  return { shown: items.slice(0, n), hidden: Math.max(0, items.length - n) };
}
