// cg171 — the mock engine's Overview (project "Larch", invented names and figures only). Pick a
// state with ?overview=<scenario>:
//   full         (default) a deal: every tab filled
//   partial      several facts and the whole Vendors tab not stated
//   building     the first overview is being prepared; what is already known shows
//   reading-off  key documents and people from calls; the numbers need Reading switched on
//   general      a project that is not a deal: fewer tabs, none empty
//   pnl          the Financials tab as a P&L read from a workbook: lines by year, change on the year, five years
//   two-values   key documents that differ for the same year
//   longtext     150-character document names, long system names, 30 sites
//   corrected    facts the person fixed, with the original behind them
//   opportunities  the AI opportunities and risks analysis, written
//   edit         `full`, with Edit page on
//   add-block    `full`, edit mode with the block chooser open
//   question     a tab of the person's own questions: asked, working, answered, not stated
//   custom       a page the person rebuilt
//   proposal     an AI app proposed two changes
// The engine's rules are mirrored where the page depends on them (a fact not stated is absent;
// a correction keeps its original; layout is stored; a hidden default tab stays hidden).

import type { Alt, Analysis, Answer, DateSuggestion, Fact, FinancialMetric, FinancialsData, KeyDate, Overview, Proposal, SavedBlock, SavedLayout, Site, Source, Subject, System, Vendor } from "../lib/overview";
import { DEFAULT_TAB_DEFS, hasContent, parseDateInput } from "../lib/overview";
import * as L from "../lib/overviewLayout";
import type { PanelProposal, PanelRun, PanelSummary } from "../lib/panels";
import * as W from "./workspace329";
import { accountOverview } from "./accountPage";
import * as PIC from "./picture";

export const SCENARIOS = ["full", "partial", "building", "reading-off", "general", "pnl", "two-values", "longtext", "corrected", "opportunities", "edit", "add-block", "question", "custom", "proposal", "table-sites", "requests", "workspace", "workspace-empty", "panels", "proposal-sections", "rows", "change", "direct", "account", "account-empty", "attention"] as const;
export type Scenario = (typeof SCENARIOS)[number];

const params = typeof location !== "undefined" ? new URLSearchParams(location.search) : new URLSearchParams();
const asked = params.get("overview");
export const scenario: Scenario = (SCENARIOS as readonly string[]).includes(asked ?? "") ? (asked as Scenario) : "full";
export const active = params.has("overview");
/** UI state a scenario starts in (the page reads it once) */
export const startEditing = scenario === "edit" || scenario === "add-block";
export const startChooser = scenario === "add-block";
export const startTab: string | null = params.get("tab") ?? (scenario === "question" ? "t:1" : scenario === "custom" ? "t:1" : null);
const WS = scenario === "workspace" || scenario === "workspace-empty" || scenario === "proposal-sections" || scenario === "change" || scenario === "direct";

const day = (d: number, h = 9, m = 0) => new Date(2026, 11, d, h, m).toISOString();

const IM = "Information Memorandum.pdf";
const MP = "Management Presentation.pdf";
const FM = "Financial Model.xlsx";
const PL = "Process Letter.pdf";
const SP = "Separation Playbook.pdf";
const II = "IT Inventory.xlsx";

function src(document: string, where: string | null, quote: string): Source {
  return { document, doc_id: document, where, quote, char_start: null, char_end: null };
}
let fid = 0;
function fact(value: string, document: string, where: string | null, quote: string, extra: Partial<Fact> = {}): Fact {
  return { id: extra.id ?? `f${++fid}`, value, source: src(document, where, quote), ...extra };
}
const alt = (value: string, document: string, where: string, quote: string): Alt => ({ value, source: src(document, where, quote) });

/** the P&L scenario (cg185): lines by year read from one workbook's cells, invented numbers */
function pnlFinancials(): FinancialsData {
  const YEARS = ["FY2022", "FY2023", "FY2024", "FY2025", "FY2026"];
  const BASIS = ["actual", "actual", "actual", "actual", "budget"];
  const cols = "BCDEF";
  const SHEET = "P&L";
  const line = (id: string, label: string, group: string, vals: (number | null)[], row: number, extra: { also?: Record<string, [number, string]> } = {}): FinancialMetric => {
    const cells: Record<string, Fact | null> = {};
    const yoy: Record<string, number | null> = {};
    const yb: Record<string, string> = {};
    YEARS.forEach((y, i) => {
      const v = vals[i];
      if (v == null) { cells[y] = null; yoy[y] = null; return; }
      const text = String(v);
      const o = extra.also?.[y];
      cells[y] = { id: `pnl:${id}:${y}`, slot: `pnl|${id}|${y}`, value: text, unit: "EUR k", period: y, basis: BASIS[i],
        source: { document: FM, doc_id: FM, where: `${SHEET}!${cols[i]}${row}`, quote: `${label}: ${text}`, char_start: null, char_end: null },
        ...(o ? { also: [{ value: String(o[0]), unit: "EUR k", basis: BASIS[i], source: { document: "Board Pack.xlsx", doc_id: "Board Pack.xlsx", where: o[1], quote: `${label}: ${o[0]}`, char_start: null, char_end: null } }] } : {}) };
      const prev = vals[i - 1];
      yoy[y] = i > 0 && prev != null && prev !== 0 ? Math.round(((v - prev) / Math.abs(prev)) * 1e6) / 1e6 : null;
      if (yoy[y] != null && BASIS[i] !== BASIS[i - 1]) yb[y] = `${BASIS[i]} vs ${BASIS[i - 1]}`;
    });
    return { id: `m:pnl:${id}`, label, unit: "EUR k", cells, group, line: id, from: "table", yoy, yoy_computed: true, ...(Object.keys(yb).length ? { yoy_basis: yb } : {}) };
  };
  // a figure quoted from a passage fills a line the tables did not give: no change on the year, no line id
  const passage = ({ yoy, yoy_computed, ...m }: FinancialMetric): FinancialMetric => { void yoy; void yoy_computed; return { ...m, from: "passage", line: null }; };
  // a line the statement lacks, read from another table of the same document
  const filled = (m: FinancialMetric): FinancialMetric => ({ ...m, cells: Object.fromEntries(Object.entries(m.cells).map(([k, f]) => [k, f ? { ...f, filled_from_other_table: true } : f])) });
  // cost of sales the statement has no row for: net sales minus gross profit
  const computedCogs = (m: FinancialMetric): FinancialMetric => ({ ...m, cells: Object.fromEntries(Object.entries(m.cells).map(([k, f]) => [k, f ? { ...f, computed: true, computed_from: ["net_sales", "gross_profit"], source: { ...f.source, where: "Worked out: net sales minus gross profit (P&L!B5, P&L!B7)" } } : f])) });
  const metrics: FinancialMetric[] = [
    line("net_sales", "Net sales", "revenue", [41200, 44800, 47100, 52300, 55900], 5, { also: { FY2024: [47400, "Summary!D4"] } }),
    computedCogs(line("cogs", "Cost of goods sold", "cost", [-26100, -28300, -29900, -33200, -35100], 6)),
    line("gross_profit", "Gross profit", "profit", [15100, 16500, 17200, 19100, 20800], 7),
    line("sales", "Sales", "opex", [3100, 3300, 3450, 3700, 3900], 9),
    line("marketing", "Marketing", "opex", [1200, 1250, 1400, 1550, 1800], 10),
    line("r_and_d", "R&D", "opex", [2100, 2200, 2250, 2600, 2900], 11),
    line("g_and_a", "G&A", "opex", [2600, 2650, 2800, 2900, 3000], 12),
    line("it", "IT", "opex", [900, 980, 1100, 1250, 1400], 13),
    line("finance", "Finance", "opex", [700, 710, 740, 780, 800], 14),
    filled(line("hr", "HR", "opex", [500, 520, 560, 600, 640], 15)),
    line("total_opex", "Total operating expenses", "opex", [11100, 11610, 12300, 13380, 14440], 16),
    line("ebitda", "EBITDA", "profit", [4000, 4890, 4900, 5720, 6360], 18),
    line("net_income", "Net income", "profit", [1800, 2300, -400, 2100, 2500], 21),
    passage(line("capex", "Capital spending", "other", [1500, 1700, 2100, 2000, 2400], 24)),
  ];
  return {
    periods: YEARS,
    columns: YEARS.map((y, i) => ({ id: y, label: y, year: 2022 + i, part: "FY", basis: BASIS[i], unit: "EUR k" })),
    metrics,
    other_costs: { metrics: [
      { ...line("finance", "Finance", "opex", [1400, 1450, 1500, 1580, 1650], 14), source: { document: "Group Cost Report.xlsx", doc_id: "Group Cost Report.xlsx", sheet: "Costs" } },
      { ...line("marketing", "Marketing", "opex", [2200, 2300, 2500, 2700, 2900], 6), source: { document: "Group Cost Report.xlsx", doc_id: "Group Cost Report.xlsx", sheet: "Costs" } },
    ].map((m) => ({ ...m, id: m.id.replace("m:pnl:", "m:pnlx:"), cells: Object.fromEntries(Object.entries(m.cells).map(([k, f]) => [k, f ? { ...f, id: f.id.replace("pnl:", "pnlx:"), slot: f.slot!.replace("pnl|", "pnlx|") } : f])) })) },
    pnl: {
      tables: [{ document: FM, doc_id: FM, sheet: SHEET, matched: 13, unmatched: 9, role: "spine" }, { document: "Board Pack.xlsx", doc_id: "Board Pack.xlsx", sheet: "Summary", matched: 5, unmatched: 2, role: "alternative" }],
      unmapped_rows: 11, partial_periods: 6, other_perimeters: 2,
      spine: { table: "xt_fm_pl", document: FM, doc_id: FM, sheet: SHEET, statement: true, how: "consensus", candidates: 3, consensus: { documents: 2, of: 3 } },
      statements: [
        { doc_id: FM, document: FM, sheet: SHEET, lines: 13, years: 5, chosen: true },
        { doc_id: "Board Pack.xlsx", document: "Board Pack.xlsx", sheet: "Summary", lines: 5, years: 3, chosen: false },
        { doc_id: "Segment North.xlsx", document: "Segment North.xlsx", sheet: "P&L", lines: 9, years: 4, chosen: false },
      ],
    },
  };
}

