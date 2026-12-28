// cg171 — Overview: the page a project opens on. A summary of the project and company in tabs:
// headline numbers, tables, a map. Design: ~/CanonGraph/Overview — design (2026-12-01).md.
//
// THE ENGINE CONTRACT (canongraph/overview/rest.py; one schema, tests/fixtures/overview.schema.json,
// checked against the engine's output and every mock scenario):
//   GET  /api/v1/overview                         → Overview  (a saved view, never computed on a request)
//   POST /api/v1/overview/pin        {doc_id, pinned}          → {doc_id, pinned}
//   POST /api/v1/overview/correct    {fact_id, value, note?}   → {fact: Fact}   (kept; never overwritten)
//   POST /api/v1/overview/correct/undo {fact_id}               → {fact: Fact}
//   POST /api/v1/overview/layout     {ops: LayoutOp[]} | {restore: true} → {layout}   (see layoutOps)
//   POST /api/v1/overview/questions  {block_id, question, shape, tab?} → {answer: Answer}   (state "asked";
//                                      the engine answers behind: the next read says "working", then the answer)
//   POST /api/v1/overview/analyses   {kind: "ai-opportunities"}  → {analysis: Analysis} (state "working")
//   POST /api/v1/overview/analyses/{id}/keep | /drop | /edit {points}  → {analysis}
//   POST /api/v1/overview/proposals/{id}/approve | /decline    → {applied}   (an AI app proposed a change)
//   "I'm caught up" and the new-since lines are the Briefing's: POST /api/v1/briefing/caught-up (reused);
//   a settled disagreement is undone with POST /api/v1/conflicts/undo (reused).
// Rules the engine keeps: a fact the key documents do not state is ABSENT (null / missing), never "0"
// or "-"; every Fact has a quote that was checked word for word; `also` holds the same fact stated
// differently by another key document for the same period; a corrected fact keeps its original;
// facts are re-checked when a key document changes; redaction drops every fact quoting a removed
// document. Everything below the types is PURE (tests/cg171-overview.test.ts).

import { dayText } from "./briefing";
import { conflictsShown } from "./features";
import type { RequestsView } from "./requests";

// ── the contract ─────────────────────────────────────────────────────────────────────────────

/** Every item on the page is one of three things (the rule that keeps it trustworthy). */
export type Mark = "documents" | "view" | "yours";

export interface Source {
  document: string;
  doc_id: string;
  /** page, sheet cell or slide: "p.6", "Summary!C14" */
  where: string | null;
  /** the exact words relied on (checked word for word) */
  quote: string;
  char_start?: number | null;
  char_end?: number | null;
}

export interface Alt {
  value: string;
  source: Source;
  /** a table's other value carries its own unit, basis and scope (cg185) */
  unit?: string | null;
  basis?: string | null;
  scope?: string | null;
  /** cg242: stated in words in the other document: the count read from it, and the sentence */
  note?: string | null;
  words?: boolean;
}

export interface Corrected {
  /** what the documents said before the person fixed it */
  original: Alt;
  at: string;
  note?: string | null;
  /** a later document that differs from the correction: the correction is flagged, never replaced */
  newer?: Alt | null;
}

export interface Fact {
  id: string;
  /** as written, digits only for numbers: "412.0", "1,840", "18" (the page aligns decimals) */
  value: string;
  unit?: string | null;
  /** as the document gives it: "FY2025" */
  period?: string | null;
  /** engine extras: what a correction attaches to, and actual / forecast */
  slot?: string;
  basis?: string | null;
  /** "group" or "segment": the table is not the company's own (cg185) */
  scope?: string | null;
  /** a line the statement lacks, taken from another table (cg185b) */
  filled_from_other_table?: boolean;
  /** how a filled line was reached: another sheet of the statement's document, or a document of the same perimeter */
  fill?: "same_document" | "same_perimeter";
  /** worked out by CanonGraph from other cells of the statement (cost of sales = net sales minus gross profit) */
  computed?: boolean;
  computed_from?: string[];
  source: Source;
  /** the same fact, stated differently by another key document for the same period */
  also?: Alt[];
  /** cg238: a figure a later document corrects (an errata note, an answers log): not current, not a rival, reachable here */
  corrected_by?: { value: string; unit?: string | null; by: string; source: Source }[];
  corrected?: Corrected | null;
  /** cg286: a summary table's own marks: the cell is written "TBD" / "n/a" (never a zero), is a forecast, or carries a star (its `note` is the footnote) */
  not_stated?: boolean;
  forecast?: boolean;
  starred?: boolean;
  /** cg242: the answer was stated in words ("nine employees and seven contractors"): the sentence, shown small under the count */
  note?: string | null;
  /** cg242: no count could be read from the words: the tile says "Stated in words" (small) and the sentence is the note */
  words?: boolean;
}

export interface Tile {
  key: string;
  label: string;
  /** null = the documents do not state it */
  fact: Fact | null;
  /** the first overview is still being prepared and this one is not read yet */
  pending?: boolean;
  /** one short plain line under the number: "3 plants, 2 offices" */
  detail?: string | null;
  /** cg186: a count the engine states itself (the Sites tile: the sites the Locations tab lists) */
  value?: string | null;
  /** cg186: the tab this tile opens */
  goto?: string | null;
}

export interface KeyDocument {
  doc_id: string;
  name: string;
  /** one line on what it covers */
  covers: string;
  pinned: boolean;
  /** engine extras: the role it was chosen for and why */
  role?: string | null;
  why?: string | null;
  priority?: number | null;
  /** cg201: the company the document itself says it is about (its own answer) */
  company?: string | null;
  /** cg242: what was read of it, in one short phrase ("6 of 6 sheets · 212 of 240 answered rows") */
  coverage?: string | null;
}

/** cg242: one row of "What was read for this page" */
export interface ReadRow {
  doc_id: string;
  name: string;
  kind: string;
  kind_label: string;
  /** what was read, one phrase; "" when nothing was */
  read: string;
  /** facts found, by section */
  facts: Record<string, number>;
  n_facts: number;
  /** why a document that fed nothing fed nothing (a closed list), else null */
  reason: string | null;
  key: boolean;
}

export interface ReadForPage {
  label: string;
  documents: number;
  fed: number;
  rows: ReadRow[];
  more: number;
  set_aside: number;
  /** cg286: the Financials part: the documents that fed it, those set aside from it and why, the share tables left out */
  financials?: FinancialsRead | null;
}

export interface FinancialsRead {
  fed: { doc_id: string; name: string; role: string }[];
  set_aside: { doc_id: string; name: string; why: string }[];
  share_tables_left_out: number;
}

const docs = (n: number) => `${n} document${n === 1 ? "" : "s"}`;

/** PURE. The closed line under the Financials table; null when there is nothing to say. */
export function financialsReadLine(f: FinancialsRead | null | undefined): string | null {
  if (!f || (!f.fed.length && !f.set_aside.length && !f.share_tables_left_out)) return null;
  const bits = [f.fed.length ? `${docs(f.fed.length)} used` : "", f.set_aside.length ? `${f.set_aside.length} set aside` : ""].filter(Boolean);
  return `Where these figures come from${bits.length ? ": " + bits.join(", ") : ""}`;
}

/** PURE. "2 share tables left out"; null for none. */
export function shareTablesLine(n: number | null | undefined): string | null {
  return n && n > 0 ? `${n} share table${n === 1 ? "" : "s"} left out` : null;
}

/** the closed line: "What was read for this page" with the counts */
export const readLine = (r: Pick<ReadForPage, "label" | "documents" | "fed">): string =>
  `${r.label}: ${r.fed} of ${r.documents} documents gave facts`;

/** "systems 12 · vendors 3" */
export function factsLine(f: Record<string, number>): string {
  const parts = Object.entries(f).filter(([, n]) => n > 0).map(([k, n]) => `${k} ${n}`);
  return parts.length ? parts.join(" · ") : "none";
}

/** cg201: the company the project is about: the person's word ("you") or the documents' answer */
export interface Subject {
  name: string;
  by: "you" | "documents";
  /** the document the name was taken from, when the documents gave it */
  source?: string;
  names?: string[];
}

/** cg201: documents set aside because they are about another company */
export interface OtherCompany {
  name: string;
  documents: { doc_id: string; name: string }[];
  /** cg228: the document compares several companies (a benchmark, a peer study): set aside as a whole */
  compares?: boolean;
  /** cg242: the document is published market research (an industry or sector report, a common-size table): about the market, not the company */
  market?: boolean;
}

/** "About: Larch Parking B.V." beside the project name */
export const aboutLabel = (s: Pick<Subject, "name">): string => `About: ${s.name}`;

/** the closed line under Key documents: "3 documents are about Alder Mobility, not Larch: not used on this page" */
export function setAsideLine(c: OtherCompany, subject: Pick<Subject, "name"> | null | undefined): string {
  const n = c.documents.length;
  if (c.market) return `${n} ${n === 1 ? "document is" : "documents are"} about the market, not ${subject ? subject.name : "the company"}: not used on this page`;
  if (c.compares) return `${n} ${n === 1 ? "document compares" : "documents compare"} several companies${subject ? `, not only ${subject.name}` : ""}: not used on this page`;
  return `${n} ${n === 1 ? "document is" : "documents are"} about ${c.name}${subject ? `, not ${subject.name}` : ""}: not used on this page`;
}

/** cg217 / cg225: an older version that holds figures its latest version does not (a count, never the figures) */
export interface OlderVersion {
  document: string;
  latest: string;
  facts: number;
  doc_id: string;
  latest_id: string;
}

const figures = (n: number): string => `${n.toLocaleString("en-US")} ${n === 1 ? "figure" : "figures"}`;

