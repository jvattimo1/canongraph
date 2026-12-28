// cg211 — the running list of every call on this Mac (engine: canongraph/calls/calllist.py), and the
// summary a person reads. Types and PURE helpers; the screen and the store draw from here.

import { call } from "./api";
import { durationText } from "./calls";

export type CallState = "recording" | "transcribing" | "ready" | "failed";

/** One line of the list. `key` names the call for the page (`@<job>` waits to be filed; `project/doc`). */
export interface ListedCall {
  id: string;
  key: string;
  doc_id: string | null;
  job_id: string | null;
  title: string;
  started: string | null;
  duration_s: number | null;
  /** "recorded", "file", or the other platform's name */
  source: string;
  participants: string[];
  participants_total: number;
  project: string | null;
  filed: boolean;
  state: CallState;
  has_summary: boolean;
  action_items_open: number | null;
  /** cg279: its written summary is being made now ("Writing the summary…") */
  writing?: boolean;
  progress?: number | null;
  error?: string;
  url?: string | null;
}
/** cg279: the background catch-up that writes the summaries of older calls */
export interface SummaryQueue { waiting: number; paused: boolean; writing: boolean }
/** cg325: the app's own background jobs, one at a time: what runs, what waits, why */
export interface IdleState { running: string | null; since: number | null; waiting: string[]; held: string | null; line: string }
export interface CallListPage { calls: ListedCall[]; total: number; not_filed: number; archived_calls?: number; summary_queue?: SummaryQueue; idle?: IdleState; offset: number; limit: number }

/** PURE. The one line about the background jobs ("" when none runs or waits). */
export function idleLine(s: IdleState | null | undefined): string {
  return s && s.line ? s.line : "";
}

/** PURE. The one line the list shows about the catch-up ("" when there is nothing to say). */
export function queueLine(q: SummaryQueue | null | undefined): string {
  if (!q || (!q.waiting && !q.paused)) return "";
  const n = q.waiting === 1 ? "1 call is" : `${q.waiting} calls are`;
  return q.paused ? `Writing summaries is paused (${q.waiting} waiting).` : `${n} waiting for a written summary.`;
}
export type CallTab = "all" | "not" | "project";

export interface ListQuery { tab: CallTab; project: string | null; query: string; offset?: number }

/** PURE. The engine's query string for a tab. */
export function listPath(q: ListQuery): string {
  const p = new URLSearchParams();
  if (q.tab === "not") p.set("filed", "not");
  if (q.tab === "project" && q.project) p.set("project", q.project);
  if (q.query.trim()) p.set("query", q.query.trim());
  if (q.offset) p.set("offset", String(q.offset));
  const s = p.toString();
  return s ? "/api/v1/calls/all?" + s : "/api/v1/calls/all";
}

// ── the served summary (one shape for every call) ───────────────────────────────────────────────
export interface ViewItem { text: string; minute: string | null; speaker?: string | null }
export interface ViewAction { id: string; text: string; owner?: string | null; due?: string | null; due_said?: string | null; done: boolean; minute: string | null }
export interface ViewPosition { label: string; text: string; minute: string | null }
export interface ViewFigure {
  number: string; what: string; who: string; minute: string | null; period?: string | null;
  /** cg312: what the project's documents state for the same measure and period, with the document's name */
  documents_say?: { value: string; document: string } | null;
}

