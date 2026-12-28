// cg160 — the mock engine's briefing (project "Larch", invented names only). Pick a state with
// ?briefing=<scenario>:
//   new          (default) Arrived + Now disagrees + Still open
//   nothing-new  nothing since the marker: Still open moves up
//   up-to-date   nothing new and nothing open
//   importing    an import is running: coverage in the header, the working line, and three more
//                lines arrive on the next read (the "3 new lines (show)" bar)
//   preparing    the first briefing is being prepared
//   busy         the engine answers with its last saved briefing while it works
//   caught-up    "I'm caught up" was pressed: the batch is folded into Earlier
//   longtext     150-character document names, 200-character questions, long values
// The engine's rules are mirrored where the page depends on them: one line, one place; Later hides a
// line; caught-up folds new lines into `earlier` (undoable); settle reuses the conflicts check.

import type { ArrivedLine, Briefing, DisagreeLine, Side } from "../lib/briefing";

export const SCENARIOS = ["new", "nothing-new", "up-to-date", "importing", "preparing", "busy", "caught-up", "longtext", "judging", "none-confirmed", "first-arrived", "project-name", "other-values", "rules-only"] as const;
export type Scenario = (typeof SCENARIOS)[number];

const params = typeof location !== "undefined" ? new URLSearchParams(location.search) : new URLSearchParams();
// cg171: the Overview's "new since you last looked" strip reads this briefing; ?overview=<scenario>
// picks the briefing that goes with it
const OV_TO_BRIEFING: Record<string, string> = { partial: "nothing-new", building: "nothing-new", "reading-off": "up-to-date", general: "nothing-new" };
const asked = params.get("briefing") ?? OV_TO_BRIEFING[params.get("overview") ?? ""] ?? null;
export const scenario: Scenario = (SCENARIOS as readonly string[]).includes(asked ?? "") ? (asked as Scenario) : "new";
export const active = params.has("briefing") || params.has("overview");

const day = (d: number, h = 9, m = 0) => new Date(2026, 10, d, h, m).toISOString(); // November 2026, local time

function side(value: string, document: string, where: string | null, date: string | null, quote: string): Side {
  return { value, document, doc_id: document, where, date, quote, char_start: null, char_end: null };
}

function dis(id: string, question: string, sides: Side[], since: string, isNew: boolean, extra: Partial<DisagreeLine> = {}): DisagreeLine {
  return { id, question, sides, since, new: isNew, returned: null, entity_id: "e_larch", aspect: id, ...extra };
}

const ARRIVED: ArrivedLine[] = [
  { id: "imp-28nov", count: 42, at: day(28, 16, 5), from: "data room folder 8.3" },
  { id: "imp-29nov", count: 6, at: day(29, 10, 40), from: "email from Ilse Varnholt" },
];

const NEW_DIS: DisagreeLine[] = [
  dis("transition", "Transition period: 12 months or 0–18 months?", [
    side("12 months", "Separation Playbook.pdf", "p.14", day(12), "The transition services will run for 12 months from completion."),
    side("0–18 months", "Standalone Cost Assumptions.xlsx", "Assumptions!C9", day(20), "TSA duration 0–18 months"),
  ], day(28), true),
  dis("sites", "Sites in scope: 14 or 11?", [
    side("14 sites", "Larch Operations Overview.pptx", "slide 6", day(18), "Operations span 14 sites across four countries."),
    side("11 sites", "Property Schedule v3.xlsx", "Sites!A2:A12", day(28), "11 rows, one per site"),
  ], day(28), true, { returned: "back" }),
];

