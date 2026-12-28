// CG 2.3 — the Conflicts view's contract with the engine (canongraph/conflicts/rest.py) and the
// pure helpers the screens share. The engine DETECTS and ranks; a person RESOLVES (each resolution
// is an event, undoable); source reliability is folded from those resolutions only.
import { call } from "./api";

export type Verdict = "conflict" | "change_over_time" | "different_scope" | "rounding" | "same_value";
export type Resolution = "pick" | "history" | "both_valid" | "source_outdated" | "not_a_conflict" | "reopen";
/** Graph 2.0 K1 (canongraph/conflicts/classify.py): what KIND of disagreement a finding is. Only
 * `genuine` reaches a person; the others are resolved automatically, with their reason. */
export type ConflictClass = "genuine" | "superseded" | "restated" | "different_basis" | "different_period" | "authority" | "mapping_suspect" | "different_view" | "agree";

export interface SourceReliability {
  reliability: number;
  confirmed: number;
  contradicted: number;
  weight: number;
}

export interface ConflictSide {
  claim_id: string;
  /** the EXACT stated value (what was compared; shown in a tooltip) */
  value: string;
  /** cg34: the value as a person reads it ("$19,869", "$54.8M", "12.3%") — see `shown` */
  display?: string;
  quote?: string | null;
  doc_id?: string | null;
  document?: string | null;
  document_date?: string | null;
  /** 2.6: the human form of document_date ("Feb 2021") */
  document_date_display?: string | null;
  chunk_id?: string | null;
  char_start?: number | null;
  char_end?: number | null;
  source_kind?: string;
  trust?: string | null;
  scope?: Record<string, unknown>;
  reliability?: SourceReliability;
  proposal_id?: string;
  cell?: unknown;
  /** K1 — the side's two dates: the period it describes and its source's as-of */
  period?: string | null;
  as_of?: string | null;
  /** K1 — the side's source class (conflicts/authority.py) */
  authority?: string | null;
  authority_label?: string | null;
}

export interface Conflict {
  id: string;
  /** Graph 2.0 D2 (listed with mentions=1): about a name that is not a graph node */
  about_mention?: boolean;
  detector: string;
  entity_id: string;
  entity?: string | null;
  aspect: string;
  verdict: Verdict;
  reason: string;
  order?: string;
  /** 2.6: "newer_source" — the newer document's value wins; the older is kept as history */
  basis?: string;
  /** 2.6: with basis newer_source, the side index that is current */
  current?: 0 | 1;
  materiality: number;
  sides: [ConflictSide, ConflictSide];
  /** K1: "auto" — resolved by the classification itself (not a person's): see klass / klass_reason */
  status: "open" | "resolved" | "auto";
  /** K1: the disagreement's class and why; `auto` = not genuine (resolved by itself) */
  klass?: ConflictClass;
  klass_reason?: string;
  klass_code?: string;
  auto?: boolean;
  resolution?: { resolution: Resolution; pick?: number; outdated?: number; actor?: string; at?: string };
  /** 2.7: a newer-source UPDATE — the value moved from the older document's to the newer one's */
  update?: ConflictUpdate | null;
  advice?: { verdict?: string; note?: string; model?: string };
  /** cg31 (listing with collapse=1): how many more conflicts state the same two values about the
   * same entity and measure — copies of one disagreement — and their ids */
  similar?: number;
  similar_ids?: string[];
}

export interface UpdateEnd {
  value: string;
  display?: string;
  date?: string | null;
  doc_id?: string | null;
  document?: string | null;
}

export interface ConflictUpdate {
  from: UpdateEnd;
  to: UpdateEnd;
  /** "updated from X (Mar 2026) to Y (May 2026)" */
  sentence?: string;
}

/** PURE. A stated value for DISPLAY: the engine's formatted form (currency "$19,869", large "$54.8M",
 * percent "12.3%", counts with separators — canongraph/conflicts/display.py), else the value as
 * stated. The exact value stays in `value`; show it as the tooltip with `exactTitle`. */
export function shown(v: { value: string; display?: string | null } | null | undefined): string {
  return v ? (v.display || v.value) : "";
}