/** cg308 PURE. The columns of "Figures said", and a figure as one row of it ("—" where nothing was said). */
export const FIGURE_COLUMNS = ["Who", "What", "Value", "Period", "Minute"] as const;
/** cg312 PURE. The column the documents' own value sits in, plainly marked as theirs, not the speaker's. */
export const DOCUMENTS_COLUMN = "Documents say";
/** cg312 PURE. Does any figure carry what the documents say (then, and only then, the table has the column)? */
export function hasDocumentsColumn(figs: ViewFigure[] | null | undefined): boolean {
  return !!figs?.some((f) => f.documents_say?.value);
}
export function figureRow(f: ViewFigure): { who: string; what: string; value: string; period: string; minute: string | null; documents?: string } {
  const d = f.documents_say;
  return {
    who: f.who || "—", what: f.what || "—", value: f.number || "—", period: f.period || "—", minute: f.minute ?? null,
    ...(d?.value ? { documents: `${d.value} (in ${d.document || "the documents"})` } : {}),
  };
}
// ── cg317 "Since the last call": what became of the previous related call's action items ──────────────────
export type SinceShown = "done" | "open" | "not_mentioned" | "dropped";
export type SinceMark = "done" | "open" | "dropped";
export interface SinceItem {
  id: string; text: string; owner?: string | null; due?: string | null; due_date?: string | null;
  /** the code's own verdict; the person's mark (when set) decides `shown` */
  status: "done" | "mentioned" | "not mentioned"; overdue: boolean; ts?: string; prev_ts?: string | null;
  mark: SinceMark | null; ticked: boolean; shown: SinceShown;
}
export interface SinceLast { call: { id: string; title: string; date: string }; items: SinceItem[]; counts: Record<SinceShown, number> }
export const SINCE_HEADS: { key: SinceShown; label: string }[] = [
  { key: "done", label: "Done" }, { key: "open", label: "Still open" }, { key: "not_mentioned", label: "Not mentioned" }, { key: "dropped", label: "Dropped" },
];
/** The person's choices for one item; "" is the code's own verdict. */
export const SINCE_CHOICES: { value: "" | SinceMark; label: string }[] = [
  { value: "", label: "Automatic" }, { value: "done", label: "Done" }, { value: "open", label: "Open" }, { value: "dropped", label: "Dropped" },
];
/** PURE. The block's one-line heading. */
export function sinceHeading(b: SinceLast): string {
  return `Since the last call (${b.call.date}, ${b.call.title})`;
}
/** PURE. The items grouped Done / Still open / Not mentioned (/ Dropped), empty groups left out. */
export function sinceGroups(b: SinceLast | null | undefined): { key: SinceShown; label: string; items: SinceItem[] }[] {
  if (!b) return [];
  return SINCE_HEADS.map((h) => ({ ...h, items: b.items.filter((i) => i.shown === h.key) })).filter((g) => g.items.length);
}
/** PURE. Where an item is shown: the person's mark, else their tick, else the code's verdict. */
export function sinceShown(i: Pick<SinceItem, "status" | "mark" | "ticked">): SinceShown {
  if (i.mark) return i.mark === "done" ? "done" : i.mark === "open" ? "open" : "dropped";
  if (i.ticked) return "done";
  return i.status === "done" ? "done" : i.status === "mentioned" ? "open" : "not_mentioned";
}
/** PURE. The small grey words after an item. */
export function sinceNote(i: SinceItem): string {
  const bits: string[] = [];
  if (i.due) bits.push(`due ${i.due_date ?? i.due}`);
  if (i.overdue) bits.push("overdue");
  if (i.mark) bits.push(`marked ${i.mark} by you`);
  else if (i.ticked) bits.push("ticked by you");
  else if (i.status === "mentioned") bits.push("mentioned, no sign it is finished");
  return bits.join(" · ");
}
/** PURE. The block with one item's mark set (null clears it), shown again at once. */
export function withSinceMark(b: SinceLast, id: string, mark: SinceMark | null): SinceLast {
  const items = b.items.map((i) => {
    if (i.id !== id) return i;
    const n = { ...i, mark };
    return { ...n, shown: sinceShown(n), overdue: n.overdue && sinceShown(n) !== "done" && sinceShown(n) !== "dropped" };
  });
  const counts = { done: 0, open: 0, not_mentioned: 0, dropped: 0 } as Record<SinceShown, number>;
  for (const i of items) counts[i.shown]++;
  return { ...b, items, counts };
}

