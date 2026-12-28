// cg286 — the Financials tab shows what the engine now provides: the sentence when no statement was found, "not stated"
// (never 0 or blank), "forecast" in words, a starred cell with its note, and one closed line saying which documents fed it.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { financialsReadLine, financialsTable, hasContent, shareTablesLine, type FinancialsRead, type Fact, type FinancialsData } from "../src/lib/overview";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
const fact = (id: string, value: string, extra: Partial<Fact> = {}): Fact => ({ id, value, period: "FY2024", source: { document: "Willow memo.pdf", doc_id: "d1", where: "p.3", quote: "q" } as Fact["source"], ...extra });

const fin = (cells: Record<string, Fact | null>, columns?: FinancialsData["columns"]): FinancialsData => ({
  periods: ["FY2024", "FY2025"],
  metrics: [{ id: "m1", label: "Net sales", unit: "USD", cells, from: "table", group: "revenue", line: "net_sales", yoy: { FY2024: null, FY2025: 0.3 } } as FinancialsData["metrics"][number]],
  columns: columns ?? [{ id: "FY2024", label: "FY2024", year: 2024, part: "FY", basis: "actual", unit: "USD" }, { id: "FY2025", label: "FY2025", year: 2025, part: "FY", basis: "actual", unit: "USD" }],
  pnl: { tables: [{ document: "Willow memo.pdf", doc_id: "d1", sheet: null, matched: 3, unmatched: 0 }], unmapped_rows: 0, partial_periods: 0 },
});

describe("cg286 cells", () => {
  it("a not-stated cell reads 'not stated', never 0 or blank, and has no change on the year", () => {
    const m = financialsTable(fin({ FY2024: fact("a", "412,300"), FY2025: fact("b", "not stated", { not_stated: true }) }));
    const c = m.rows[0].cells.FY2025 as any;
    expect(c.text).toBe("not stated");
    expect(c.yoy).toBeNull();
  });
  it("a forecast cell is marked 'forecast' in words", () => {
    const m = financialsTable(fin({ FY2024: fact("a", "412,300"), FY2025: fact("b", "538,700", { forecast: true }) }));
    expect((m.rows[0].cells.FY2025 as any).mark).toBe("forecast");
    expect((m.rows[0].cells.FY2024 as any).mark ?? null).toBeNull();
  });
  it("a forecast column says so in its header even when the table is not a P&L", () => {
    const f = fin({ FY2024: fact("a", "1"), FY2025: fact("b", "2") }, [{ id: "FY2024", label: "FY2024", year: 2024, part: "FY", basis: "actual", unit: null }, { id: "FY2025", label: "FY2025", year: 2025, part: "FY", basis: "forecast", unit: null }]);
    const m = financialsTable(f);
    expect(m.columns[2].sub).toMatch(/Forecast/);
  });
  it("a starred cell keeps its star and shows its note in the title and as a footnote line", () => {
    const m = financialsTable(fin({ FY2024: fact("a", "412,300"), FY2025: fact("b", "601,400", { starred: true, note: "Extension year" }) }));
    const c = m.rows[0].cells.FY2025 as any;
    expect(c.star).toBe(true);
    expect(c.starNote).toBe("Extension year");
    expect(m.footer).toMatch(/\* Extension year/);
  });
});

describe("cg286 the sentence and the closed line", () => {
  it("the Financials block is there for the sentence alone", () => {
    const o: any = { financials: null, key_measures: null, financials_note: "No statement of the company's own figures was found." };
    expect(hasContent("financials", o, {} as any)).toBe(true);
    expect(hasContent("financials", { ...o, financials_note: null }, {} as any)).toBe(false);
  });
  const read: FinancialsRead = { fed: [{ doc_id: "d1", name: "Willow memo.pdf", role: "the statement" }], set_aside: [{ doc_id: "d2", name: "Sector report.pdf", why: "about the market" }], share_tables_left_out: 2 };
  it("the closed line counts what fed and what was set aside; nothing to say gives none", () => {
    expect(financialsReadLine(read)).toBe("Where these figures come from: 1 document used, 1 set aside");
    expect(financialsReadLine({ fed: [], set_aside: [], share_tables_left_out: 0 })).toBeNull();
  });
  it("share tables left out are counted in words", () => {
    expect(shareTablesLine(1)).toBe("1 share table left out");
    expect(shareTablesLine(2)).toBe("2 share tables left out");
    expect(shareTablesLine(0)).toBeNull();
  });
  it("the component and the page are text only and wired", () => {
    const c = src("components/overview/FinancialsRead.svelte");
    expect(c).not.toMatch(/\{@html/);
    expect(c).toMatch(/ui\.go\("library", id\)/);
    expect(c).toMatch(/data-testid="financials-read"/);
    const o = src("screens/Overview.svelte");
    expect(o).toMatch(/<FinancialsRead read=\{ov\.read_for_page\.financials\}/);
    expect(o).toMatch(/data-testid="financials-note"/);
    expect(o).not.toMatch(/\{@html/);
    expect(src("components/overview/DataTable.svelte")).toMatch(/data-testid="cell-mark"/);
  });
  it("the measures are called Key measures", () => {
    expect(src("components/overview/FinancialsRead.svelte")).not.toMatch(new RegExp("K" + "PI", "i"));
  });
});