/** PURE. The tooltip for a formatted value: the exact figure, only when it differs. */
export function exactTitle(v: { value: string; display?: string | null } | null | undefined): string | undefined {
  return v && v.display && v.display !== v.value ? `Exact value: ${v.value}` : undefined;
}

export interface ConflictGroup {
  entity_id: string;
  entity?: string | null;
  conflicts: Conflict[];
  max_materiality: number;
}

/** cg31 — ONE question per entity and measure: every value stated about it, each with its sources */
export interface QuestionSource {
  doc_id?: string | null;
  document?: string | null;
  name: string;
  document_date?: string | null;
  document_date_display?: string | null;
  quote?: string | null;
  trust?: string | null;
  reliability: number;
  char_start?: number | null;
  char_end?: number | null;
}

export interface QuestionValue {
  value: string;
  /** cg34: `value` as a person reads it */
  display?: string;
  forms: string[];
  /** cg34: `forms`, each as a person reads it (same order) */
  forms_display?: string[];
  sources: QuestionSource[];
  documents: number;
  trust?: string | null;
}

export interface ConflictQuestion {
  id: string;
  entity_id: string;
  entity?: string | null;
  aspect: string;
  verdict: Verdict;
  values: QuestionValue[];
  documents: number;
  conflict_ids: string[];
  materiality: number;
  /** index into `values`, or null when the engine does not recommend one */
  recommended: number | null;
  recommendation: string;
  /** one plain sentence: what the disagreement is */
  sentence: string;
}

export interface ConflictListing {
  /** cg31 (questions=1) */
  questions?: ConflictQuestion[];
  question_total?: number;
  groups: ConflictGroup[];
  count: number;
  total: number;
  by_verdict: Partial<Record<Verdict, number>>;
  /** 2.7: open updates (newer source won, not reverted) — carried by every listing */
  updates?: number;
  /** cg31: the measures of the rows the other filters kept, most first */
  by_aspect?: Record<string, number>;
  /** cg31 (collapse=1): how many distinct disagreements the `total` rows are */
  clusters?: number;
  /** cg34 (queue=…): how many open conflicts are the person's and how many the curator's */
  queues?: { enabled: boolean; person: number; doubts: number } | null;
  /** Graph 2.0 D2: conflicts about MENTIONS (names that are not graph nodes) the other filters
   * kept — out of the default list and of every count; `mentions=1` lists them */
  about_mentions?: number;
  mentions_shown?: boolean;
  /** K1: how many disagreements were resolved automatically, and every disagreement by class */
  auto?: number;
  by_class?: Partial<Record<ConflictClass, number>>;
  /** cg163: the engine has no conflicts base yet and is building one — not "nothing found" */
  building?: boolean;
  retry_after?: number;
  /** cg163: made from an older base while a newer one is built (`as_of_event`: its log head) */
  updating?: boolean;
  as_of_event?: number;
}

export interface Disputed {
  conflict_id: string;
  entity?: string | null;
  aspect: string;
  this_side: string;
  other_side: { value: string; document?: string | null; quote?: string | null };
}

export interface Consistency {
  doc_id: string;
  counts: Partial<Record<Verdict, number>>;
  disagrees: number;
  changes: number;
  /** 2.7: of `changes`, the newer-source updates (the recency rule) */
  updated?: number;
  against_documents: string[];
  summary: string;
  conflicts: Conflict[];
}

export interface ConflictQuery {
  verdict?: Verdict | null;
  entity?: string | null;
  /** 2.7: "updates" = the newer-source updates only (open = not reverted) */
  status?: "open" | "resolved" | "all" | "updates" | "auto";
  minMateriality?: number;
  limit?: number;
  /** cg31: one measure only */
  aspect?: string | null;
  /** cg31: one row per near-duplicate cluster */
  collapse?: boolean;
  /** cg31: one question per entity and measure */
  questions?: boolean;
  /** cg34: the person's (what the curator held) or the curator's doubts */
  queue?: "person" | "doubts" | null;
  /** Graph 2.0 D2: also list the conflicts about mentions (marked `about_mention`) */
  mentions?: boolean;
}