export interface ViewTopic { heading: string; points: ViewItem[] }
export interface ViewAttendee { name: string; org: string | null; share: number | null }
export interface SummaryView {
  doc_id: string;
  /** cg308: a written summary that was cut before the end of a long call, and the last minute it reaches */
  cut?: { up_to: string | null } | null;
  kind: "rules" | "claude" | "platform";
  written_by: string;
  what: { lines: string[]; highlights: ViewItem[] };
  /** the 3 to 6 points that matter most; none on an older or built-in summary */
  takeaways?: ViewItem[];
  /** cg279: a summary written as meeting notes has its context and positions agreed */
  context: ViewItem[];
  positions: ViewPosition[];
  decisions: ViewItem[];
  action_items: ViewAction[];
  open_questions: ViewItem[];
  figures: ViewFigure[];
  topics: ViewTopic[];
  attendees: ViewAttendee[];
  note?: string | null;
  partial?: string | null;
  unfiled?: boolean;
  /** cg317: what became of the previous related call's action items (none for a first call) */
  since_last?: SinceLast | null;
}

export interface FileManyResult { id: string; ok: boolean; doc_id?: string; code?: string; error?: string; already?: boolean }
export interface FileManyReply { project: string; results: FileManyResult[]; filed: number; failed: number }

export const listApi = {
  /** cg317: the person's own status of an item of the EARLIER call `prev` (null clears it) */
  markSince: (prev: string, item: string, status: SinceMark | null, project: string | null) =>
    call<{ call: string; item: string; status: SinceMark | null }>("/api/v1/calls/summary/since", project ? { id: prev, item, status, project } : { id: prev, item, status }),
  all: (q: ListQuery) => call<CallListPage>(listPath(q)),
  fileMany: (ids: string[], project: string) => call<FileManyReply>("/api/v1/calls/file", { ids, project }),
  unfile: (id: string, project: string) => call<{ ok: boolean; job_id: string; project: string; doc_id: string }>("/api/v1/calls/unfile", { id, project }),
  title: (id: string, title: string, project: string | null) =>
    call<{ id: string; title: string | null }>("/api/v1/calls/title", project ? { id, title, project } : { id, title }),
  tick: (id: string, item: string, done: boolean, project: string | null) =>
    call<{ doc_id: string; item: string; done: boolean }>("/api/v1/calls/summary/tick", project ? { id, item, done, project } : { id, item, done }),
};

// ── pure helpers ────────────────────────────────────────────────────────────────────────────────

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

/** PURE. "2026-11-02T09:15:00Z" -> the day part "2026-11-02"; none -> null. Dates are shown as written
 *  (a call's own clock), never shifted by this Mac's zone. */
export function dayOf(started: string | null | undefined): string | null {
  const m = /^(\d{4}-\d{2}-\d{2})/.exec(started ?? "");
  return m ? m[1] : null;
}

/** PURE. The time of day a call started ("09:15"), "" when only a date is known. */
export function timeOf(started: string | null | undefined): string {
  const m = /T(\d{2}:\d{2})/.exec(started ?? "");
  return m ? m[1] : "";
}

function ymd(d: Date): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

/** PURE. "Today", "Yesterday", "Mon 2 Nov" (the year when it is not this one), "No date". */
export function dayLabel(day: string | null, now: Date = new Date()): string {
  if (!day) return "No date";
  if (day === ymd(now)) return "Today";
  const y = new Date(now);
  y.setDate(y.getDate() - 1);
  if (day === ymd(y)) return "Yesterday";
  const [yy, mm, dd] = day.split("-").map(Number);
  const dow = DAYS[new Date(yy, mm - 1, dd).getDay()];
  return `${dow} ${dd} ${MONTHS[mm - 1]}${yy === now.getFullYear() ? "" : ` ${yy}`}`;
}

export interface DayGroup { id: string; day: string | null; label: string; calls: ListedCall[] }

