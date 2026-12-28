// cg380 — a client account for the preview (?overview=account, account-empty). Everything here is invented.
import type * as A from "../lib/account";
import type { Fact, Overview, Source } from "../lib/overview";

const PLAN = "Larch Capital account plan.docx";
const NOTES = "Relationship notes.docx";
const src = (document: string, where: string, quote: string): Source => ({ document, doc_id: document, where, quote, char_start: null, char_end: null });
const fact = (id: string, value: string, where = "p.1", doc = PLAN): Fact => ({ id, slot: id, value, source: src(doc, where, value) });

type P = [id: string, name: string, role: string, org: string, sentiment: A.SentimentValue, known: string, manager?: string];
const PEOPLE: P[] = [
  ["ap:marta", "Marta Quill", "Managing Partner", "Larch Capital", "positive", "Goal: agree one shared plan for the portfolio"],
  ["ap:tomas", "Tomas Reeve", "Operating Partner", "Larch Capital", "mixed", "Goal: meet each quarter on delivery", "ap:marta"],
  ["ap:ines", "Ines Holm", "Chief Executive", "Alder Foods", "positive", "Backs the data platform review"],
  ["ap:sam", "Sam Rowe", "Finance Director", "Sorrel Logistics", "neutral", "Goal: first workshop on the fleet budget"],
  ["ap:wren", "Wren Fell", "Technology Director", "Birch Health", "unknown", ""],
];
const WORD: Record<A.SentimentValue, string> = { positive: "Positive", neutral: "Neutral", negative: "Negative", mixed: "Mixed", unknown: "Not stated" };

export function accountOverview(o: Overview, empty: boolean): Overview {
  const node = (p: P): A.TreeNode => ({ id: p[0], name: p[1], role: p[2], sentiment: p[4], reports: PEOPLE.filter((x) => x[6] === p[0]).map(node) });
  const orgs = [...new Set(PEOPLE.map((p) => p[3]))];
  const companies: A.CompanyRow[] = ([
    ["alder", "Alder Foods", "Food maker", "Data platform review and rollout", "yes", "Ines Holm"],
    ["sorrel", "Sorrel Logistics", "Freight and warehousing", "Fleet systems assessment", "yes", "Sam Rowe"],
    ["birch", "Birch Health", "Clinics in four regions", "", "unknown", "Wren Fell"],
  ] as const).map(([id, name, what, work, w, who]) => ({
    id: `ac:${id}`, name, what_it_is: what, work, working_with: w, working: w === "yes", working_reason: w === "yes" ? "stated" : null,
    stakeholders: PEOPLE.filter((p) => p[1] === who).map((p) => ({ id: p[0], name: p[1], role: p[2] })), stakeholders_more: 0, opportunities: [], engagements: [], cells: {}, source: src(PLAN, "p.4", name),
  }));
  const opps: A.OppRow[] = ([
    ["alder", "Data platform, second phase", "Alder Foods", "proposal sent", "Send the revised budget by 15 January"],
    ["sorrel", "Fleet systems replacement", "Sorrel Logistics", "scoping", "Workshop with the finance team"],
    ["birch", "Clinic scheduling review", "Birch Health", "idea", "Ask Marta Quill for an introduction"],
  ] as const).map(([id, name, company, stage, next]) => ({ id: `ao:${id}`, name, company, company_id: `ac:${id}`, owner: "Priya Nandan", stage, notes: "", next_step: next, cells: {}, source: src(PLAN, "p.6", name) }));
  const people: A.Person[] = PEOPLE.map((p) => ({
    id: p[0], name: p[1], role: p[2], organisation: p[3], company_id: null, company: null, is_firm: p[3] === "Larch Capital", reports_to: "", manager_id: p[6] ?? null, known: p[5], our_contact: "Priya Nandan",
    sentiment: { value: p[4], label: WORD[p[4]], written: "", by: "documents", mark: "documents", fact_id: `${p[0]}#sentiment`, source: null }, opportunities: [], cells: {}, source: src(NOTES, "p.2", p[1]),
  }));
  const goals = people.filter((p) => p.known.startsWith("Goal: "));
  const counts = (["positive", "neutral", "negative", "mixed", "unknown"] as const).map((v) => ({ value: v, label: WORD[v], count: empty ? 0 : PEOPLE.filter((p) => p[4] === v).length }));
  const facts: A.AccountFactsData = empty
    ? { account_name: null, account_what: null, relationship: null, plan_period: null, our_leads: [], goals: [] }
    : {
        account_name: fact("account_name", "Larch Capital"), account_what: fact("account_what", "A growth investor with nine companies in Northern Europe"),
        relationship: fact("relationship", "Adviser since 2023"), plan_period: fact("plan_period", "Calendar year 2027"),
        our_leads: [{ ...fact("lead1", "Priya Nandan"), role: "Partner" }, { ...fact("lead2", "Dev Anand"), role: "Engagement lead" }],
        goals: [fact("goal1", "Extend the work to Birch Health", "p.2"), fact("goal2", "One shared delivery calendar across the portfolio", "p.2")],
      };
  const b = (kind: string, data: unknown, width: "full" | "half" = "full") => ({ id: `b:${kind}`, kind, key: kind, width, data });
  const bi = (key: string, width: "full" | "half" = "full") => ({ id: `b:${key}`, kind: "builtin", key, width, data: null });
  const focus: A.FocusData = {
    opportunities: opps, opportunities_more: 0, companies: companies.filter((c) => c.working), companies_more: 0,
    people: goals.map((p) => ({ id: p.id, name: p.name, role: p.role, goal: p.known.slice(6), source: p.source })), people_more: 0,
  };
  const tabs = [
    { id: "glance", title: "At a glance", blocks: [...(empty ? [] : [b("account_focus", focus)]), b("account_facts", facts), b("sentiment_chart", { order: counts.map((c) => c.value), total: empty ? 0 : 5, stated: empty ? 0 : 4, counts }, "half"), bi("keydocs", "half"), bi("keydates", "half"), bi("newsince")] },
    { id: "people", title: "People", blocks: [b("people_tree", { count: empty ? 0 : 5, people: empty ? [] : people, organisations: empty ? [] : orgs.map((n) => { const ps = PEOPLE.filter((p) => p[3] === n); return { id: `org:${n}`, name: n, company_id: null, is_firm: n === "Larch Capital", count: ps.length, people: ps.filter((p) => !p[6]).map(node) }; }) })] },
    { id: "companies", title: "Portfolio companies", blocks: [b("companies", { count: empty ? 0 : 3, working: empty ? 0 : 2, items: empty ? [] : companies })] },
    { id: "opportunities", title: "Opportunities", blocks: [b("account_opps", { count: empty ? 0 : 3, items: empty ? [] : opps })] },
    { id: "work", title: "Work", blocks: [b("linked_work", { count: 0, items: [] })] },
  ];
  return {
    ...o,
    header: { ...o.header, project: "Larch Capital", kind: "account", account_why: "description", subject: null },
    one_line: empty ? null : fact("one", "Larch Capital is a growth investor; the plan for 2027 is to widen the work across its companies."),
    tiles: [], financials: null, technology: [], locations: [], customers: [], products: [], people: [], headcount: [], vendors: [], decisions: [],
    key_documents: empty ? [] : [
      { ...o.key_documents[0], doc_id: PLAN, name: PLAN, covers: "goals, people, companies and opportunities" },
      { ...o.key_documents[1], doc_id: NOTES, name: NOTES, covers: "who we know and what they asked for" },
    ],
    key_dates: empty ? [] : o.key_dates, date_suggestions: [],
    page: { tabs } as unknown as Overview["page"],
  };
}
