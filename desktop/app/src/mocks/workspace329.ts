// cg329 — invented data (plants and trees only) for the screens built in cg320 to cg327, so the screenshot script can
// look at them: the Requests tab, Findings, the written sections and diagrams of the Overview, the call re-check.
// Used by mocks/overview.ts (scenarios) and mocks/transport.ts (findings, calls). Nothing here is a real name.

import type { RequestChanges, RequestRow, RequestStatus, RequestsView } from "../lib/requests";
import type { Finding, FindingsView } from "../lib/findings";
import type { Diagram, TextDoc } from "../lib/workspace";
import type { SinceLast } from "../lib/calllist";
import type { BriefPage } from "../lib/brief";

const LIST = "Request list v3.xlsx";
const PREV = "Request list v2.xlsx";

type R = [ref: string, category: string, request: string, response: string, status: RequestStatus, note?: string, docs?: [string, string][]];
const ROWS: R[] = [
  ["1.1", "Finance", "Audited accounts for the last three years", "Uploaded to the room, folder 1.", "answered", "", [["1.1 Audited accounts FY23-FY25.pdf", "file name starts with 1.1"]]],
  ["1.2", "Finance", "Monthly management accounts for the current year", "Uploaded to the room: January to October.", "received", "", [["1.2 Management accounts YTD.xlsx", "file name starts with 1.2"]]],
  ["1.3", "Finance", "Budget for next year, with the assumptions behind it", "", "outstanding"],
  ["1.4", "Finance", "Debt schedule: lenders, amounts, maturities and covenants", "Marked closed in the list.", "outstanding", "Marked closed in the list, no response written"],
  ["1.5", "Finance", "Capital spending plan for the three nurseries", "See request 1.3: the plan is part of the budget pack.", "pointed"],
  ["1.6", "Finance", "Transfer pricing documentation", "Not applicable: all sales are within one country.", "not_applicable"],
  ["1.7", "Finance", "Inventory of seedling stock by species and age at 31 October", "Answered in the stock ledger.", "answered", "", [["1.7 Nursery stock ledger.xlsx", "file name starts with 1.7"], ["Stock count notes.docx", "named in the response"]]],
  ["2.1", "Legal", "Articles of association and shareholder agreements", "Uploaded.", "answered", "", [["2.1 Articles and shareholder agreement.pdf", "file name starts with 2.1"]]],
  ["2.2", "Legal", "List of all land leases, with terms and break dates", "Eleven leases listed in the attached sheet; the Alder Hill lease is being renegotiated and will follow.", "received", "The response says one lease will follow; it has not arrived", [["2.2 Land leases.xlsx", "file name starts with 2.2"]]],
  ["2.3", "Legal", "Pending or threatened claims", "None.", "answered"],
  ["2.4", "Legal", "Environmental permits for each site", "", "outstanding"],
  ["2.5", "Legal", "Supplier agreements above 100,000 per year", "Uploaded: 14 agreements.", "received", "", [["2.5 Supplier agreements (1 of 3).zip", "file name starts with 2.5"], ["2.5 Supplier agreements (2 of 3).zip", "file name starts with 2.5"], ["2.5 Supplier agreements (3 of 3).zip", "file name starts with 2.5"], ["2.5 Index of agreements.xlsx", "file name starts with 2.5"]]],
  ["2.6", "Legal", "Insurance policies and claims history for five years", "", "outstanding"],
  ["3.1", "Grove operations", "Production volumes by species for the last three seasons", "Uploaded.", "answered", "", [["3.1 Production by species.xlsx", "file name starts with 3.1"]]],
  ["3.2", "Grove operations", "Description of the irrigation and water rights at each site", "A summary is in the management presentation, page 17.", "pointed", "Points to a presentation, not a document of its own"],
  ["3.3", "Grove operations", "Maintenance log for the greenhouse climate system", "", "outstanding"],
  ["3.4", "Grove operations", "Seed and sapling supplier list with volumes bought", "Uploaded.", "received", "", [["3.4 Suppliers of seed and saplings.xlsx", "file name starts with 3.4"]]],
  ["3.5", "Grove operations", "Quality complaints from customers in the last two seasons", "Three complaints, all settled; details in the attached file.", "answered", "", [["3.5 Complaints register.xlsx", "file name starts with 3.5"]]],
  ["3.6", "Grove operations", "Organic certification for the Birch Row site", "Not applicable: the site is not certified.", "not_applicable"],
  ["4.1", "People", "Organisation chart with names, roles and years of service", "Uploaded.", "answered", "", [["4.1 Organisation chart.pdf", "file name starts with 4.1"]]],
  ["4.2", "People", "Employment contracts for the ten highest paid people", "Contracts are being anonymised and will follow.", "outstanding", "A response is written, but no document has arrived"],
  ["4.3", "People", "Seasonal labour: number of workers by month and the agency used", "Uploaded.", "received", "", [["4.3 Seasonal labour by month.xlsx", "file name starts with 4.3"]]],
  ["4.4", "People", "Pension plans and any deficit", "Not applicable: defined contribution only.", "not_applicable"],
  ["4.5", "People", "Staff turnover by site for three years", "", "outstanding"],
];

