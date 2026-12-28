// cg375 — the account Overview (a project of kind "Client account"): the data shapes of the six block kinds the
// engine draws for it, and the PURE helpers the blocks use. The engine's contract is its "Page model" section
// (cg374). Every string here comes from documents and is untrusted: the blocks draw it as text, never as markup.

import type { Fact, Source } from "./overview";

export const ACCOUNT_KINDS = ["account_facts", "account_focus", "sentiment_chart", "people_tree", "companies", "account_opps", "linked_work"] as const;
export type AccountKind = (typeof ACCOUNT_KINDS)[number];
export const isAccountKind = (k: string): k is AccountKind => (ACCOUNT_KINDS as readonly string[]).includes(k);

/** the title of each block, in the page's own words */
export const ACCOUNT_TITLES: Record<AccountKind, string> = {
  account_facts: "The account",
  account_focus: "What to work on",
  sentiment_chart: "How people feel",
  people_tree: "People",
  companies: "Portfolio companies",
  account_opps: "Opportunities",
  linked_work: "Linked projects",
};

// ── sentiment ────────────────────────────────────────────────────────────────────────────────

export const SENTIMENTS = ["positive", "neutral", "negative", "mixed", "unknown"] as const;
export type SentimentValue = (typeof SENTIMENTS)[number];

/** the word shown for a value (never a colour alone) */
export const SENTIMENT_WORDS: Record<SentimentValue, string> = {
  positive: "Positive",
  neutral: "Neutral",
  negative: "Negative",
  mixed: "Mixed",
  unknown: "Not stated",
};

export const isSentiment = (v: unknown): v is SentimentValue => typeof v === "string" && (SENTIMENTS as readonly string[]).includes(v);
/** an unknown or odd value reads as "Not stated" */
export const sentimentWord = (v: string | null | undefined): string => (isSentiment(v) ? SENTIMENT_WORDS[v] : SENTIMENT_WORDS.unknown);
export const sentimentOf = (v: string | null | undefined): SentimentValue => (isSentiment(v) ? v : "unknown");

// ── the data of each block (as the engine gives it) ──────────────────────────────────────────

export interface AccountLead extends Fact {
  role?: string;
  organisation?: string;
}
export interface AccountFactsData {
  account_name: Fact | null;
  account_what: Fact | null;
  relationship: Fact | null;
  plan_period: Fact | null;
  our_leads: AccountLead[];
  goals: Fact[];
  /** counts the block carries (people, companies, working with, open opportunities, linked work); drawn when the engine gives them */
  counts?: Partial<AccountCounts>;
}
export interface AccountCounts {
  people: number;
  companies: number;
  working: number;
  opportunities: number;
  work: number;
}

export interface SentimentChartData {
  order: string[];
  total: number;
  stated: number;
  counts: { value: string; label: string; count: number }[];
  by_organisation?: { id: string; organisation: string; company_id: string | null; counts: Record<string, number> }[];
}

export interface TreeNode {
  id: string;
  name: string;
  role: string;
  sentiment: string;
  reports: TreeNode[];
}
export interface TreeOrg {
  id: string;
  name: string;
  company_id: string | null;
  is_firm: boolean;
  count: number;
  people: TreeNode[];
}
export interface PersonSentiment {
  value: string;
  label: string;
  written: string;
  by: "documents" | "person";
  written_by?: "documents" | "person";
  mark: "documents" | "yours";
  fact_id: string;
  written_fact_id?: string;
  source: Source | null;
  original?: { value: string; source: Source };
}
export interface Person {
  id: string;
  name: string;
  role: string;
  organisation: string;
  company_id: string | null;
  company: string | null;
  is_firm: boolean;
  reports_to: string;
  manager_id: string | null;
  known: string;
  our_contact: string;
  sentiment: PersonSentiment;
  opportunities: { id: string; name: string; stage: string }[];
  cells: Record<string, Fact | undefined>;
  source: Source | null;
}
export interface PeopleTreeData {
  count: number;
  organisations: TreeOrg[];
  people: Person[];
  unplaced_corrections?: number;
}

