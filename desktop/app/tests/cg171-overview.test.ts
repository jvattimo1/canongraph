// cg171 — the Overview page on the mock engine ("Larch", invented). Deliberate breaks (applied,
// failed, reverted): factCell turning a missing fact into text "0" → "is never a zero or a dash"
// failed; markOfFact always "documents" → "every item is one of three things" failed.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";

const calls: { path: string; body: unknown }[] = [];
let handler: (path: string, body: unknown) => unknown = () => ({});
vi.mock("../src/lib/api", () => ({
  call: (path: string, body?: unknown) => {
    calls.push({ path, body });
    try {
      return Promise.resolve(handler(path, body));
    } catch (e) {
      return Promise.reject(e);
    }
  },
}));

import * as MOCK from "../src/mocks/overview";
import {
  alignDecimals, allFacts, customersTable, dateText, DEFAULT_TAB_DEFS, factIdsOf, factLabels, financialsTable, hasContent, headcountTable, markOfBlock, markOfFact, NOT_STATED, NOT_STATED_SHORT, parseNum, technologyTable, vendorsTable,
  type Overview,
} from "../src/lib/overview";
import { defaultTabs } from "../src/lib/overviewLayout";
import { OverviewStore } from "../src/lib/stores/overview.svelte";
import { openingScreen } from "../src/lib/briefing";
import { PLACES } from "../src/lib/places";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
const sc = (s: MOCK.Scenario): Overview => MOCK.scenarioOverview(s);
const tabsOf = (o: Overview, newSince = true) => defaultTabs(DEFAULT_TAB_DEFS, (k) => hasContent(k, o, { newSince })).map((t) => t.id);

describe("tabs", () => {
  it("a full deal has the seven tabs and This week in the design's order", () => {
    expect(tabsOf(sc("full"))).toEqual(["glance", "financials", "technology", "locations", "customers", "people", "vendors", "week"]);
  });
  it("a tab with nothing stated is left out (partial: no Vendors)", () => {
    expect(tabsOf(sc("partial"))).toEqual(["glance", "financials", "technology", "locations", "customers", "people", "week"]);
  });
  it("a project that is not a deal shows fewer tabs, none empty", () => {
    expect(tabsOf(sc("general"))).toEqual(["glance", "locations", "people", "week"]);
    for (const s of MOCK.SCENARIOS) for (const id of tabsOf(sc(s))) expect(DEFAULT_TAB_DEFS.some((d) => d.id === id)).toBe(true);
  });
  it("with Reading off there are no numbers: key documents and people from calls, and the plain note", () => {
    const o = sc("reading-off");
    expect(tabsOf(o, false)).toEqual(["glance", "people", "week"]);
    expect(hasContent("reading", o)).toBe(true);
    expect(hasContent("tiles", o)).toBe(false);
    expect(hasContent("ai", o)).toBe(false);
    expect(o.people.every((p) => p.appears.every((a) => a.kind === "call"))).toBe(true);
  });
  it("while the first overview is built, what is known shows and the rest is marked still reading", () => {
    const o = sc("building");
    expect(o.header.state).toBe("building");
    expect(o.tiles.filter((t) => t.pending).length).toBeGreaterThan(0);
    expect(hasContent("tiles", o)).toBe(true);
  });
  it("the AI button is offered once, and not when an analysis exists", () => {
    expect(hasContent("ai", sc("full"))).toBe(true);
    expect(hasContent("ai", sc("full"), { hasAnalysis: true })).toBe(false);
  });
});