let subjectWord: Subject | null = null;
function build(s: Scenario): Overview {
  fid = 0;
  const general = s === "general";
  const long = s === "longtext";
  const LDOC = "Project Larch — Separation Playbook and Day-One Readiness Assessment (Final Draft for Steering Committee Review, Version 7.3, Restricted Distribution).pdf";
  const LDOC2 = "Larch Standalone Cost Assumptions Workbook — Constant Currency Restatement incl. TSA Exit Costs, One-Off Separation Costs and Run-Rate Model v12.xlsx";

  const rev = (p: string, v: string, where: string, extra: Partial<Fact> = {}) => fact(v, IM, where, `Revenue ${p} EUR ${v}m`, { id: `rev-${p}`, unit: "EUR m", period: p, ...extra });
  const ebitda25 = fact("61.0", IM, "p.6", "EBITDA FY25 EUR 61.0m", { id: "ebitda-FY25", unit: "EUR m", period: "FY25", also: s === "two-values" || s === "full" || s === "corrected" ? [alt("58.0", FM, "Summary!C14", "EBITDA FY25 58.0")] : [] });

  const dealTiles = [
    { key: "revenue", label: "Revenue", fact: rev("FY25", "412.0", "p.6") },
    { key: "ebitda", label: "EBITDA", fact: ebitda25 },
    { key: "margin", label: "EBITDA margin", fact: fact("14.8", IM, "p.6", "EBITDA margin 14.8%", { id: "margin-FY25", unit: "%", period: "FY25" }) },
    { key: "employees", label: "Employees", fact: fact("1,840", MP, "p.3", "1,840 employees at year end", { id: "emp", period: "Dec 2025" }) },
    { key: "sites", label: "Sites", fact: fact("5", MP, "p.9", "three plants and two offices", { id: "sites", unit: "sites" }), detail: "3 plants, 2 offices" },
    { key: "topcust", label: "Largest customer", fact: fact("18", IM, "p.22", "Halvorsen Automotive Group, 18% of revenue", { id: "cust-halvorsen", unit: "%" }), detail: "of revenue, Halvorsen Automotive Group" },
  ];

  const sites: Site[] = [
    { id: "s1", name: "Odense", country: "Denmark", lat: 55.4, lon: 10.39, kind: "plant", what: "Cold forming, heat treatment, main data centre", headcount: fact("620", MP, "p.9", "Odense 620 staff", { id: "hc-odense" }), source: src(MP, "p.9", "Odense plant: 620 staff") },
    { id: "s2", name: "Västerås", country: "Sweden", lat: 59.61, lon: 16.55, kind: "plant", what: "Precision screws, surface treatment", headcount: fact("540", MP, "p.9", "Västerås 540 staff", { id: "hc-vasteras" }), source: src(MP, "p.9", "Västerås plant: 540 staff") },
    { id: "s3", name: "Tartu", country: "Estonia", lat: 58.38, lon: 26.72, kind: "plant", what: "Anchor systems, threaded rod", headcount: fact("410", MP, "p.9", "Tartu 410 staff", { id: "hc-tartu" }), source: src(MP, "p.9", "Tartu plant: 410 staff") },
    { id: "s4", name: "Copenhagen", country: "Denmark", lat: 55.68, lon: 12.57, kind: "office", what: "Head office, finance and IT", headcount: fact("140", MP, "p.9", "Copenhagen 140 staff", { id: "hc-cph" }), source: src(MP, "p.9", "Head office, 140 staff") },
    { id: "s5", name: "Hamburg", country: "Germany", lat: 53.55, lon: 9.99, kind: "office", what: "Sales office for the German market", headcount: fact("130", MP, "p.9", "Hamburg 130 staff", { id: "hc-ham" }), source: src(MP, "p.9", "Sales office, 130 staff") },
  ];
  const longSites: Site[] = long
    ? Array.from({ length: 30 }, (_, i) => {
        const cities: [string, string, number, number][] = [["Aalborg", "Denmark", 57.05, 9.92], ["Linköping", "Sweden", 58.41, 15.62], ["Pärnu", "Estonia", 58.38, 24.5], ["Turku", "Finland", 60.45, 22.27], ["Bergen", "Norway", 60.39, 5.32], ["Gdańsk", "Poland", 54.35, 18.65], ["Riga", "Latvia", 56.95, 24.11], ["Kaunas", "Lithuania", 54.9, 23.9], ["Bremen", "Germany", 53.08, 8.8], ["Rotterdam", "Netherlands", 51.92, 4.48]];
        const c = cities[i % cities.length];
        return { id: `ls${i}`, name: `${c[0]} ${i < 10 ? "plant" : i < 20 ? "distribution centre" : "service point"} ${Math.floor(i / 10) + 1}`, country: c[1], lat: c[2] + (i % 3) * 0.12, lon: c[3] + (i % 4) * 0.1, kind: "other" as const, what: i % 4 === 0 ? "Cold forming, heat treatment, surface treatment and final inspection of automotive fasteners for the Nordic market" : "Warehouse and dispatch", headcount: i % 5 === 4 ? null : fact(String(40 + ((i * 37) % 420)), LDOC, `p.${20 + i}`, `staff ${i}`, { id: `hc-l${i}` }), source: src(LDOC, `p.${20 + i}`, "site schedule") };
      })
    : [];

  const systems: System[] = [
    { id: "y1", category: "erp", name: "Vantage ERP 9.2", hosting: "On premises, Odense", notes: "Runs all three plants; upgrade planned for FY27", source: src(II, "ERP!B2", "Vantage ERP 9.2, on premises") },
    { id: "y2", category: "erp", name: "Plant Floor Scheduler", hosting: "On premises, each plant", notes: "Production planning; custom-built", source: src(II, "ERP!B3", "Plant Floor Scheduler") },
    { id: "y3", category: "crm", name: "Orbit CRM", hosting: "Vendor cloud", notes: "210 seats; used by sales in four countries", source: src(MP, "p.27", "Orbit CRM, 210 seats") },
    { id: "y4", category: "hr", name: "Pelican HR", hosting: "Vendor cloud", notes: "Payroll is run in-house", source: src(II, "HR!B2", "Pelican HR, payroll in-house") },
    { id: "y5", category: "data", name: "Quarry Data Warehouse", hosting: "Fjord Cloud, EU region", notes: "Nightly load from the ERP", source: src(MP, "p.28", "Quarry Data Warehouse") },
    { id: "y6", category: "data", name: "Lantern BI", hosting: "Fjord Cloud, EU region", notes: "120 report users", source: src(MP, "p.28", "Lantern BI, 120 users") },
    { id: "y7", category: "infrastructure", name: "Fjord Cloud", hosting: "Vendor cloud", notes: "Hosts data and test systems", source: src(II, "Infra!B2", "Fjord Cloud") },
    { id: "y8", category: "infrastructure", name: "Odense data centre", hosting: "On premises", notes: "Exit planned for 2027", source: src(SP, "p.12", "data centre exit 2027") },
    { id: "y9", category: "security", name: "Guardline Endpoint", hosting: "Vendor cloud", notes: "All 1,100 laptops and servers", source: src(II, "Sec!B2", "Guardline Endpoint") },
    { id: "y10", category: "security", name: "Keyholder Identity", hosting: "Vendor cloud", notes: "Single sign-on for 14 applications", source: src(II, "Sec!B3", "Keyholder Identity") },
    { id: "y11", category: "other", name: "Drawbridge PLM", hosting: "On premises, Copenhagen", notes: "Engineering drawings and product data", source: src(MP, "p.29", "Drawbridge PLM") },
  ];
  const longSystems: System[] = long
    ? systems.map((y, i) => (i % 3 === 0 ? { ...y, name: `${y.name} — Group Enterprise Resource Planning Platform, Release Train 2026.3 with Regional Localisation Packs`, hosting: "On premises, Odense, with a disaster recovery copy at a second site 40 km away", source: src(LDOC2, "Systems!B" + (i + 2), "long") } : y))
    : systems;

  const vendors: Vendor[] = [
    { id: "v1", name: "Fjord Cloud", purpose: "Cloud hosting", annual_cost: fact("1,900", II, "Contracts!D2", "Fjord Cloud EUR 1.9m per year", { id: "vc1", unit: "EUR k" }), renewal: fact("2027-03-31", II, "Contracts!E2", "renews 31 March 2027", { id: "vr1" }), source: src(II, "Contracts!A2", "Fjord Cloud") },
    { id: "v2", name: "Vantage Software", purpose: "ERP maintenance", annual_cost: fact("1,200", II, "Contracts!D3", "maintenance EUR 1.2m", { id: "vc2", unit: "EUR k" }), renewal: fact("2026-12-31", II, "Contracts!E3", "renews 31 December 2026", { id: "vr2" }), source: src(II, "Contracts!A3", "Vantage Software") },
    { id: "v3", name: "Northwave Telecom", purpose: "Wide-area network", annual_cost: fact("420", II, "Contracts!D4", "EUR 420k", { id: "vc3", unit: "EUR k" }), renewal: null, source: src(II, "Contracts!A4", "Northwave Telecom") },
    { id: "v4", name: "Orbit Systems", purpose: "CRM subscription", annual_cost: fact("310", II, "Contracts!D5", "EUR 310k", { id: "vc4", unit: "EUR k" }), renewal: fact("2027-06-30", II, "Contracts!E5", "renews 30 June 2027", { id: "vr4" }), source: src(II, "Contracts!A5", "Orbit Systems") },
    { id: "v5", name: "Pelican Payroll", purpose: "HR system", annual_cost: fact("260", II, "Contracts!D6", "EUR 260k", { id: "vc5", unit: "EUR k" }), renewal: fact("2027-09-30", II, "Contracts!E6", "renews 30 September 2027", { id: "vr5" }), source: src(II, "Contracts!A6", "Pelican Payroll") },
    { id: "v6", name: "Guardline Security", purpose: "Endpoint protection", annual_cost: fact("180", II, "Contracts!D7", "EUR 180k", { id: "vc6", unit: "EUR k" }), renewal: fact("2027-02-28", II, "Contracts!E7", "renews 28 February 2027", { id: "vr6" }), source: src(II, "Contracts!A7", "Guardline Security") },
  ];

  // cg188: the timeline is the person's; what the documents state is offered apart
  const kd: KeyDate[] = [
    { id: "dt1", label: "Non-binding offers due", date: "2027-01-12", note: "Counsel reviews the draft the week before", by: "accepted", precision: "day", state: "upcoming", in_days: 40, source: src(PL, "p.3", "offers are due on 12 January 2027") },
    { id: "dt2", label: "Signing planned", date: "2027-03", note: "", by: "you", precision: "month", state: "upcoming" },
  ];
  const suggestions: DateSuggestion[] = [
    { sid: "f_s1", label: "Management sessions", date: "2026-12-02", source: src(PL, "p.2", "Management sessions on 2 December") },
    { sid: "f_s2", label: "Target completion", date: "2027-07-01", source: src(SP, "p.3", "completion targeted for 1 July 2027") },
  ];

  const o: Overview = {
    header: { project: "Larch", kind: general ? "general" : "deal", state: "ready", as_of: day(1, 10, 40), reading: "on", progress: null, subject: general ? null : (subjectWord ?? { name: "Larch Holdings", by: "documents", source: IM }) },
    left_out: { older_version_only: general || s !== "full" ? [] : [{ document: "Larch model v2.xlsx", latest: "Larch model v3.xlsx", facts: 14, doc_id: "Larch model v2.xlsx", latest_id: "Larch model v3.xlsx" }] },
    other_companies: general || s !== "full" ? [] : [{ name: "Alder Mobility", documents: [{ doc_id: "Alder technology report.pdf", name: "Alder technology report.pdf" }, { doc_id: "Alder fleet notes.docx", name: "Alder fleet notes.docx" }] }],
    one_line: general
      ? fact("Notes, papers and interviews from the Larch field study across four sites.", "Study Protocol.pdf", "p.1", "a field study across four sites", { id: "line" })
      : fact("Larch Holdings makes industrial fasteners in three plants in Northern Europe; the seller is carving out the Fasteners division and signing is planned for March 2027.", IM, "p.3", "signing is planned for March", { id: "line" }),
    tiles: general
      ? [
          { key: "papers", label: "Papers", fact: fact("14", "Study Protocol.pdf", "p.2", "14 papers", { id: "t-papers" }) },
          { key: "sites", label: "Sites", fact: fact("4", "Study Protocol.pdf", "p.2", "four sites", { id: "t-sites" }) },
          { key: "interviews", label: "Interviews", fact: fact("31", "Interview Log.xlsx", "Log!A2", "31 interviews", { id: "t-int" }) },
          { key: "start", label: "Fieldwork ends", fact: fact("15 Mar 2027", "Study Protocol.pdf", "p.5", "fieldwork ends on 15 March 2027", { id: "t-end" }) },
        ]
      : dealTiles,
    key_documents: general
      ? [
          { doc_id: "Study Protocol.pdf", name: "Study Protocol.pdf", covers: "aims, sites and timetable", pinned: false },
          { doc_id: "Interview Log.xlsx", name: "Interview Log.xlsx", covers: "who was interviewed, when and where", pinned: false },
          { doc_id: "Ethics Approval.pdf", name: "Ethics Approval.pdf", covers: "consent rules and data handling", pinned: false },
        ]
      : [
          { doc_id: IM, name: long ? LDOC : IM, covers: "what the business is, financials, deal process", pinned: false },
          { doc_id: MP, name: MP, covers: "strategy, organisation, IT landscape", pinned: false },
          { doc_id: FM, name: long ? LDOC2 : FM, covers: "five-year plan, cost base", pinned: false },
          { doc_id: PL, name: PL, covers: "timetable and bid rules", pinned: false },
          { doc_id: SP, name: SP, covers: "carve-out steps, transition services", pinned: true },
        ],
    key_dates: general ? [] : kd,
    date_suggestions: general ? [{ sid: "f_g1", label: "Fieldwork ends", date: "2027-03-15", source: src("Study Protocol.pdf", "p.5", "fieldwork ends on 15 March 2027") }] : suggestions,
    financials: general
      ? null
      : {
          periods: ["FY23", "FY24", "FY25"],
          metrics: [
            { id: "m-rev", label: "Revenue", unit: "EUR m", cells: { FY23: rev("FY23", "371.8", "p.6"), FY24: rev("FY24", "392.4", "p.6"), FY25: dealTiles[0].fact } },
            { id: "m-ebitda", label: "EBITDA", unit: "EUR m", cells: { FY23: fact("49.6", IM, "p.6", "EBITDA FY23 49.6", { id: "ebitda-FY23", unit: "EUR m", period: "FY23" }), FY24: fact("55.1", IM, "p.6", "EBITDA FY24 55.1", { id: "ebitda-FY24", unit: "EUR m", period: "FY24", also: s === "two-values" ? [alt("54.2", FM, "Summary!B14", "EBITDA FY24 54.2")] : [] }), FY25: ebitda25 } },
            { id: "m-margin", label: "EBITDA margin", unit: "%", cells: { FY23: fact("13.3", IM, "p.6", "13.3%", { id: "mg-23", unit: "%", period: "FY23" }), FY24: fact("14.0", IM, "p.6", "14.0%", { id: "mg-24", unit: "%", period: "FY24" }), FY25: dealTiles[2].fact } },
            { id: "m-capex", label: "Capital spending", unit: "EUR m", cells: { FY23: fact("18.2", FM, "Cash!B8", "capex 18.2", { id: "cx-23", unit: "EUR m", period: "FY23" }), FY24: fact("21.5", FM, "Cash!C8", "capex 21.5", { id: "cx-24", unit: "EUR m", period: "FY24", also: s === "two-values" ? [alt("22.9", IM, "p.8", "capital expenditure 22.9")] : [] }), FY25: fact("24.0", FM, "Cash!D8", "capex 24.0", { id: "cx-25", unit: "EUR m", period: "FY25" }) } },
            { id: "m-fte", label: "Employees at year end", unit: "FTE", cells: { FY23: fact("1,790", MP, "p.3", "1,790", { id: "fte-23", period: "FY23" }), FY24: fact("1,815", MP, "p.3", "1,815", { id: "fte-24", period: "FY24" }), FY25: dealTiles[3].fact } },
            { id: "m-debt", label: "Net debt", unit: "EUR m", cells: { FY23: null, FY24: null, FY25: fact("96.5", FM, "Cash!D20", "net debt 96.5", { id: "nd-25", unit: "EUR m", period: "FY25" }) } },
          ],
        },
    technology: general ? [] : long ? longSystems : systems,
    locations: general
      ? [
          { id: "g-a", name: "Bergen", country: "Norway", lat: 60.39, lon: 5.32, kind: "other", what: "Coastal fieldwork", headcount: null, source: src("Study Protocol.pdf", "p.2", "Bergen") },
          { id: "g-b", name: "Tromsø", country: "Norway", lat: 69.65, lon: 18.96, kind: "other", what: "Northern fieldwork", headcount: null, source: src("Study Protocol.pdf", "p.2", "Tromsø") },
          { id: "g-c", name: "Umeå", country: "Sweden", lat: 63.83, lon: 20.26, kind: "other", what: "Inland fieldwork", headcount: null, source: src("Study Protocol.pdf", "p.2", "Umeå") },
          { id: "g-d", name: "Oulu", country: "Finland", lat: 65.01, lon: 25.47, kind: "other", what: "Inland fieldwork", headcount: null, source: src("Study Protocol.pdf", "p.2", "Oulu") },
        ]
      : long
        ? [...sites, ...longSites]
        : sites,
    customers: general
      ? []
      : [
          { id: "c1", name: "Halvorsen Automotive Group", what: "Cold-formed bolts", share: dealTiles[5].fact, source: src(IM, "p.22", "Halvorsen Automotive Group, 18% of revenue") },
          { id: "c2", name: "Brightwater Machinery", what: "Precision screws", share: fact("12", IM, "p.22", "Brightwater 12%", { id: "cust-bw", unit: "%" }), source: src(IM, "p.22", "Brightwater Machinery 12%") },
          { id: "c3", name: "Norra Rail Systems", what: "Anchor systems", share: fact("9", IM, "p.22", "Norra Rail 9%", { id: "cust-nr", unit: "%" }), source: src(IM, "p.22", "Norra Rail Systems 9%") },
          { id: "c4", name: "Kestrel Construction Supply", what: "Threaded rod", share: fact("7", IM, "p.22", "Kestrel 7%", { id: "cust-ks", unit: "%" }), source: src(IM, "p.22", "Kestrel Construction Supply 7%") },
          { id: "c5", name: "Ostrava Drives", what: "Precision screws", share: s === "partial" ? null : fact("6", IM, "p.22", "Ostrava 6%", { id: "cust-od", unit: "%" }), source: src(IM, "p.22", "Ostrava Drives") },
        ],
    products: general
      ? []
      : [
          { id: "pl1", label: "Automotive fasteners", items: [{ id: "p1", name: "Cold-formed bolts", detail: "Wheel and chassis bolts, grades 8.8 to 12.9", source: src(IM, "p.12", "cold-formed bolts") }, { id: "p2", name: "Precision screws", detail: "Small screws for drives and electronics", source: src(IM, "p.12", "precision screws") }] },
          { id: "pl2", label: "Industrial fasteners", items: [{ id: "p3", name: "Anchor systems", detail: "Heavy anchors for rail and building", source: src(IM, "p.13", "anchor systems") }, { id: "p4", name: "Threaded rod", detail: "Cut to length, coated", source: src(IM, "p.13", "threaded rod") }] },
          { id: "pl3", label: "Services", items: [{ id: "p5", name: "Engineering support", detail: "Joint design with customers", source: src(IM, "p.14", "engineering support") }, { id: "p6", name: "Surface treatment", detail: "Coating for third parties", source: src(IM, "p.14", "surface treatment") }] },
        ],
    people: [
      { id: "pe1", name: "Ana Ruiz", role: "Chief Financial Officer", organisation: "Larch Holdings", appears: [{ label: "Information Memorandum, p.41", kind: "document", source: src(IM, "p.41", "Ana Ruiz, CFO") }, { label: "Call 24 Nov", kind: "call", source: null }] },
      { id: "pe2", name: "Tom Berg", role: "Chief Information Officer", organisation: "Larch Holdings", appears: [{ label: "Management Presentation, p.26", kind: "document", source: src(MP, "p.26", "Tom Berg, CIO") }, { label: "Call 24 Nov", kind: "call", source: null }] },
      { id: "pe3", name: "Marek Holm", role: "Chief Operating Officer", organisation: "Fasteners division", appears: [{ label: "Information Memorandum, p.40", kind: "document", source: src(IM, "p.40", "Marek Holm, COO") }] },
      { id: "pe4", name: "Ilse Varnholt", role: "Head of Corporate Development", organisation: "Larch Holdings", appears: [{ label: "Process Letter, p.5", kind: "document", source: src(PL, "p.5", "contact: Ilse Varnholt") }, { label: "Call 26 Nov", kind: "call", source: null }] },
      { id: "pe5", name: "Siv Lund", role: "Head of People", organisation: "Larch Holdings", appears: [{ label: "Management Presentation, p.15", kind: "document", source: src(MP, "p.15", "Siv Lund") }] },
      { id: "pe6", name: "Jonas Brandt", role: "Sell-side adviser", organisation: "Eastgate Advisory", appears: [{ label: "Process Letter, p.5", kind: "document", source: src(PL, "p.5", "Jonas Brandt") }] },
    ],
    headcount: general
      ? []
      : [
          { id: "h1", label: "Production", count: fact("1,020", MP, "p.14", "production 1,020", { id: "hf1" }) },
          { id: "h2", label: "Logistics and quality", count: fact("346", MP, "p.14", "logistics and quality 346", { id: "hf2" }) },
          { id: "h3", label: "Sales and service", count: fact("190", MP, "p.14", "sales and service 190", { id: "hf3" }) },
          { id: "h4", label: "Engineering", count: fact("160", MP, "p.14", "engineering 160", { id: "hf4" }) },
          { id: "h5", label: "Finance", count: fact("62", MP, "p.14", "finance 62", { id: "hf5" }) },
          { id: "h6", label: "IT", count: fact("38", MP, "p.14", "IT 38", { id: "hf6" }) },
          { id: "h7", label: "People", count: fact("24", MP, "p.14", "HR 24", { id: "hf7" }) },
        ],
    vendors: general ? [] : vendors,
    answers: {},
    analyses: [],
    proposals: [],
    decisions: s === "full" || s === "two-values" ? DECISIONS : [],
    layout: null,
  };
  void MP; void SP;

  if (PIC.on) { o.header.as_of = day(3, 10, 40); o.left_out = { older_version_only: [] }; o.other_companies = []; o.decisions = []; }
  if (s === "pnl") o.financials = pnlFinancials();
  if (s === "account" || s === "account-empty") return accountOverview(o, s === "account-empty");
  if (s === "attention") {
    // cg380: rows on one source, and a correction a later document reads differently
    o.one_source_count = 3;
    o.tiles = o.tiles.map((t) => (t.key === "employees" && t.fact ? { ...t, fact: { ...t.fact, value: "1,852", corrected: { original: { value: t.fact.value, source: t.fact.source }, at: day(1), note: null, newer: alt("1,861", "Board Pack.xlsx", "Summary!B9", "headcount 1,861") } } } : t));
  }
  if (s === "partial") {
    o.tiles = o.tiles.map((t) => (t.key === "ebitda" || t.key === "topcust" ? { ...t, fact: null } : t));
    o.financials!.metrics = o.financials!.metrics.map((m) => (m.id === "m-fte" ? { ...m, cells: { FY23: null, FY24: null, FY25: m.cells.FY25 } } : m)).filter((m) => m.id !== "m-capex");
    o.financials!.metrics[1].cells = { FY23: null, FY24: o.financials!.metrics[1].cells.FY24, FY25: null };
    o.vendors = [];
    o.key_dates = o.key_dates.slice(0, 1);
    o.technology = o.technology.map((y) => (y.id === "y3" ? { ...y, hosting: null } : y));
    o.locations[4] = { ...o.locations[4], headcount: null };
  }
  if (s === "table-sites") {
    // cg186: places read from the tables, on three continents, one country with no city, two values no place was found for
    const t = (id: string, city: string, country: string, lat: number, lon: number, rows: number, tables: number, cell: string): Site => ({
      id, name: city, country, lat, lon, kind: "other", what: `Named in ${rows} rows of ${II} \u00b7 Sites`, headcount: null, rows, tables,
      source: src(II, `Sites \u00b7 ${cell}`, city), sources: [src(II, `Sites \u00b7 ${cell}`, city)],
    });
    o.locations = [t("ts:dk:odense", "Odense", "Denmark", 55.4, 10.39, 14, 2, "B2"), t("ts:us:austin", "Austin", "United States of America", 30.27, -97.74, 6, 1, "B9"), t("ts:in:pune", "Pune", "India", 18.52, 73.86, 3, 1, "B14"), t("ts:dk:aalborg", "Aalborg", "Denmark", 57.05, 9.92, 1, 1, "B20")];
    o.location_more = {
      countries: [{ country: "Brazil", iso: "br", rows: 4, tables: 1, sources: [src(II, "Sites \u00b7 C7", "Brazil")] }],
      unplaced: [{ value: "Plant 7 (old)", rows: 2, source: src(II, "Sites \u00b7 B30", "Plant 7 (old)") }, { value: "Remote", rows: 1, source: src(II, "Sites \u00b7 B31", "Remote") }],
      unplaced_more: 0, columns: 2,
      left_out: { other_parties: 2, excluded: [{ doc_id: II, document: II, sheet: "Vendors", column: "Site", }] },
    };
    const nm = (id: string, name: string, rows: number, cell: string, lat: number | null, lon: number | null, country: string): Site => ({
      id, name, country, lat, lon, kind: "other", what: `Named in ${rows} rows of ${II} \u00b7 Apps`, headcount: null, rows, tables: 1, named: true, placed_by: lat != null ? "name" : null,
      source: src(II, `Apps \u00b7 ${cell}`, name), sources: [src(II, `Apps \u00b7 ${cell}`, name)], exclude: [{ doc_id: II, sheet: "Apps", column: "Site" }],
    });
    o.locations.push(nm("tn:graz-plant", "Graz Plant", 9, "C3", 47.07, 15.44, "Austria"), nm("tn:alder-yard", "Alder Yard", 5, "C8", null, null, ""), nm("tn:sorrel-depot", "Sorrel Depot", 2, "C12", null, null, ""));
    o.tiles = o.tiles.map((x) => (x.key === "sites" ? { key: "sites", label: "Sites", fact: null, value: "7", detail: "in 5 countries", goto: "locations" } : x));
  }
  if (s === "building") {
    o.header = { ...o.header, state: "building", progress: { answered: 9, of: 25 } };
    o.one_line = null;
    o.tiles = o.tiles.map((t, i) => (i < 2 ? t : { ...t, fact: null, pending: true }));
    o.key_documents = o.key_documents.slice(0, 3);
    o.key_dates = [];
    o.financials = { periods: ["FY23", "FY24", "FY25"], metrics: [o.financials!.metrics[0]] };
    o.technology = [];
    o.locations = o.locations.slice(0, 3);
    o.customers = [];
    o.products = [];
    o.people = o.people.slice(0, 2);
    o.headcount = [];
    o.vendors = [];
  }
  if (s === "reading-off") {
    o.header = { ...o.header, reading: "off" };
    o.one_line = null;
    o.tiles = [];
    o.key_dates = [];
    o.date_suggestions = [];
    o.financials = null;
    o.technology = [];
    o.locations = [];
    o.customers = [];
    o.products = [];
    o.headcount = [];
    o.vendors = [];
    o.people = o.people.map((p) => ({ ...p, role: "", organisation: "", appears: p.appears.filter((a) => a.kind === "call") })).filter((p) => p.appears.length);
  }
  if (s === "corrected") {
    const rv = o.financials!.metrics[0].cells.FY24!;
    const fixed: Fact = { ...rv, value: "394.1", corrected: { original: { value: "392.4", source: rv.source }, at: day(1, 9, 12), note: "The restated figure is in the audited accounts.", newer: null } };
    o.financials!.metrics[0].cells.FY24 = fixed;
    const emp = o.tiles[3].fact!;
    const fixedEmp: Fact = { ...emp, value: "1,852", corrected: { original: { value: "1,840", source: emp.source }, at: day(1, 9, 20), newer: alt("1,861", FM, "HR!C4", "headcount 1,861 at year end") } };
    o.tiles[3] = { ...o.tiles[3], fact: fixedEmp };
    o.financials!.metrics[4].cells.FY25 = fixedEmp;
    const loc = o.locations[0];
    o.locations[0] = { ...loc, headcount: { ...loc.headcount!, value: "640", corrected: { original: { value: "620", source: loc.headcount!.source }, at: day(1, 9, 30), newer: null } } };
  }
  if (s === "opportunities") {
    o.analyses = [{
      id: "an1", kind: "ai-opportunities", title: "AI opportunities and risks", state: "draft", written_at: day(1, 10, 52),
      points: [
        { id: "ap1", kind: "opportunity", title: "Forecast demand from customer orders", text: "Five customers make up 52% of revenue and order on a regular cycle, so a forecast built from their orders could cut stock in the three plants.", rests_on: ["cust-halvorsen", "cust-bw", "rev-FY25"] },
        { id: "ap2", kind: "opportunity", title: "Plan production with the scheduler's history", text: "The Plant Floor Scheduler is custom-built and holds years of plans, which suits a model that suggests schedules.", rests_on: ["hc-odense", "hc-vasteras"] },
        { id: "ap3", kind: "risk", title: "The ERP upgrade and the data centre exit overlap", text: "Both land in 2027, the year of completion, so data work for AI would compete for the same IT team of 38 people.", rests_on: ["hf6", "vr1"] },
        { id: "ap4", kind: "risk", title: "Maintenance renewal comes before signing", text: "The ERP maintenance contract renews on 31 December 2026, before signing is planned.", rests_on: ["vr2", "vc2"] },
      ],
    }];
  }
  if (s === "requests") o.requests = W.requestsView();
  if (s === "panels") o.unplaced_panels = [{ name: "supplier-renewals", title: "Supplier renewals" }, { name: "site-headcount", title: "Headcount by site" }];
  if (s === "rows") {
    o.row_marks = { c4: { one_source: { document: IM, doc_id: IM } }, c5: { one_source: { document: IM, doc_id: IM } }, v3: { one_source: { document: II, doc_id: II } }, y2: { earlier: "Information Memorandum v1.pdf" } };
    o.one_source_count = 3;
  }
  if (["workspace", "workspace-empty", "proposal-sections", "change", "direct", "rows", "panels", "requests"].includes(s)) o.header = { ...o.header, change_on: true, change_to: { id: "local", label: "the model on this Mac" } };
  if (s === "proposal-sections") {
    const lines = (k: string, kind: "text" | "diagram", content: unknown) => [{ k, t: "", kind, content }];
    o.proposals = [{ id: 301, by: "Claude Desktop", at: day(1, 9, 50), summary: "A short memo on the grove with a diagram of how a tree gets to a customer.", op: { type: "add_block", tab_id: "t:1", block: { kind: "text", content: W.proseDoc() } },
      ops: [{ type: "add_block", tab_id: "t:1", block: { kind: "text", content: W.proseDoc() } }, { type: "add_block", tab_id: "t:1", block: { kind: "diagram", content: W.flowDiagram() } }],
      steps: [{ text: "Add a written section to the page “Grove memo”", lines: lines("Written section", "text", W.proseDoc()) }, { text: "Add a diagram to the page “Grove memo”", lines: lines("Diagram", "diagram", W.flowDiagram()) }], applies: true, tab_title: "Grove memo" }];
  }
  if (s === "change") {
    o.proposals = [{ id: 310, by: "your request", at: day(0, 9, 0), summary: "Put the timeline first and hide Locations", op: { type: "hide_tab", tab_id: "locations" }, ops: [{ type: "move_tab", tab_id: "glance", to: 0 }, { type: "hide_tab", tab_id: "locations" }], steps: [{ text: "Move the tab “At a glance” to the front" }, { text: "Hide the tab “Locations”" }], drafted: true, applies: true }];
  }
  if (s === "question" || s === "custom") {
    // the person's own tab is added to the layout below
  }
  return o;
}