const enc = encodeURIComponent;

/** PURE. The list request. */
export function conflictsPath(q: ConflictQuery = {}): string {
  const parts: string[] = [];
  if (q.verdict) parts.push(`verdict=${enc(q.verdict)}`);
  if (q.entity) parts.push(`entity=${enc(q.entity)}`);
  if (q.status && q.status !== "open") parts.push(`status=${q.status}`);
  if (q.minMateriality) parts.push(`min_materiality=${q.minMateriality}`);
  if (q.aspect) parts.push(`aspect=${enc(q.aspect)}`);
  if (q.collapse) parts.push("collapse=1");
  if (q.questions) parts.push("questions=1");
  if (q.queue) parts.push(`queue=${q.queue}`);
  if (q.mentions) parts.push("mentions=1");
  parts.push(`limit=${q.limit ?? 200}`);
  return `/api/v1/conflicts?${parts.join("&")}`;
}

/** PURE. Graph 2.0 D2: the "Also show conflicts about mentions" filter — offered with its own
 * count when the engine reports any (or while it is on, so it can be turned off); null otherwise. */
export function mentionsFilter(l: ConflictListing | null, on: boolean): { count: number; on: boolean; label: string } | null {
  const count = l?.about_mentions;
  if (typeof count !== "number") return on ? { count: 0, on, label: "Also show conflicts about mentions" } : null;
  if (!count && !on) return null;
  return { count, on, label: "Also show conflicts about mentions" };
}

export const conflictsApi = {
  list: (q: ConflictQuery = {}) => call<ConflictListing>(conflictsPath(q)),
  resolve: (id: string, resolution: Resolution, extra: { pick?: 0 | 1; outdated?: 0 | 1; note?: string } = {}) =>
    call<{ conflict_id: string; resolution: Resolution; wrote_fact: boolean }>("/api/v1/conflicts/resolve", { id, resolution, ...extra }),
  undo: (id: string) => call<{ conflict_id: string; undone: number }>("/api/v1/conflicts/undo", { id }),
  /** cg31: one decision for many — a cluster's ids, or every open conflict of one kind */
  resolveBatch: (req: BatchRequest) => call<BatchResult>("/api/v1/conflicts/resolve_batch", req),
  /** cg31: answer one question — every finding about the entity's measure, one batch */
  resolveQuestion: (q: Pick<ConflictQuestion, "entity_id" | "aspect" | "verdict">, resolution: Resolution, keepValue?: string) =>
    call<BatchResult & { conflicts: number }>("/api/v1/conflicts/resolve_question", { entity_id: q.entity_id, aspect: q.aspect, verdict: q.verdict, resolution, ...(keepValue != null ? { keep_value: keepValue } : {}) }),
  undoBatch: (batchId: string) => call<{ batch_id: string; undone: number }>("/api/v1/conflicts/undo_batch", { batch_id: batchId }),
  consistency: (docId: string) => call<Consistency>(`/api/v1/documents/${enc(docId)}/consistency`),
  reliability: () => call<{ documents: ({ doc_id: string } & SourceReliability)[]; model: string }>("/api/v1/reliability"),
};

export interface BatchRequest {
  ids?: string[];
  filter?: { verdict?: Verdict; aspect?: string | null; entity?: string | null };
  resolution: Resolution;
  keep_value?: string;
  note?: string;
}

export interface BatchResult {
  batch_id: string | null;
  resolved: number;
  skipped: number;
  wrote_facts?: number;
}

/** PURE. cg31 — the request that applies ONE choice to a whole near-duplicate cluster: every id in
 * it, a pick by the kept VALUE (each copy may list the two sides in either order). Null when the
 * choice names one side of one conflict only (a source declared outdated). */
export function clusterRequest(c: Pick<Conflict, "id" | "sides" | "similar_ids">, resolution: Resolution, pick?: 0 | 1): BatchRequest | null {
  if (resolution === "source_outdated") return null;
  const ids = [c.id, ...(c.similar_ids ?? [])];
  if (resolution === "pick") {
    if (pick !== 0 && pick !== 1) return null;
    return { ids, resolution, keep_value: c.sides[pick].value };
  }
  return { ids, resolution };
}

