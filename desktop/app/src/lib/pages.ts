// cg255 — subject pages: one per vendor and per contract, written by the engine (no model call) from the
// contract registers, the contract documents, the person's notes and corrections and the session log
// (canongraph/pages/). Every fact and quote carries its source; text is shown as text, never as HTML.
import { call } from "./api";
import type { Source } from "./overview";

export type PageKind = "vendor" | "contract" | "system" | "person";
export interface PageRow { id: string; kind: PageKind; title: string; facts: number; documents: number; questions: number; names?: string[]; state?: string; org?: string }
export interface PageList { pages: PageRow[]; more?: number; counts?: Record<string, number>; updating?: boolean; /** cg277: the first build is still running */ preparing?: boolean }
/** cg277: `row` names the register row a cell came from (a system with one row per environment). */
export interface PageFact { id: string; role: string; label: string; value: string; unit?: string; differs?: boolean; by_model?: boolean; source: Source; row?: string }
export interface PageRowGroup { id: string; document?: string; where?: string }
export interface PageDoc { doc_id: string; name: string; role: "contract" | "register" | "report" | "names them" | "mentions"; places: number }
/** cg268: a system's state (in use, retired, planned, offered by a vendor) with the cell or quote it comes from. */
export interface PageState { value: string; text?: string; source?: Source; by_model?: boolean; differs?: boolean; also?: { value: string; text?: string; source?: Source }[] }
export interface PageQuote { id: string; clause: string; heading: string | null; text: string; source: Source }
export interface PageCorrection { label: string; value: string; was: string | null; was_source: Partial<Source> | null; note: string | null }
export interface PageAsked { when: string; app: string; question: string; session: string }
export interface SubjectPage {
  id: string;
  kind: PageKind;
  title: string;
  names: string[];
  vendor?: { id: string; title: string };
  contracts?: { id: string; title: string }[];
  /** cg268: a system's state and the vendor pages it links to; a vendor page lists its systems (ids and titles only) */
  state?: PageState;
  vendors?: { id: string; title: string }[];
  systems?: { id: string; title: string }[];
  read_by_model?: boolean;
  /** cg268: a person's organisation (when a document states it) and the calls they attended (date and call id) */
  org?: string | null;
  calls?: { id: string; date: string; title: string }[];
  facts: PageFact[];
  documents: PageDoc[];
  quotes: PageQuote[];
  yours: { corrections?: PageCorrection[]; notes?: { id: string; first_line: string }[] };
  asked?: PageAsked[];
  /** cg265: served from the last build while the documents changed; the engine rebuilds it behind. */
  updating?: boolean;
  /** cg277: the register rows the facts come from; with more than one, a row's cells are shown together. */
  rows?: PageRowGroup[];
  /** cg277: the answer while the pages are being built for the first time (no page yet). */
  preparing?: boolean;
}

export const pagesApi = {
  list: () => call<PageList>("/api/v1/pages"),
  one: (id: string) => call<SubjectPage>(`/api/v1/pages/${encodeURIComponent(id)}`),
};

const LEGAL = new Set("gmbh ag plc bv nv llp ltd limited se kft ab inc co corp corporation sa srl spa oy as llc the".split(" "));

/** PURE. A name as the engine folds it for "the same vendor" on a page: lower case, no accents, no legal-form
 *  words, and no "and" ("&" is not a letter), so "Elm & Ash" and "Elm and Ash Ltd" are one. */
export function nameWords(name: string): string[] {
  const t = name.normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
  return t.split(" ").filter((w) => w && w !== "and" && !LEGAL.has(w));
}

/** PURE. The vendor page of a supplier row: only the SAME vendor (equal names). A name that merely begins with a
 *  page's name ("Oak Valley Farms" for an "Oak" page) is not that vendor: it opens its own page, or none. */
export function pageForVendor(name: string, rows: PageRow[]): PageRow | null {
  const a = nameWords(name);
  if (!a.length) return null;
  for (const r of rows) {
    if (r.kind !== "vendor") continue;
    const b = nameWords(r.title);
    if (a.length === b.length && a.every((w, i) => b[i] === w)) return r;
  }
  return null;
}