// ── state ────────────────────────────────────────────────────────────────────────────────────
let current: Overview | null = null;
let reads = 0;
let layout: SavedLayout | null = null;
const pins = new Map<string, boolean>();
const corrections = new Map<string, Fact>();
const answers = new Map<string, Answer & { _reads: number }>();
const deniedProposals = new Set<string | number>();
const DECISIONS = [
  { id: "cf-1", question: "Employees at Odense", answer: "620", reason: "The Management Presentation is dated after the Information Memorandum", at: day(1, 15, 20) },
  { id: "cf-2", question: "Go-live quarter", answer: "Both were true, at different times", reason: "The plan moved after the Steering Committee on 24 Nov", at: day(1, 15, 24) },
];
let seq = 0;
let analysisSeed: Analysis | null = null;
let analysisReads = 0;

function baseLayout(s: Scenario): SavedLayout | null {
  if (s === "question") {
    const t = (id: string, title: string, blocks: SavedBlock[], extra: object = {}) => ({ id, title, custom: true, blocks, ...extra });
    return {
      v: 1,
      tabs: [
        { id: "glance", blocks: [] }, { id: "financials", blocks: [] }, { id: "technology", blocks: [] }, { id: "locations", blocks: [] }, { id: "customers", blocks: [] }, { id: "people", blocks: [] }, { id: "vendors", blocks: [] },
        t("t:1", "My questions", [
          { id: "q:1", kind: "question", question: "Which ERP version do the plants run?", shape: "value", width: "half" },
          { id: "q:2", kind: "question", question: "Which countries have a plant?", shape: "list", width: "half" },
          { id: "q:3", kind: "question", question: "What are the notice periods in the three largest customer contracts?", shape: "table", width: "full" },
          { id: "q:4", kind: "question", question: "What did Larch pay in dividends in FY25?", shape: "value", width: "half" },
          { id: "q:5", kind: "question", question: "Is there a works council at the Odense plant?", shape: "value", width: "half" },
          { id: "q:6", kind: "question", question: "Who signs for the seller?", shape: "value", width: "half" },
        ]),
      ],
    };
  }
  const DEF = ["glance", "financials", "technology", "locations", "customers", "people", "vendors"].map((id) => ({ id, blocks: [] as SavedBlock[] }));
  if (s === "workspace" || s === "proposal-sections" || s === "change" || s === "direct") {
    return { v: 1, tabs: [...DEF, { id: "t:1", title: "Grove memo", custom: true, blocks: W.WORKSPACE_BLOCKS as SavedBlock[] }] };
  }
  if (s === "workspace-empty") {
    return { v: 1, tabs: [...DEF, { id: "t:1", title: "Grove memo", custom: true, blocks: [] as SavedBlock[] }] };
  }
  if (s === "custom") {
    return {
      v: 1,
      tabs: [
        { id: "glance", blocks: [{ id: "b:tiles", kind: "builtin", key: "tiles", width: "full" }, { id: "n:1", kind: "note", text: "Call Ana before the 12 Jan deadline about the transition period. The Playbook and the Cost Assumptions disagree.", width: "half" }, { id: "b:keydocs", kind: "builtin", key: "keydocs", width: "half" }, { id: "b:keydates", kind: "builtin", key: "keydates", hidden: true }] },
        { id: "financials", blocks: [] },
        { id: "technology", hidden: true, blocks: [] },
        { id: "locations", title: "Sites", blocks: [] },
        { id: "customers", blocks: [] },
        { id: "people", blocks: [] },
        { id: "vendors", blocks: [] },
        { id: "t:1", title: "Separation watch", custom: true, blocks: [{ id: "p:1", kind: "panel", panel: "supplier-renewals", width: "full" }, { id: "p:2", kind: "panel", panel: "open-questions", width: "half" }, { id: "n:2", kind: "note", text: "Open items to close before bids: TSA length, standalone cost, go-live quarter.", width: "half" }] },
      ],
    };
  }
  return null;
}