/** the closed line under Key documents: "2 older versions hold figures their latest version does not: this page reads the latest only" */
export function olderVersionsLine(list: OlderVersion[]): string {
  const n = list.length;
  return `${n} older ${n === 1 ? "version holds figures its" : "versions hold figures their"} latest version does not: this page reads the latest only`;
}

/** one row of that list, after the older document's name: "holds 12 figures that Plan v2.xlsx does not" */
export const olderVersionRow = (v: OlderVersion): string => `holds ${figures(v.facts)} that`;

export const NAME_MAX = 120;
export const ALIASES_MAX = 10;

/** the About form: the name and the other names (separated by commas or semicolons), checked before anything is sent */
export function parseSubject(name: string, others: string): { ok: true; name: string; aliases: string[] } | { ok: false; error: string } {
  const n = name.replace(/\s+/g, " ").trim();
  if (!n) return { ok: false, error: "Type the company's name." };
  if (n.length > NAME_MAX) return { ok: false, error: `A company name can be at most ${NAME_MAX} characters.` };
  const aliases = others.split(/[,;\n]/).map((x) => x.replace(/\s+/g, " ").trim()).filter(Boolean);
  if (aliases.length > ALIASES_MAX || aliases.some((a) => a.length > NAME_MAX)) return { ok: false, error: `At most ${ALIASES_MAX} other names of ${NAME_MAX} characters each.` };
  return { ok: true, name: n, aliases };
}

/** a tile shows at most ONE other value; the rest are "N more in the sources", opened by the pop-up */
export function tileOthers(fact: Pick<Fact, "also">): { first: Alt | null; more: number } {
  const a = fact.also ?? [];
  return { first: a[0] ?? null, more: Math.max(0, a.length - 1) };
}
export const moreInSources = (n: number): string => `${n} more in the sources`;

/** cg188: a date on the project's timeline, set by the person (typed, or taken from the documents) */
export interface KeyDate {
  id: string;
  label: string;
  /** YYYY-MM-DD, YYYY-MM or YYYY */
  date: string;
  note: string;
  by: "you" | "accepted";
  precision: "day" | "month" | "year";
  state: "past" | "today" | "upcoming";
  in_days?: number;
  /** present while its document is still in the project */
  source?: Source;
}

/** cg188: a date the documents state; never on the timeline until the person accepts it */
export interface DateSuggestion {
  sid: string;
  date: string;
  label: string;
  source: Source;
}

export interface FinancialMetric {
  id: string;
  label: string;
  /** "EUR m", "%", "FTE": shown in the row label */
  unit: string | null;
  /** by period; a missing or null period is "not stated" */
  cells: Record<string, Fact | null>;
  /** cg185, engine extras of a P&L line: revenue | cost | opex | profit | other */
  group?: string | null;
  line?: string | null;
  /** "table": read from a table's cells; "passage": a figure quoted from a passage (it filled a line the tables did not give) */
  from?: "table" | "passage";
  /** change on the year before, a fraction (0.1 = +10%), worked out by CanonGraph, not stated by any document; null = none to give */
  yoy?: Record<string, number | null>;
  yoy_computed?: boolean;
  /** where a change compares two bases: { FY2026: "budget vs actual" } */
  yoy_basis?: Record<string, string>;
}

export interface PnlStatement {
  doc_id: string;
  document: string;
  sheet: string | null;
  lines: number;
  years: number;
  chosen: boolean;
}

/** the table a P&L is read from, and how it was chosen: anchor (matches a stated revenue), consensus
 * (the perimeter most documents agree on), choice (the person's), rank (no complete statement) */
export interface PnlSpine {
  table: string;
  document: string;
  doc_id: string;
  sheet: string | null;
  statement: boolean;
  how: "anchor" | "consensus" | "choice" | "rank";
  candidates: number;
  anchor?: { matched: boolean; fact: string | null; period: string; document: string | null };
  consensus?: { documents: number; of: number };
}

export interface FinancialColumn {
  id: string;
  label: string;
  year: number | null;
  part: string;
  /** "actual" | "budget" | "forecast" | null (not stated: shown without a label) */
  basis: string | null;
  unit: string | null;
}

export interface FinancialsData {
  periods: string[];
  metrics: FinancialMetric[];
  /** function costs from documents that state no net sales (scope unknown), shown apart (cg185c) */
  other_costs?: { metrics: (FinancialMetric & { source?: { document: string; doc_id: string; sheet: string | null } })[] } | null;
  columns?: FinancialColumn[];
  /** the tables a P&L was read from (cg185) */
  pnl?: { tables: { document: string; doc_id: string; sheet: string | null; matched: number; unmatched: number; role?: string }[]; unmapped_rows: number; partial_periods: number; other_perimeters?: number; other_company_tables?: number; spine?: PnlSpine; statements?: PnlStatement[] } | null;
  /** cg242: no statement table of the company's own: only the figures its documents quote in a sentence, labelled so */
  passages?: { label: string; note: string } | null;
}

/** cg227: the business's own key measures, by fiscal year, each cell cited (engine: overview/kpi.py) */
export interface KeyMeasurePeriod {
  id: string;
  label: string;
  year: number;
  part: string;
  /** "actual" | "budget" | "forecast" | null (the years differ or none is stated) */
  basis: string | null;
}

export interface KeyMeasureRow {
  id: string;
  label: string;
  unit: string | null;
  /** by period; a missing or null period is "not stated". A cell's `also` holds another document's different value. */
  cells: Record<string, Fact | null>;
  /** other ways the table writes this measure */
  also: string[];
}

export interface KeyMeasures {
  periods: KeyMeasurePeriod[];
  rows: KeyMeasureRow[];
  tables: { document: string; doc_id: string; sheet: string | null; rows: number; role: string }[];
  left_out: { partial_periods?: number; statement_lines?: number; headcount_rows?: number; not_measures?: number; other_company_tables?: number; older_version_tables?: number; repeated_rows?: number; earlier_years?: number; more_rows?: number };
  /** rows the person called "not a key measure": they can bring them back */
  hidden?: { id: string; label: string }[];
}

export type TechCategory = "erp" | "crm" | "hr" | "finance" | "data" | "infrastructure" | "security" | "industry" | "other";

export interface System {
  id: string;
  category: TechCategory;
  name: string;
  hosting: string | null;
  notes: string | null;
  source: Source;
  /** cg228: the shorter names this system is also written as, and the sources of every name */
  also_written?: string[];
  sources?: Source[];
  /** cg306: a name only heard on a call (no document spells it) */
  heard_only?: boolean;
}

/** cg228: a system a document says is not in use today (retired, planned, a pilot) or a vendor offers */
export interface ClosedSystem {
  id: string;
  category: TechCategory;
  name: string;
  vendor?: string | null;
  state: string;
  state_class: "retired" | "planned" | "offered";
  source: Source;
}

/** cg228: a site a table or document says is closed, sold, planned or not yet open */
export interface ClosedSite {
  id: string;
  name: string;
  country: string;
  state: string;
  state_class: "closed" | "planned";
  sources: Source[];
}

/** the closed line over a group: "3 systems are not in use: ..." */
export function closedLine(kind: "systems" | "sites" | "people", n: number): string {
  if (kind === "people") return `${n} ${n === 1 ? "other person is" : "other people are"} named: not the company's, not counted`;
  if (kind === "systems") return `${n} ${n === 1 ? "system is" : "systems are"} not in use today: not counted`;
  return `${n} ${n === 1 ? "site is" : "sites are"} closed or planned: not counted`;
}

export interface Site {
  id: string;
  name: string;
  country: string;
  /** null when the city is not certain in the place list: the site is listed without a dot */
  lat: number | null;
  lon: number | null;
  kind?: "plant" | "office" | "other";
  /** what is there: "Cold forming and heat treatment" */
  what: string;
  headcount: Fact | null;
  source: Source;
  /** cg186: how many table rows name this site, in how many tables, and up to 3 of their cells */
  rows?: number;
  tables?: number;
  sources?: Source[];
  /** cg213: the company's own name(s) for this site, when a named site was found to be this city */
  label?: string;
  labels?: string[];
  /** cg217: a city with two or more named sites is one dot; each named site is listed under it */
  under?: string;
  children?: string[];
  /** cg186b: a site named in a table column (not a gazetteer place) */
  named?: boolean;
  /** a named site several tables use (or one placed by a city in its name) is counted; a name in
   * ONE table may be any category that column holds, so it is listed apart and not counted */
  support?: "several" | "one";
  /** "name": the dot is placed by the city inside the site's name */
  placed_by?: "name" | null;
  /** the table column behind each source, aligned with `sources` */
  exclude?: ColumnRef[];
}

/** a table column the person can leave out of the Locations ("not one of our locations") */
export interface ColumnRef {
  doc_id: string;
  sheet: string;
  column: string;
}

/** cg186: a country named in a table with no city beside it */
export interface CountryPresence {
  country: string;
  iso: string;
  rows: number;
  tables: number;
  sources: Source[];
  exclude?: ColumnRef[];
}
export interface UnplacedValue {
  value: string;
  rows: number;
  source: Source | null;
  exclude?: ColumnRef | null;
}
export interface LocationMore {
  countries: CountryPresence[];
  unplaced: UnplacedValue[];
  /** values past the 50 listed */
  unplaced_more: number;
  columns: number;
  /** cg228: "Closed or planned": never counted, never placed as a current site */
  closed?: ClosedSite[];
  /** cg186b: tables of other parties (customers, vendors ...) not counted, and the columns the person left out */
  left_out?: { other_parties: number; other_company_tables?: number; excluded: (ColumnRef & { document: string })[] };
}

export interface Customer {
  id: string;
  name: string;
  /** what they buy / which segment */
  what?: string | null;
  /** share of revenue, as a percent number ("18"), unit "%" */
  share: Fact | null;
  source: Source;
  /** cg238: a contract row of a register (its type and when it renews), cited to the renewal cell */
  contract?: string;
  contract_source?: Source;
  /** cg306: a name only heard on a call (no document spells it) */
  heard_only?: boolean;
}