function localDay(now: Date): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}`;
}

/** PURE. cg365: the rows with each `key` once (the first wins). The list is drawn keyed by it, and two
 *  rows under one key stop the whole screen from drawing; a repeated row is never worth that. */
export function uniqueByKey<T extends { key: string }>(rows: readonly T[]): T[] {
  const seen = new Set<string>();
  return rows.filter((r) => (seen.has(r.key) ? false : (seen.add(r.key), true)));
}

/** PURE. The list grouped by day, in the order given (the engine sends newest first; no date last).
 *  cg300: a call still being transcribed has no date yet and is sorted first, so it used to open a
 *  second "no date" group above the dated days while another sat at the end: two groups under one
 *  list key, and the whole screen failed to draw the moment a recording was stopped. Such a call
 *  belongs to today, and every group carries an `id` that is unique whatever order the rows come in. */
export function groupByDay(calls: ListedCall[], now: Date = new Date()): DayGroup[] {
  const out: DayGroup[] = [];
  const seen = new Map<string, number>();
  for (const c of calls) {
    const day = dayOf(c.started) ?? (c.state === "transcribing" ? localDay(now) : null);
    const last = out[out.length - 1];
    if (last && last.day === day) { last.calls.push(c); continue; }
    const base = day ?? "none";
    const n = seen.get(base) ?? 0;
    seen.set(base, n + 1);
    out.push({ id: n ? `${base}#${n}` : base, day, label: dayLabel(day, now), calls: [c] });
  }
  return out;
}

/** PURE. "Mara Lind, Pat Okoro and 3 more". */
export function peopleText(c: Pick<ListedCall, "participants" | "participants_total">, shown = 2): string {
  const names = c.participants.slice(0, shown);
  const more = Math.max(0, (c.participants_total || c.participants.length) - names.length);
  if (!names.length) return "";
  return names.join(", ") + (more ? ` and ${more} more` : "");
}

/** PURE. "recorded" -> "Recorded here"; "file" -> "From a file"; a platform's name stays. */
export function sourceLabel(source: string | null | undefined): string {
  if (source === "recorded") return "Recorded here";
  if (source === "word") return "Imported at your word";   // cg291: a file the person said is a call
  if (source === "file" || !source) return "From a file";
  return source;
}

/** PURE. Where a call is: its project's name, or "Not filed". */
export function whereText(c: Pick<ListedCall, "project">): string {
  return c.project ?? "Not filed";
}

/** PURE. A line's quiet second row: people, length, source. */
export function metaLine(c: ListedCall): string {
  return [peopleText(c), durationText(c.duration_s), sourceLabel(c.source)].filter(Boolean).join(" · ");
}

/** PURE. What a call that is not ready says in the list. */
export function stateLine(c: Pick<ListedCall, "state" | "progress" | "error">): string {
  if (c.state === "transcribing") return typeof c.progress === "number" ? `Transcribing ${Math.round(c.progress * 100)}%` : "Transcribing";
  if (c.state === "recording") return "Recording";
  if (c.state === "failed") return c.error || "It did not finish";
  return "";
}

/** cg308 PURE. The one plain line above a summary that was cut: how far it reaches, and whether the rest is on its way
 *  (a model will write it again by itself) or the person has to ask. Null when the summary is not cut. */
export function cutLine(cut: { up_to: string | null } | null | undefined, rewriting: boolean): string | null {
  if (!cut) return null;
  const head = cut.up_to ? `This summary covers the call up to ${cut.up_to}.` : "This summary covers only part of the call.";
  return `${head} ${rewriting ? "The rest is being summarised." : "Use Write it again to summarise the whole call."}`;
}

/** PURE. What a ready row says about its summary while a model is writing it. */
export const WRITING_LINE = "Writing the summary…";

/** PURE. The tab's own count text: "Not filed 3". */
export function tabs(total: number, notFiled: number, project: string | null): { id: CallTab; label: string; count: number | null }[] {
  const out: { id: CallTab; label: string; count: number | null }[] = [
    { id: "all", label: "All", count: null },
    { id: "not", label: "Not filed", count: notFiled },
  ];
  if (project) out.push({ id: "project", label: "This project", count: null });
  void total;
  return out;
}

