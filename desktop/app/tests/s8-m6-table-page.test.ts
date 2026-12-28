// s8 b4 M6: the table viewer draws a first page; rows that must be seen are always drawn; the rest is reachable.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { TABLE_PAGE, rowsToDraw } from "../src/lib/stores/tables.svelte";

describe("s8 M6 table viewer paging", () => {
  it("a tall window still sees a full first page, and a short table is drawn whole", () => {
    expect(TABLE_PAGE).toBeGreaterThanOrEqual(200);
    expect(rowsToDraw(1000, TABLE_PAGE, [])).toBe(TABLE_PAGE);
    expect(rowsToDraw(50, TABLE_PAGE, [])).toBe(50);
  });
  it("an emphasised row or the selected row far down is included (the draw stretches to it)", () => {
    expect(rowsToDraw(1000, TABLE_PAGE, [3, 640])).toBe(641);
    expect(rowsToDraw(1000, TABLE_PAGE, [2000])).toBe(1000);
  });
  it("more pages reach every row", () => {
    let limit = TABLE_PAGE; let g = 0;
    while (rowsToDraw(1000, limit, []) < 1000 && g++ < 50) limit += TABLE_PAGE;
    expect(rowsToDraw(1000, limit, [])).toBe(1000);
  });
  it("the viewer draws through the page", () => {
    const src = readFileSync("src/components/TableViewer.svelte", "utf8");
    expect(src).toMatch(/\{#each drawn as row \(row\.ri\)\}/);
    expect(src).toMatch(/data-testid="table-show-more"/);
  });
});