export interface ProductLine {
  id: string;
  label: string;
  items: { id: string; name: string; detail?: string | null; source: Source; heard_only?: boolean }[];
}

export interface Appearance {
  label: string;
  kind: "document" | "call";
  source?: Source | null;
}

export interface Person {
  id: string;
  name: string;
  role: string;
  organisation: string;
  appears: Appearance[];
  also_written?: string[];
  /** cg228: the older documents' titles of a person whose newest document gives another */
  also_roles?: string[];
}

export interface HeadcountRow {
  id: string;
  label: string;
  count: Fact | null;
  /** cg306: a name only heard on a call (no document spells it) */
  heard_only?: boolean;
}

export interface Vendor {
  id: string;
  name: string;
  purpose: string;
  /** a number, unit "EUR k" */
  annual_cost: Fact | null;
  /** an ISO date */
  renewal: Fact | null;
  source: Source;
  /** cg306: a name only heard on a call (no document spells it) */
  heard_only?: boolean;
}

export type AnswerShape = "value" | "list" | "table";
export type AnswerState = "asked" | "working" | "answered" | "not_stated" | "needs_reading";

/** The engine's answer to a "Your question" block, kept by the block's id. */
export interface Answer {
  block_id: string;
  question: string;
  shape: AnswerShape;
  state: AnswerState;
  value?: Fact | null;
  items?: Fact[];
  table?: { columns: string[]; rows: { id: string; cells: string[]; source: Source }[] } | null;
}

export interface AnalysisPoint {
  id: string;
  kind: "opportunity" | "risk";
  title: string;
  text: string;
  /** ids of the facts it rests on */
  rests_on: string[];
}

export interface Analysis {
  id: string;
  kind: "ai-opportunities";
  title: string;
  /** working: being written; draft: written, not kept yet; kept */
  state: "working" | "draft" | "kept";
  written_at?: string | null;
  points: AnalysisPoint[];
}

/** What a proposed block carries (a note, a question or a panel; the engine checked every word). */
export interface ProposedBlock {
  kind: "note" | "question" | "panel" | "text" | "diagram";
  title?: string;
  text?: string;
  question?: string;
  panel?: string;
  /** cg324: a written section's or a diagram's content */
  content?: unknown;
}

export type ProposalOp =
  | { type: "add_tab"; title: string; blocks?: ProposedBlock[] }
  | { type: "add_block"; tab_id: string; block: ProposedBlock | SavedBlock }
  | { type: "rename_tab"; tab_id: string; title: string }
  | { type: "edit_note"; block_id: string; text: string }
  | { type: "add_date"; date: string; label: string; note?: string; source?: { doc_id: string; where?: string } }
  // cg309: everything a person can do on the page, an AI app (or the "Change this page" box) can propose
  | { type: "hide_tab" | "show_tab" | "remove_tab"; tab_id: string }
  | { type: "move_tab"; tab_id: string; to?: number; before?: string }
  | { type: "hide_block" | "show_block" | "remove_block"; block_id: string }
  | { type: "move_block"; block_id: string; tab_id?: string; to?: number; before?: string }
  | { type: "set_width"; block_id: string; width: "full" | "half" }
  | { type: "rename_block"; block_id: string; title: string }
  | { type: "edit_question"; block_id: string; text?: string; shape?: "value" | "list" | "table" }
  | { type: "restore_default" }
  | { type: "edit_content"; block_id: string; content: unknown }
  | { type: "correct_fact"; fact_id: string; value: string; note?: string; doc_id?: string }
  | { type: "remove_row"; table: string; row_id: string; reason: string; note?: string; name?: string };

/** cg309: one op of a proposal in plain words (written by the engine, from the page's own names). */
export interface ProposalStep {
  text: string;
  /** cg324: a line of a written section or a diagram also carries its content, so the card can draw it */
  lines?: { k: string; t: string; kind?: "text" | "diagram"; content?: unknown }[];
  before?: string;
  after?: string;
}

/** An AI app asked to change the page; it waits for the person (as a panel proposal does). */
export interface Proposal {
  id: string | number;
  by: string;
  at: string | null;
  /** what the AI app said it is for (at most 300 characters) */
  summary: string;
  op: ProposalOp;
  /** cg309: every op of the proposal, in the order they are applied (one for an older proposal) */
  ops?: ProposalOp[];
  /** cg309: each op in plain words, in the same order */
  steps?: ProposalStep[];
  /** cg309: the "Change this page" box wrote it from the person's sentence (not an AI app) */
  drafted?: boolean;
  /** cg328: why it waits when CanonGraph could not check it: the checks that failed, in plain words */
  held?: string[];
  /** false when what it points at has gone (a tab removed meanwhile): it can only be dismissed */
  applies?: boolean;
  /** the title of the tab the change goes to, or is renamed from */
  tab_title?: string | null;
  /** edit_note: the note as it is now */
  note_title?: string | null;
  current_text?: string;
}

/** What the approval card says, in plain words. `before` / `after` (edit_note) go one above the other. */
export interface ProposalCard {
  headline: string;
  before?: string;
  after?: string;
  /** the card says it no longer applies and offers Dismiss only */
  gone: boolean;
  /** cg202: every other word the approval would write (a new tab's blocks, a note's full text and
   * title, a date's note), one per line, so what is approved is what was shown */
  lines?: { k: string; t: string; kind?: "text" | "diagram"; content?: unknown }[];
  /** cg309: a proposal of several ops (or one of the newer ops) lists each, in order */
  steps?: ProposalStep[];
}

const OLD_OPS = ["add_tab", "add_block", "rename_tab", "edit_note", "add_date"];

function blockLines(b: ProposedBlock, n?: number): { k: string; t: string; kind?: "text" | "diagram"; content?: unknown }[] {
  const at = n === undefined ? "" : ` ${n}`;
  if (b.kind === "text") return [{ k: `Written section${at}`, t: "", kind: "text", content: b.content }];
  if (b.kind === "diagram") return [{ k: `Diagram${at}`, t: "", kind: "diagram", content: b.content }];
  if (b.kind === "note") return [{ k: `Note${at}${b.title ? ` \u201c${b.title}\u201d` : ""}`, t: b.text ?? "" }];
  if (b.kind === "question") return [{ k: `Question${at}`, t: b.question ?? "" }];
  return [{ k: `Panel${at}`, t: b.panel ?? "" }];
}

const clip = (t: string, n: number) => {
  const one = t.replace(/\s+/g, " ").trim();
  return one.length > n ? `${one.slice(0, n).trimEnd()}\u2026` : one;
};

/** PURE. The plain words of one proposal's approval card. */
export function proposalCard(p: Proposal): ProposalCard {
  const op = p.op;
  const gone = p.applies === false;
  const many = (p.ops?.length ?? 1) > 1;
  if (p.steps?.length && (many || !OLD_OPS.includes(op.type))) {
    const n = p.steps.length;
    return { headline: n === 1 ? p.steps[0].text : `Change the page: ${n} changes, applied in this order`, gone, steps: p.steps };
  }
  const tab = p.tab_title || (op.type === "add_block" || op.type === "rename_tab" ? op.tab_id : "");
  let headline = p.summary;
  let before: string | undefined;
  let after: string | undefined;
  let lines: { k: string; t: string; kind?: "text" | "diagram"; content?: unknown }[] = [];
  if (op.type === "add_tab") {
    const n = op.blocks?.length ?? 0;
    lines = (op.blocks ?? []).flatMap((b, i) => blockLines(b, i + 1));
    headline = `Add a tab \u201c${op.title}\u201d${n ? ` with ${n} block${n === 1 ? "" : "s"}` : ""}`;
  } else if (op.type === "add_block") {
    const b = op.block as ProposedBlock;
    if (b.kind !== "panel") lines = blockLines(b);
    if (b.kind === "note") headline = `Add a note to ${tab}: ${clip(b.text ?? "", 140)}`;
    else if (b.kind === "question") headline = `Add a question to ${tab}: ${clip(b.question ?? "", 140)}`;
    else if (b.kind === "text") headline = `Add a written section to ${tab}`;
    else if (b.kind === "diagram") headline = `Add a diagram to ${tab}`;
    else if (b.kind === "panel") headline = `Add the panel \u201c${b.panel ?? ""}\u201d to ${tab}`;
  } else if (op.type === "rename_tab") {
    headline = `Rename the tab \u201c${tab}\u201d to \u201c${op.title}\u201d`;
  } else if (op.type === "edit_note") {
    headline = `Replace the text of the note \u201c${p.note_title || op.block_id}\u201d`;
    before = p.current_text ?? "";
    after = op.text;
  } else if (op.type === "add_date") {
    headline = `Add ${dateText(op.date)} \u201c${op.label}\u201d to your timeline`;
    if (op.note) lines = [{ k: "Note", t: op.note }];
  }
  return { headline, before, after, gone, ...(lines.length ? { lines } : {}) };
}

/** PURE. A long old / new text is collapsed on the card. */
export const LONG_TEXT = 280;

/** A disagreement the person settled: what they decided, their reason, and the id Undo takes. */
export interface Decision {
  id: string;
  question: string;
  answer: string;
  reason: string;
  at: string;
}

export type OverviewKind = "deal" | "general" | "account";

