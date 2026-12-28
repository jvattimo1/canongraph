// cg320 — the Requests tab of the Overview: a request list kept live. PURE helpers (tests/cg320-requests.test.ts).
// The engine reads the list and the names of the project's documents (no model); the page filters, words and copies.

import { call } from "./api";

export type RequestStatus = "answered" | "received" | "outstanding" | "pointed" | "not_applicable";
export type RequestFilter = RequestStatus | "all";

export interface RequestDoc {
  doc_id: string;
  name: string;
  /** why it is linked: "file name starts with 1.1" */
  why: string;
}

export interface RequestRow {
  id: string;
  ref: string;
  category: string;
  request: string;
  response: string;
  status: RequestStatus;
  list_status?: string;
  /** says where the list and the response disagree ("Marked closed in the list, no response written") */
  note: string;
  list: string;
  doc_id: string;
  sheet: string;
  row: number;
  char_start: number | null;
  char_end: number | null;
  docs: RequestDoc[];
  docs_more: number;
}

export type ChangeKind = "added" | "removed" | "newly_answered" | "response_changed" | "status_changed";

export interface RequestChange {
  kind: ChangeKind;
  ref: string;
  request: string;
  before: string | null;
  after: string | null;
  id: string | null;
}

export interface RequestChanges {
  list: string;
  doc_id: string;
  previous: string;
  previous_id: string;
  counts: Record<ChangeKind, number>;
  rows: RequestChange[];
}

export interface RequestsView {
  v: number;
  lists: { doc_id: string; name: string; n: number; previous: string | null }[];
  rows: RequestRow[];
  counts: Record<RequestStatus, number> & { total: number };
  /** the newest list's date as the documents write it ("4 Mar 2026"), or null */
  as_of: string | null;
  categories: string[];
  changes: RequestChanges[];
}

export const STATUS_LABEL: Record<RequestStatus, string> = {
  answered: "Answered",
  received: "Document received",
  outstanding: "Outstanding",
  pointed: "Points elsewhere",
  not_applicable: "Not applicable",
};
export const STATUS_ORDER: RequestStatus[] = ["outstanding", "received", "answered", "pointed", "not_applicable"];

export const CHANGE_LABEL: Record<ChangeKind, string> = {
  added: "Added",
  removed: "Removed",
  newly_answered: "Newly answered",
  response_changed: "Response changed",
  status_changed: "Status changed",
};
const CHANGE_ORDER: ChangeKind[] = ["added", "removed", "newly_answered", "response_changed", "status_changed"];

const n = (k: number, one: string, many: string) => `${k.toLocaleString("en-US")} ${k === 1 ? one : many}`;

/** "42 requests: 20 answered, 5 document received, 14 outstanding, 3 not applicable" (+ " · as of 4 Mar 2026"). */
export function headerLine(v: RequestsView): string {
  const c = v.counts;
  const parts = [`${c.answered} answered`, `${c.received} document received`, `${c.outstanding} outstanding`, `${c.not_applicable} not applicable`];
  if (c.pointed) parts.push(`${c.pointed} point${c.pointed === 1 ? "s" : ""} elsewhere`);
  return `${n(c.total, "request", "requests")}: ${parts.join(", ")}` + (v.as_of ? ` · as of ${v.as_of}` : "");
}

/** PURE. The rows of one status and one category ("all" = no filter). */
export function filterRows(rows: RequestRow[], status: RequestFilter, category: string | "all"): RequestRow[] {
  return rows.filter((r) => (status === "all" || r.status === status) && (category === "all" || r.category === category));
}

/** The status filter's choices, each with its count of the rows the CATEGORY filter leaves. */
export function statusChoices(rows: RequestRow[], category: string | "all"): { key: RequestFilter; label: string; count: number }[] {
  const inCat = filterRows(rows, "all", category);
  return [
    { key: "all", label: "All", count: inCat.length },
    ...STATUS_ORDER.map((s) => ({ key: s as RequestFilter, label: STATUS_LABEL[s], count: inCat.filter((r) => r.status === s).length })),
  ];
}

