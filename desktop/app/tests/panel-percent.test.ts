import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { chartGeometry, formatCell, percentPoints } from "../src/lib/panels";

// The same columns the engine's export is tested on: the screen and the file must agree.
const cases: { values: (number | null)[]; shown: (string | null)[] }[] = JSON.parse(readFileSync(new URL("../../../tests/fixtures/percent_columns.json", import.meta.url), "utf-8")).columns;
const rowsOf = (values: (number | null)[]) => values.map((v) => ({ cells: { p: v } }));

describe("percent columns", () => {
  it.each(cases)("one unit per column: $values", ({ values, shown }) => {
    const rows = rowsOf(values);
    const points = percentPoints(rows as never, "p");
    expect(rows.map((r) => (r.cells.p === null ? null : formatCell(r.cells.p, "percent", undefined, points)))).toEqual(shown);
  });

  it("a chart plots and labels the column in that unit", () => {
    const g = chartGeometry(rowsOf([3.5, 0.8]) as never, { kind: "bar", x: "x", y: ["p"], format: "percent" });
    expect(g.bars.map((b) => b.value)).toEqual([3.5, 0.8]);
    expect(g.ticks.map((t) => t.label)).toContain("1%");
    const f = chartGeometry(rowsOf([0.035, 0.008]) as never, { kind: "bar", x: "x", y: ["p"], format: "percent" });
    expect(f.bars.map((b) => Math.round(b.value * 10) / 10)).toEqual([3.5, 0.8]);
  });
});