export interface OverviewHeader {
  project: string;
  kind: OverviewKind;
  /** why it is laid out as a client account: "person" | "description" | "name" | "reading" */
  account_why?: string | null;
  /** building: the first overview is being prepared */
  state: "ready" | "building" | "empty";
  as_of: string;
  /** off: Reading is switched off, so no summary or numbers */
  /** "sample": the sample project (its facts are replayed; Reading itself stays off) */
  reading: "on" | "off" | "sample";
  progress?: { answered: number; of: number } | null;
  /** cg194: documents in the project, when the page would otherwise say there are none */
  documents?: number;
  /** cg194: files are still being read into the project */
  importing?: boolean;
  /** cg201: the company the project is about (null: no key document states one) */
  subject?: Subject | null;
  /** cg249: the sample project (invented data, facts prepared in advance); `sample_note` is the line under the title */
  sample?: boolean;
  sample_note?: string;
  /** cg311: the project's Reading provider a "Change this page" request goes to; absent when none would */
  change_on?: boolean;
  change_to?: { id: string; label: string };
  /** cg313: the box's own disclosure (shown once, per provider), its version, and whether it is still to be agreed */
  change_agreement?: { text: string; version: string; needs_agreement: boolean };
}

/** cg297: one statement of "What we understand so far". Only a stated one is a fact a source says. */
export type UnderstandingMark = "stated" | "note" | "deduced" | "assumed";
export interface Statement {
  id: string;
  text: string;
  mark: UnderstandingMark;
  /** stated, or from a note: the source and its words */
  source?: { doc_id: string | null; name: string | null; quote: string | null; where?: string | null };
  /** deduced: why, and the statements it rests on; assumed: why and what would confirm it */
  why?: string;
  from?: string[];
  confirm?: string;
  /** cg305: its only source is the older side of a later_version link: shown "from an earlier version" */
  earlier?: boolean;
  history: { at: string; note: string | null }[];
}
export interface RereadChange {
  id: string;
  run: string;
  at: string;
  kind: string;
  summary: string;
  evidence: { doc_id?: string | null; name?: string | null; quote?: string | null; where?: string | null }[];
  undone: boolean;
}
export interface Understanding {
  statements: Statement[];
  questions: { id: string; text: string }[];
  changes: { n: number; since: string | null; recent: RereadChange[]; runs: string[] };
}

/** cg297: the words in front of a statement. A deduction and an assumption are never shown as facts. */
export const UNDERSTANDING_MARKS: Record<UnderstandingMark, string> = { stated: "Stated", note: "From a note", deduced: "Deduced", assumed: "Assumed" };

/** cg305: the words beside a statement whose only source has a later version. */
export const EARLIER_VERSION_WORDS = "from an earlier version";

/** cg297: the line under the block, closed until the person opens it. */
export function rereadingLine(c: Understanding["changes"]): string {
  return `Re-reading: ${c.n} ${c.n === 1 ? "change" : "changes"}${c.since ? ` since ${dateText(c.since)}` : ""}`;
}

/** cg297: the most recent run that still has a change to undo, so "Undo this run" has a target. */
export function lastRunWithChanges(c: Understanding["changes"]): string | null {
  return c.recent.find((x) => !x.undone)?.run ?? null;
}

export interface Overview {
  header: OverviewHeader;
  /** ONE line saying what the project is */
  one_line: Fact | null;
  tiles: Tile[];
  key_documents: KeyDocument[];
  key_dates: KeyDate[];
  date_suggestions?: DateSuggestion[];
  /** cg318: the rows the person called wrong (with what each also took out) and the marks on rows, by row id */
  removed_rows?: RemovedRow[];
  row_marks?: Record<string, RowMark>;
  /** cg318 B: how many rows on the page rest on one source */
  one_source_count?: number;
  financials: FinancialsData | null;
  /** cg227: the operating measures the documents present as key measures, by year; absent when there are none */
  key_measures?: KeyMeasures | null;
  technology: System[];
  /** cg228: systems not in use today, with their state as written */
  technology_closed?: ClosedSystem[];
  /** cg238: people the documents name who are not the company's (a parent's executive, an adviser's or vendor's staff, an expert), with who they are with as written */
  people_other?: Person[];
  locations: Site[];
  location_more?: LocationMore;
  /** cg201: documents set aside because they are about another company */
  other_companies?: OtherCompany[];
  /** cg217: what the page did not read; older versions with figures of their own are named, never their figures */
  left_out?: { older_version_only: OlderVersion[] };
  /** cg242: what was read for this page, per document */
  read_for_page?: ReadForPage | null;
  /** cg286: one sentence when no statement of the company's own figures was found */
  financials_note?: string | null;
  customers: Customer[];
  /** cg213: answers that name a segment or end market, not a customer: plain text under the table, not counted */
  customer_segments?: { id: string; name: string; source: Source }[] | null;
  products: ProductLine[];
  people: Person[];
  headcount: HeadcountRow[];
  vendors: Vendor[];
  /** cg320: the project's request list(s) kept live; null (or absent) = no request list, no Requests tab */
  requests?: RequestsView | null;
  answers: Record<string, Answer>;
  analyses: Analysis[];
  proposals: Proposal[];
  /** cg297: what re-reading understands so far; absent until it has read something. It feeds nothing else on the page. */
  understanding?: Understanding | null;
  /** the disagreements the person settled, newest first (the Conflicts screen is hidden) */
  decisions: Decision[];
  /** the person's page; null = the app's default layout */
  layout: SavedLayout | null;
  /** cg324: the page as the engine draws it: a written section's or a diagram's block carries `data` (the content with
   *  each citation's document name, "as of", the documents cited that changed since, what was forgotten) */
  page?: { tabs: { id: string; title?: string; blocks: { id: string; kind?: string; key?: string; title?: string; width?: Width; data?: unknown; direct?: import("./direct").DirectMark }[] }[] };
  /** cg328: what AI apps added without asking, newest first (the Overview's own "recent changes") */
  recent_changes?: { id: string; by: string | null; at: string | null; text: string; undone: boolean; undo: boolean }[];
  /** cg324: saved panels on no tab: the Overview's own "Panels" tab holds them */
  unplaced_panels?: { name: string; title: string }[];
  /** cg373: set up like the last project of the same kind (while that is in force); `items` are counts only, no project name; `undo`: this reader may take it back */
  carried?: Carried | null;
}

export interface Carried {
  at: string | null;
  items: Record<string, number>;
  undo: boolean;
}

/** cg373: the one quiet line at the top of the Overview, or null when the page is not set up like another project. Names no project. */
export const carriedLine = (c: Carried | null | undefined): string | null => (c ? "Set up like your last project of this kind." : null);

// the saved layout (stored with the project like any other action of the person)
export type BuiltinKey = "decisions" | "tiles" | "keydocs" | "keydates" | "newsince" | "ai" | "financials" | "technology" | "locations" | "customers" | "customer_types" | "products" | "people" | "headcount" | "vendors" | "reading" | "requests" | "week";
export type BlockKind = "builtin" | "question" | "panel" | "note" | "analysis" | "text" | "diagram" | "account_facts" | "account_focus" | "sentiment_chart" | "people_tree" | "companies" | "account_opps" | "linked_work";
export type Width = "full" | "half";

export interface SavedBlock {
  id: string;
  kind: BlockKind;
  key?: BuiltinKey;
  width?: Width;
  hidden?: boolean;
  /** question */
  question?: string;
  shape?: AnswerShape;
  /** panel: the saved panel's name */
  panel?: string;
  /** note */
  text?: string;
  /** analysis: its id */
  analysis?: string;
  /** cg324: a written section's or a diagram's content (a citation holds no word of a document), who made it, when */
  content?: unknown;
  by?: string;
  at?: string;
}

export interface SavedTab {
  id: string;
  title?: string;
  hidden?: boolean;
  /** made by the person (not one of the app's tabs) */
  custom?: boolean;
  blocks: SavedBlock[];
}

export interface SavedLayout {
  v: 1;
  tabs: SavedTab[];
}

// ── words ────────────────────────────────────────────────────────────────────────────────────

/** A fact the documents do not state (never a zero, never a dash). */
export const NOT_STATED = "Not stated in the key documents";
/** the same, for a table cell (the full words are in its title and label) */
export const NOT_STATED_SHORT = "Not stated";
/** cg286: a summary table's own "TBD" or "n/a" cell */
export const NOT_STATED_LOWER = "not stated";
/** while the first overview is still being prepared */
export const STILL_READING = "Still reading";

export const MARK_WORDS: Record<Mark, string> = {
  documents: "From the documents",
  view: "The app's view",
  yours: "Yours",
};
export const MARK_HINTS: Record<Mark, string> = {
  documents: "Quoted from your documents; checked when they change.",
  view: "A judgment the app wrote from the facts. The facts it rests on are listed.",
  yours: "Written or corrected by you.",
};

/** cg380: said once for the page; a block carries a mark of its own only when it is something else */
export const PAGE_MARK_LINE = "From your documents unless marked. Click a value to see its source.";
export const blockMark = (m: Mark): Mark | null => (m === "documents" ? null : m);

/** PURE. What a fact is: the person's correction is theirs; everything else is from the documents. */
export function markOfFact(f: Pick<Fact, "corrected"> | null | undefined): Mark {
  return f?.corrected ? "yours" : "documents";
}

/** PURE. What a block is. A note is the person's; an analysis is the app's view; the rest are cited. */
export function markOfBlock(kind: BlockKind): Mark {
  return kind === "note" || kind === "text" || kind === "diagram" || kind === "linked_work" ? "yours" : kind === "analysis" ? "view" : "documents";
}

/** PURE. "Information Memorandum" from "Information Memorandum.pdf" */
export function docShort(name: string): string {
  return name.replace(/\.(pdf|docx?|xlsx?|pptx?|csv|md|txt|eml)$/i, "");
}

/** PURE. "Information Memorandum, p.6" */
export function sourceLabel(s: Pick<Source, "document" | "where">): string {
  return `${docShort(s.document)}${s.where ? ", " + s.where : ""}`;
}