const OPEN: DisagreeLine[] = [
  dis("standalone", "Standalone cost: 4.2m or 5.1m?", [
    side("EUR 4.2m", "Standalone Cost Assumptions.xlsx", "Summary!F22", day(12), "Total standalone cost 4.2m"),
    side("EUR 5.1m", "Management Presentation.pdf", "p.31", day(9), "standalone costs of EUR 5.1m per year"),
  ], day(12), false),
  dis("headcount", "Headcount basis: 516 or 530 users?", [
    side("516 users", "IT Inventory.xlsx", "Users!B3", day(19), "516 active users"),
    side("530 users", "Separation Playbook.pdf", "p.8", day(12), "around 530 users will move"),
  ], day(19), false),
  dis("golive", "Go-live: Q2 or Q3?", [
    side("Q2 2027", "Programme Plan.pdf", "p.3", day(19), "Go-live is planned for Q2 2027."),
    side("Q3 2027", "Steering Committee Notes 18 Nov.docx", "p.2", day(18), "go-live moves to Q3"),
  ], day(19), false),
  dis("licences", "Licence count: 610 or 640?", [side("610", "Licence Register.xlsx", "A1", day(10), "610"), side("640", "Vendor Letter.pdf", "p.1", day(11), "640")], day(11), false),
];

const MORE_FROM_IMPORT: { arrived: ArrivedLine[]; disagrees: DisagreeLine[] } = {
  arrived: [{ id: "imp-30nov-b", count: 120, at: day(30, 11, 24), from: "data room folder 9.1" }],
  disagrees: [
    dis("dataroom", "Data centre exit date: March or June 2027?", [
      side("March 2027", "Hosting Contract Summary.pdf", "p.2", day(30), "exit by 31 March 2027"),
      side("June 2027", "Programme Plan.pdf", "p.5", day(19), "data centre exit June 2027"),
    ], day(30), true),
    dis("payroll", "Payroll provider after close: in-house or outsourced?", [
      side("in-house", "HR Separation Plan.docx", "p.4", day(30), "payroll will be run in-house"),
      side("outsourced", "Separation Playbook.pdf", "p.22", day(12), "payroll outsourced to a provider"),
    ], day(30), true),
  ],
};

const LONG_DOC_A = "Project Larch — Separation Playbook and Day-One Readiness Assessment (Final Draft for Steering Committee Review, Version 7.3, Restricted Distribution).pdf";
const LONG_DOC_B = "Larch Standalone Cost Assumptions Workbook — Constant Currency Restatement incl. TSA Exit Costs, One-Off Separation Costs and Run-Rate Model v12.xlsx";
const LONG_Q = "Total one-off separation cost for the IT carve-out, including the data centre exit, licence novation and the transitional service agreement exit fees: EUR 4,236,000 or EUR 5,180,000?";

const LONG: DisagreeLine[] = [
  dis("long-cost", LONG_Q, [
    side("EUR 4,236,000 (FY26 budget, constant currency)", LONG_DOC_B, "One-off Separation Costs!F122", day(27), "Total one-off separation cost EUR 4,236,000 (FY26 budget, constant currency)"),
    side("EUR 5,180,000 (management case, including contingency of 12%)", LONG_DOC_A, "p.142", day(24), "we expect one-off separation costs of EUR 5,180,000 including a contingency of 12%"),
  ], day(28), true),
  dis("long-2", "Transition period: 12 months or 0–18 months?", [
    side("12 months", LONG_DOC_A, "p.14", day(12), "The transition services will run for 12 months from completion."),
    side("0–18 months", LONG_DOC_B, "Assumptions!C9", day(20), "TSA duration 0–18 months"),
  ], day(28), true),
];

function base(): Briefing {
  return {
    header: { project: "Larch", since: day(27, 17, 30), as_of: day(30, 11, 20), coverage: { read: 803, total: 803 }, state: "ready" },
    arrived: [],
    disagrees: [],
    still_open: [],
    more_open: 0,
    possible: 0,
    earlier: null,
    working: null,
  };
}

/** cg161: every scenario's briefing, for the schema test shared with the engine
 * (tests/fixtures/briefing.schema.json). */
export function scenarioBriefing(s: Scenario): Briefing {
  return build(s);
}