export function requestsView(): RequestsView {
  const rows: RequestRow[] = ROWS.map((r, i) => {
    const [ref, category, request, response, status, note, docs] = r;
    return {
      id: `rq${i + 1}`, ref, category, request, response, status, note: note ?? "", list: LIST, doc_id: LIST, sheet: "Requests", row: i + 5,
      char_start: null, char_end: null,
      docs: (docs ?? []).slice(0, 3).map(([name, why]) => ({ doc_id: name, name, why })),
      docs_more: Math.max(0, (docs ?? []).length - 3),
    };
  });
  const counts = { answered: 0, received: 0, outstanding: 0, pointed: 0, not_applicable: 0, total: rows.length };
  for (const r of rows) counts[r.status]++;
  const changes: RequestChanges = {
    list: LIST, doc_id: LIST, previous: PREV, previous_id: PREV,
    counts: { added: 2, removed: 1, newly_answered: 3, response_changed: 1, status_changed: 2 },
    rows: [
      { kind: "added", ref: "4.5", request: "Staff turnover by site for three years", before: null, after: null, id: "rq25" },
      { kind: "added", ref: "2.6", request: "Insurance policies and claims history for five years", before: null, after: null, id: "rq13" },
      { kind: "removed", ref: "3.7", request: "Lease of the old packing shed", before: null, after: null, id: null },
      { kind: "newly_answered", ref: "1.1", request: "Audited accounts for the last three years", before: null, after: "Uploaded to the room, folder 1.", id: "rq1" },
      { kind: "newly_answered", ref: "3.1", request: "Production volumes by species for the last three seasons", before: null, after: "Uploaded.", id: "rq14" },
      { kind: "newly_answered", ref: "4.1", request: "Organisation chart with names, roles and years of service", before: null, after: "Uploaded.", id: "rq21" },
      { kind: "response_changed", ref: "2.2", request: "List of all land leases, with terms and break dates", before: "Nine leases listed.", after: "Eleven leases listed; Alder Hill to follow.", id: "rq9" },
      { kind: "status_changed", ref: "1.5", request: "Capital spending plan for the three nurseries", before: "Outstanding", after: "Points elsewhere", id: "rq5" },
      { kind: "status_changed", ref: "1.4", request: "Debt schedule: lenders, amounts, maturities and covenants", before: "Answered", after: "Outstanding", id: "rq4" },
    ],
  };
  return {
    v: 1,
    lists: [{ doc_id: LIST, name: LIST, n: rows.length, previous: PREV }],
    rows, counts, as_of: "4 Dec 2026",
    categories: ["Finance", "Legal", "Grove operations", "People"],
    changes: [changes],
  };
}

// ── written section and diagrams (the content the engine stores; each citation also carries the document's name) ─────────

const cite = (doc: string, locator: string, changed = false) => ({ doc_id: doc, locator, name: doc, ...(changed ? { changed: true } : {}) });
const HB = "Handbook of the Birch Row nursery.pdf";
const SL = "Nursery stock ledger.xlsx";
const SC = "Seasonal labour plan.xlsx";

export function proseDoc(): TextDoc {
  return {
    blocks: [
      { t: "h", text: "Where the grove stands" },
      { t: "p", runs: [
        { text: "The grove sells young trees from three nurseries. " },
        { text: "Birch Row holds 41,000 saplings, 58% of the stock", cite: cite(SL, "Stock!C14") },
        { text: ", and the " },
        { text: "spring planting window", b: true },
        { text: " closes on " },
        { text: "30 April", i: true },
        { text: ". Staff numbers rise from 62 to 95 for the season " },
        { text: "(labour plan, page 3)", cite: cite(SC, "p.3", true) },
        { text: "." },
      ] },
      { t: "ul", items: [
        [{ text: "Water rights at Alder Hill are renewed every five years; the next date is 2028." }],
        [{ text: "The Fir Lane greenhouse climate system has no maintenance log in the room yet." }],
        [{ text: "Nine seedling species account for nearly all sales." }, { text: " The handbook names them.", cite: cite(HB, "p.12") }],
      ] },
      { t: "table", head: ["Nursery", "Saplings", "Staff in season"], rows: [
        [[{ text: "Birch Row" }], [{ text: "41,000", cite: cite(SL, "Stock!C14") }], [{ text: "44" }]],
        [[{ text: "Alder Hill" }], [{ text: "19,500", cite: cite(SL, "Stock!C15") }], [{ text: "29" }]],
        [[{ text: "Fir Lane" }], [{ text: "10,000", cite: cite(SL, "Stock!C16") }], [{ text: "22" }]],
      ] },
    ],
  };
}