export interface CompanyRow {
  id: string;
  name: string;
  what_it_is: string;
  work: string;
  working_with: "yes" | "no" | "past" | "unknown" | string;
  working: boolean;
  working_reason: "stated" | "engagement" | null;
  stakeholders: { id: string; name: string; role: string }[];
  stakeholders_more: number;
  opportunities: { id: string; name: string; stage: string; owner: string }[];
  engagements: { id: string; name: string; kind: string | null; status: string }[];
  cells: Record<string, Fact | undefined>;
  source: Source | null;
}
export interface CompaniesData {
  count: number;
  working: number;
  items: CompanyRow[];
  unplaced_corrections?: number;
}

export interface OppRow {
  id: string;
  name: string;
  company: string;
  company_id: string | null;
  owner: string;
  stage: string;
  notes: string;
  next_step: string;
  cells: Record<string, Fact | undefined>;
  source: Source | null;
}
/** the first tab's short lists: the opportunities to move, and the companies with work */
export interface FocusData {
  opportunities: Pick<OppRow, "id" | "name" | "company" | "stage" | "next_step" | "notes" | "source">[];
  opportunities_more: number;
  companies: Pick<CompanyRow, "id" | "name" | "work" | "source">[];
  companies_more: number;
  /** the people the plan sets a goal for */
  people?: { id: string; name: string; role: string; goal: string; source: Source | null }[];
  people_more?: number;
}
/** PURE. The companies whose name, business or work holds every word typed */
export function filterCompanies(items: CompanyRow[], text: string): CompanyRow[] {
  const words = fold(text).split(" ").filter(Boolean);
  return words.length ? items.filter((c) => { const t = fold(`${c.name} ${c.what_it_is} ${c.work}`); return words.every((w) => t.includes(w)); }) : items;
}
/** PURE. Why the page is laid out as a client account, in words (null: the person chose it, or it is not one) */
export function layoutLine(why: string | null | undefined): string | null {
  const from = ({ description: "your description of the project", name: "the project's name", reading: "what Reading found" } as Record<string, string>)[String(why ?? "")];
  return from ? `Laid out as a client account, going by ${from}.` : null;
}
export interface OppsData {
  count: number;
  items: OppRow[];
  unplaced_corrections?: number;
}

export interface WorkRow {
  id: string;
  name: string;
  kind: string | null;
  status: "active" | "closed" | string;
  how: "linked" | "reads" | string;
  company_id: string | null;
  company: string | null;
}
export interface WorkData {
  count: number;
  items: WorkRow[];
}

// ── words ────────────────────────────────────────────────────────────────────────────────────

/** an empty table says so in plain words, never an empty frame */
export const EMPTY_WORDS = {
  noPlan: "No account plan has been read yet. When one is added to the documents, the account, its people, companies and opportunities fill in here.",
  readingOff: "Nothing found in an account plan or tracker yet. Reading is off: switch it on in Settings and this also fills in from ordinary documents.",
  noPeople: "No people found in the documents yet.",
  noCompanies: "No portfolio companies found in the documents yet.",
  noOpportunities: "No opportunities found in the documents yet.",
  noWork: "No linked projects yet. A project that is linked to this one, or that reads it, appears here.",
  nothingKnown: "Nothing more is known about this person yet.",
  noMatch: "No one matches.",
} as const;

/** "1 correction of yours no longer matches a row" (nothing when there is none) */
export function unplacedLine(n: number | null | undefined): string | null {
  const k = Number(n ?? 0);
  if (!(k > 0)) return null;
  return k === 1 ? "1 correction of yours no longer matches a row." : `${k} corrections of yours no longer match a row.`;
}

export const WORKING_WORDS: Record<string, string> = { yes: "Yes", no: "No", past: "Past", unknown: "Not stated" };
export const workingWord = (v: string | null | undefined): string => WORKING_WORDS[String(v ?? "")] ?? WORKING_WORDS.unknown;
/** the sort order of "working with": yes first, then past, no, and not stated last */
const WORKING_RANK: Record<string, number> = { yes: 0, past: 1, no: 2, unknown: 3 };
export const workingRank = (v: string | null | undefined): number => WORKING_RANK[String(v ?? "")] ?? 3;

/** PURE. The companies, sorted by "working with" when asked (a stable sort; the name breaks ties) */
export function sortCompanies(items: CompanyRow[], by: "none" | "working" | "working-desc"): CompanyRow[] {
  if (by === "none") return items;
  const s = by === "working" ? 1 : -1;
  return items
    .map((c, i) => ({ c, i }))
    .sort((a, b) => s * (workingRank(a.c.working_with) - workingRank(b.c.working_with)) || a.i - b.i)
    .map((x) => x.c);
}