/** PURE. The call a route or a key names, among the loaded rows: a row key, else a document of the
 *  open project, else (cg221) a "<project>/<doc id>" naming a project we know - a call just filed there
 *  that the list has not loaded yet is still found, in that project - else the key as it is (read in
 *  the open project). */
export function resolveCall(key: string | null, rows: ListedCall[], active: string | null, projects: readonly string[] = []): { id: string; project: string | null; row: ListedCall | null } | null {
  if (!key) return null;
  if (key.startsWith("@")) return { id: key, project: null, row: rows.find((r) => r.key === key) ?? null };
  const hit = rows.find((r) => r.key === key) ?? rows.find((r) => r.doc_id === key && r.project === active) ?? rows.find((r) => r.doc_id === key);
  if (hit) return { id: hit.doc_id ?? key, project: hit.project && hit.project !== active ? hit.project : null, row: hit };
  const owner = [...projects].sort((a, b) => b.length - a.length).find((p) => key.startsWith(p + "/") && key.length > p.length + 1);
  if (owner) return { id: key.slice(owner.length + 1), project: owner !== active ? owner : null, row: null };
  return { id: key, project: null, row: null };
}

/** PURE. Rows selected among the unfiled ones (only those can be filed). */
export function fileable(rows: ListedCall[], selected: ReadonlySet<string>): ListedCall[] {
  return rows.filter((r) => selected.has(r.key) && r.project === null && r.state === "ready");
}

/** PURE. One line of what filing did: "Filed 3 calls into Larch. 1 could not be filed: ...". */
export function fileOutcome(r: FileManyReply): { text: string; ok: boolean } {
  const n = r.filed;
  const first = r.results.find((x) => !x.ok);
  const head = n ? `Filed ${n} ${n === 1 ? "call" : "calls"} into ${r.project}.` : "";
  const tail = r.failed ? `${r.failed} could not be filed${first?.error ? `: ${first.error}` : ""}.` : "";
  return { text: [head, tail].filter(Boolean).join(" "), ok: r.failed === 0 };
}

/** PURE. Done action items of a view, for "2 of 5 done". */
export function actionProgress(items: ViewAction[]): { done: number; total: number } {
  return { done: items.filter((i) => i.done).length, total: items.length };
}

/** PURE. A share as "34%". */
export function shareText(s: number | null | undefined): string {
  return typeof s === "number" ? `${s}%` : "";
}

/** PURE. Is the summary view empty (nothing to show beyond the title line)? */
export function viewEmpty(v: SummaryView | null | undefined): boolean {
  if (!v) return true;
  return !(v.takeaways?.length || v.decisions.length || v.action_items.length || v.open_questions.length || v.figures.length || v.topics.length || v.context?.length || v.positions?.length);
}

/** PURE. The first block of a call's page: its takeaways, else a built-in summary's highlights (moved up
 *  from their lower place), else nothing. */
export function leadBlock(v: SummaryView): { title: string; items: ViewItem[]; highlights: boolean } | null {
  if (v.takeaways?.length) return { title: "Key takeaways", items: v.takeaways, highlights: false };
  if (v.kind === "rules" && !v.context.length && v.what.highlights.length) return { title: "Highlights", items: v.what.highlights, highlights: true };
  return null;
}

/** PURE. The lower block: the context, else the highlights unless `leadBlock` already shows them. */
export function restBlock(v: SummaryView): { title: string; items: ViewItem[] } | null {
  if (v.context.length) return { title: "Context", items: v.context };
  if (v.what.highlights.length && !leadBlock(v)?.highlights) return { title: "Highlights", items: v.what.highlights };
  return null;
}

/** PURE. Next/previous index in a list for the arrow keys, clamped. */
export function stepIndex(cur: number, dir: 1 | -1, len: number): number {
  if (!len) return -1;
  if (cur < 0) return dir === 1 ? 0 : len - 1;
  return Math.min(len - 1, Math.max(0, cur + dir));
}

/** PURE. The transcript, cut to its first lines until "Show all". */
export function previewLines<T>(lines: T[], all: boolean, n = 8): T[] {
  return all ? lines : lines.slice(0, n);
}