/** PURE. cg31 — the measures to offer "dismiss all of this kind" for: the listing's by_aspect, most
 * first, at most `n`. */
export function topAspects(l: Pick<ConflictListing, "by_aspect"> | null, n = 8): { aspect: string; count: number }[] {
  return Object.entries(l?.by_aspect ?? {})
    .map(([aspect, count]) => ({ aspect, count }))
    .sort((a, b) => b.count - a.count || a.aspect.localeCompare(b.aspect))
    .slice(0, n);
}

/** The filters the screen offers — `same_value` is never a finding a person needs to see. */
export const VERDICTS: { id: Verdict; label: string; hint: string }[] = [
  { id: "conflict", label: "Conflicts", hint: "The same thing, the same scope, different values — one of them is wrong" },
  { id: "change_over_time", label: "Changes over time", hint: "Dated and ordered — probably both right, at different times" },
  { id: "different_scope", label: "Different scope", hint: "Different period, place, currency or unit — probably not the same claim" },
  { id: "rounding", label: "Rounding", hint: "The same value at different precision" },
];

// ---- 2.7 updates: the newer source won ------------------------------------------------------------

/** PURE. The side a "Keep older" picks: the one that did NOT win. */
export function olderIndex(c: Pick<Conflict, "current">): 0 | 1 {
  return c.current === 0 ? 1 : 0;
}

/** PURE. The exact "Keep older" request: pick the older side (1 - current). */
export function keepOlderRequest(c: Pick<Conflict, "id" | "current">): { id: string; resolution: "pick"; pick: 0 | 1 } {
  return { id: c.id, resolution: "pick", pick: olderIndex(c) };
}

/** PURE. A person reverted this update: it is resolved by picking the older side. */
export function keptOlder(c: Pick<Conflict, "status" | "resolution" | "current">): boolean {
  return c.status === "resolved" && c.resolution?.resolution === "pick" && c.resolution.pick === olderIndex(c);
}

/** PURE. "updated from 410 (Feb 2021) to 620 (30 Jun 2026)" — the engine's sentence, else built from
 * the two sides (older first). */
export function updateSentence(c: Pick<Conflict, "update" | "sides" | "current">): string {
  if (c.update?.sentence) return c.update.sentence;
  const end = (v: string, d?: string | null) => (d ? `${v} (${d})` : v);
  if (c.update?.from && c.update?.to) return `updated from ${end(shown(c.update.from), c.update.from.date)} to ${end(shown(c.update.to), c.update.to.date)}`;
  const cur = c.current === 0 ? 0 : 1;
  const o = c.sides[1 - cur];
  const n = c.sides[cur];
  return `updated from ${end(shown(o), o.document_date_display ?? o.document_date)} to ${end(shown(n), n.document_date_display ?? n.document_date)}`;
}

/** PURE. "Northwind Mobility · headcount: updated from 410 (Feb 2021) to 620 (30 Jun 2026)" */
export function updateLine(c: Pick<Conflict, "entity" | "entity_id" | "aspect" | "update" | "sides" | "current">): string {
  const aspect = c.aspect.replace(/^rel:/, "").replace(/_/g, " ");
  return `${c.entity ?? c.entity_id} · ${aspect}: ${updateSentence(c)}`;
}

export { updatedWording } from "./format";

/** PURE. 2.6: the engine settled this by document dates — the newer source's value is current. */
export function isNewerSource(c: Pick<Conflict, "verdict" | "basis" | "current">): boolean {
  return c.verdict === "change_over_time" && c.basis === "newer_source" && (c.current === 0 || c.current === 1);
}

export function verdictLabel(v: Verdict | string): string {
  return VERDICTS.find((x) => x.id === v)?.label.replace(/s$/, "") ?? String(v).replace(/_/g, " ");
}

/** PURE. The quote split around the side's value, so the value can be marked (amber) in context.
 * Case-insensitive; the first occurrence; the whole quote when the value is not in it. */