/** PURE. "2 of the 5 people" style counts for the facts block, only for what the engine gave */
export function countTiles(c: Partial<AccountCounts> | undefined): { key: keyof AccountCounts; label: string; n: number }[] {
  if (!c) return [];
  const names: [keyof AccountCounts, string][] = [["people", "People"], ["companies", "Portfolio companies"], ["working", "Working with"], ["opportunities", "Open opportunities"], ["work", "Linked work"]];
  return names.filter(([k]) => typeof c[k] === "number").map(([k, label]) => ({ key: k, label, n: c[k] as number }));
}

/** PURE. The counts of the glance block, taken from the other blocks' data when the engine did not put them on this one */
export function countsFrom(blocks: { people?: PeopleTreeData | null; companies?: CompaniesData | null; opps?: OppsData | null; work?: WorkData | null }): Partial<AccountCounts> {
  const out: Partial<AccountCounts> = {};
  if (blocks.people) out.people = blocks.people.count;
  if (blocks.companies) {
    out.companies = blocks.companies.count;
    out.working = blocks.companies.working;
  }
  if (blocks.opps) out.opportunities = blocks.opps.count;
  if (blocks.work) out.work = blocks.work.count;
  return out;
}

/** PURE. Does the facts block have anything answered? */
export function hasAccountFacts(d: AccountFactsData | null | undefined): boolean {
  if (!d) return false;
  return !!(d.account_name?.value || d.account_what?.value || d.relationship?.value || d.plan_period?.value || d.our_leads?.length || d.goals?.length);
}

// ── the people tree ──────────────────────────────────────────────────────────────────────────

/** PURE. Every node of a node list, depth first, with its depth */
export function walk(nodes: TreeNode[], depth = 0): { node: TreeNode; depth: number }[] {
  const out: { node: TreeNode; depth: number }[] = [];
  for (const n of nodes) {
    out.push({ node: n, depth });
    out.push(...walk(n.reports, depth + 1));
  }
  return out;
}

/** a long list gets a filter box by name (more than about 25 people) */
export const FILTER_FROM = 25;

export interface TreeFilter {
  /** only people of this sentiment (the chart's bar); null = everyone */
  sentiment: SentimentValue | null;
  /** part of a name, any case; "" = everyone */
  text: string;
}

const fold = (s: string) => s.toLowerCase().normalize("NFKD").replace(/[^\p{L}\p{N}]+/gu, " ").trim();

/** PURE. The tree after a filter: a person stays when they match, or when someone under them does (so a match keeps its place in the tree).
 * Organisations left with no one are dropped. A match keeps `matched` true; the people kept only for their reports keep it false. */
export function filterTree(orgs: TreeOrg[], f: TreeFilter): { orgs: (TreeOrg & { people: (TreeNode & { matched: boolean })[] })[]; shown: number } {
  const q = fold(f.text);
  const keep = (n: TreeNode): (TreeNode & { matched: boolean }) | null => {
    const kids = n.reports.map(keep).filter((x): x is TreeNode & { matched: boolean } => !!x);
    const self = (!f.sentiment || sentimentOf(n.sentiment) === f.sentiment) && (!q || fold(n.name).includes(q));
    if (!self && !kids.length) return null;
    return { ...n, reports: kids, matched: self };
  };
  let shown = 0;
  const out = orgs
    .map((o) => ({ ...o, people: o.people.map(keep).filter((x): x is TreeNode & { matched: boolean } => !!x) }))
    .filter((o) => o.people.length > 0);
  for (const o of out) shown += walk(o.people).filter((x) => (x.node as { matched?: boolean }).matched).length;
  return { orgs: out, shown };
}

/** PURE. The people the tree must open to show the person `id`: the organisation and every manager above them */
export function pathTo(orgs: TreeOrg[], id: string): { org: string; managers: string[] } | null {
  const find = (nodes: TreeNode[], trail: string[]): string[] | null => {
    for (const n of nodes) {
      if (n.id === id) return trail;
      const r = find(n.reports, [...trail, n.id]);
      if (r) return r;
    }
    return null;
  };
  for (const o of orgs) {
    const r = find(o.people, []);
    if (r) return { org: o.id, managers: r };
  }
  return null;
}