export function flowDiagram(): Diagram {
  const labels = ["Seed collected", "Seed cleaned and tested", "Sown in trays", "Pricked out", "Potted on", "Hardened off outdoors", "Sorted and labelled", "Shipped to customers"];
  const nodes = labels.map((label, i) => ({ id: `n${i + 1}`, label, ...(i === 1 ? { source: cite(HB, "p.7") } : {}) }));
  return { type: "flow", title: "From seed to shipment", nodes, edges: nodes.slice(1).map((n, i) => ({ from: `n${i + 1}`, to: n.id, ...(i === 3 ? { label: "after 6 weeks" } : {}) })) };
}

export function swimDiagram(): Diagram {
  const lanes = [{ id: "l1", label: "Nursery" }, { id: "l2", label: "Office" }, { id: "l3", label: "Customer" }];
  const nodes = [
    { id: "n1", label: "Sapling batch ready", lane: "l1" }, { id: "n2", label: "Count and grade", lane: "l1" },
    { id: "n3", label: "Invoice raised", lane: "l2", source: cite(SL, "Orders!A2") }, { id: "n4", label: "Plant passport issued", lane: "l2" },
    { id: "n5", label: "Order placed", lane: "l3" }, { id: "n6", label: "Pack and load", lane: "l1" },
    { id: "n7", label: "Delivery received", lane: "l3" }, { id: "n8", label: "Payment sent", lane: "l3" }, { id: "n9", label: "Payment matched", lane: "l2" },
  ];
  const e = (a: number, b: number, label?: string) => ({ from: `n${a}`, to: `n${b}`, ...(label ? { label } : {}) });
  return { type: "swimlane", title: "Who does what in an order", lanes, nodes, edges: [e(5, 1), e(1, 2), e(2, 3), e(3, 4), e(4, 6), e(6, 7), e(7, 8), e(8, 9, "within 30 days")] };
}

export function matrixDiagram(): Diagram {
  const it = (label: string, x: number, y: number, source?: ReturnType<typeof cite>) => ({ label, x, y, ...(source ? { source } : {}) });
  return {
    type: "matrix", title: "Species by effort and return",
    x: { label: "Effort to grow", low: "Low", high: "High" }, y: { label: "Return per tree", low: "Low", high: "High" },
    items: [it("Silver birch", 0.15, 0.8, cite(SL, "Stock!B4")), it("Rowan", 0.3, 0.62), it("Hazel", 0.12, 0.35), it("Field maple", 0.4, 0.45), it("Oak", 0.88, 0.9), it("Beech", 0.75, 0.7), it("Yew", 0.92, 0.55), it("Scots pine", 0.55, 0.2), it("Willow", 0.1, 0.12), it("Hornbeam", 0.65, 0.35)],
  };
}

const at = "2026-12-08T09:30:00.000Z";
export const WORKSPACE_BLOCKS = [
  { id: "x:1", kind: "text" as const, width: "full" as const, content: proseDoc(), by: "Claude Desktop", at },
  { id: "x:2", kind: "diagram" as const, width: "full" as const, content: flowDiagram(), by: "you", at },
  { id: "x:3", kind: "diagram" as const, width: "full" as const, content: swimDiagram(), by: "Claude Code", at },
  { id: "x:4", kind: "diagram" as const, width: "full" as const, content: matrixDiagram(), by: "you", at },
];