export function markValue(quote: string | null | undefined, value: string | null | undefined): { before: string; hit: string; after: string } {
  const q = String(quote ?? "");
  const v = String(value ?? "").trim();
  if (!q || !v) return { before: q, hit: "", after: "" };
  const i = q.toLowerCase().indexOf(v.toLowerCase());
  if (i < 0) return { before: q, hit: "", after: "" };
  return { before: q.slice(0, i), hit: q.slice(i, i + v.length), after: q.slice(i + v.length) };
}

/** PURE. "reliable" | "questioned" | null — only a source people have actually judged is labelled. */
export function reliabilityTone(r: SourceReliability | null | undefined): "reliable" | "questioned" | null {
  if (!r || r.confirmed + r.contradicted === 0) return null;
  return r.weight < 1 ? "questioned" : "reliable";
}

export function reliabilityLine(r: SourceReliability | null | undefined): string {
  if (!r || r.confirmed + r.contradicted === 0) return "No resolutions involving this source yet";
  return `Kept ${r.confirmed}× · found wrong or outdated ${r.contradicted}× · reliability ${Math.round(r.reliability * 100)}%`;
}

/** PURE. The resolutions offered for a verdict, in the order a person most likely wants them. */
export function resolutionsFor(v: Verdict): { id: Resolution | "pick0" | "pick1" | "outdated0" | "outdated1"; label: string }[] {
  const base: { id: Resolution | "pick0" | "pick1" | "outdated0" | "outdated1"; label: string }[] = [
    { id: "pick0", label: "Keep left" },
    { id: "pick1", label: "Keep right" },
  ];
  if (v === "change_over_time") return [{ id: "history", label: "Both — a change over time" }, ...base];
  if (v === "different_scope") return [{ id: "both_valid", label: "Both valid — different scope" }, ...base, { id: "not_a_conflict", label: "Not a conflict" }];
  if (v === "rounding") return [{ id: "not_a_conflict", label: "Not a conflict" }, ...base];
  return [...base, { id: "history", label: "Both — changed over time" }, { id: "both_valid", label: "Both valid" }, { id: "not_a_conflict", label: "Not a conflict" }];
}

/** PURE. The open conflicts' entity ids (graph markers). */
export function conflictedEntities(l: ConflictListing | null): Set<string> {
  const s = new Set<string>();
  for (const g of l?.groups ?? []) if (g.conflicts.some((c) => c.status === "open")) s.add(g.entity_id);
  return s;
}


// ---- cg31: what each answer does, in plain words ----------------------------------------------

export interface QuestionAction {
  id: "recommended" | "keep" | "history" | "not_a_conflict" | "both_valid";
  label: string;
  explain: string;
  resolution: Resolution;
  keepValue?: string;
  primary?: boolean;
}

/** PURE. The answers offered for a question: the recommendation first (when there is one), then
 * "Both true", "Not a conflict"; "Both valid (different scope)" lives under More. */
export function questionActions(q: Pick<ConflictQuestion, "values" | "recommended" | "aspect">): { main: QuestionAction[]; more: QuestionAction[] } {
  const what = q.aspect.replace(/^prop:|^rel:/, "").replace(/_/g, " ");
  const main: QuestionAction[] = [];
  const rec = q.recommended != null ? q.values[q.recommended] : null;
  if (rec) main.push({ id: "recommended", label: "Accept recommendation", primary: true, resolution: "pick", keepValue: rec.value,
    explain: `Keep “${shown(rec)}” as the ${what}; the other values are kept as older or mistaken statements. Undo any time.` });
  main.push({ id: "history", label: "Both true (changed over time)", resolution: "history",
    explain: `Every value was right at its own time — recorded as the ${what}'s history, nothing is marked wrong.` });
  main.push({ id: "not_a_conflict", label: "Not a conflict", resolution: "not_a_conflict",
    explain: "These do not really disagree (different things, or a misreading) — dismissed, nothing changes." });
  const more: QuestionAction[] = [{ id: "both_valid", label: "Both valid (different scope)", resolution: "both_valid",
    explain: "Each value is right for a different scope (period, segment, place) — both stay." }];
  return { main, more };
}

