// cg185 — the Financials tab as a P&L read from tables: lines grouped, the change on the year under
// each value, an "another table says" marker, the basis and unit in the column header, the footer.
// Invented figures (the mock's "Larch"). Deliberate breaks (applied, failed, reverted): yoyText
// without the minus sign → "signs" failed; the footer not counting tables → "footer" failed;
// the group sort removed → "groups" failed.
import { readFileSync } from "node:fs";
import { describe, expect, it, vi } from "vitest";

vi.mock("../src/lib/api", () => ({ call: () => Promise.resolve({}) }));

import * as MOCK from "../src/mocks/overview";
import { financialsTable, otherCostsTable, OTHER_COSTS_NOTE, OTHER_COSTS_TITLE, pnlFooter, pnlSourceLines, yoyText, type Overview } from "../src/lib/overview";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
const pnl = (): Overview => MOCK.scenarioOverview("pnl");
type FactCell = Extract<ReturnType<typeof financialsTable>["rows"][number]["cells"][string], { kind: "fact" }>;

describe("the P&L table", () => {
  it("groups: Revenue, Costs, Profit, Other, in that order, each heading once", () => {
    const t = financialsTable(pnl().financials!);
    const seen: string[] = [];
    for (const r of t.rows) if (r.group && r.group !== seen[seen.length - 1]) seen.push(r.group);
    expect(seen).toEqual(["Revenue", "Costs", "Profit", "Other"]);
    expect(t.rows[0].id).toBe("m:pnl:net_sales");
    expect(t.rows.find((r) => r.id === "m:pnl:capex")!.group).toBe("Other");
  });

  it("lines: every line has a value for every year it has, as figures with equal decimals", () => {
    const t = financialsTable(pnl().financials!);
    const ns = t.rows.find((r) => r.id === "m:pnl:net_sales")!.cells;
    expect((ns.FY2022 as FactCell).text).toBe("41,200");
    const cogs = t.rows.find((r) => r.id === "m:pnl:cogs")!.cells;
    expect((cogs.FY2024 as FactCell).text).toBe("-29,900");
    expect(t.columns.length).toBe(6);                        // the line and five years
    expect(t.columns[0].label).toBe("Line");
  });

  it("the unit and the basis are in the column header, not in every row", () => {
    const t = financialsTable(pnl().financials!);
    expect(t.columns.find((c) => c.key === "FY2024")!.sub).toBe("Actual · EUR k");
    expect(t.columns.find((c) => c.key === "FY2026")!.sub).toBe("Budget · EUR k");
    expect((t.rows[0].cells.metric as { text: string }).text).toBe("Net sales");
  });

  it("yoy: the change on the year before sits under the value, with its sign", () => {
    const t = financialsTable(pnl().financials!);
    const ns = t.rows.find((r) => r.id === "m:pnl:net_sales")!.cells;
    expect((ns.FY2022 as FactCell).yoy).toBeNull();          // nothing before the first year
    expect((ns.FY2023 as FactCell).yoy).toBe("+8.7%");
    const ni = t.rows.find((r) => r.id === "m:pnl:net_income")!.cells;
    expect((ni.FY2024 as FactCell).yoy).toBe("−117.4%");
    expect((ns.FY2026 as FactCell).yoy).toBe("+6.9%");       // a budget on an actual: given, and labelled
    expect((ns.FY2026 as FactCell).yoyNote).toBe("budget vs actual");
    expect((ns.FY2025 as FactCell).yoyNote).toBeNull();
  });

  it("signs: plus, minus, zero and none", () => {
    expect(yoyText(0.1)).toBe("+10.0%");
    expect(yoyText(-0.034)).toBe("−3.4%");
    expect(yoyText(0)).toBe("0.0%");
    expect(yoyText(0.00001)).toBe("0.0%");
    expect(yoyText(null)).toBeNull();
    expect(yoyText(undefined)).toBeNull();
  });

  it("a cell another table disagrees on carries a marker, not a second value", () => {
    const t = financialsTable(pnl().financials!);
    const c = t.rows.find((r) => r.id === "m:pnl:net_sales")!.cells.FY2024 as FactCell;
    expect(c.differs).toContain("47,400");
    expect(c.also).toEqual([]);
    expect(c.fact!.source.where).toBe("P&L!D5");
    expect(c.fact!.also![0].source.where).toBe("Summary!D4");
    const plain = t.rows.find((r) => r.id === "m:pnl:cogs")!.cells.FY2024 as FactCell;
    expect(plain.differs).toBeNull();
  });

  it("a line from a quoted passage says so and has no change", () => {
    const t = financialsTable(pnl().financials!);
    const r = t.rows.find((x) => x.id === "m:pnl:capex")!;
    expect((r.cells.metric as { text: string }).text).toContain("quoted passage");
    expect((r.cells.FY2024 as FactCell).yoy).toBeNull();
  });

  it("footer: how many tables, how many rows are not shown", () => {
    const t = financialsTable(pnl().financials!);
    expect(t.footer).toBe("From 2 tables. 11 more rows in these tables are not shown.");
    const one = { tables: [{ document: "a", doc_id: "a", sheet: null, matched: 4, unmatched: 1 }], unmapped_rows: 1, partial_periods: 0 };
    expect(pnlFooter(one)).toBe("From 1 table. 1 more row in this table is not shown.");
    expect(pnlFooter({ ...one, unmapped_rows: 0 })).toBe("From 1 table.");
    expect(pnlFooter({ ...one, unmapped_rows: 23689 })).toContain("23,689 more rows");
  });

  it("a Financials tab that is not a P&L is what it was (no groups, no footer, no yoy)", () => {
    const t = financialsTable(MOCK.scenarioOverview("full").financials!);
    expect(t.footer).toBeUndefined();
    expect(t.rows.every((r) => !r.group)).toBe(true);
    expect(t.columns[0].label).toBe("Metric");
    expect(t.columns.every((c) => !c.sub)).toBe(true);
  });

  it("the table draws the yoy, the marker, the header line and the footer, and has no scroll box of its own width", () => {
    const text = src("components/overview/DataTable.svelte");
    expect(text).toMatch(/data-testid="yoy"/);
    expect(text).toMatch(/data-testid="differs"/);
    expect(text).toMatch(/class="sub"/);
    expect(text).toMatch(/data-testid="table-footer"/);
    expect(text).toMatch(/\.yoy \{[^}]*font-variant-numeric: tabular-nums/);
    expect(text).not.toMatch(/innerHTML|\{@html/);
    const t = financialsTable(pnl().financials!);
    const widths = t.columns.map((c) => parseInt(c.width ?? "0", 10));
    expect(widths.reduce((a, b) => a + b, 0)).toBeLessThanOrEqual(100);   // five years fit the width
  });

  it("a line the statement lacks is marked as read from another table", () => {
    const t = financialsTable(pnl().financials!);
    expect((t.rows.find((r) => r.id === "m:pnl:hr")!.cells.FY2024 as FactCell).filled).toBe(true);
    expect((t.rows.find((r) => r.id === "m:pnl:net_sales")!.cells.FY2024 as FactCell).filled).toBe(false);
    expect(src("components/overview/DataTable.svelte")).toMatch(/data-testid="filled"/);
  });
});

describe("the statement the P&L comes from", () => {
  const sp = () => pnl().financials!.pnl!.spine!;
  it("names the document and sheet, and says why that statement", () => {
    expect(pnlSourceLines(sp()).from).toBe("From Financial Model.xlsx \u00b7 P&L");
    expect(pnlSourceLines(sp()).why).toBe("Its net sales agree across 2 of 3 documents.");
    expect(pnlSourceLines({ ...sp(), how: "anchor", anchor: { matched: true, fact: "f1", period: "FY2025", document: "Information Memorandum.pdf" } }).why).toBe("Matches the revenue stated in Information Memorandum.pdf.");
    expect(pnlSourceLines({ ...sp(), how: "choice" }).why).toBe("The statement you chose.");
    expect(pnlSourceLines({ ...sp(), how: "rank", statement: false }).why).toContain("No complete income statement");
  });

  it("the Change control lists the other statements, Choose automatically only after a choice, and calls the engine", () => {
    const text = src("components/overview/PnlSource.svelte");
    expect(text).toMatch(/data-testid="pnl-source"/);
    expect(text).toMatch(/Change<\/button>/);
    expect(text).toMatch(/Choose automatically/);
    expect(text).toMatch(/sp\.how === "choice"/);
    expect(text).toMatch(/S\.setPnlSource/);
    expect(text).not.toMatch(/innerHTML|\{@html/);
    expect(src("lib/stores/overview.svelte.ts")).toMatch(/\/api\/v1\/overview\/pnl-source/);
    expect(src("screens/Overview.svelte")).toMatch(/<PnlSource pnl=/);
  });
});

// cg187: a line the statement lacks may be filled from a table of ANOTHER document (same perimeter
// group, or a table with no net sales of its own): the marker must not say "the same document".
describe("cg187 the filled-from-another-table marker", () => {
  it("does not claim the other table is in the same document", () => {
    const dt = src("components/overview/DataTable.svelte");
    const marker = dt.slice(dt.indexOf('data-testid="filled"'), dt.indexOf('data-testid="filled"') + 300);
    expect(marker).not.toMatch(/same document/);
    expect(marker).toMatch(/From another table, not from the statement/);
  });
});

describe("cost of sales worked out, and the costs of unknown scope apart", () => {
  it("a worked-out cell says so and cites where", () => {
    const t = financialsTable(pnl().financials!);
    const c = t.rows.find((r) => r.id === "m:pnl:cogs")!.cells.FY2024 as FactCell;
    expect(c.computed).toBe("Worked out: net sales minus gross profit");
    expect(c.fact!.source.where).toContain("Worked out: net sales minus gross profit");
    expect(((t.rows.find((r) => r.id === "m:pnl:net_sales")!.cells.FY2024) as FactCell).computed).toBeNull();
    expect(src("components/overview/DataTable.svelte")).toMatch(/data-testid="computed"/);
  });

  it("the second table: its own title and sentence, the same columns and change, no markers, no groups", () => {
    const f = pnl().financials!;
    const o = otherCostsTable(f)!;
    expect(o.label).toBe(OTHER_COSTS_TITLE);
    expect(OTHER_COSTS_NOTE).toBe("These come from documents that do not state net sales, so they may cover a different part of the business than the statement above.");
    expect(o.columns.map((c) => c.key)).toEqual(financialsTable(f).columns.map((c) => c.key));
    expect(o.rows.map((r) => r.id)).toEqual(["m:pnlx:finance", "m:pnlx:marketing"]);
    expect(o.rows.every((r) => !r.group && !o.footer)).toBe(true);
    const c = o.rows[0].cells.FY2024 as FactCell;
    expect(c.yoy).toBe("+3.4%");
    expect(c.filled).toBe(false);
    expect(c.differs).toBeNull();
    expect(c.fact!.id).toBe("pnlx:finance:FY2024");
    expect((o.rows[0].cells.metric as { title?: string }).title).toBe("From Group Cost Report.xlsx \u00b7 Costs");
    expect(otherCostsTable(MOCK.scenarioOverview("full").financials!)).toBeNull();
    expect(src("screens/Overview.svelte")).toMatch(/data-testid="other-costs"/);
  });
});