describe("a missing fact", () => {
  it("is never a zero or a dash: the cell has no value and says it is not stated", () => {
    const t = financialsTable(sc("full").financials!);
    const debt = t.rows.find((r) => r.id === "m-debt")!;
    for (const p of ["FY23", "FY24"]) {
      const c = debt.cells[p];
      expect(c).toMatchObject({ kind: "fact", fact: null, text: null, missing: true });
    }
    expect(debt.cells.FY25).toMatchObject({ missing: false, text: "96.5" });
    const v = vendorsTable(sc("full").vendors);
    expect(v.rows.find((r) => r.id === "v3")!.cells.renewal).toMatchObject({ missing: true, text: null });
    const text = src("components/overview/DataTable.svelte");
    expect(text).toContain("NOT_STATED_SHORT");
    expect(text).toContain("in the key documents");
    expect(NOT_STATED).toBe("Not stated in the key documents");
    expect(NOT_STATED_SHORT).toBe("Not stated");
  });
  it("a tile without a fact says so in full; a system with no hosting says so too", () => {
    const tiles = src("components/overview/Tiles.svelte");
    expect(tiles).toMatch(/\{NOT_STATED\}/);
    const o = sc("partial");
    expect(o.tiles.find((t) => t.key === "ebitda")!.fact).toBeNull();
    const row = technologyTable(o.technology).rows.find((r) => r.id === "y3")!;
    expect(row.cells.hosting).toMatchObject({ kind: "text", text: NOT_STATED_SHORT, title: NOT_STATED });
    const hc = headcountTable([{ id: "h", label: "Legal", count: null }]);
    expect(hc.rows[0].cells.count).toMatchObject({ kind: "bar", fact: null, text: null });
  });
});

describe("two values", () => {
  it("a cell where two key documents differ carries both, each with its source", () => {
    const t = financialsTable(sc("two-values").financials!);
    const c = t.rows.find((r) => r.id === "m-ebitda")!.cells.FY24 as Extract<ReturnType<typeof financialsTable>["rows"][number]["cells"][string], { kind: "fact" }>;
    expect(c.text).toBe("55.1");
    expect(c.also).toHaveLength(1);
    expect(c.also[0].text).toBe("54.2");
    expect(c.also[0].alt.source.document).toBe("Financial Model.xlsx");
    const plain = t.rows.find((r) => r.id === "m-rev")!.cells.FY24 as { also: unknown[] };
    expect(plain.also).toEqual([]);
  });
});

describe("numbers", () => {
  it("align on the decimal: one row's values share their decimals", () => {
    expect(alignDecimals(["371.8", "392", "412.05"])).toEqual(["371.80", "392.00", "412.05"]);
    expect(alignDecimals(["1,790", "1,815", null])).toEqual(["1,790", "1,815", null]);
    const t = financialsTable(sc("full").financials!);
    const row = t.rows.find((r) => r.id === "m-ebitda")!;
    expect(["FY23", "FY24", "FY25"].map((p) => (row.cells[p] as { text: string }).text)).toEqual(["49.6", "55.1", "61.0"]);
    expect(parseNum("1,840")).toBe(1840);
    expect(parseNum("n/a")).toBeNull();
    expect(dateText("2027-03-31")).toBe("31 Mar 2027");
  });
  it("shares scale to the largest, and customers sort largest first", () => {
    const t = customersTable(sc("full").customers);
    expect(t.rows.map((r) => r.id)).toEqual(["c1", "c2", "c3", "c4", "c5"]);
    expect((t.rows[0].cells.share as { pct: number }).pct).toBe(100);
    expect((t.rows[1].cells.share as { pct: number }).pct).toBeCloseTo(66.67, 1);
  });
});