/** PURE. A system name as the engine folds it: lower case, no accents, words only. */
export function systemWords(name: string): string {
  return name.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
}

/** PURE. The page of a system row of the Technology tab: the page that goes by exactly this name (its title or a
 *  name it is also written as). Two pages that both go by it, or none, is no page: it never opens a guess. */
export function pageForSystem(name: string, rows: PageRow[]): PageRow | null {
  const k = systemWords(name);
  if (!k) return null;
  const hits = rows.filter((r) => r.kind === "system" && [r.title, ...(r.names ?? [])].some((n) => systemWords(n) === k));
  return hits.length === 1 ? hits[0] : null;
}

/** PURE. The page of a person row of the People tab: the page that goes by this name (its title or a spelling it is
 *  also written as) AND the same organisation (both stated, or neither). Two such pages, or none, is no page. */
export function pageForPerson(name: string, org: string, rows: PageRow[]): PageRow | null {
  const k = systemWords(name);
  if (!k) return null;
  const o = systemWords(org || "");
  const hits = rows.filter((r) => r.kind === "person" && [r.title, ...(r.names ?? [])].some((n) => systemWords(n) === k) && systemWords(r.org ?? "") === o);
  return hits.length === 1 ? hits[0] : null;
}

/** cg277 PURE. How long to wait before asking again while a reply says "updating" or "being prepared": 3 s, growing
 *  by half each time, never more than 30 s; and no more than POLL_MAX_ATTEMPTS asks for one open page. */
export const POLL_MAX_ATTEMPTS = 40;
export function nextPollMs(attempt: number): number {
  return Math.min(30000, Math.round(3000 * 1.5 ** Math.max(0, attempt)));
}

/** cg277 PURE. The facts of a page as groups: the facts of one register row together (in the order of the rows), the
 *  rest first and unnamed. A page with one row or none is one unnamed group, as before. */
export function factGroups(p: SubjectPage): { row: PageRowGroup | null; facts: PageFact[] }[] {
  const rows = p.rows ?? [];
  if (rows.length < 2) return p.facts.length ? [{ row: null, facts: p.facts }] : [];
  const out: { row: PageRowGroup | null; facts: PageFact[] }[] = [];
  const loose = p.facts.filter((f) => !f.row || !rows.some((r) => r.id === f.row));
  if (loose.length) out.push({ row: null, facts: loose });
  for (const r of rows) {
    const mine = p.facts.filter((f) => f.row === r.id);
    if (mine.length) out.push({ row: r, facts: mine });
  }
  return out;
}

export function contractRows(rows: PageRow[]): PageRow[] {
  return rows.filter((r) => r.kind === "contract");
}

export interface PageSection { key: "facts" | "documents" | "quotes" | "yours" | "asked" | "contracts" | "links" | "calls"; title: string }

/** PURE. The sections a page shows, in order; an empty one is absent. */
export function sections(p: SubjectPage): PageSection[] {
  const out: PageSection[] = [];
  if (p.facts.length) out.push({ key: "facts", title: "Facts" });
  if (p.contracts?.length) out.push({ key: "contracts", title: "Contracts" });
  if (p.vendors?.length || p.systems?.length) out.push({ key: "links", title: p.vendors?.length ? "Vendor" : "Systems" });
  if (p.documents.length) out.push({ key: "documents", title: "Documents" });
  if (p.calls?.length) out.push({ key: "calls", title: "Calls attended" });
  if (p.quotes.length) out.push({ key: "quotes", title: "Quotes" });
  if (p.yours.corrections?.length || p.yours.notes?.length) out.push({ key: "yours", title: "Yours" });
  if (p.asked?.length) out.push({ key: "asked", title: "Asked before" });
  return out;
}

export const KIND_LABEL: Record<PageKind, string> = { vendor: "Vendor", contract: "Contract", system: "System", person: "Person" };
export const STATE_LABEL: Record<string, string> = { "in use": "In use", retired: "Retired", planned: "Planned", offered: "Offered by a vendor, not in use" };

export function placesWord(n: number): string {
  return n === 1 ? "1 place" : `${n} places`;
}
