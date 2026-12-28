// cg227 — the key measures table under the P&L (invented names).
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { allFacts, factIdsOf, hasContent, keyMeasuresFooter, keyMeasuresTable, type KeyMeasures, type Overview } from "../src/lib/overview";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
const source = (d = "grove.xlsx", w = "Operating KPI!E5") => ({ document: d, doc_id: d, where: w, quote: "On-time delivery: 93.4", char_start: null, char_end: null });
const fact = (id: string, value: string, extra: Record<string, unknown> = {}) => ({ id, slot: "km|x|" + id, value, source: source(), ...extra });

const km: KeyMeasures = {
  periods: [{ id: "FY2024", label: "FY2024", year: 2024, part: "FY", basis: "actual" }, { id: "FY2025", label: "FY2025", year: 2025, part: "FY", basis: null }],
  rows: [
    { id: "km:ot-1", label: "On-time delivery", unit: "%", also: [], cells: { FY2024: fact("a", "92"), FY2025: fact("b", "93.4", { also: [{ value: "93.8", source: source("deck.pptx", "slide 4") }] }) } },
    { id: "km:lt-2", label: "Lead time", unit: "days", also: ["Delivery lead time"], cells: { FY2024: fact("c", "36"), FY2025: fact("d", "97", { basis: "forecast" }) } },
  ],
  tables: [{ document: "grove.xlsx", doc_id: "grove.xlsx", sheet: "Operating KPI", rows: 2, role: "named" }],
  left_out: { partial_periods: 3, other_company_tables: 1 },
};

describe("cg227 key measures", () => {
  it("is a table of measure by year, the unit in the row, the basis under the year", () => {
    const t = keyMeasuresTable(km);
    expect(t.columns.map((c) => c.label)).toEqual(["Measure", "FY2024", "FY2025"]);
    expect(t.columns[1].sub).toBe("Actual");
    expect(JSON.stringify(t.rows[0].cells.measure)).toContain("On-time delivery (%)");
    expect(JSON.stringify(t.rows[1].cells.measure)).toContain("Also written Delivery lead time");
  });
  it("keeps a second document's value beside the first and marks a forecast cell", () => {
    const t = keyMeasuresTable(km);
    const c = t.rows[0].cells.FY2025;
    expect(c.kind === "fact" && c.also.map((a) => a.text)).toEqual(["93.8"]);
    const f = t.rows[1].cells.FY2025;
    expect(f.kind === "fact" && f.differs).toBe("Forecast figure");
  });
  it("says what was left out, in the P&L's way of speaking", () => {
    expect(keyMeasuresFooter(km)).toBe("From 1 document. 3 monthly or quarterly series are not shown as years. 1 table of another company is not read.");
  });
  it("the block has content from the measures alone and their cells are facts of the page", () => {
    const o = { financials: null, key_measures: km, header: { state: "ready", reading: "on" }, tiles: [], technology: [], locations: [], customers: [], headcount: [], vendors: [], answers: {}, one_line: null } as unknown as Overview;
    expect(hasContent("financials", o)).toBe(true);
    expect(factIdsOf("financials", o)).toEqual(["a", "b", "c", "d"]);
    expect(allFacts(o).has("b")).toBe(true);
  });
  it("the page draws it under the P&L from text, with a way to leave a row out and back", () => {
    const o = src("screens/Overview.svelte");
    expect(o).toContain("<KeyMeasures km={ov.key_measures}");
    const k = src("components/overview/KeyMeasures.svelte");
    expect(k).toContain("Not a key measure");
    expect(k).not.toContain("{@html");
    expect(src("lib/stores/overview.svelte.ts")).toContain("/api/v1/overview/measures/hide");
  });
});