describe("marks", () => {
  it("every item is one of three things", () => {
    const o = sc("corrected");
    const fixed = o.financials!.metrics[0].cells.FY24!;
    expect(markOfFact(fixed)).toBe("yours");
    expect(markOfFact(o.financials!.metrics[0].cells.FY23)).toBe("documents");
    expect(markOfBlock("note")).toBe("yours");
    expect(markOfBlock("analysis")).toBe("view");
    expect(markOfBlock("question")).toBe("documents");
    expect(markOfBlock("panel")).toBe("documents");
    expect(markOfBlock("builtin")).toBe("documents");
    expect(src("components/overview/MarkLabel.svelte")).toMatch(/MARK_WORDS\[mark\]/);
  });
  it("a corrected fact keeps its original value and source, and a later document is flagged", () => {
    const o = sc("corrected");
    const emp = o.tiles.find((t) => t.key === "employees")!.fact!;
    expect(emp.value).toBe("1,852");
    expect(emp.corrected!.original).toMatchObject({ value: "1,840" });
    expect(emp.corrected!.original.source.document).toBe("Management Presentation.pdf");
    expect(emp.corrected!.newer!.value).toBe("1,861");
  });
  it("an analysis point rests on facts that exist and can be found", () => {
    const o = sc("opportunities");
    const facts = allFacts(o);
    const labels = factLabels(o);
    for (const p of o.analyses[0].points) for (const id of p.rests_on) {
      expect(facts.has(id), id).toBe(true);
      expect(labels.get(id), id).toBeTruthy();
    }
    expect(factIdsOf("financials", o)).toContain("rev-FY25");
  });
});

describe("store: pin, correct, undo, layout, proposals", () => {
  let s: OverviewStore;
  const ctx = { empty: false, fail: (st: number, b: Record<string, unknown>): never => { throw new Error(`${st}: ${JSON.stringify(b)}`); } };
  beforeEach(() => {
    calls.length = 0;
    handler = (p, body) => MOCK.route(p, body as Record<string, unknown>, ctx);
    s = new OverviewStore();
  });
  it("pin and unpin send the document and keep the answer on screen", async () => {
    await s.load();
    expect(s.data!.key_documents.find((d) => d.doc_id === "Information Memorandum.pdf")!.pinned).toBe(false);
    await s.pin("Information Memorandum.pdf", true);
    expect(calls.find((c) => c.path === "/api/v1/overview/pin")!.body).toEqual({ doc_id: "Information Memorandum.pdf", pinned: true });
    expect(s.data!.key_documents.find((d) => d.doc_id === "Information Memorandum.pdf")!.pinned).toBe(true);
    await s.pin("Information Memorandum.pdf", false);
    expect(s.data!.key_documents.find((d) => d.doc_id === "Information Memorandum.pdf")!.pinned).toBe(false);
  });
  it("correct keeps the original; undo brings the documents' value back", async () => {
    await s.load();
    const f = s.data!.financials!.metrics[0].cells.FY24!;
    expect(await s.correct(f, "  394.1 ")).toBe(true);
    const fixed = s.data!.financials!.metrics[0].cells.FY24!;
    expect(fixed.value).toBe("394.1");
    expect(fixed.corrected!.original.value).toBe("392.4");
    expect(await s.correct(f, "   ")).toBe(false);
    await s.undoCorrection(f.id);
    const back = s.data!.financials!.metrics[0].cells.FY24!;
    expect(back.value).toBe("392.4");
    expect(back.corrected ?? null).toBeNull();
  });
  it("layout edits are shown at once and stored; restore sends null", async () => {
    await s.load();
    s.hideTab("technology");
    expect(s.shownTabs.map((t) => t.id)).not.toContain("technology");
    s.renameTab("customers", "Customers");
    s.addBlock("glance", { kind: "note", text: "mine" });
    expect(s.tabs.find((t) => t.id === "glance")!.blocks.at(-1)).toMatchObject({ kind: "note", text: "mine" });
    expect(calls.filter((c) => c.path === "/api/v1/overview/layout").length).toBe(3);
    // cg174: the engine is told what was DONE (ops), never a snapshot of the page
    expect(calls.find((c) => c.path === "/api/v1/overview/layout")!.body).toEqual({ ops: [{ op: "tab_hide", tab: "technology", hidden: true }] });
    s.restoreDefault();
    expect(s.layout).toBeNull();
    expect(s.tabs.map((t) => t.id)).toContain("technology");
    expect(calls.at(-1)).toMatchObject({ path: "/api/v1/overview/layout", body: { restore: true } });
  });
  it("a question block is asked of the engine when it is added", async () => {
    await s.load();
    const id = s.addBlock("glance", { kind: "question", question: "Who signs for the seller?", shape: "value" });
    expect(calls.find((c) => c.path === "/api/v1/overview/questions")!.body).toEqual({ block_id: id, question: "Who signs for the seller?", shape: "value", tab: "glance" });
  });
  it("a proposal applies only when approved, and a decline changes nothing", async () => {
    await s.load();
    s.data = { ...s.data!, proposals: [{ id: 202, by: "Claude Desktop", at: null, summary: "rename the tab", op: { type: "rename_tab", tab_id: "customers", title: "Customers" } }, { id: 203, by: "Claude Desktop", at: null, summary: "add", op: { type: "add_block", tab_id: "glance", block: { id: "q", kind: "note", text: "x" } } }] };
    await s.answerProposal(s.data.proposals[1], "decline");
    expect(s.tabs.find((t) => t.id === "glance")!.blocks.some((b) => b.kind === "note")).toBe(false);
    await s.answerProposal(s.data.proposals[0], "approve");
    // cg174: the engine applies an approved change to the page it holds; the page sends no layout op for it
    expect(calls.some((c) => c.path === "/api/v1/overview/layout")).toBe(false);
    expect(s.data.proposals).toEqual([]);
    expect(calls.filter((c) => c.path.startsWith("/api/v1/overview/proposals/")).map((c) => c.path)).toEqual(["/api/v1/overview/proposals/203/decline", "/api/v1/overview/proposals/202/approve"]);
  });
});