/** the engine's reading of those blocks (`page.tabs[].blocks[].data`) */
export function workspacePage(tabId: string, direct = false) {
  return {
    tabs: [{
      id: tabId,
      blocks: WORKSPACE_BLOCKS.map((b) => ({
        id: b.id,
        // cg328: an AI app's addition saved without asking: its mark, the checks in words, and whether Undo is still offered
        ...(direct && b.id === "x:1" ? { direct: { pid: "pr1a2b3c4d", by: "Claude Desktop", score: 100, undo: true, why: ["3 figures cited", "2 citations found in the documents", "nothing differs from a figure the page shows", "nothing repeats what you removed or declined", "small enough to save without asking", "no wording addressed to an AI app"] } } : {}),
        ...(direct && b.id === "x:3" ? { direct: { pid: "pr5e6f7a8b", by: "Claude Code", score: 100, undo: true, why: ["questions and panels are computed from the documents", "small enough to save without asking"] } } : {}),
        data: { content: b.content, as_of: b.at, by: b.by, ...(b.id === "x:1" ? { changed: [SC], line: "A document this section cites changed after it was written: Seasonal labour plan.xlsx." } : {}) },
      })),
    }],
  };
}

// ── Findings: one item of every kind ──────────────────────────────────────────────────────────────────────────────────

const F = (id: string, kind: Finding["kind"], title: string, o: Partial<Finding>): Finding => ({ id, kind, title, where: [], since: "3 days ago", people: [], state: "open", ...o });

export function findingsView(scn: string): FindingsView {
  if (scn === "empty") return { items: [], counts: { open: 0, done: 0, dismissed: 0, by_kind: {} }, line: "", as_of: "2026-12-09T08:00:00Z", skipped: [] };
  const items: Finding[] = [
    F("a1", "action_open", "Send the revised planting schedule to the board", { owner: "Mara Lind", due: "Monday", since: "2 days ago", people: ["Mara Lind"], where: [{ label: "Birch Row planning call, 14 Dec", call: "c1", ts: "02:21", locator: "02:21" }] }),
    F("a2", "action_open", "Name an owner for the Alder Hill water rights renewal", { owner: null, due: "end of month", overdue: true, since: "9 days ago", people: ["Pat Okoro"], where: [{ label: "Alder Hill review call", call: "c2", ts: "06:16", locator: "06:16" }] }),
    F("a3", "action_open", "Check the maintenance log of the Fir Lane greenhouse with the site manager", { owner: "Gus Ferro", since: "5 days ago", people: ["Gus Ferro"], where: [{ label: "Fir Lane site call", call: "c3", ts: "11:02", locator: "11:02" }] }),
    F("q1", "open_question", "Who covers the nursery lease renewal while Gus is away?", { since: "2 days ago", people: ["Mara Lind", "Gus Ferro"], where: [{ label: "Birch Row planning call, 14 Dec", call: "c1", ts: "03:46", locator: "03:46" }] }),
    F("q2", "open_question", "Is the organic certificate for Birch Row still valid after the move?", { since: "6 days ago", people: ["Nora Vance"], where: [{ label: "Certification call", call: "c4", ts: "08:30", locator: "08:30" }, { label: "Handbook of the Birch Row nursery.pdf", doc_id: "hb", locator: "p.31" }] }),
    F("s1", "said_vs_documents", "Sapling losses: said 8.2% on a call, the stock ledger says 5.1%", { detail: "Dana Kline said it at 00:21; the ledger row is Stock!F9.", since: "4 days ago", people: ["Dana Kline"], where: [{ label: "Stock review call", call: "c5", ts: "00:21", locator: "00:21" }, { label: "Nursery stock ledger.xlsx", doc_id: "sl", locator: "Stock!F9" }] }),
    F("s2", "said_vs_documents", "Seasonal staff: said 140 on a call, the labour plan says 95", { since: "4 days ago", people: ["Marcus Webb"], where: [{ label: "Stock review call", call: "c5", ts: "01:52", locator: "01:52" }, { label: "Seasonal labour plan.xlsx", doc_id: "sc", locator: "p.3" }] }),
    F("r1", "request_outstanding", "1.3 Budget for next year, with the assumptions behind it", { since: "9 days ago", where: [{ label: "Request list v3.xlsx", doc_id: "rl", locator: "row 7", request: "rq3" }] }),
    F("r2", "request_outstanding", "2.4 Environmental permits for each site", { since: "9 days ago", where: [{ label: "Request list v3.xlsx", doc_id: "rl", locator: "row 14", request: "rq11" }] }),
    F("r3", "request_outstanding", "3.3 Maintenance log for the greenhouse climate system", { since: "9 days ago", where: [{ label: "Request list v3.xlsx", doc_id: "rl", locator: "row 21", request: "rq16" }] }),
    F("o1", "one_source_row", "Customer Halvorsen Nursery Supplies rests on one document", { detail: "Only the Information Memorandum names it.", since: "1 day ago", where: [{ label: "Overview, Customers", screen: "overview", row: { table: "customers", id: "c4" } }] }),
    F("o2", "one_source_row", "Vendor Fjord Irrigation rests on one document", { since: "1 day ago", where: [{ label: "Overview, Vendors", screen: "overview", row: { table: "vendors", id: "v3" } }] }),
    F("p1", "needs_your_approval", "Claude Desktop proposes a written section and a diagram on the Grove memo page", { since: "today", where: [{ label: "Overview", screen: "overview", proposal: 301 }] }),
    F("d1", "action_open", "Book the greenhouse inspection", { state: "done", owner: "Pat Okoro", since: "12 days ago", people: ["Pat Okoro"], where: [{ label: "Fir Lane site call", call: "c3", ts: "12:40", locator: "12:40" }] }),
    F("d2", "open_question", "Does the water licence cover the new pond?", { state: "dismissed", since: "12 days ago", people: ["Nora Vance"], where: [{ label: "Certification call", call: "c4", ts: "04:10", locator: "04:10" }] }),
  ];
  const shown = scn === "allmarked" ? items.map((i) => ({ ...i, state: i.state === "open" ? ("done" as const) : i.state })) : items;
  const by_kind: FindingsView["counts"]["by_kind"] = {};
  for (const i of shown) if (i.state === "open") by_kind[i.kind] = (by_kind[i.kind] ?? 0) + 1;
  return { items: shown, counts: { open: shown.filter((i) => i.state === "open").length, done: shown.filter((i) => i.state === "done").length, dismissed: shown.filter((i) => i.state === "dismissed").length, by_kind }, line: "", as_of: "2026-12-09T08:00:00Z", skipped: [] };
}