const ANSWERS: Record<string, (id: string, q: string, shape: "value" | "list" | "table") => Partial<Answer>> = {};
void ANSWERS;
function answerFor(blockId: string, question: string, shape: "value" | "list" | "table"): Answer {
  const base: Answer = { block_id: blockId, question, shape, state: "answered" };
  if (/dividend/i.test(question) || /works council/i.test(question) || /signs/i.test(question)) return { ...base, state: "not_stated" };
  if (shape === "list") {
    return { ...base, items: [fact("Denmark", MP, "p.9", "Odense, Denmark", { id: `${blockId}-a` }), fact("Sweden", MP, "p.9", "Västerås, Sweden", { id: `${blockId}-b` }), fact("Estonia", MP, "p.9", "Tartu, Estonia", { id: `${blockId}-c` })] };
  }
  if (shape === "table") {
    return { ...base, table: { columns: ["Customer", "Notice period", "Term"], rows: [
      { id: "r1", cells: ["Halvorsen Automotive Group", "12 months", "5 years"], source: src(IM, "p.23", "twelve months notice") },
      { id: "r2", cells: ["Brightwater Machinery", "6 months", "3 years"], source: src(IM, "p.23", "six months notice") },
      { id: "r3", cells: ["Norra Rail Systems", "9 months", "4 years"], source: src(IM, "p.24", "nine months notice") },
    ] } };
  }
  return { ...base, value: fact("Vantage ERP 9.2", II, "ERP!B2", "Vantage ERP 9.2, on premises", { id: `${blockId}-v` }) };
}