function build(s: Scenario): Briefing {
  const b = base();
  switch (s) {
    case "new":
      return { ...b, arrived: ARRIVED, disagrees: NEW_DIS, still_open: OPEN.slice(0, 3), more_open: 4, possible: 2 };
    case "nothing-new":
      return { ...b, still_open: OPEN.slice(0, 3), more_open: 4 };
    case "up-to-date":
      return b;
    case "importing":
      return {
        ...b,
        header: { ...b.header, coverage: { read: 666, total: 803 } },
        arrived: [ARRIVED[0]],
        disagrees: [NEW_DIS[0]],
        still_open: OPEN.slice(0, 3),
        more_open: 4,
        working: { read: 666, total: 803 },
      };
    case "preparing":
      return { ...b, header: { ...b.header, since: null, state: "preparing", coverage: { read: 212, total: 803 } }, working: { read: 212, total: 803 } };
    case "busy":
      return { ...b, header: { ...b.header, as_of: day(30, 9, 5) }, arrived: ARRIVED, disagrees: NEW_DIS, still_open: OPEN.slice(0, 3), more_open: 4, updating: true };
    case "caught-up":
      return { ...b, header: { ...b.header, since: day(30, 11, 30) }, still_open: OPEN.slice(0, 3), more_open: 4, earlier: { at: day(30, 11, 30), arrived: ARRIVED, disagrees: NEW_DIS } };
    case "longtext":
      return {
        ...b,
        header: { ...b.header, coverage: { read: 12_480, total: 12_803 } },
        arrived: [{ id: "imp-long", count: 1_204, at: day(28, 16, 5), from: "data room folder 8.3 — Commercial / Customer Contracts / Framework Agreements and Amendments 2019–2026 (scanned copies)" }],
        disagrees: LONG,
        still_open: [dis("long-open", LONG_Q.replace("one-off", "recurring"), LONG[0].sides, day(12), false), ...OPEN.slice(0, 2)],
        more_open: 38,
        possible: 11,
        working: { read: 12_480, total: 12_803 },
      };
    case "judging":
      // cg164: the judge is part-way through a rebuild; confirmed lines appear as it goes
      return {
        ...b,
        header: { ...b.header, rules_only: false, judge: { checked: 12, of: 226, running: true, run: { done: 12, of: 30 } } },
        disagrees: [NEW_DIS[0]],
        possible: 214,
      };
    case "none-confirmed":
      // cg164: the judge read 30 of 226 and confirmed none: said plainly, no count of "possible"
      return { ...b, header: { ...b.header, rules_only: false, judge: { checked: 30, of: 226, running: false } }, possible: 224 };
    case "first-arrived":
      // cg164b: no "I'm caught up" yet: every import so far is ONE Arrived line
      return {
        ...b,
        header: { ...b.header, since: null, rules_only: false, judge: { checked: 30, of: 226, running: false } },
        arrived: [
          { id: "imp-18nov", count: 1_100, at: day(18, 9, 10), from: "data room folder 1" },
          { id: "imp-20nov", count: 260, at: day(20, 14, 0), from: "data room folder 4.2" },
          { id: "imp-21nov", count: 31, at: day(21, 8, 30), from: "email from Ilse Varnholt" },
        ],
        disagrees: [NEW_DIS[0]],
      };
    case "project-name":
      // cg164b: a project whose name already starts with "Project" is shown as it is
      return { ...b, header: { ...b.header, project: "Project Larch Carve-out" }, arrived: ARRIVED, disagrees: NEW_DIS };
    case "other-values":
      // cg164b: the judge read the two most material of four values; the line says so
      return {
        ...b,
        header: { ...b.header, rules_only: false, judge: { checked: 30, of: 226, running: false } },
        disagrees: [dis("rev4", "Larch Holdings FY2025 revenue: 21,000 or 19,400? (and 2 other values)", [
          side("21,000", "Larch Holdings plan.md", "p.1", day(20), "Larch Holdings expects revenue of 21,000 in FY2025"),
          side("19,400", "Larch plan.xlsx", "Plan!B6", day(18), "Cell B6: 19400"),
          side("20,100", "Larch board pack.xlsx", "Plan!B6", day(19), "Cell B6: 20100"),
          side("19,950", "Larch budget.xlsx", "Plan!B6", day(17), "Cell B6: 19950"),
        ], day(28), true)],
      };
    case "rules-only":
      // cg164b: Reading is off: no judge line, the rules' lines and the "N possible" link, said plainly
      return { ...b, header: { ...b.header, rules_only: true }, disagrees: NEW_DIS, still_open: OPEN.slice(0, 2), possible: 2 };
  }
}