// ── Calls: "Since the last call" and the brief ─────────────────────────────────────────────────────────────────────────

export function sinceLast(): SinceLast {
  const mk = (id: string, text: string, status: "done" | "mentioned" | "not mentioned", o: object = {}) => ({ id, text, status, overdue: false, mark: null, ticked: false, shown: "open" as const, ...o });
  const items = [
    mk("s1", "Send the revised planting schedule to the board", "done", { owner: "Mara Lind", shown: "done" }),
    mk("s2", "Check the Fir Lane greenhouse maintenance log", "mentioned", { owner: "Gus Ferro", due: "Friday", shown: "open" }),
    mk("s3", "Name an owner for the Alder Hill water rights renewal", "not mentioned", { due: "end of month", overdue: true, shown: "not_mentioned" }),
    mk("s4", "Ask the seed supplier for a price for next season", "not mentioned", { owner: "Pat Okoro", shown: "not_mentioned" }),
    mk("s5", "Order new labels for the Birch Row beds", "not mentioned", { mark: "dropped", shown: "dropped" }),
  ];
  return { call: { id: "c0", title: "Birch Row planning call", date: "26 Nov 2026" }, items: items as SinceLast["items"], counts: { done: 1, open: 1, not_mentioned: 2, dropped: 1 } };
}

export function briefPage(names: string[]): BriefPage {
  const c = { id: "c1", title: "Birch Row planning call", date: "26 Nov 2026" };
  const d = { id: "c2", title: "Alder Hill review call", date: "19 Nov 2026" };
  return {
    with: names, people: names.map((n) => ({ name: n, calls: 3, last_call: c })), last_call: c,
    open_items: [
      { text: "Check the Fir Lane greenhouse maintenance log", owner: "Gus Ferro", due: "Friday", status: "mentioned", side: "theirs", call: c, ts: "11:02", cite: "Birch Row planning call, 26 Nov" },
      { text: "Name an owner for the water rights renewal", owner: null, due: "end of month", status: "not mentioned", side: "unassigned", call: d, ts: "06:16", cite: "Alder Hill review call, 19 Nov" },
    ],
    waiting_on_us: [{ text: "Send the revised planting schedule", owner: "Mara Lind", due: "Monday", status: "not mentioned", side: "ours", call: c, ts: "02:21", cite: "Birch Row planning call, 26 Nov" }],
    questions: [{ text: "Who covers the lease renewal while Gus is away?", source: "call", call: c, ts: "03:46", cite: "Birch Row planning call, 26 Nov" }],
    contradicted: [{ what: "sapling losses", said: "8.2%", period: "last season", speaker: "Dana Kline", documents_say: "5.1%", document: "Nursery stock ledger.xlsx", call: d, ts: "00:21", cite: "Alder Hill review call, 19 Nov" }],
    lines: 5, text: "Before this call\n- Check the Fir Lane greenhouse maintenance log",
  };
}