function seedAnswers(s: Scenario) {
  if (s !== "question") return;
  const L = baseLayout(s)!.tabs.find((t) => t.id === "t:1")!.blocks;
  for (const b of L) {
    const a = answerFor(b.id, b.question!, b.shape!);
    if (b.id === "q:5") answers.set(b.id, { ...a, state: "asked", value: null, _reads: -99 });
    else if (b.id === "q:6") answers.set(b.id, { ...a, state: "working", _reads: -99 });
    else answers.set(b.id, { ...a, _reads: 99 });
  }
  // q:4 (dividends) stays "not stated"; q:5 asked, q:6 working are held by _reads -99
}

function view(empty: boolean): Overview {
  if (empty) return { ...build("full"), header: { project: "Larch", kind: "deal", state: "empty", as_of: day(1), reading: "on" }, tiles: [], key_documents: [], key_dates: [], date_suggestions: [], financials: null, technology: [], locations: [], customers: [], products: [], people: [], headcount: [], vendors: [], one_line: null };
  if (!current) {
    current = build(scenario);
    layout = baseLayout(scenario);
    seedAnswers(scenario);
    if (scenario === "proposal") {
      current.proposals = [
        { id: 201, by: "Claude Desktop", at: day(1, 9, 50), summary: "add a block to At a glance: the question “Which ERP version do the plants run?”", op: { type: "add_block", tab_id: "glance", block: { id: "q:9", kind: "question", question: "Which ERP version do the plants run?", shape: "value", width: "half" } }, tab_title: "At a glance", applies: true },
        { id: 202, by: "Claude Desktop", at: day(1, 9, 51), summary: "rename the tab “Customers and products” to “Customers”", op: { type: "rename_tab", tab_id: "customers", title: "Customers" }, tab_title: "Customers and products", applies: true },
        { id: 203, by: "Claude Code", at: day(1, 9, 52), summary: "a place for the IT cost questions", op: { type: "add_tab", title: "IT costs", blocks: [{ kind: "note", text: "Larch runs two ERPs." }, { kind: "question", question: "Which ERP version do the plants run?" }] }, applies: true },
        { id: 204, by: "Claude Code", at: day(1, 9, 53), summary: "closing date from the term sheet", op: { type: "add_date", date: "2027-03-31", label: "Closing" }, applies: true },
        { id: 205, by: "Claude Code", at: day(1, 9, 54), summary: "the lease note is out of date", op: { type: "edit_note", block_id: "n:lease", text: "The Alder lease ends in 2029, not 2027." }, note_title: "Lease", current_text: "The Alder lease ends in 2027.", applies: true },
        { id: 206, by: "Claude Code", at: day(1, 9, 55), summary: "a note for the tab you removed", op: { type: "add_block", tab_id: "removed-tab", block: { kind: "note", text: "Check the Larch invoices." } }, tab_title: null, applies: false },
      ];
    }
  }
  reads++;
  const o = current;
  // facts the person corrected
  const fix = (f: Fact | null): Fact | null => (f && corrections.has(f.id) ? corrections.get(f.id)! : f);
  const metrics = o.financials?.metrics.map((m) => ({ ...m, cells: Object.fromEntries(Object.entries(m.cells).map(([k, v]) => [k, fix(v)])) }));
  const ans: Record<string, Answer> = {};
  for (const [id, a] of answers) {
    let st = a.state;
    if (a._reads === -99) st = a.state;
    else if (a.state === "asked") st = reads - a._reads >= 2 ? "working" : "asked";
    if (a.state === "working" && a._reads !== -99) st = reads - a._reads >= 3 ? "answered" : "working";
    const { _reads, ...rest } = a;
    void _reads;
    ans[id] = { ...rest, state: st === "answered" && a.value === undefined && !a.items && !a.table ? "not_stated" : st };
  }
  const analyses = o.analyses.map((a) => (a.state === "working" && analysisSeed && analysisReads++ >= 1 ? { ...analysisSeed, state: "draft" as const } : a));
  return {
    ...o,
    tiles: o.tiles.map((t) => ({ ...t, fact: fix(t.fact) })),
    financials: o.financials ? { ...o.financials, metrics: metrics! } : null,
    key_documents: o.key_documents.map((d) => (pins.has(d.doc_id) ? { ...d, pinned: pins.get(d.doc_id)! } : d)),
    answers: ans,
    analyses,
    ...(WS && scenario !== "workspace-empty" ? { page: W.workspacePage("t:1", scenario === "direct") } : {}),
    proposals: o.proposals.filter((p) => !deniedProposals.has(p.id)),
    layout,
  };
}