describe("opening screen and rail", () => {
  it("a project with documents opens on the Overview; the Briefing has no rail entry but its route stays", () => {
    expect(openingScreen(5)).toBe("overview");
    expect(openingScreen(0)).toBe("library");
    expect(PLACES[0]).toMatchObject({ id: "overview", label: "Overview" });
    expect(PLACES.flatMap((p) => p.tabs.map((t) => t.screen))).not.toContain("briefing");
    expect(src("App.svelte")).toMatch(/ui\.route\.screen === "briefing"\}<Briefing \/>/);
    expect(src("App.svelte")).toMatch(/ui\.route\.screen === "overview"\}<Overview \/>/);
  });
});

describe("keyboard and labels", () => {
  const page = src("screens/Overview.svelte");
  it("tabs use arrow keys with one tab stop, and every table and the map have names", () => {
    expect(page).toMatch(/role="tablist"/);
    expect(page).toMatch(/tabindex=\{on \? 0 : -1\}/);
    expect(page).toMatch(/"ArrowLeft", "ArrowRight", "Home", "End"/);
    expect(src("components/overview/DataTable.svelte")).toMatch(/<caption class="sr">\{model\.label\}<\/caption>/);
    expect(src("components/overview/Locations.svelte")).toMatch(/role="group" tabindex="0".*aria-label="Map of/);
    expect(src("components/overview/Locations.svelte")).toMatch(/<ul class="list" aria-label="Sites/);
  });
  it("every action is a real button with a name; a block's controls have the block's name in them", () => {
    const f = src("components/overview/BlockFrame.svelte");
    for (const w of ["Move {title} up", "Move {title} down", "Hide {title}", "Remove {title}", "Alt and the Up or Down arrow"]) expect(f).toContain(w);
    expect(src("components/overview/KeyDocs.svelte")).toMatch(/aria-pressed=\{d\.pinned\}/);
    expect(page).toMatch(/Restore the default layout/);
  });
  it("the page uses innerHTML nowhere", () => {
    for (const f of ["screens/Overview.svelte", ...["AddBlock", "AnalysisBlock", "BlockFrame", "DataTable", "FactButton", "FactPop", "KeyDocs", "Timeline", "Locations", "NewSince", "NoteBlock", "PanelBlock", "QuestionBlock", "SourceChip", "Tiles"].map((n) => `components/overview/${n}.svelte`)]) {
      expect(src(f), f).not.toMatch(/innerHTML|\{@html/);
    }
  });
});
