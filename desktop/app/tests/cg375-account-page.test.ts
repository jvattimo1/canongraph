// cg375 — the account Overview: each block kind the engine draws for a client account renders its rows, the tree nests,
// the person's detail shows the sentiment in words with its source (or "set by you"), the sentiment control calls the
// correction with one of the five values, the chart counts, the companies / opportunities / work tables, every empty
// state, and an ordinary page is untouched. Invented names only.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render } from "svelte/server";

vi.mock("../src/lib/api", () => ({ call: () => Promise.resolve({}) }));

import * as A from "../src/lib/account";
import { accountUi } from "../src/lib/stores/account.svelte";
import { OverviewStore } from "../src/lib/stores/overview.svelte";
import { DEFAULT_TAB_DEFS, type Fact, type Overview, type Source } from "../src/lib/overview";
import AccountFacts from "../src/components/overview/AccountFacts.svelte";
import SentimentChart from "../src/components/overview/SentimentChart.svelte";
import PeopleTree from "../src/components/overview/PeopleTree.svelte";
import PersonDetail from "../src/components/overview/PersonDetail.svelte";
import CompaniesTable from "../src/components/overview/CompaniesTable.svelte";
import OppsTable from "../src/components/overview/OppsTable.svelte";
import LinkedWork from "../src/components/overview/LinkedWork.svelte";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
const text = (html: string) => html.replace(/<!--[\s\S]*?-->/g, "").replace(/<[^>]+>/g, " ").replace(/&[a-z]+;|&#\d+;/g, " ").replace(/\s+/g, " ");

// ── invented data ────────────────────────────────────────────────────────────────────────────
const source = (doc = "Larch account plan.docx", quote = "The plan quote"): Source => ({ document: doc, doc_id: "d-" + doc, where: "p.2", quote, char_start: 0, char_end: 5 });
const fact = (id: string, value: string, extra: Partial<Fact> = {}): Fact => ({ id, slot: id, value, source: source(), ...extra });

function sent(value: string, o: Partial<A.PersonSentiment> = {}): A.PersonSentiment {
  return { value, label: A.sentimentWord(value), written: "", by: "documents", written_by: "documents", mark: "documents", fact_id: "f-sent", source: null, ...o };
}
function person(id: string, name: string, o: Partial<A.Person> = {}): A.Person {
  return {
    id, name, role: "", organisation: "", company_id: null, company: null, is_firm: false, reports_to: "", manager_id: null, known: "", our_contact: "",
    sentiment: sent("unknown", { fact_id: `${id}#sentiment` }), opportunities: [], cells: {}, source: source(), ...o,
  };
}
const ines = person("ap:ineshol", "Ines Holm", {
  role: "Chief Executive", organisation: "Alder Foods", company_id: "ac:alderfoods", company: "Alder Foods", known: "Backs the data platform review", our_contact: "Priya Nandan",
  sentiment: sent("positive", { written: "Ines is keen to move quickly", source: source("Call 3.txt", "keen to move"), fact_id: "ap:ineshol#sentiment" }),
  opportunities: [{ id: "ao:alderdataplatformreview", name: "Alder data platform review", stage: "proposal sent" }],
  cells: { role: fact("ap:ineshol|role", "Chief Executive"), sentiment: fact("ap:ineshol|sentiment", "positive") },
});
const tomas = person("ap:tomasreeve", "Tomas Reeve", { role: "Operating Partner", organisation: "Larch Capital", is_firm: true, reports_to: "Marta Quill", manager_id: "ap:martaquill", sentiment: sent("negative", { written: "Tomas doubts the budget", source: source("Call 4.txt", "doubts the budget"), fact_id: "ap:tomasreeve#sentiment" }) });
const marta = person("ap:martaquill", "Marta Quill", { role: "Managing Partner", organisation: "Larch Capital", is_firm: true });
const sam = person("ap:samrowe", "Sam Rowe", { role: "Finance Director", organisation: "Sorrel Logistics", company_id: "ac:sorrellogistics", company: "Sorrel Logistics", sentiment: sent("mixed", { by: "person", mark: "yours", fact_id: "ap:samrowe#sentiment", original: { value: "neutral", source: source("Plan.docx", "Sam is measured") }, written: "Sam is measured", source: source("Plan.docx", "Sam is measured") }), cells: { sentiment: fact("ap:samrowe|sentiment", "mixed", { corrected: { original: { value: "neutral", source: source() }, at: "2026-12-01", note: "" } }) } });
const nobody = person("ap:wrenfell", "Wren Fell", { sentiment: sent("unknown", { fact_id: "ap:wrenfell#sentiment" }), source: null });
const node = (p: A.Person, reports: A.TreeNode[] = []): A.TreeNode => ({ id: p.id, name: p.name, role: p.role, sentiment: p.sentiment.value, reports });
const tree = (extra: Partial<A.PeopleTreeData> = {}): A.PeopleTreeData => ({
  count: 5,
  organisations: [
    { id: "org:larchcapital", name: "Larch Capital", company_id: null, is_firm: true, count: 2, people: [node(marta, [node(tomas)])] },
    { id: "org:alderfoods", name: "Alder Foods", company_id: "ac:alderfoods", is_firm: false, count: 1, people: [node(ines)] },
    { id: "org:sorrellogistics", name: "Sorrel Logistics", company_id: "ac:sorrellogistics", is_firm: false, count: 1, people: [node(sam)] },
    { id: "org:none", name: "", company_id: null, is_firm: false, count: 1, people: [node(nobody)] },
  ],
  people: [marta, tomas, ines, sam, nobody],
  ...extra,
});
const chart = (): A.SentimentChartData => ({
  order: [...A.SENTIMENTS], total: 5, stated: 3,
  counts: [{ value: "positive", label: "Positive", count: 1 }, { value: "neutral", label: "Neutral", count: 0 }, { value: "negative", label: "Negative", count: 1 }, { value: "mixed", label: "Mixed", count: 1 }, { value: "unknown", label: "Not stated", count: 2 }],
});
const companies = (extra: Partial<A.CompaniesData> = {}): A.CompaniesData => ({
  count: 3, working: 1,
  items: [
    { id: "ac:birchhealth", name: "Birch Health", what_it_is: "Clinics", work: "", working_with: "unknown", working: false, working_reason: null, stakeholders: [], stakeholders_more: 0, opportunities: [], engagements: [], cells: {}, source: source() },
    { id: "ac:alderfoods", name: "Alder Foods", what_it_is: "Food maker", work: "Data platform", working_with: "yes", working: true, working_reason: "stated", stakeholders: [{ id: "ap:ineshol", name: "Ines Holm", role: "Chief Executive" }], stakeholders_more: 2, opportunities: [{ id: "ao:alderdataplatformreview", name: "Alder data platform review", stage: "proposal sent", owner: "Priya Nandan" }], engagements: [{ id: "w:alderrollout", name: "Alder rollout", kind: "Project", status: "active" }], cells: {}, source: source() },
    { id: "ac:sorrellogistics", name: "Sorrel Logistics", what_it_is: "Freight", work: "", working_with: "past", working: false, working_reason: null, stakeholders: [], stakeholders_more: 0, opportunities: [], engagements: [], cells: {}, source: null },
  ],
  ...extra,
});
const longNote = "Sorrel wants a fleet data review. ".repeat(12);
const opps = (extra: Partial<A.OppsData> = {}): A.OppsData => ({
  count: 2,
  items: [
    { id: "ao:alderdataplatformreview", name: "Alder data platform review", company: "Alder Foods", company_id: "ac:alderfoods", owner: "Priya Nandan", stage: "proposal sent", notes: "Short note", next_step: "Send the budget", cells: {}, source: source() },
    { id: "ao:sorrelfleetreview", name: "Sorrel fleet review", company: "Sorrel Logistics", company_id: "ac:sorrellogistics", owner: "Dev Anand", stage: "idea", notes: longNote, next_step: "", cells: {}, source: source("Call 5.txt") },
  ],
  ...extra,
});
const work = (): A.WorkData => ({ count: 2, items: [
  { id: "w:alderrollout", name: "Alder rollout", kind: "Technology due diligence", status: "active", how: "linked", company_id: "ac:alderfoods", company: "Alder Foods" },
  { id: "w:oldreview", name: "Old review", kind: null, status: "closed", how: "reads", company_id: null, company: null },
] });
const accountFacts = (): A.AccountFactsData => ({
  account_name: fact("account_name", "Larch Capital"), account_what: fact("account_what", "A growth investor"), relationship: fact("relationship", "Strategic advisor"), plan_period: fact("plan_period", "calendar year 2027"),
  our_leads: [{ ...fact("lead1", "Priya Nandan"), role: "Partner", organisation: "our firm" }], goals: [fact("goal1", "Extend our work to Birch Health")],
});

beforeEach(() => accountUi.reset());

// ── At a glance ──────────────────────────────────────────────────────────────────────────────
describe("account_facts", () => {
  it("draws the answered facts, our leads, the goals and the counts the page carries", () => {
    const t = text(render(AccountFacts, { props: { data: accountFacts(), counts: { people: 5, companies: 3, working: 1, opportunities: 2, work: 2 } } }).body);
    for (const w of ["Larch Capital", "A growth investor", "Strategic advisor", "calendar year 2027", "Priya Nandan", "Partner, our firm", "Extend our work to Birch Health", "Larch account plan, p.2"]) expect(t).toContain(w);
    const html = render(AccountFacts, { props: { data: accountFacts(), counts: { people: 5, companies: 3, working: 1, opportunities: 2, work: 2 } } }).body;
    for (const k of ["people", "companies", "working", "opportunities", "work"]) expect(html).toContain(`data-count="${k}"`);
    expect(t).toContain("Open opportunities");
  });
  it("says there is no account plan yet, and that Reading is off when it is", () => {
    const empty = { account_name: null, account_what: null, relationship: null, plan_period: null, our_leads: [], goals: [] };
    expect(text(render(AccountFacts, { props: { data: empty } }).body)).toContain("No account plan has been read yet");
    expect(text(render(AccountFacts, { props: { data: empty, readingOff: true } }).body)).toContain("Reading is off");
    expect(text(render(AccountFacts, { props: { data: null } }).body)).toContain("No account plan has been read yet");
  });
});

// ── the tree ─────────────────────────────────────────────────────────────────────────────────
describe("people_tree", () => {
  it("nests organisation, person and reports; a person with no manager sits under the organisation", () => {
    const html = render(PeopleTree, { props: { data: tree() } }).body;
    const t = text(html);
    expect(html.match(/data-testid="person-row"/g)?.length).toBe(5);
    const marta_i = html.indexOf("Marta Quill"), tomas_i = html.indexOf("Tomas Reeve");
    expect(marta_i).toBeGreaterThan(0);
    expect(tomas_i).toBeGreaterThan(marta_i);
    // Tomas is in a nested list inside Marta's item; Ines (no manager) is a first-level row of her own organisation
    expect(html.slice(marta_i, tomas_i)).toContain('class="lvl');
    const ines_i = html.indexOf("Ines Holm");
    expect(html.slice(html.indexOf('data-org="org:alderfoods"'), ines_i)).not.toContain("lvl svelte");
    expect(t).toContain("Larch Capital");
    expect(t).toContain("No organisation stated");
  });
  it("labels the firm and the portfolio companies", () => {
    const html = render(PeopleTree, { props: { data: tree() } }).body;
    expect(html.match(/data-testid="org-portfolio"/g)?.length).toBe(2);
    expect(html.match(/data-testid="org-firm"/g)?.length).toBe(1);
  });
  it("every person row has the sentiment in a word", () => {
    const t = text(render(PeopleTree, { props: { data: tree() } }).body);
    for (const w of ["Positive", "Negative", "Mixed", "Not stated"]) expect(t).toContain(w);
  });
  it("opens the detail beside the tree, tree still drawn", () => {
    accountUi.select("ap:ineshol");
    const html = render(PeopleTree, { props: { data: tree() } }).body;
    expect(html).toContain('data-testid="person-detail"');
    expect(html).toContain('data-testid="people-tree"');
    expect(html.match(/data-testid="person-row"/g)?.length).toBe(5);
    expect(html).not.toContain('role="dialog"');
  });
  it("folds an organisation", () => {
    accountUi.toggleFold("org:larchcapital");
    const html = render(PeopleTree, { props: { data: tree() } }).body;
    expect(html.match(/data-testid="person-row"/g)?.length).toBe(3);
  });
  it("has a name filter only for a long list, and filters by name keeping the manager of a match", () => {
    expect(render(PeopleTree, { props: { data: tree() } }).body).not.toContain('data-testid="tree-filter"');
    expect(render(PeopleTree, { props: { data: tree({ count: 26 }) } }).body).toContain('data-testid="tree-filter"');
    accountUi.nameFilter = "tomas";
    const html = render(PeopleTree, { props: { data: tree() } }).body;
    expect(html.match(/data-testid="person-row"/g)?.length).toBe(2); // Tomas and Marta (kept for her report)
    expect(html).not.toContain("Ines Holm");
    accountUi.nameFilter = "zzz";
    expect(text(render(PeopleTree, { props: { data: tree() } }).body)).toContain("No one matches.");
  });
  it("the chart's bar filters it, and a second choice clears it", () => {
    accountUi.toggleSentiment("negative");
    const html = render(PeopleTree, { props: { data: tree() } }).body;
    expect(html).toContain("Tomas Reeve");
    expect(html).not.toContain("Ines Holm");
    expect(text(html)).toContain("Showing only people who are Negative");
    accountUi.toggleSentiment("negative");
    expect(accountUi.sentiment).toBeNull();
    expect(render(PeopleTree, { props: { data: tree() } }).body).toContain("Ines Holm");
  });
  it("says so when there are no people, and when Reading is off", () => {
    expect(text(render(PeopleTree, { props: { data: { count: 0, organisations: [], people: [] } } }).body)).toContain("No people found in the documents yet.");
    expect(text(render(PeopleTree, { props: { data: null, readingOff: true } }).body)).toContain("Reading is off");
  });
  it("shows one quiet line for corrections that match no row", () => {
    expect(text(render(PeopleTree, { props: { data: tree({ unplaced_corrections: 1 }) } }).body)).toContain("1 correction of yours no longer matches a row");
    expect(text(render(PeopleTree, { props: { data: tree({ unplaced_corrections: 3 }) } }).body)).toContain("3 corrections of yours no longer match a row");
    expect(render(PeopleTree, { props: { data: tree({ unplaced_corrections: 0 }) } }).body).not.toContain("unplaced-corrections");
  });
});

describe("the person's detail", () => {
  const opts = (p: A.Person, extra: Record<string, unknown> = {}) => ({ props: { person: p, onclose: () => {}, oncorrect: async () => true, onundo: async () => {}, ...extra } });
  it("shows role, organisation, what we know, who knows them, the words, the source and the ties", () => {
    const html = render(PersonDetail, opts(ines)).body;
    const t = text(html);
    for (const w of ["Ines Holm", "Chief Executive", "Alder Foods", "Backs the data platform review", "Priya Nandan", "Positive", "Ines is keen to move quickly", "Call 3, p.2", "Alder data platform review", "proposal sent"]) expect(t).toContain(w);
    expect(html).toContain('data-testid="source-chip"');
    expect(html).not.toContain("sentiment-yours");
  });
  it("says 'set by you' for a corrected sentiment and keeps the document's value", () => {
    const html = render(PersonDetail, opts(sam)).body;
    expect(html).toContain('data-testid="sentiment-yours"');
    expect(text(html)).toContain("set by you");
    expect(text(html)).toContain("Mixed");
    expect(text(html)).toContain("The documents said Neutral");
    expect(html).toContain('data-testid="sentiment-undo"');
  });
  it("says a person with nothing known has nothing known", () => {
    expect(text(render(PersonDetail, opts(nobody)).body)).toContain("Nothing more is known about this person yet.");
  });
  it("draws the five values as the control, and none for a reader", () => {
    const html = render(PersonDetail, opts(ines)).body;
    expect(html).toContain('data-testid="sentiment-control"');
    for (const v of A.SENTIMENTS) expect(html).toContain(`data-value="${v}"`);
    const reader = render(PersonDetail, opts(ines, { canEdit: false })).body;
    expect(reader).not.toContain("sentiment-control");
    expect(reader).not.toContain("sentiment-undo");
    expect(render(PersonDetail, { props: { person: ines, onclose: () => {} } }).body).not.toContain("sentiment-control");
  });
  it("the buttons call setSentiment, which calls the correction with the person's sentiment cell and one of the five values", async () => {
    const calls: [string, string][] = [];
    const correct = async (f: Fact, v: string) => (calls.push([f.id, v]), true);
    for (const v of A.SENTIMENTS) expect(await A.setSentiment(ines, v, correct)).toBe(true);
    expect(calls.map((c) => c[1])).toEqual(["positive", "neutral", "negative", "mixed", "unknown"]);
    expect(new Set(calls.map((c) => c[0]))).toEqual(new Set(["ap:ineshol|sentiment"]));
    expect(await A.setSentiment(ines, "ecstatic", correct)).toBe(false);
    expect(await A.setSentiment(ines, "", correct)).toBe(false);
    expect(calls).toHaveLength(5);
    const code = src("components/overview/PersonDetail.svelte");
    expect(code).toMatch(/onclick=\{\(\) => void choose\(v\)\}/);
    expect(code).toMatch(/setSentiment\(p, v, oncorrect\)/);
  });
  it("undo goes back to the document, and only for a corrected sentiment", async () => {
    const ids: string[] = [];
    const undo = async (id: string) => void ids.push(id);
    expect(await A.undoSentiment(sam, undo)).toBe(true);
    expect(ids).toEqual(["ap:samrowe|sentiment"]);
    expect(await A.undoSentiment(ines, undo)).toBe(false);
    expect(ids).toHaveLength(1);
  });
  it("the Overview screen wires the controls to the store's correct and undo", () => {
    const s = src("screens/Overview.svelte");
    expect(s).toContain("oncorrect={(f, v) => S.correct(f, v)}");
    expect(s).toContain("onundo={(id) => S.undoCorrection(id)}");
  });
});

// ── the chart ────────────────────────────────────────────────────────────────────────────────
describe("sentiment_chart", () => {
  it("draws the five bars with their counts and 'Not stated' quieter", () => {
    const html = render(SentimentChart, { props: { data: chart() } }).body;
    for (const v of A.SENTIMENTS) expect(html).toContain(`data-value="${v}"`);
    expect([...html.matchAll(/data-testid="bar-count">(\d+)</g)].map((m) => m[1])).toEqual(["1", "0", "1", "1", "2"]);
    expect(html).toMatch(/class="bar[^"]* quiet[^"]*" data-value="unknown"/);
    expect(text(html)).toContain("Not stated");
    expect(text(html)).toContain("3 of 5 people have a stated sentiment");
  });
  it("bars are buttons only when the tree is on the page", () => {
    expect(render(SentimentChart, { props: { data: chart(), filterable: true } }).body.match(/aria-pressed/g)?.length).toBe(5);
    expect(render(SentimentChart, { props: { data: chart() } }).body).not.toContain("aria-pressed");
  });
  it("names the filter and offers to clear it", () => {
    accountUi.toggleSentiment("mixed");
    const t = text(render(SentimentChart, { props: { data: chart(), filterable: true } }).body);
    expect(t).toContain("shows only people who are Mixed");
    expect(t).toContain("Clear");
  });
  it("says so with no people", () => {
    expect(text(render(SentimentChart, { props: { data: { order: [], total: 0, stated: 0, counts: [] } } }).body)).toContain("No people found");
  });
});

// ── companies, opportunities, work ───────────────────────────────────────────────────────────
describe("companies", () => {
  it("shows working with as a word, the stakeholders and the opportunity count", () => {
    const html = render(CompaniesTable, { props: { data: companies(), onperson: () => {} } }).body;
    const t = text(html);
    for (const w of ["Alder Foods", "Sorrel Logistics", "Birch Health", "Food maker", "Ines Holm", "and 2 more", "1 opportunity", "Alder data platform review", "proposal sent", "Alder rollout"]) expect(t).toContain(w);
    expect([...html.matchAll(/data-testid="working-with" data-working="(\w+)"[^>]*>([^<]*)/g)].map((m) => [m[1], m[2].trim()])).toEqual([["unknown", "Not stated"], ["yes", "Yes"], ["past", "Past"]]);
    expect(html).toContain('data-testid="stakeholder"');
    expect(html.match(/data-testid="source-chip"/g)?.length).toBe(2);
  });
  it("a stakeholder is a button only when the page can open a person", () => {
    expect(render(CompaniesTable, { props: { data: companies(), onperson: () => {} } }).body).toMatch(/<button[^>]*data-testid="stakeholder"/);
    expect(render(CompaniesTable, { props: { data: companies() } }).body).not.toMatch(/<button[^>]*data-testid="stakeholder"/);
  });
  it("sorts by working with, yes first, then the other way, then as given", () => {
    const names = () => [...render(CompaniesTable, { props: { data: companies() } }).body.matchAll(/data-row="ac:(\w+)"/g)].map((m) => m[1]);
    expect(names()).toEqual(["birchhealth", "alderfoods", "sorrellogistics"]);
    accountUi.nextWorkingSort();
    expect(names()).toEqual(["alderfoods", "sorrellogistics", "birchhealth"]);
    accountUi.nextWorkingSort();
    expect(names()).toEqual(["birchhealth", "sorrellogistics", "alderfoods"]);
    accountUi.nextWorkingSort();
    expect(names()).toEqual(["birchhealth", "alderfoods", "sorrellogistics"]);
  });
  it("empty and unplaced", () => {
    expect(text(render(CompaniesTable, { props: { data: companies({ items: [], count: 0 }) } }).body)).toContain("No portfolio companies found in the documents yet.");
    expect(text(render(CompaniesTable, { props: { data: companies({ unplaced_corrections: 2 }) } }).body)).toContain("2 corrections of yours no longer match a row");
    expect(text(render(CompaniesTable, { props: { data: null, readingOff: true } }).body)).toContain("Reading is off");
  });
});

describe("account_opps", () => {
  it("draws each row with its source chip and clamps a long note", () => {
    const html = render(OppsTable, { props: { data: opps() } }).body;
    const t = text(html);
    for (const w of ["Alder data platform review", "Alder Foods", "Priya Nandan", "proposal sent", "Short note", "Send the budget", "Sorrel fleet review", "Dev Anand", "idea"]) expect(t).toContain(w);
    expect(html.match(/data-testid="source-chip"/g)?.length).toBe(2);
    expect(html.match(/data-testid="opp-more"/g)?.length).toBe(1);
    expect(t).not.toContain(longNote.trim());
  });
  it("shows the whole note once opened", () => {
    accountUi.toggleOpen("ao:sorrelfleetreview");
    const html = render(OppsTable, { props: { data: opps() } }).body;
    expect(text(html)).toContain(longNote.trim());
    expect(html).not.toContain('data-testid="opp-more"');
  });
  it("empty, Reading off and unplaced", () => {
    expect(text(render(OppsTable, { props: { data: opps({ items: [], count: 0 }) } }).body)).toContain("No opportunities found in the documents yet");
    expect(text(render(OppsTable, { props: { data: null, readingOff: true } }).body)).toContain("Reading is off");
    expect(text(render(OppsTable, { props: { data: opps({ unplaced_corrections: 1 }) } }).body)).toContain("1 correction of yours no longer matches a row");
  });
});

describe("linked_work", () => {
  it("lists each project; a project the app has is a button, another is plain text", () => {
    const html = render(LinkedWork, { props: { data: work(), canOpen: (n: string) => n === "Alder rollout", onopen: () => {} } }).body;
    const t = text(html);
    for (const w of ["Alder rollout", "Technology due diligence", "Active", "Alder Foods", "Old review", "Closed", "Reads this project"]) expect(t).toContain(w);
    expect(html.match(/<button[^>]*data-testid="open-project"/g)?.length).toBe(1);
    expect(html.match(/data-testid="project-name"/g)?.length).toBe(1);
    expect(render(LinkedWork, { props: { data: work() } }).body).not.toContain("open-project");
  });
  it("empty", () => {
    expect(text(render(LinkedWork, { props: { data: { count: 0, items: [] } } }).body)).toContain("No linked projects yet");
  });
});

// ── the page ─────────────────────────────────────────────────────────────────────────────────
const accountPage = {
  tabs: [
    { id: "glance", title: "At a glance", blocks: [{ id: "b:account_facts", kind: "account_facts", key: "account_facts", width: "full" }, { id: "b:sentiment_chart", kind: "sentiment_chart", width: "half" }, { id: "b:keydocs", kind: "builtin", key: "keydocs", width: "half" }, { id: "b:keydates", kind: "builtin", key: "keydates", width: "half" }, { id: "b:newsince", kind: "builtin", key: "newsince", width: "full" }] },
    { id: "people", title: "People", blocks: [{ id: "b:people_tree", kind: "people_tree", width: "full" }] },
    { id: "companies", title: "Portfolio companies", blocks: [{ id: "b:companies", kind: "companies", width: "full" }] },
    { id: "opportunities", title: "Opportunities", blocks: [{ id: "b:account_opps", kind: "account_opps", width: "full" }] },
    { id: "work", title: "Work", blocks: [{ id: "b:linked_work", kind: "linked_work", width: "full" }] },
  ],
};
const baseOverview = (kind: string, page?: unknown) =>
  ({ header: { project: "Larch", kind, state: "ready", as_of: "2026-12-01T10:00:00Z", reading: "on" }, tiles: [], key_documents: [{ doc_id: "d1", name: "Plan.docx", covers: "x", pinned: false }], analyses: [], proposals: [], answers: {}, decisions: [], layout: null, people: [], technology: [], locations: [], customers: [], products: [], headcount: [], vendors: [], page }) as unknown as Overview;

describe("the page", () => {
  it("an account page has the five tabs of the engine, each with its block kind", () => {
    const s = new OverviewStore();
    s.data = baseOverview("account", accountPage);
    expect(s.tabs.map((t) => t.id)).toEqual(["glance", "people", "companies", "opportunities", "work"]);
    expect(s.tabs.map((t) => t.title)).toEqual(["At a glance", "People", "Portfolio companies", "Opportunities", "Work"]);
    expect(s.tabs.map((t) => t.blocks.map((b) => b.kind))).toEqual([["account_facts", "sentiment_chart", "builtin", "builtin"], ["people_tree"], ["companies"], ["account_opps"], ["linked_work"]]);
    expect(s.tabs[0].blocks[1].width).toBe("half");
    expect(A.ACCOUNT_KINDS.every((k) => !!A.ACCOUNT_TITLES[k])).toBe(true);
  });
  it("an ordinary deal or general page model still draws the old tabs and block kinds", () => {
    const deal = baseOverview("deal", { tabs: [{ id: "glance", blocks: [{ id: "b:keydocs", kind: "builtin" }] }] });
    expect(A.isAccountPage(deal.header, deal.page)).toBe(false);
    const s = new OverviewStore();
    s.data = deal;
    expect(s.tabs[0].id).toBe("glance");
    expect(s.tabs[0].blocks.every((b) => b.kind === "builtin")).toBe(true);
    expect(s.tabs.every((t) => t.blocks.every((b) => !A.isAccountKind(b.kind)))).toBe(true);
    expect(s.tabs.map((t) => t.id).every((id) => DEFAULT_TAB_DEFS.some((d) => d.id === id))).toBe(true);
    const gen = baseOverview("general");
    expect(A.isAccountPage(gen.header, gen.page)).toBe(false);
  });
  it("the Overview screen draws every account kind, with text only", () => {
    const s = src("screens/Overview.svelte");
    for (const k of A.ACCOUNT_KINDS) expect(s).toContain(`b.kind === "${k}"`);
    for (const f of ["AccountFacts", "SentimentChart", "PeopleTree", "CompaniesTable", "OppsTable", "LinkedWork"]) expect(s).toContain(`<${f} `);
    for (const f of ["AccountFacts", "SentimentChart", "PeopleTree", "PersonDetail", "CompaniesTable", "OppsTable", "LinkedWork", "AccountEmpty", "Unplaced", "SentimentMark"]) {
      const c = src(`components/overview/${f}.svelte`);
      expect(c).not.toContain("{@html");
      expect(c).not.toContain("innerHTML");
    }
  });
  it("no new route: the page uses the correction and undo routes already allowed", () => {
    expect(src("lib/stores/overview.svelte.ts")).toContain('"/api/v1/overview/correct/undo"');
  });
});

describe("helpers", () => {
  it("the unplaced line", () => {
    expect(A.unplacedLine(0)).toBeNull();
    expect(A.unplacedLine(undefined)).toBeNull();
    expect(A.unplacedLine(1)).toBe("1 correction of yours no longer matches a row.");
  });
  it("odd sentiment values read as Not stated", () => {
    expect(A.sentimentWord("weird")).toBe("Not stated");
    expect(A.sentimentOf(null)).toBe("unknown");
  });
  it("pathTo finds the organisation and managers above a person", () => {
    expect(A.pathTo(tree().organisations, "ap:tomasreeve")).toEqual({ org: "org:larchcapital", managers: ["ap:martaquill"] });
    expect(A.pathTo(tree().organisations, "ap:nobody")).toBeNull();
  });
  it("clampText", () => {
    expect(A.clampText("short", false).clipped).toBe(false);
    expect(A.clampText(longNote, false).clipped).toBe(true);
    expect(A.clampText(longNote, true).text).toBe(longNote);
  });
});