/** PURE. "Keep the other": keeping a specific value that is not the recommendation. */
export function keepAction(v: QuestionValue, aspect: string): QuestionAction {
  const what = aspect.replace(/^prop:|^rel:/, "").replace(/_/g, " ");
  return { id: "keep", label: `Keep “${shown(v)}”`, resolution: "pick", keepValue: v.value,
    explain: `“${shown(v)}” is the right ${what}; the other values are kept as older or mistaken statements.` };
}

// ---- Graph 2.0 K1: conflict classes ------------------------------------------------------------

export const CLASS_LABELS: Record<ConflictClass, string> = {
  genuine: "Genuine contradiction",
  superseded: "Superseded",
  restated: "Restated",
  different_basis: "Different basis",
  different_period: "Different period",
  authority: "Resolved by authority",
  mapping_suspect: "Likely mis-mapped",
  different_view: "Independent view vs management",
  agree: "Same value",
};

/** PURE. A class as a person reads it (an unknown one falls back to its key, readable). */
export function classLabel(k: string | null | undefined): string {
  if (!k) return CLASS_LABELS.genuine;
  return (CLASS_LABELS as Record<string, string>)[k] ?? k.replace(/_/g, " ");
}

/** PURE. The auto-resolved disagreements' classes, most first, for the tab's summary line
 * ("212 different period · 5 resolved by authority"). */
export function autoSummary(l: Pick<ConflictListing, "by_class"> | null | undefined): string {
  const rows = Object.entries(l?.by_class ?? {}).filter(([k, n]) => k !== "genuine" && (n ?? 0) > 0) as [string, number][];
  rows.sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  return rows.map(([k, n]) => `${n} ${classLabel(k).toLowerCase()}`).join(" · ");
}

/** PURE. A side's two dates in one line: "FY26-Q2 · as of 8 Oct 2025" (either may be missing). */
export function sideDates(s: Pick<ConflictSide, "period" | "as_of">): string {
  return [s.period ? `for ${s.period}` : null, s.as_of ? `as of ${s.as_of}` : null].filter(Boolean).join(" · ");
}

// ---- cg83: Conflicts as a call-out list --------------------------------------------------------
// The engine states each disagreement in plain words (GET /api/v1/conflicts/issues); a person may
// check one and say which side is right — optional, quiet, undoable. Nothing waits on anyone.

export interface IssueSource {
  doc_id: string | null;
  name: string;
  quote: string | null;
  char_start: number | null;
  char_end: number | null;
  chunk_id?: string | null;
  document_date?: string | null;
  document_date_display?: string | null;
  /** "p.12" | "Sheet!B7" | "slide 4" */
  where?: string | null;
  authority?: string | null;
  authority_rank?: number | null;
}

export interface IssueValue {
  value: string;
  display?: string | null;
  documents: number;
  trust?: string | null;
  sources: IssueSource[];
}

export interface IssueChecked {
  answer: IssueAnswer;
  kept: string | null;
  note: string | null;
  by?: string | null;
  at?: string | null;
  batch_id?: string | null;
}

export type IssueAnswer = "a" | "b" | "both" | "neither";

export interface Issue {
  id: string;
  entity_id: string;
  entity: string | null;
  aspect: string;
  measure: string;
  headline: string;
  values: IssueValue[];
  difference: { abs?: number; pct?: number; abs_display?: string; pct_display?: string; between: [number, number] } | null;
  same_in: number;
  rank: number;
  rank_parts?: Record<string, number>;
  conflict_ids: string[];
  checked: IssueChecked | null;
}

export interface IssueCompany {
  entity_id: string;
  entity: string | null;
  top: number;
  issues: Issue[];
}

export interface IssueListing {
  status: "open" | "checked";
  count: number;
  shown: number;
  open: number;
  checked: number;
  explained: number;
  headline: string;
  companies: IssueCompany[];
  issues: Issue[];
  /** cg163: no conflicts base yet, one is being built — an empty list here means "not known yet" */
  building?: boolean;
  retry_after?: number;
  /** cg163: made from an older base while a newer one is built */
  updating?: boolean;
  as_of_event?: number;
}

/** PURE (cg163). The engine is still building the conflicts base: the answer is empty because
 * nothing is known yet, never because the documents agree. */