/** cg313: the proposals "Change this page" drafted, by the request's token (read by the second step) */
const drafted = new Map<string, { id: string; summary: string; ops: number }>();

export function owns(p: string): boolean {
  return p.startsWith("/api/v1/overview") || (active && p.startsWith("/api/v1/panels"));
}

const PANELS: PanelSummary[] = [
  { name: "supplier-renewals", title: "Supplier renewals", description: "Contracts by renewal date", version: 1, state: "fresh", recipe: "renewals", display: { type: "table", options: { columns: [{ key: "vendor", label: "Supplier" }, { key: "renews", label: "Renews", format: "date" }, { key: "cost", label: "Annual cost (EUR k)", format: "number" }] } }, saved_at: day(1, 8), last_run_at: day(1, 9) },
  { name: "open-questions", title: "Open questions", description: "", version: 1, state: "fresh", recipe: "oq", display: { type: "checklist", options: { label: "q", done: "done" } }, saved_at: day(1, 8), last_run_at: day(1, 9) },
  { name: "site-headcount", title: "Headcount by site", description: "", version: 1, state: "fresh", recipe: "hc", display: { type: "chart", options: { kind: "bar", x: "site", y: ["n"], format: "number" } }, saved_at: day(1, 8), last_run_at: day(1, 9) },
];
const PANEL_PROPOSAL: PanelProposal = { id: 41, name: "headcount-by-month", title: "Seasonal staff by month", description: "How many seasonal workers each nursery plans to have, month by month.", proposed_by: "Claude Desktop", proposed_at: day(1, 9, 40), replaces_existing: false, withheld: false, display: { type: "chart", options: { kind: "bar", x: "month", y: ["n"], format: "number" } }, shows: "a bar chart of n by month", runs: "the saved script \"labour-by-month\"", recipe: "labour-by-month" };
const cite = (d: string, l: string) => ({ doc_id: d, locator: l });
function runPanel(name: string): PanelRun {
  const p = PANELS.find((x) => x.name === name);
  if (!p) throw new Error("404: " + JSON.stringify({ error: "Not Found" }));
  const rows =
    name === "supplier-renewals"
      ? [
          { cells: { vendor: "Vantage Software", renews: "2026-12-31", cost: 1200 }, cite: cite(II, "Contracts!A3") },
          { cells: { vendor: "Guardline Security", renews: "2027-02-28", cost: 180 }, cite: cite(II, "Contracts!A7") },
          { cells: { vendor: "Fjord Cloud", renews: "2027-03-31", cost: 1900 }, cite: cite(II, "Contracts!A2") },
        ]
      : name === "open-questions"
        ? [{ cells: { q: "Length of the transition period", done: false }, cite: cite(SP, "p.14") }, { cells: { q: "Standalone cost basis", done: false }, cite: cite(FM, "Summary!F22") }, { cells: { q: "Go-live quarter", done: true }, cite: cite(SP, "p.3") }]
        : [{ cells: { site: "Odense", n: 620 }, cite: cite(MP, "p.9") }, { cells: { site: "Västerås", n: 540 }, cite: cite(MP, "p.9") }, { cells: { site: "Tartu", n: 410 }, cite: cite(MP, "p.9") }];
  return { name, title: p.title, display: p.display, rows, citations: [], state: "fresh", ran_at: day(1, 9), truncated: false, uncited_rows: 0, problems: [] };
}