/** the tab of a project's own people name this way for a person with no organisation */
export const NO_ORG_NAME = "No organisation stated";
export const orgName = (o: Pick<TreeOrg, "name">): string => o.name || NO_ORG_NAME;

// ── a person's detail ────────────────────────────────────────────────────────────────────────

/** PURE. What the person's sentiment says about itself: where the value came from, in words */
export function sentimentOrigin(s: PersonSentiment): "yours" | "documents" | "none" {
  if (s.by === "person" || s.mark === "yours") return "yours";
  return sentimentOf(s.value) === "unknown" && !s.source ? "none" : "documents";
}

/** PURE. Has the person anything known beyond their name? */
export function knowsNothing(p: Person): boolean {
  return !p.role && !p.organisation && !p.reports_to && !p.known && !p.our_contact && !p.opportunities.length && sentimentOf(p.sentiment.value) === "unknown" && !p.sentiment.written;
}

/** PURE. The fact a sentiment correction is made on: the person's sentiment cell (its id is what the engine takes) */
export function sentimentFact(p: Person): Fact | null {
  const c = p.cells?.sentiment;
  if (c) return c;
  if (!p.sentiment.fact_id) return null;
  return { id: p.sentiment.fact_id, value: p.sentiment.value, slot: "sentiment", source: p.sentiment.source ?? p.source ?? { document: "", doc_id: "", where: null, quote: "" } };
}

/** PURE. Set a person's sentiment to one of the five values through the correction call. Resolves false (and calls nothing)
 * for a value that is not one of the five, or a person with no sentiment cell. */
export async function setSentiment(p: Person, value: string, correct: (f: Fact, value: string) => Promise<boolean>): Promise<boolean> {
  if (!isSentiment(value)) return false;
  const f = sentimentFact(p);
  if (!f) return false;
  return correct(f, value);
}

/** PURE. Take a corrected sentiment back to what the document said. Calls nothing when it is not corrected. */
export async function undoSentiment(p: Person, undo: (factId: string) => Promise<void>): Promise<boolean> {
  if (sentimentOrigin(p.sentiment) !== "yours") return false;
  const f = sentimentFact(p);
  if (!f) return false;
  await undo(f.id);
  return true;
}

/** PURE. A long note shows this many characters until "more" is chosen */
export const CLAMP = 160;
export const clampText = (t: string, open: boolean): { text: string; clipped: boolean } => (open || t.length <= CLAMP ? { text: t, clipped: false } : { text: t.slice(0, CLAMP).trimEnd() + "…", clipped: true });

/** PURE. Can a linked project be opened: is it one of the projects the app lists? */
export const projectExists = (name: string, projects: { name: string }[]): boolean => projects.some((p) => p.name === name);

// ── the page the engine draws for an account ─────────────────────────────────────────────────

type PageTabs = { id: string; title?: string; blocks: { id: string; kind?: string; key?: string; width?: "full" | "half" }[] }[];

/** PURE. Does the engine's page hold a block of the account kinds? (Then the page is drawn from the engine's tabs.) */
export const isAccountPage = (header: { kind?: string } | undefined, page: { tabs: PageTabs } | undefined): boolean =>
  header?.kind === "account" || !!page?.tabs.some((t) => t.blocks.some((b) => !!b.kind && isAccountKind(b.kind)));

/** PURE. The app's default tabs for an account: the engine's five tabs, each with its account blocks (always drawn, so an empty
 * one can say why) and the builtin blocks that have something to show (`has`). */
export function accountDefaultTabs(page: { tabs: PageTabs }, has: (key: string) => boolean): import("./overviewLayout").Tab[] {
  return page.tabs
    .map((t) => ({
      id: t.id,
      title: t.title ?? t.id,
      defaultTitle: t.title ?? t.id,
      builtin: true,
      hidden: false,
      blocks: t.blocks.flatMap((b): import("./overviewLayout").Block[] => {
        if (b.kind && isAccountKind(b.kind)) return [{ id: b.id, kind: b.kind, width: b.width ?? "full", hidden: false }];
        if (b.kind === "builtin" && b.key && has(b.key)) return [{ id: b.id, kind: "builtin", key: b.key as import("./overview").BuiltinKey, width: b.width ?? "full", hidden: false }];
        return [];
      }),
    }))
    .filter((t) => t.blocks.length > 0);
}