export function isBuilding(r: unknown): boolean {
  return !!r && typeof r === "object" && (r as { building?: unknown }).building === true;
}

/** PURE (cg163). When to ask again after a `building` answer: the engine's `retry_after` seconds,
 * kept between 2 s and 30 s (5 s when it names none). */
export function buildingDelayMs(r: unknown): number {
  const s = r && typeof r === "object" ? (r as { retry_after?: unknown }).retry_after : undefined;
  const sec = typeof s === "number" && Number.isFinite(s) ? s : 5;
  return Math.round(Math.min(30, Math.max(2, sec)) * 1000);
}

export interface IssueQuery {
  status?: "open" | "checked";
  limit?: number;
  entity?: string | null;
}

export function issuesPath(q: IssueQuery = {}): string {
  const parts = [`status=${q.status ?? "open"}`, `limit=${q.limit ?? 60}`];
  if (q.entity) parts.push(`entity=${enc(q.entity)}`);
  return `/api/v1/conflicts/issues?${parts.join("&")}`;
}

export interface CheckRequest {
  entity_id: string;
  aspect: string;
  answer: IssueAnswer;
  keep_value?: string;
  note?: string;
}

export interface CheckResult {
  batch_id: string;
  resolved: number;
}

export const issuesApi = {
  list: (q: IssueQuery = {}) => call<IssueListing>(issuesPath(q)),
  check: (req: CheckRequest) => call<CheckResult>("/api/v1/conflicts/check", req),
};

/** PURE. The request for "Checked — A is right" etc. "a"/"b" carry the VALUE that is right. */
export function checkRequest(issue: Pick<Issue, "entity_id" | "aspect" | "values" | "difference">, answer: IssueAnswer, note?: string): CheckRequest {
  const req: CheckRequest = { entity_id: issue.entity_id, aspect: issue.aspect, answer };
  if (answer === "a" || answer === "b") {
    const [i, j] = issue.difference?.between ?? [0, 1];
    const v = issue.values[answer === "a" ? i : j];
    if (v) req.keep_value = v.value;
  }
  const n = (note ?? "").trim();
  if (n) req.note = n;
  return req;
}

/** PURE. The quiet check choices for an issue, in the order shown. */
export function checkChoices(issue: Pick<Issue, "values" | "difference">): { answer: IssueAnswer; label: string; title: string }[] {
  const [i, j] = issue.difference?.between ?? [0, 1];
  const a = issue.values[i];
  const b = issue.values[j];
  const av = a ? shown(a) : valueLetter(i);
  const bv = b ? shown(b) : valueLetter(j);
  return [
    { answer: "a", label: `Checked — ${valueLetter(i)} is right`, title: `You checked and ${av} is right` },
    { answer: "b", label: `Checked — ${valueLetter(j)} is right`, title: `You checked and ${bv} is right` },
    { answer: "both", label: "Both valid", title: "Both are correct — they describe different things" },
    { answer: "neither", label: "Not a conflict", title: "These do not actually disagree" },
  ];
}

/** PURE. "A" / "B" / "C" — a value's letter is its position in the issue's value list. */
export function valueLetter(index: number): string {
  return String.fromCharCode(65 + Math.max(0, Math.min(index, 25)));
}

/** PURE. "Open at p.12" — the button on a source; falls back to a plain "Open". */
export function openAtLabel(s: Pick<IssueSource, "where">): string {
  const w = (s.where ?? "").trim();
  return w ? `Open at ${w}` : "Open";
}

/** PURE. "Checked — A is right (kept $41.0M)" for the Checked section. */
export function checkedLine(c: IssueChecked, issue: Pick<Issue, "values" | "difference">): string {
  const kept = c.kept != null && c.kept !== "" ? (issue.values.find((v) => v.value === c.kept) ? shown(issue.values.find((v) => v.value === c.kept)) : c.kept) : null;
  switch (c.answer) {
    case "a":
    case "b":
      return kept ? `Checked — ${kept} is right` : `Checked — ${valueLetter(c.answer === "a" ? (issue.difference?.between[0] ?? 0) : (issue.difference?.between[1] ?? 1))} is right`;
    case "both":
      return "Checked — both valid";
    default:
      return "Checked — not a conflict";
  }
}