/** The response in short: one line, cut at a word. */
export function shortResponse(r: string, max = 110): string {
  const t = r.replace(/\s+/g, " ").trim();
  if (t.length <= max) return t;
  const cut = t.slice(0, max - 1);
  const sp = cut.lastIndexOf(" ");
  return (sp > max * 0.6 ? cut.slice(0, sp) : cut).trimEnd() + "…";
}

/** The documents of a row in one line: names, then how many more. */
export function docsLine(r: RequestRow): string {
  if (!r.docs.length) return "";
  return r.docs.map((d) => d.name).join(", ") + (r.docs_more ? ` and ${r.docs_more} more` : "");
}

/** One line for a block of changes: "2 added, 1 removed, 3 newly answered" ("No change" when none). */
export function changeLine(c: RequestChanges): string {
  const parts = CHANGE_ORDER.filter((k) => c.counts[k]).map((k) => `${c.counts[k]} ${CHANGE_LABEL[k].toLowerCase()}`);
  return parts.length ? parts.join(", ") : "No change";
}

/** The changes grouped by kind, in the order the page shows them. */
export function changeGroups(c: RequestChanges): { kind: ChangeKind; label: string; rows: RequestChange[] }[] {
  return CHANGE_ORDER.map((k) => ({ kind: k, label: CHANGE_LABEL[k], rows: c.rows.filter((r) => r.kind === k) })).filter((g) => g.rows.length);
}

export const hasChanges = (c: RequestChanges): boolean => CHANGE_ORDER.some((k) => c.counts[k] > 0);

const isoDay = (d: Date): string => d.toISOString().slice(0, 10);

/** PURE. The outstanding requests as a follow-up to paste in an e-mail: plain text, grouped by category, each line
 * the reference and the request, headed "Outstanding as of <date>" (the list's own date, else `today`). No model, nothing sent. */
export function followUpText(v: RequestsView, today: Date = new Date(), category: string | "all" = "all"): string {
  // cg322: the category filter the person chose narrows the copy, and the heading says so
  const out = filterRows(v.rows, "outstanding", category);
  const head = `Outstanding as of ${v.as_of ?? isoDay(today)}` + (category === "all" ? "" : ` (${category || "Other"} only)`);
  if (!out.length) return `${head}\n\nNothing is outstanding.`;
  const groups: { name: string; rows: RequestRow[] }[] = [];
  for (const r of out) {
    let g = groups.find((x) => x.name === r.category);
    if (!g) groups.push((g = { name: r.category, rows: [] }));
    g.rows.push(r);
  }
  const named = category === "all" && groups.some((g) => g.name);
  const lines: string[] = [head];
  for (const g of groups) {
    lines.push("", ...(named ? [g.name || "Other"] : []));
    for (const r of g.rows) lines.push(`${r.ref ? r.ref + " " : "- "}${r.request.replace(/\s+/g, " ").trim()}`);
  }
  return lines.join("\n");
}

/** cg322: what the Copy button copied, in words: how many, and what the category filter left out. */
export function copiedNote(v: RequestsView, category: string | "all"): string {
  const all = filterRows(v.rows, "outstanding", "all").length;
  const k = filterRows(v.rows, "outstanding", category).length;
  const what = `${k} outstanding request${k === 1 ? "" : "s"}`;
  if (category === "all") return `Copied ${what}, every category. Paste it into an e-mail.`;
  const left = all - k;
  return `Copied ${what} in ${category || "Other"} only` + (left ? `; ${left} in other categories ${left === 1 ? "is" : "are"} not included` : "") + ". Paste it into an e-mail.";
}

/** cg322: rows drawn at first; a list of 2,000 is offered in full on request. */
export const ROWS_SHOWN = 300;

/** The engine's read of the same view (`GET /api/v1/requests`, no model): the page asks it again when the Requests
 * tab is open so a document that has just arrived shows without waiting for the Overview's next read. */
export const requestsApi = {
  get: () => call<RequestsView>("/api/v1/requests?limit=2000"),
};