export function route(p: string, body: Record<string, unknown> | undefined, ctx: { empty: boolean; fail: (s: number, b: Record<string, unknown>) => never }): unknown {
  if (p === "/api/v1/panels") return { count: PANELS.length, panels: PANELS };
  if (p === "/api/v1/panels/proposals") return scenario === "panels" ? { count: 1, proposals: [PANEL_PROPOSAL] } : { count: 0, proposals: [] };
  const pr = /^\/api\/v1\/panels\/([^/]+)\/run$/.exec(p);
  if (pr) return runPanel(decodeURIComponent(pr[1]));
  if (p === "/api/v1/overview") return view(ctx.empty);
  if (p === "/api/v1/overview/carried/undo") return { undone: true };
  if (p === "/api/v1/overview/measures/hide") return { id: body?.id, hidden: body?.hidden !== false };
  if (p === "/api/v1/overview/sites/exclude") return { doc_id: body?.doc_id, column: body?.column, excluded: body?.excluded !== false };
  if (p === "/api/v1/overview/about") {
    if ("subject" in (body ?? {})) {
      const sv = body?.subject as { name: string; aliases?: string[] } | null;
      subjectWord = sv ? { name: sv.name, by: "you", names: [sv.name, ...(sv.aliases ?? [])] } : null;
      return { subject: sv };
    }
    return { doc_id: body?.doc_id, about: body?.about ?? null, company: body?.company ?? null };
  }
  if (p === "/api/v1/overview/pin") {
    pins.set(String(body?.doc_id), !!body?.pinned);
    return { doc_id: body?.doc_id, pinned: !!body?.pinned };
  }
  if (p === "/api/v1/overview/pnl-source") {
    const pn = (current ?? build(scenario)).financials?.pnl;
    const id = (body?.doc_id as string | null) ?? null;
    if (pn?.spine && pn.statements) {
      const hit = pn.statements.find((x) => x.doc_id === id && (!body?.sheet || x.sheet === body.sheet));
      pn.statements = pn.statements.map((x) => ({ ...x, chosen: hit ? x === hit : x.doc_id === pn.spine!.doc_id }));
      if (hit) pn.spine = { ...pn.spine, document: hit.document, doc_id: hit.doc_id, sheet: hit.sheet, how: "choice", consensus: undefined };
      else if (!id) pn.spine = { ...pn.spine, how: "consensus", consensus: { documents: 2, of: 3 } };
    }
    return { doc_id: id, sheet: (body?.sheet as string | null) ?? null };
  }
  if (p === "/api/v1/overview/dates") {
    const o = current ?? build(scenario);
    const act = String(body?.action ?? "");
    const bad = (m: string): never => ctx.fail(400, { error: m });
    const dt = (v: unknown) => {
      const r = parseDateInput(String(v ?? ""));
      return r.ok ? r.value : bad(r.error);
    };
    let id = String(body?.id ?? "");
    if (act === "add") {
      const label = String(body?.label ?? "").trim();
      if (!label) bad("A date needs a label: say in a few words what happens that day.");
      id = `dt${Date.now()}${o.key_dates.length}`;
      o.key_dates.push({ id, date: dt(body?.date), label, note: String(body?.note ?? ""), by: "you", precision: "day", state: "upcoming" });
    } else if (act === "edit" || act === "remove") {
      if (!o.key_dates.some((k) => k.id === id)) ctx.fail(409, { error: "There is no such date on the timeline." });
      if (act === "remove") o.key_dates = o.key_dates.filter((k) => k.id !== id);
      else o.key_dates = o.key_dates.map((k) => (k.id === id ? { ...k, ...(body?.date !== undefined ? { date: dt(body.date) } : {}), ...(body?.label !== undefined ? { label: String(body.label) } : {}), ...(body?.note !== undefined ? { note: String(body.note ?? "") } : {}) } : k));
    } else if (act === "accept" || act === "dismiss") {
      const sg = (o.date_suggestions ?? []).find((x) => x.sid === body?.sid);
      if (!sg) ctx.fail(409, { error: "That date is no longer among those found in the documents." });
      o.date_suggestions = (o.date_suggestions ?? []).filter((x) => x.sid !== body?.sid);
      if (act === "accept") o.key_dates.push({ id: `dt-${sg!.sid}`, date: sg!.date, label: sg!.label, note: "", by: "accepted", precision: sg!.date.length === 4 ? "year" : sg!.date.length === 7 ? "month" : "day", state: "upcoming", source: sg!.source });
    } else bad("action must be add, edit, remove, accept or dismiss");
    return { id, key_dates: o.key_dates, date_suggestions: o.date_suggestions ?? [] };
  }
  if (p === "/api/v1/overview/wrong") {
    if (scenario === "rows" && body?.reason === "other_company") return { rid: "w1", preview: { removes: [{ table: "products", kind: "product", name: "Alder cones", how: "its only source is the same documents" }, { table: "people", kind: "person", name: "Ines Alder", how: "named only with this customer" }], earlier: ["Ostrava Drives"], warning: "Documents about this name will be set aside as about another company." } };
    return { rid: "w1", preview: { removes: [], earlier: [] } };
  }
  if (p === "/api/v1/overview/wrong/undo") return { rid: String(body?.rid ?? "") };
  if (p === "/api/v1/overview/correct") {
    const all = JSON.stringify(current ?? build(scenario));
    void all;
    const id = String(body?.fact_id ?? "");
    const base = findFact(id);
    if (!base) ctx.fail(404, { error: "No such fact" });
    const prev = corrections.get(id) ?? base;
    const fixed: Fact = { ...base, value: String(body?.value ?? ""), corrected: { original: prev.corrected?.original ?? { value: base.value, source: base.source }, at: new Date().toISOString(), note: (body?.note as string) ?? null, newer: null } };
    corrections.set(id, fixed);
    return { fact: fixed };
  }
  if (p === "/api/v1/overview/correct/undo") {
    const id = String(body?.fact_id ?? "");
    corrections.delete(id);
    return { fact: findFact(id) };
  }
  if (p === "/api/v1/overview/layout") {
    if (body?.restore) layout = null;
    else {
      const o = current ?? build(scenario);
      const defaults = L.defaultTabs(DEFAULT_TAB_DEFS, (k) => hasContent(k, o, { newSince: true }));
      layout = L.toSaved(L.applyOps(L.resolveLayout(defaults, layout), (body?.ops as L.LayoutOp[]) ?? []), layout);
    }
    return { layout };
  }
  if (p === "/api/v1/overview/questions") {
    const id = String(body?.block_id ?? "");
    const a = answerFor(id, String(body?.question ?? ""), (body?.shape as "value") ?? "value");
    answers.set(id, { ...a, state: "asked", _reads: reads });
    return { answer: { ...a, state: "asked" } };
  }
  if (p === "/api/v1/overview/analyses") {
    const full = build("opportunities").analyses[0];
    analysisSeed = { ...full, id: "an-new" };
    analysisReads = 0;
    if (!current) view(false);
    current!.analyses = [{ ...full, id: "an-new", state: "working", points: [] }];
    return { analysis: current!.analyses[0] };
  }
  const am = /^\/api\/v1\/overview\/analyses\/([^/]+)\/(keep|drop|edit)$/.exec(p);
  if (am) {
    if (!current) view(false);
    if (am[2] === "drop") current!.analyses = current!.analyses.filter((a) => a.id !== am[1]);
    else current!.analyses = current!.analyses.map((a) => (a.id === am[1] ? { ...a, state: am[2] === "keep" ? "kept" : a.state, points: am[2] === "edit" ? (body?.points as Analysis["points"]) : a.points } : a));
    return { analysis: current!.analyses.find((a) => a.id === am[1]) ?? null };
  }
  if (p === "/api/v1/overview/change/cancel") return { cancelled: false };
  if (p === "/api/v1/overview/change/agree") return { agreed: true };
  if (p.startsWith("/api/v1/overview/change?")) {        // cg313: step two (the answer is ready at once here)
    const tok = new URLSearchParams(p.split("?")[1]).get("token") ?? "";
    const got = drafted.get(tok);
    if (!got) ctx.fail(404, { error: "This request is not known (it may have finished a while ago). Nothing was changed." });
    return { token: tok, state: "done", proposal: got };
  }
  if (p === "/api/v1/overview/change") {
    const o = current ?? build(scenario);
    const text = String(body?.request ?? "").trim();
    if (!text) ctx.fail(400, { error: "Write what the page should show, in a sentence." });
    if (/colou?r|font/i.test(text)) return { token: String(body?.token ?? "tok-x"), state: "refused", error: "This page cannot change colours or fonts. It can add, move, rename or hide tabs and sections, and add a note, a question, a table, a written section or a diagram. Nothing was changed." };
    const id = 300 + o.proposals.length;
    o.proposals = [...o.proposals, { id, by: "your request", at: day(0, 9, 0), summary: "Hide the Locations tab", op: { type: "hide_tab", tab_id: "locations" }, ops: [{ type: "hide_tab", tab_id: "locations" }], steps: [{ text: "Hide the tab \u201cLocations\u201d" }], drafted: true, applies: true }];
    current = o;
    const token = String(body?.token ?? `tok-${id}`);
    drafted.set(token, { id: String(id), summary: "Hide the Locations tab", ops: 1 });
    return { token, state: "waiting" };
  }
  // cg328: the person's switch for what an AI app may add without asking, and the one-click undo
  if (p === "/api/v1/overview/direct") {
    directSettings = { ...directSettings, ...(body ?? {}) };
    directSettings.mode = directSettings.project ?? directSettings.all;
    return directSettings;
  }
  if (/^\/api\/v1\/overview\/direct\/[^/]+\/undo$/.test(p)) return { undone: true, removed: 1, kept: 0 };
  const pm = /^\/api\/v1\/overview\/proposals\/([^/]+)\/(approve|decline)$/.exec(p);
  if (pm) {
    deniedProposals.add(pm[1]);
    deniedProposals.add(Number(pm[1]));
    return { applied: pm[2] === "approve" };
  }
  ctx.fail(404, { error: "Not Found" });
}

let directSettings: { all: "ask" | "checked"; project: "ask" | "checked" | null; mode: "ask" | "checked"; daily: number; switch: "session" | "always" | "never" } = { all: "checked", project: null, mode: "checked", daily: 20, switch: "session" };

function findFact(id: string): Fact | null {
  const o = current ?? build(scenario);
  const all: (Fact | null | undefined)[] = [o.one_line, ...o.tiles.map((t) => t.fact), ...(o.financials?.metrics.flatMap((m) => Object.values(m.cells)) ?? []), ...o.locations.map((s) => s.headcount), ...o.customers.map((c) => c.share), ...o.headcount.map((h) => h.count), ...o.vendors.flatMap((v) => [v.annual_cost, v.renewal])];
  return all.find((f) => f?.id === id) ?? null;
}

/** every scenario, for the schema-shaped test */
export function scenarioOverview(s: Scenario): Overview {
  return build(s);
}
export type { Proposal };