/** PURE. A value's extra documents beyond the two shown: the "+ N more documents" expander. */
export function extraSources(v: Pick<IssueValue, "sources">, shownCount = 1): IssueSource[] {
  return v.sources.slice(shownCount);
}

/** PURE. Narrow a listing to issues one document takes part in (Activity / tray links). */
export function issuesForDocument(l: IssueListing | null, docId: string | null): IssueListing | null {
  if (!l || !docId) return l;
  const has = (i: Issue) => i.values.some((v) => v.sources.some((s) => s.doc_id === docId));
  const companies = l.companies.map((c) => ({ ...c, issues: c.issues.filter(has) })).filter((c) => c.issues.length);
  const issues = l.issues.filter(has);
  return { ...l, companies, issues, count: issues.length, shown: issues.length };
}

/** PURE. The quote split around a value as the person reads it ("$41.0M"), else as stored. */
export function markIssueValue(quote: string | null | undefined, v: Pick<IssueValue, "value" | "display">): { before: string; hit: string; after: string } {
  const a = markValue(quote, v.display);
  return a.hit ? a : markValue(quote, v.value);
}

/** PURE. The chip beside an issue's headline: "same disagreement in 3 documents" (only when > 2). */
export function sameInChip(issue: Pick<Issue, "same_in">): string | null {
  return issue.same_in > 2 ? `same disagreement in ${issue.same_in} documents` : null;
}

/** PURE. "N explained differences" — the quiet, collapsed line (null when there are none). */
export function explainedLine(n: number | null | undefined): string | null {
  const c = Number(n ?? 0);
  return c > 0 ? `${c} explained difference${c === 1 ? "" : "s"}` : null;
}

/** s8: where an issue sat in its company card, and where its company sat in the list */
export interface IssuePlace { within: number; company: number }
/** PURE (s8). Where `issue` sits now, to hand back to `putBackIssue` after an optimistic removal. */
export function issuePlace(l: IssueListing | null, issue: Pick<Issue, "id" | "entity_id">): IssuePlace {
  const company = Math.max(0, l?.companies.findIndex((c) => c.entity_id === issue.entity_id) ?? 0);
  const within = Math.max(0, l?.companies[company]?.issues.findIndex((x) => x.id === issue.id) ?? 0);
  return { within, company };
}

/** PURE (s8). Put ONE issue back into the open list where it was (a refused decision), keeping every other
 * change made since: a later decision that was recorded stays out. */
export function putBackIssue(l: IssueListing | null, issue: Issue, index: number, place?: IssuePlace): IssueListing | null {
  if (!l || l.issues.some((x) => x.id === issue.id)) return l;
  const issues = l.issues.slice();
  issues.splice(Math.max(0, Math.min(index, issues.length)), 0, issue);
  const companies = l.companies.map((c) => ({ ...c, issues: c.issues.slice() }));
  const co = companies.find((c) => c.entity_id === issue.entity_id);
  if (co) co.issues.splice(Math.max(0, Math.min(place?.within ?? co.issues.length, co.issues.length)), 0, issue);
  else companies.splice(Math.max(0, Math.min(place?.company ?? companies.length, companies.length)), 0, { entity_id: issue.entity_id, entity: issue.entity, top: issue.rank, issues: [issue] });
  return { ...l, issues, companies, count: issues.length, shown: issues.length, open: l.open + 1, checked: Math.max(0, l.checked - 1) };
}

/** PURE (s8). Put ONE question back into the listing (a refused answer), keeping later changes. */
export function putBackQuestion<Q extends { id: string }>(
  l: { questions?: Q[]; question_total?: number } | null,
  q: Q,
  index: number,
): typeof l {
  if (!l?.questions || l.questions.some((x) => x.id === q.id)) return l;
  const questions = l.questions.slice();
  questions.splice(Math.max(0, Math.min(index, questions.length)), 0, q);
  return { ...l, questions, question_total: (l.question_total ?? questions.length - 1) + 1 };
}
