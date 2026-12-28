// CG 3.0 workbooks as data: the pure helpers the Library's sheet list and the table viewer use, and
// the mock engine's contract for GET /api/v1/tables/sheets (a hidden tab and an unreadable tab are
// listed, never dropped; a workbook table's rows say which are the sheet's own totals).
//
// DELIBERATE BREAK (applied, saw fail, restored): `groupBySheet` returning only sheets that have
// tables (`.filter((g) => g.tables.length)`) — "lists every sheet, even one with no table" failed
// with the hidden "Workings" tab and the unreadable "Archive" tab missing.
import { describe, expect, it } from "vitest";
import { citationPlace, groupBySheet, rowKind } from "../src/lib/stores/tables.svelte";
import type { SheetInfo, TableInfo, TableQueryResult } from "../src/lib/types";

const sheet = (name: string, extra: Partial<SheetInfo> = {}): SheetInfo => ({ name, state: "visible", rows: 3, tables: 0, ...extra });
const table = (sql: string, sh: string | null): TableInfo => ({
  sql_name: sql, table_id: sql, doc_id: "plan.xlsx", source: "plan.xlsx", title: sql, sheet: sh, page: null, columns: [], row_count: 1, truncated: false,
});

describe("workbook helpers", () => {
  it("lists every sheet, even one with no table, in workbook order", () => {
    const g = groupBySheet([sheet("Inputs"), sheet("Workings", { state: "hidden" }), sheet("Archive", { error: "bad XML" })], [table("xt_a", "Inputs"), table("xt_b", "Inputs")]);
    expect(g.map((x) => x.sheet?.name)).toEqual(["Inputs", "Workings", "Archive"]);
    expect(g[0].tables.map((t) => t.sql_name)).toEqual(["xt_a", "xt_b"]);
    expect(g[1].tables).toEqual([]);
  });

  it("keeps a table whose sheet is not in the inventory, and a non-workbook stays flat", () => {
    expect(groupBySheet([sheet("A")], [table("xt_x", "Gone")]).at(-1)).toEqual({ sheet: null, tables: [table("xt_x", "Gone")] });
    expect(groupBySheet([], [table("xt_p", null)])).toEqual([{ sheet: null, tables: [table("xt_p", null)] }]);
    expect(groupBySheet([], [])).toEqual([]);
  });

  it("reads a row's kind and names a cell the way a spreadsheet does", () => {
    expect(rowKind(["_row", "a", "_kind"], [1, 5, "total"])).toBe("total");
    expect(rowKind(["_row", "a", "_kind"], [1, 5, null])).toBeNull();
    expect(rowKind(["_row", "a"], [1, 5])).toBeNull();
    expect(citationPlace({ cell: "COST SAVINGS!E6", sheet: "COST SAVINGS", src_row: 6, src_col: "E", row: 2, column: "annual" })).toBe("COST SAVINGS!E6");
    expect(citationPlace({ cell: "", sheet: "Plan", src_row: 4, src_col: "C", row: 1, column: "x" })).toBe("Plan!C4");
    expect(citationPlace({ cell: "", sheet: null, src_row: 4, src_col: "2", row: 3, column: "arr" })).toBe("row 3, arr");
  });
});

describe("the mock engine serves the workbook contract", () => {
  it("lists a workbook's sheets with hidden and unreadable tabs, and marks total rows", async () => {
    (globalThis as unknown as { window?: unknown }).window ??= globalThis;
    const { mockTransport } = await import("../src/mocks/transport");
    const t = mockTransport();
    const call = <T>(path: string, body?: unknown) => t.invoke<T>("cg_call", body === undefined ? { path } : { path, body });
    const res = await call<{ sheets: SheetInfo[]; tables: TableInfo[] }>("/api/v1/tables/sheets?doc_id=Org%20chart.xlsx");
    expect(res.sheets.map((s) => s.name)).toEqual(["Headcount", "Cost savings", "Workings", "Archive"]);
    expect(res.sheets.find((s) => s.name === "Workings")?.state).toBe("hidden");
    expect(res.sheets.find((s) => s.name === "Archive")?.error).toBeTruthy();
    const plan = res.tables.find((x) => x.sheet === "Cost savings")!;
    expect(plan.range).toBe("A3:E14");
    expect(plan.totals).toBe(3);
    const q = await call<TableQueryResult>("/api/v1/tables/query", { sql: `SELECT * FROM "${plan.sql_name}"` });
    expect(q.columns.at(-1)).toBe("_kind");
    const kinds = q.rows.map((r) => rowKind(q.columns, r.values));
    expect(kinds.filter((k) => k === "total")).toHaveLength(3);
    const cited = q.rows.find((r) => r.citations.length)!.citations[0];
    expect(cited.cell.startsWith("Cost savings!")).toBe(true);
    const other = await call<{ sheets: SheetInfo[] }>("/api/v1/tables/sheets?doc_id=Q2%20board%20deck.pdf");
    expect(other.sheets).toEqual([]);
  }, 15000);
});