// ---- state ------------------------------------------------------------------------------------
let current: Briefing | null = null;
let reads = 0;
let caughtUndo: Briefing | null = null;
const later = new Set<string>();
const settled = new Map<string, string>(); // batch → line id
const clientQuestions = new Set<string>();
let seq = 0;

function view(empty: boolean): Briefing {
  if (empty) return { ...base(), header: { ...base().header, state: "empty", since: null, coverage: { read: 0, total: 0 } } };
  if (!current) current = build(scenario);
  reads++;
  // importing: the background rebuild lands after the page's first read
  if (scenario === "importing" && reads === 2) {
    current = {
      ...current,
      header: { ...current.header, coverage: { read: 731, total: 803 }, as_of: day(30, 11, 26) },
      arrived: [...current.arrived, ...MORE_FROM_IMPORT.arrived],
      disagrees: [...current.disagrees, ...MORE_FROM_IMPORT.disagrees],
      working: { read: 731, total: 803 },
    };
  }
  const hide = (xs: DisagreeLine[]) => xs.filter((x) => !later.has(x.id) && ![...settled.values()].includes(x.id));
  return { ...current, disagrees: hide(current.disagrees), still_open: hide(current.still_open), arrived: current.arrived.filter((a) => !later.has(a.id)) };
}

/** true when this module answers the path (the transport tries it before the conflicts routes). */
export function owns(p: string, body: Record<string, unknown> | undefined): boolean {
  if (p.startsWith("/api/v1/briefing")) return true;
  if (p === "/api/v1/conflicts/check") return String(body?.entity_id ?? "") === "e_larch";
  if (p === "/api/v1/conflicts/undo_batch") return settled.has(String(body?.batch_id ?? ""));
  return false;
}

export function route(p: string, body: Record<string, unknown> | undefined, ctx: { empty: boolean; fail: (s: number, b: Record<string, unknown>) => never }): unknown {
  if (p === "/api/v1/briefing") return view(ctx.empty);
  if (p === "/api/v1/briefing/caught-up") {
    if (!current) current = build(scenario);
    caughtUndo = current;
    const now = new Date().toISOString();
    current = { ...current, header: { ...current.header, since: now }, arrived: [], disagrees: [], earlier: { at: now, arrived: current.arrived, disagrees: current.disagrees } };
    return { marker: now, undo_token: `cu-${++seq}` };
  }
  if (p === "/api/v1/briefing/caught-up/undo") {
    if (caughtUndo) current = caughtUndo;
    caughtUndo = null;
    return { marker: current?.header.since ?? null };
  }
  if (p === "/api/v1/briefing/later") {
    const id = String(body?.line_id ?? "");
    if (!id) ctx.fail(400, { error: "line_id is required" });
    later.add(id);
    return { line_id: id, back_at: new Date(Date.now() + 3 * 86_400_000).toISOString() };
  }
  if (p === "/api/v1/briefing/client-questions") {
    clientQuestions.add(String(body?.line_id ?? ""));
    return { line_id: body?.line_id, count: clientQuestions.size };
  }
  if (p === "/api/v1/conflicts/check") {
    const id = String(body?.aspect ?? "");
    const batch = `brf-${++seq}`;
    settled.set(batch, id);
    return { batch_id: batch, resolved: 1 };
  }
  if (p === "/api/v1/conflicts/undo_batch") {
    settled.delete(String(body?.batch_id ?? ""));
    return { undone: 1 };
  }
  ctx.fail(404, { error: "Not Found" });
}