/** PURE. A fact's value with its unit, for a sentence or a title: "EUR 412.0m" is not guessed;
 * the unit follows the number as written: "412.0 EUR m". */
export function factText(f: Pick<Fact, "value" | "unit" | "period">): string {
  return [f.value, f.unit].filter(Boolean).join(" ") + (f.period ? ` (${f.period})` : "");
}

// ── numbers ──────────────────────────────────────────────────────────────────────────────────

/** PURE. 1840 from "1,840"; null when the text is not a plain number. */
export function parseNum(v: string | null | undefined): number | null {
  if (v == null) return null;
  const t = String(v).trim().replace(/,/g, "");
  return /^-?\d+(\.\d+)?$/.test(t) ? Number(t) : null;
}

/** PURE. Digits after the point in the text as written ("412.0" -> 1, "1,840" -> 0). */
export function decimalsOf(v: string): number {
  const m = /\.(\d+)$/.exec(String(v).trim());
  return m ? m[1].length : 0;
}

/** PURE. A number with thousands separators and a fixed number of decimals; other text unchanged. */
export function formatNum(v: string, decimals: number): string {
  const n = parseNum(v);
  if (n == null) return v;
  return n.toLocaleString("en-GB", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
}

/** PURE. The values of one row written with the same number of decimals, so right-aligned they
 * line up on the point. Non-numbers stay as they are. */
export function alignDecimals(values: (string | null | undefined)[]): (string | null)[] {
  const d = Math.max(0, ...values.map((v) => (v == null || parseNum(v) == null ? 0 : decimalsOf(v))));
  return values.map((v) => (v == null ? null : formatNum(v, d)));
}

/** PURE. "31 Mar 2027" from an ISO date, "Mar 2027" from a month, "2027" from a year; the text unchanged when it is not a date. */
export function dateText(iso: string | null | undefined): string {
  if (!iso) return "";
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (m) {
    const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
    return `${dayText(d.toISOString())} ${m[1]}`;
  }
  const mo = /^(\d{4})-(\d{2})$/.exec(iso);
  if (mo && Number(mo[2]) >= 1 && Number(mo[2]) <= 12) return `${MONTHS[Number(mo[2]) - 1]} ${mo[1]}`;
  return iso;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export const BAD_DATE = "Write the date as a day (2027-03-31), a month (2027-03) or a year (2027).";

/** PURE. What the person typed in the date field (the engine checks it again): a day, a month or a year. */
export function parseDateInput(text: string): { ok: true; value: string; precision: "day" | "month" | "year" } | { ok: false; error: string } {
  const t = text.trim();
  const m = /^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$/.exec(t);
  if (!m || Number(m[1]) < 1000) return { ok: false, error: t ? BAD_DATE : "Add the date." };
  const y = Number(m[1]);
  if (m[2] === undefined) return { ok: true, value: m[1], precision: "year" };
  const mo = Number(m[2]);
  if (mo < 1 || mo > 12) return { ok: false, error: `${t} is not a real date. ${BAD_DATE}` };
  if (m[3] === undefined) return { ok: true, value: `${m[1]}-${m[2]}`, precision: "month" };
  const d = Number(m[3]);
  if (d < 1 || d > new Date(y, mo, 0).getDate()) return { ok: false, error: `${t} is not a real date. ${BAD_DATE}` };
  return { ok: true, value: t, precision: "day" };
}

/** PURE. The first day a stored date covers, as YYYY-MM-DD (a month: its first day; a year: 1 January). */
export function sortDay(date: string): string {
  return date.length === 4 ? `${date}-01-01` : date.length === 7 ? `${date}-01` : date;
}

/** PURE. The timeline in date order (the order added breaks a tie). */
export function sortDates<T extends { date: string }>(dates: T[]): T[] {
  return dates.map((d, i) => ({ d, i })).sort((a, b) => sortDay(a.d.date).localeCompare(sortDay(b.d.date)) || a.i - b.i).map((x) => x.d);
}

/** PURE. The id of the next date still ahead (today counts), or null. */
export function nextDateId(dates: KeyDate[]): string | null {
  return sortDates(dates).find((d) => d.state !== "past")?.id ?? null;
}

/** PURE. "today", "in 12 days", "in 1 day" for a date still ahead and counted in days; "" otherwise. */
export function whenText(d: Pick<KeyDate, "state" | "in_days">): string {
  if (d.state === "today") return "today";
  if (d.state === "upcoming" && typeof d.in_days === "number") return d.in_days === 1 ? "in 1 day" : `in ${d.in_days} days`;
  return "";
}

// ── tables ───────────────────────────────────────────────────────────────────────────────────

export type TableCell =
  | { kind: "text"; text: string; title?: string; strong?: boolean }
  /** a number or text value with its source; `fact` null = not stated. `also` values are drawn under it. */
  | { kind: "fact"; fact: Fact | null; text: string | null; also: { text: string; alt: Alt }[]; numeric: boolean; missing: boolean;
      /** the change on the year before ("+10.2%"), muted under the value; null = none */ yoy?: string | null;
      /** another table says something else: a marker, the pop-up lists it */ differs?: string | null;
      /** where the change compares two bases ("budget vs actual") */ yoyNote?: string | null;
      /** from another table than the statement the page is read from */ filled?: boolean;
      /** the title of the filled marker: where it was reached */ filledNote?: string | null;
      /** worked out by CanonGraph, not stated: "net sales minus gross profit" */ computed?: string | null;
      /** cg286: a word beside the number ("forecast") */ mark?: string | null;
      /** cg286: the cell keeps its star; the note is its footnote */ star?: boolean; starNote?: string | null }
  | { kind: "bar"; fact: Fact | null; text: string | null; pct: number | null }
  | { kind: "sources"; items: Appearance[] }
  | { kind: "source"; source: Source };

export interface TableColumn {
  key: string;
  label: string;
  align: "left" | "right";
  /** a fixed share of the table, when columns should line up (the years) */
  width?: string;
  /** a second, muted line in the header: "Actual · EUR k" */
  sub?: string;
}

export interface TableRow {
  id: string;
  /** a heading row above this row when it differs from the previous row's */
  group?: string;
  cells: Record<string, TableCell>;
  /** cg306: a small line under the row's name (a name only heard on a call) */
  note?: string;
}

/** cg306: the mark on a row whose name only a call gives: the transcript's spelling, no document confirms it */
export const HEARD_ON_CALL = "Heard on a call; spelling not checked against a document";
const heardNote = (x: { heard_only?: boolean }): { note?: string } => (x.heard_only ? { note: HEARD_ON_CALL } : {});

export interface TableModel {
  /** the screen-reader name of the table */
  label: string;
  columns: TableColumn[];
  rows: TableRow[];
  /** one line under the table */
  footer?: string;
}

const missing = (): TableCell => ({ kind: "fact", fact: null, text: null, also: [], numeric: false, missing: true });

function factCell(f: Fact | null | undefined, text: string | null, numeric: boolean, decimals = 0): TableCell {
  if (!f) return missing();
  const shown = text ?? f.value;
  return {
    kind: "fact",
    fact: f,
    text: numeric ? formatNum(shown, decimals) : shown,
    also: (f.also ?? []).map((a) => ({ text: numeric ? formatNum(a.value, decimals) : a.value, alt: a })),
    numeric,
    missing: false,
  };
}

/** PURE. "+10.2%", "−3.0%", "0.0%"; null for none. A fraction in, a percentage out. */
export function yoyText(v: number | null | undefined): string | null {
  if (v == null || !Number.isFinite(v)) return null;
  const p = Math.round(Math.abs(v) * 1000) / 10;
  return `${v > 0 && p > 0 ? "+" : v < 0 && p > 0 ? "\u2212" : ""}${p.toFixed(1)}%`;
}

const BASIS_WORD: Record<string, string> = { actual: "Actual", budget: "Budget", forecast: "Forecast" };
const GROUP_ORDER = ["Revenue", "Costs", "Profit", "Other"];
const GROUP_OF: Record<string, string> = { revenue: "Revenue", cost: "Costs", opex: "Costs", profit: "Profit", other: "Other" };

/** PURE. "From 3 tables. 1,204 more rows in these tables are not shown." */
export function pnlFooter(p: NonNullable<FinancialsData["pnl"]>): string {
  const n = p.tables.length;
  const m = p.unmapped_rows;
  const a = `From ${n} table${n === 1 ? "" : "s"}.`;
  return m > 0 ? `${a} ${m.toLocaleString("en-GB")} more row${m === 1 ? "" : "s"} in ${n === 1 ? "this table" : "these tables"} ${m === 1 ? "is" : "are"} not shown.` : a;
}

/** PURE. Metric by period; unit in the row label; each row's numbers share their decimals. A P&L read
 * from tables (cg185) is grouped Revenue / Costs / Profit / Other, each cell with its change on the
 * year before under it, the basis and unit in the column header and the tables counted under it. */
export function financialsTable(f: NonNullable<Overview["financials"]>): TableModel {
  const pnl = !!f.pnl && f.metrics.some((m) => m.from === "table");
  const pw = `${Math.floor((pnl ? 74 : 68) / Math.max(1, f.periods.length))}%`;
  const col = (id: string) => f.columns?.find((c) => c.id === id);
  const sub = (id: string) => {
    const c = col(id);
    return [c?.basis ? BASIS_WORD[c.basis] ?? c.basis : "", c?.unit ?? ""].filter(Boolean).join(" \u00b7 ");
  };
  const columns: TableColumn[] = [{ key: "metric", label: pnl ? "Line" : "Metric", align: "left", width: pnl ? "26%" : "32%" }, ...f.periods.map((p) => ({ key: p, label: col(p)?.label ?? p, align: "right" as const, width: pw, ...((pnl || col(p)?.basis === "forecast") && sub(p) ? { sub: sub(p) } : {}) }))];
  const ordered = pnl ? [...f.metrics].sort((a, b) => GROUP_ORDER.indexOf(GROUP_OF[a.group ?? "other"] ?? "Other") - GROUP_ORDER.indexOf(GROUP_OF[b.group ?? "other"] ?? "Other")) : f.metrics;
  const notes = new Set<string>();
  const rows = ordered.map((m): TableRow => {
    const all: string[] = [];
    for (const p of f.periods) {
      const c = m.cells[p];
      if (c && !c.not_stated) all.push(c.value, ...(c.also ?? []).map((a) => a.value));
    }
    const d = Math.max(0, ...all.map((v) => (parseNum(v) == null ? 0 : decimalsOf(v))));
    // a P&L's unit is in the column header: the row names its own only where it differs from it
    const colUnits = new Set(f.periods.map((p) => col(p)?.unit ?? null));
    const showUnit = !!m.unit && (!pnl || colUnits.size !== 1 || [...colUnits][0] !== m.unit);
    const name = (showUnit ? `${m.label} (${m.unit})` : m.label) + (pnl && m.from === "passage" ? " \u00b7 quoted passage" : "");
    const cells: Record<string, TableCell> = { metric: { kind: "text", text: name, strong: true, ...(pnl && m.from === "passage" ? { title: "Not in the tables: quoted from a passage of a document" } : {}) } };
    for (const p of f.periods) {
      const fc = factCell(m.cells[p], null, true, d);
      if (pnl && fc.kind === "fact" && fc.fact) {
        const alts = fc.also;
        fc.also = [];
        fc.differs = alts.length ? `Another table says ${alts.map((a) => a.text + (a.alt.unit && a.alt.unit !== m.cells[p]?.unit ? " " + a.alt.unit : "") + (a.alt.basis && a.alt.basis !== m.cells[p]?.basis ? " (" + a.alt.basis + ")" : "")).join(", ")}` : null;
        fc.yoy = yoyText(m.yoy?.[p]);
        fc.yoyNote = fc.yoy && m.yoy_basis?.[p] ? m.yoy_basis[p] : null;
        fc.filled = !!m.cells[p]?.filled_from_other_table;
        fc.filledNote = fc.filled ? (m.cells[p]?.fill === "same_perimeter" ? "From another document that states the same net sales" : "From another sheet of the same document") : null;
        fc.computed = m.cells[p]?.computed ? "Worked out: net sales minus gross profit" : null;
      }
      const c = m.cells[p];
      if (fc.kind === "fact" && c) {
        if (c.not_stated) {
          fc.text = NOT_STATED_LOWER;                        // never 0, never blank; no change on the year
          fc.yoy = null;
          fc.yoyNote = null;
        }
        if (c.forecast && !c.not_stated) fc.mark = "forecast";
        if (c.starred) {
          fc.star = true;
          fc.starNote = c.note ?? null;
          if (c.note) notes.add(c.note);
        }
      }
      cells[p] = fc;
    }
    return { id: m.id, ...(pnl ? { group: GROUP_OF[m.group ?? "other"] ?? "Other" } : {}), cells };
  });
  const foot = [pnl ? pnlFooter(f.pnl!) : "", ...[...notes].map((n) => `* ${n}`)].filter(Boolean).join(" ");
  return { label: pnl ? "Profit and loss by line and year" : "Revenue and key financial metrics by year", columns, rows, ...(foot ? { footer: foot } : {}) };
}

export const TECH_LABELS: Record<TechCategory, string> = { erp: "ERP", crm: "CRM", hr: "HR", finance: "Finance", data: "Data", infrastructure: "Infrastructure", security: "Security", industry: "Industry", other: "Other" };
const TECH_ORDER: TechCategory[] = ["erp", "crm", "hr", "finance", "data", "infrastructure", "security", "industry", "other"];

/** PURE. Systems grouped by category in a fixed order; a category with no systems is not drawn. */
export function technologyTable(systems: System[]): TableModel {
  const sorted = [...systems].sort((a, b) => TECH_ORDER.indexOf(a.category) - TECH_ORDER.indexOf(b.category));
  const rows = sorted.map((s): TableRow => ({
    id: s.id,
    ...heardNote(s),
    group: TECH_LABELS[s.category],
    cells: {
      system: { kind: "text", text: s.name, strong: true },
      hosting: s.hosting ? { kind: "text", text: s.hosting } : { kind: "text", text: NOT_STATED_SHORT, title: NOT_STATED },
      notes: { kind: "text", text: [s.notes ?? "", s.also_written?.length ? `also written ${s.also_written.join(", ")}` : ""].filter(Boolean).join(" · ") },
      source: { kind: "source", source: s.source },
    },
  }));
  return {
    label: "Systems by category",
    columns: [{ key: "system", label: "System", align: "left" }, { key: "hosting", label: "Hosting", align: "left" }, { key: "notes", label: "Notes", align: "left" }, { key: "source", label: "Source", align: "left" }],
    rows,
  };
}

/** PURE. Key customers, largest share first; a share the documents do not state says so. */
export function customersTable(customers: Customer[]): TableModel {
  const sorted = [...customers].sort((a, b) => (parseNum(b.share?.value) ?? -1) - (parseNum(a.share?.value) ?? -1));
  const max = Math.max(0, ...sorted.map((c) => parseNum(c.share?.value) ?? 0));
  return {
    label: "Key customers and their share of revenue",
    columns: [{ key: "name", label: "Customer", align: "left" }, { key: "what", label: "Buys", align: "left" }, ...(customers.some((c) => c.contract) ? [{ key: "contract", label: "Contract", align: "left" as const }] : []), { key: "share", label: "Share of revenue", align: "left" }, { key: "source", label: "Source", align: "left" }],
    rows: sorted.map((c) => ({
      id: c.id,
      ...heardNote(c),
      cells: {
        name: { kind: "text", text: c.name, strong: true },
        what: { kind: "text", text: c.what ?? "" },
        ...(customers.some((x) => x.contract) ? { contract: { kind: "text", text: c.contract ?? "" } } : {}),
        share: c.share ? { kind: "bar", fact: c.share, text: formatNum(c.share.value, decimalsOf(c.share.value)), pct: max > 0 ? Math.max(0, ((parseNum(c.share.value) ?? 0) / max) * 100) : null } : { kind: "bar", fact: null, text: null, pct: null },
        source: { kind: "source", source: c.source },
      },
    })),
  };
}

/** cg306: the kinds of customer the documents name (retailers, brokers ...): their own block, never counted as customers. */
export function customerTypesTable(types: { id: string; name: string; source: Source }[]): TableModel {
  return {
    label: "Types of customer the documents name",
    columns: [{ key: "name", label: "Customer type", align: "left" }, { key: "source", label: "Source", align: "left" }],
    rows: types.map((t) => ({ id: t.id, cells: { name: { kind: "text", text: t.name, strong: true }, source: { kind: "source", source: t.source } } })),
  };
}

/** PURE. Products and services, one group per line. */
export function productsTable(lines: ProductLine[]): TableModel {
  return {
    label: "Products and services by line",
    columns: [{ key: "name", label: "Product or service", align: "left" }, { key: "detail", label: "What it is", align: "left" }, { key: "source", label: "Source", align: "left" }],
    rows: lines.flatMap((l) => l.items.map((i): TableRow => ({ id: i.id, ...heardNote(i), group: l.label, cells: { name: { kind: "text", text: i.name, strong: true }, detail: { kind: "text", text: i.detail ?? "" }, source: { kind: "source", source: i.source } } }))),
  };
}

/** PURE. Key people with where they appear (documents and calls). */
export function peopleTable(people: Person[]): TableModel {
  return {
    label: "Key people",
    columns: [{ key: "name", label: "Name", align: "left" }, { key: "role", label: "Role", align: "left" }, { key: "org", label: "Organisation", align: "left" }, { key: "appears", label: "Where they appear", align: "left" }],
    rows: people.map((p) => ({ id: p.id, cells: { name: { kind: "text", text: p.name, strong: true }, role: { kind: "text", text: p.also_roles?.length ? `${p.role} (also: ${p.also_roles.join("; ")})` : p.role }, org: { kind: "text", text: p.organisation }, appears: { kind: "sources", items: p.appears } } })),
  };
}

/** PURE. Headcount by function with a bar; the bar scales to the largest function. */
export function headcountTable(rows: HeadcountRow[]): TableModel {
  const max = Math.max(0, ...rows.map((r) => parseNum(r.count?.value) ?? 0));
  return {
    label: "Headcount by function",
    columns: [{ key: "label", label: "Function", align: "left" }, { key: "count", label: "Headcount", align: "left" }, { key: "source", label: "Source", align: "left" }],
    rows: rows.map((r) => ({
      id: r.id,
      ...heardNote(r),
      cells: {
        label: { kind: "text", text: r.label, strong: true },
        count: r.count ? { kind: "bar", fact: r.count, text: formatNum(r.count.value, decimalsOf(r.count.value)), pct: max > 0 ? ((parseNum(r.count.value) ?? 0) / max) * 100 : null } : { kind: "bar", fact: null, text: null, pct: null },
        source: r.count ? { kind: "source", source: r.count.source } : { kind: "text", text: "" },
      },
    })),
  };
}

/** PURE. Main suppliers: what for, annual cost (unit in the heading), renewal date. */
export function vendorsTable(vendors: Vendor[]): TableModel {
  const unit = vendors.find((v) => v.annual_cost?.unit)?.annual_cost?.unit ?? null;
  const d = Math.max(0, ...vendors.map((v) => (v.annual_cost ? decimalsOf(v.annual_cost.value) : 0)));
  return {
    label: "Main suppliers and contracts",
    columns: [
      { key: "name", label: "Supplier", align: "left" },
      { key: "purpose", label: "What for", align: "left" },
      { key: "cost", label: unit ? `Annual cost (${unit})` : "Annual cost", align: "right" },
      { key: "renewal", label: "Renews", align: "left" },
      { key: "source", label: "Source", align: "left" },
    ],
    rows: vendors.map((v) => ({
      id: v.id,
      ...heardNote(v),
      cells: {
        name: { kind: "text", text: v.name, strong: true },
        purpose: { kind: "text", text: v.purpose },
        cost: factCell(v.annual_cost, null, true, d),
        renewal: v.renewal ? { kind: "fact", fact: v.renewal, text: dateText(v.renewal.value), also: [], numeric: false, missing: false } : missing(),
        source: { kind: "source", source: v.source },
      },
    })),
  };
}

// ── facts, by id (an analysis points at them; the page jumps to them) ────────────────────────

/** PURE. Every fact the page can show, by id (corrections and alternatives included as their own). */
export function allFacts(o: Overview): Map<string, Fact> {
  const m = new Map<string, Fact>();
  const add = (f: Fact | null | undefined) => {
    if (f) m.set(f.id, f);
  };
  add(o.one_line);
  o.tiles.forEach((t) => add(t.fact));
  o.financials?.metrics.forEach((x) => Object.values(x.cells).forEach(add));
  o.key_measures?.rows.forEach((x) => Object.values(x.cells).forEach(add));
  o.locations.forEach((s) => add(s.headcount));
  o.customers.forEach((c) => add(c.share));
  o.headcount.forEach((h) => add(h.count));
  o.vendors.forEach((v) => (add(v.annual_cost), add(v.renewal)));
  Object.values(o.answers).forEach((a) => (add(a.value), a.items?.forEach(add)));
  return m;
}

/** PURE. The ids of the facts a block shows (the tab that holds a fact is found from these). */
export function factIdsOf(key: BuiltinKey, o: Overview): string[] {
  const ids = (xs: (Fact | null | undefined)[]) => xs.filter((f): f is Fact => !!f).map((f) => f.id);
  switch (key) {
    case "tiles":
      return ids(o.tiles.map((t) => t.fact));
    case "financials":
      return ids([...(o.financials?.metrics ?? []).flatMap((m) => Object.values(m.cells)), ...(o.key_measures?.rows ?? []).flatMap((r) => Object.values(r.cells).flatMap((c) => (c ? [c] : [])))]);
    case "locations":
      return ids(o.locations.map((s) => s.headcount));
    case "customers":
      return ids(o.customers.map((c) => c.share));
    case "headcount":
      return ids(o.headcount.map((h) => h.count));
    case "vendors":
      return ids(o.vendors.flatMap((v) => [v.annual_cost, v.renewal]));
    default:
      return [];
  }
}

/** PURE. Does a built-in block have anything to show? Empty blocks (and so empty tabs) are not drawn. */
export function hasContent(key: BuiltinKey, o: Overview, ctx: { newSince?: boolean; hasAnalysis?: boolean } = {}): boolean {
  switch (key) {
    case "tiles":
      return o.tiles.length > 0 && (o.header.state === "building" || o.tiles.some((t) => t.fact || t.pending));
    case "keydocs":
      return o.key_documents.length > 0;
    case "keydates":
      return true; // cg188: the timeline is the person's: its block is there to add to, even with no date yet
    case "newsince":
      return !!ctx.newSince;
    case "ai":
      return (o.header.reading === "on" || !!o.header.sample) && o.header.state === "ready" && !ctx.hasAnalysis && o.tiles.some((t) => t.fact);
    case "financials":
      return (!!o.financials && o.financials.metrics.some((m) => Object.values(m.cells).some(Boolean))) || !!o.key_measures || !!o.financials_note;
    case "technology":
      return o.technology.length > 0;
    case "locations":
      return o.locations.length > 0;
    case "customers":
      return o.customers.length > 0;
    case "customer_types":
      return (o.customer_segments ?? []).length > 0;
    case "products":
      return o.products.some((p) => p.items.length > 0);
    case "people":
      return o.people.length > 0;
    case "headcount":
      return o.headcount.length > 0;
    case "vendors":
      return o.vendors.length > 0;
    case "requests":
      return !!o.requests && o.requests.lists.length > 0;
    case "week":
      return true;                      // cg338: always there; it asks the engine when it is opened
    case "reading":
      return o.header.reading === "off";
    case "decisions":
      return conflictsShown() && (o.decisions ?? []).length > 0; // settled disagreements: Conflicts is off
  }
}

export const BLOCK_TITLES: Record<BuiltinKey, string> = {
  tiles: "Headline numbers",
  keydocs: "Key documents",
  keydates: "Timeline",
  newsince: "New since you last looked",
  ai: "AI opportunities and risks",
  decisions: "Your decisions",
  financials: "Revenue and key figures",
  technology: "Systems",
  locations: "Sites",
  customers: "Key customers",
  customer_types: "Customer types",
  products: "Products and services",
  people: "Key people",
  headcount: "Headcount by function",
  vendors: "Suppliers and contracts",
  requests: "Requests",
  week: "This week",
  reading: "Reading is off",
};

/** The app's default tabs, in order. A tab or block with nothing to show is left out. */
export const DEFAULT_TAB_DEFS: { id: string; title: string; blocks: { key: BuiltinKey; width: Width }[] }[] = [
  { id: "glance", title: "At a glance", blocks: [{ key: "reading", width: "full" }, { key: "tiles", width: "full" }, { key: "keydocs", width: "half" }, { key: "keydates", width: "half" }, { key: "newsince", width: "full" }, { key: "decisions", width: "full" }, { key: "ai", width: "full" }] },
  { id: "financials", title: "Financials", blocks: [{ key: "financials", width: "full" }] },
  { id: "technology", title: "Technology", blocks: [{ key: "technology", width: "full" }] },
  { id: "locations", title: "Locations", blocks: [{ key: "locations", width: "full" }] },
  { id: "customers", title: "Customers and products", blocks: [{ key: "customers", width: "full" }, { key: "customer_types", width: "full" }, { key: "products", width: "full" }] },
  { id: "people", title: "People and team", blocks: [{ key: "people", width: "full" }, { key: "headcount", width: "full" }] },
  { id: "vendors", title: "Vendors and contracts", blocks: [{ key: "vendors", width: "full" }] },
  { id: "requests", title: "Requests", blocks: [{ key: "requests", width: "full" }] },   // cg320: only when the project has a request list
  { id: "week", title: "This week", blocks: [{ key: "week", width: "full" }] },   // cg338: what happened in the last 7 days
];

/** The tab that opens first: the first one that is not hidden. */
export const FIRST_TAB = "glance";

/** A person's block that was added by hand or by an AI app (not one of the app's). */
export const isAdded = (b: Pick<SavedBlock, "kind">): boolean => b.kind !== "builtin";

/** The three marks, as tab-independent labels for the legend and for tests. */
export const MARKS: Mark[] = ["documents", "view", "yours"];

// ── what a fact is called (an analysis lists the facts it rests on) ──────────────────────────

/** PURE. A short name for every fact on the page: "Revenue FY25: 412.0 EUR m". */
export function factLabels(o: Overview): Map<string, string> {
  const m = new Map<string, string>();
  const put = (f: Fact | null | undefined, name: string) => {
    if (f) m.set(f.id, `${name}: ${factText(f)}`);
  };
  put(o.one_line, "What it is");
  o.tiles.forEach((t) => put(t.fact, t.label));
  o.financials?.metrics.forEach((x) => Object.entries(x.cells).forEach(([p, f]) => put(f, `${x.label} ${p}`)));
  o.key_measures?.rows.forEach((x) => Object.entries(x.cells).forEach(([p, f]) => put(f, `${x.label} ${p}`)));
  o.locations.forEach((s) => put(s.headcount, `${s.name} headcount`));
  o.customers.forEach((c) => put(c.share, `${c.name} share`));
  o.headcount.forEach((h) => put(h.count, `${h.label} headcount`));
  o.vendors.forEach((v) => (put(v.annual_cost, `${v.name} annual cost`), v.renewal && m.set(v.renewal.id, `${v.name} renews: ${dateText(v.renewal.value)}`)));
  return m;
}

/** PURE. A fact made from one of its other values, so the source popover can show it. */
export function altFact(f: Fact, a: Alt): Fact {
  return { ...f, id: `${f.id}#alt`, value: a.value, source: a.source, also: [], corrected: null };
}

/** PURE. The line under the P&L: where it was read from and why that table. */
export function pnlSourceLines(sp: PnlSpine): { from: string; why: string } {
  const from = `From ${sp.document}${sp.sheet ? ` \u00b7 ${sp.sheet}` : ""}`;
  let why = "";
  if (sp.how === "anchor") why = `Matches the revenue stated in ${sp.anchor?.document ?? "a key document"}.`;
  else if (sp.how === "choice") why = "The statement you chose.";
  else if (sp.how === "consensus") why = sp.consensus && sp.consensus.of > 1 ? `Its net sales agree across ${sp.consensus.documents} of ${sp.consensus.of} documents.` : "";
  else why = "No complete income statement was found: this is the best table.";
  return { from, why };
}

export const OTHER_COSTS_TITLE = "Costs by function from other tables";
export const OTHER_COSTS_NOTE = "These come from documents that do not state net sales, so they may cover a different part of the business than the statement above.";

/** PURE. The second, smaller table under the P&L: costs by function from documents of unknown scope. Same
 * columns and change on the year as the main table; no markers, never part of a total. null = none. */
export function otherCostsTable(f: NonNullable<Overview["financials"]>): TableModel | null {
  const oc = f.other_costs?.metrics ?? [];
  if (!oc.length) return null;
  const t = financialsTable({ ...f, metrics: oc.map((m) => ({ ...m, from: "table" as const })), pnl: f.pnl ?? { tables: [], unmapped_rows: 0, partial_periods: 0 } });
  const rows = t.rows.map((r) => {
    const m = oc.find((x) => x.id === r.id);
    const nm = r.cells.metric;
    const where = m?.source ? `${m.source.document}${m.source.sheet ? ` \u00b7 ${m.source.sheet}` : ""}` : "";
    const cells: Record<string, TableCell> = { ...r.cells, metric: nm.kind === "text" ? { ...nm, ...(where ? { title: `From ${where}` } : {}) } : nm };
    for (const [k, c] of Object.entries(cells)) if (c.kind === "fact") cells[k] = { ...c, filled: false, filledNote: null, differs: null };
    return { ...r, group: undefined, cells };
  });
  return { label: OTHER_COSTS_TITLE, columns: t.columns, rows };
}

export const KEY_MEASURES_TITLE = "Key measures";
export const KEY_MEASURES_NOTE = "The operating figures the documents present as key measures, as written. Nothing here is worked out by CanonGraph.";

/** PURE. "3 monthly or quarterly series are not shown as years." and the other things left out, in one line. */
export function keyMeasuresFooter(km: KeyMeasures): string {
  const l = km.left_out ?? {};
  const n = (v: number | undefined, one: string, many: string) => (v && v > 0 ? [`${v.toLocaleString("en-GB")} ${v === 1 ? one : many}`] : []);
  const docs = new Set(km.tables.map((t) => t.doc_id)).size;
  const from = `From ${docs} document${docs === 1 ? "" : "s"}.`;
  const bits = [
    ...n(l.partial_periods, "monthly or quarterly series is not shown as years", "monthly or quarterly series are not shown as years"),
    ...n(l.statement_lines, "row is a statement line, shown in the P&L or not at all", "rows are statement lines, shown in the P&L or not at all"),
    ...n(l.headcount_rows, "headcount row is shown under Team", "headcount rows are shown under Team"),
    ...n(l.not_measures, "figure is an assumption, a target, a covenant or another company's, not a measure", "figures are assumptions, targets, covenants or other companies', not measures"),
    ...n(l.repeated_rows, "row repeats a label of its table (another site or segment) and is not shown", "rows repeat a label of their table (another site or segment) and are not shown"),
    ...n(l.more_rows, "more measure is not shown", "more measures are not shown"),
    ...n(l.earlier_years, "earlier year is not shown", "earlier years are not shown"),
    ...n(l.other_company_tables, "table of another company is not read", "tables of another company are not read"),
    ...n(l.older_version_tables, "table of an older version is not read", "tables of older versions are not read"),
  ];
  return [from, ...bits.map((b) => b.charAt(0).toUpperCase() + b.slice(1) + ".")].join(" ");
}

/** PURE. The key measures as a table: measure (unit in brackets), one column per year with its basis under it, a source on every value, a mark where two documents differ. */
export function keyMeasuresTable(km: KeyMeasures): TableModel {
  const pw = `${Math.floor(70 / Math.max(1, km.periods.length))}%`;
  const columns: TableColumn[] = [
    { key: "measure", label: "Measure", align: "left", width: "30%" },
    ...km.periods.map((p) => ({ key: p.id, label: p.label, align: "right" as const, width: pw, ...(p.basis ? { sub: BASIS_WORD[p.basis] ?? p.basis } : {}) })),
  ];
  const rows = km.rows.map((r): TableRow => {
    const all: string[] = [];
    for (const p of km.periods) {
      const c = r.cells[p.id];
      if (c) all.push(c.value);
    }
    const d = Math.max(0, ...all.map((v) => (parseNum(v) == null ? 0 : decimalsOf(v))));
    const cells: Record<string, TableCell> = { measure: { kind: "text", text: r.unit ? `${r.label} (${r.unit})` : r.label, strong: true, ...(r.also.length ? { title: `Also written ${r.also.join(", ")}` } : {}) } };
    for (const p of km.periods) {
      const c = r.cells[p.id];
      const fc = factCell(c, null, true, d);
      // a cell that is a forecast or a budget in a column that is not says so beside the number
      if (fc.kind === "fact" && c?.basis && c.basis !== "actual" && c.basis !== p.basis) fc.differs = `${BASIS_WORD[c.basis] ?? c.basis} figure`;
      cells[p.id] = fc;
    }
    return { id: r.id, cells };
  });
  return { label: KEY_MEASURES_TITLE, columns, rows, footer: keyMeasuresFooter(km) };
}

// ── cg318: "Wrong" on a row, and the rows you removed ───────────────────────────────────────────────

/** the tables whose rows can be called wrong (the engine's names) */
export type RowTable = "products" | "customers" | "customer_types" | "systems" | "vendors" | "sites" | "people" | "team" | "measures" | "timeline";
export type WrongReason = "other_company" | "misheard" | "out_of_date" | "not_kind" | "duplicate" | "other";

/** the row in words, and the table's own "Not a ..." */
export const WRONG_KIND: Record<RowTable, { kind: string; notA: string; tab: string }> = {
  products: { kind: "product", notA: "Not a product", tab: "customers" },
  customers: { kind: "customer", notA: "Not a customer", tab: "customers" },
  customer_types: { kind: "customer type", notA: "Not a customer type", tab: "customers" },
  systems: { kind: "system", notA: "Not a system", tab: "technology" },
  vendors: { kind: "vendor", notA: "Not a vendor", tab: "vendors" },
  sites: { kind: "site", notA: "Not a site", tab: "locations" },
  people: { kind: "person", notA: "Not a person", tab: "people" },
  team: { kind: "team row", notA: "Not a team", tab: "people" },
  measures: { kind: "key measure", notA: "Not a key measure", tab: "financials" },
  timeline: { kind: "date", notA: "Not a date", tab: "glance" },
};

/** the one question with its fixed choices, worded for the table */
export function wrongChoices(table: RowTable): { id: WrongReason; label: string }[] {
  return [
    { id: "other_company", label: "Not about this company" },
    { id: "misheard", label: "Misheard or misspelled" },
    { id: "out_of_date", label: "Out of date" },
    { id: "not_kind", label: WRONG_KIND[table].notA },
    { id: "duplicate", label: "Duplicate of another row" },
    { id: "other", label: "Something else" },
  ];
}

export interface WrongPreview {
  removes: { table: RowTable; kind: string; name: string; how: string }[];
  earlier: string[];
  /** cg319: "Not about this company" says, in the engine's words, that documents about the name are set aside */
  warning?: string;
}

/** what a reason would also do, in words (empty when it does nothing more): said before it is applied */
export function previewLines(p: WrongPreview | null | undefined): string[] {
  if (!p) return [];
  const out: string[] = [];
  if (p.warning) out.push(p.warning);
  if (p.removes.length) out.push(`This also removes ${p.removes.length} more ${p.removes.length === 1 ? "row" : "rows"}: ${p.removes.map((x) => `${x.name} (${x.kind}, ${x.how})`).join("; ")}.`);
  if (p.earlier.length) out.push(`This also marks ${p.earlier.length} ${p.earlier.length === 1 ? "row" : "rows"} as from an earlier version: ${p.earlier.join("; ")}.`);
  return out;
}

export interface RemovedRow {
  rid: string;
  table: RowTable;
  kind: string;
  name: string;
  reason: WrongReason;
  reason_label: string;
  note?: string | null;
  at?: string | null;
  also: { table: RowTable; kind: string; name: string; how: string }[];
  earlier: number;
}

/** a mark on a row: from an earlier version (cg318 A); resting on one source (cg318 B) */
export interface RowMark {
  earlier?: string;
  one_source?: { document: string; doc_id?: string };
}

export const ONE_SOURCE_WORDS = (document: string): string => `From one source: ${document}`;
export const REMOVED_TITLE = "Rows you removed";

/** the rows you removed that belong at the foot of one tab (a table's own tab) */
export function removedFor(rows: RemovedRow[] | undefined, tab: string): RemovedRow[] {
  return (rows ?? []).filter((r) => WRONG_KIND[r.table]?.tab === tab);
}

/** "3 rows rest on one source" (Part B): the header line, or null */
export const oneSourceLine = (n: number): string | null => (n > 0 ? `${n} ${n === 1 ? "row rests" : "rows rest"} on one source` : null);

/** cg380: the page's one short list of what needs a look: at most one line of each kind */
export interface AttentionItem {
  kind: "one_source" | "newer";
  text: string;
  /** the fact to go to */
  fact?: string;
}
/** PURE. Rows resting on one source, and corrections a later document reads differently (each counted once) */
export function attentionItems(o: Pick<Overview, "one_source_count" | "tiles" | "financials">): AttentionItem[] {
  const out: AttentionItem[] = [];
  const one = oneSourceLine(o.one_source_count ?? 0);
  if (one) out.push({ kind: "one_source", text: one });
  const facts = [...o.tiles.map((t) => t.fact), ...(o.financials?.metrics ?? []).flatMap((m) => Object.values(m.cells))];
  const ids = [...new Set(facts.filter((f) => f?.corrected?.newer).map((f) => f!.id))];
  if (ids.length) out.push({ kind: "newer", text: `${ids.length} ${ids.length === 1 ? "value you corrected reads" : "values you corrected read"} differently in a later document`, fact: ids[0] });
  return out;
}

/** cg318: what a table needs to give each row its "Wrong" and its marks */
export interface RowWrong {
  table: RowTable;
  editing: boolean;
  marks: Record<string, RowMark>;
  /** "3 rows rest on one source" was chosen: only the rows with that mark are shown */
  only?: boolean;
  onpreview: (rowId: string, reason: WrongReason, note: string) => Promise<WrongPreview | null>;
  onconfirm: (rowId: string, reason: WrongReason, note: string, expect: WrongPreview) => Promise<boolean>;
}
