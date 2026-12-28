// s8 review L6, Q7 and M6 (behavioural): the shared per-document table list is frozen; the tip look follows the
// "any tip unseen" boolean only; the table viewer's must-draw rows are positions in the SORTED order.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { tablesStore, mustShowIndexes, rowsToDraw, sortRows } from "../src/lib/stores/tables.svelte";
import { TipLook } from "../src/lib/tutorial/tipwatch";

describe("s8 review L6 forDoc", () => {
  it("returns a frozen array: a caller cannot sort the shared answer", () => {
    tablesStore.list = [
      { doc_id: "d1", sql_name: "b" }, { doc_id: "d1", sql_name: "a" },
    ] as never;
    const g = tablesStore.forDoc("d1");
    expect(Object.isFrozen(g)).toBe(true);
    expect(() => g.sort()).toThrow();
    expect(Object.isFrozen(tablesStore.forDoc("none"))).toBe(true);
    expect(tablesStore.forDoc("d1").map((t) => t.sql_name)).toEqual(["b", "a"]);
  });
});

describe("s8 review Q7 tip look", () => {
  beforeEach(() => { vi.useFakeTimers(); });
  afterEach(() => { vi.useRealTimers(); });
  it("syncing the same state again does not restart the interval; false stops it; true starts it again", () => {
    const spy = vi.spyOn(globalThis, "setInterval");
    let ticks = 0;
    const look = new TipLook(() => { ticks++; }, 900);
    look.sync(true);
    look.sync(true);
    look.sync(true);
    expect(spy).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(1800);
    expect(ticks).toBe(2);
    look.sync(false);
    vi.advanceTimersByTime(5000);
    expect(ticks).toBe(2);
    look.sync(true);
    expect(spy).toHaveBeenCalledTimes(2);
    look.stop();
    vi.advanceTimersByTime(5000);
    expect(ticks).toBe(2);
    spy.mockRestore();
  });
});

describe("s8 review M6 must-draw rows follow the sorted order", () => {
  const rows = [30, 10, 20].map((v, ri) => ({ ri, values: [v, ri + 1] }));
  it("an emphasised sheet row is found by its position AFTER sorting (not by its source index)", () => {
    const sorted = sortRows(rows.map((r) => ({ ...r })), 0, 1);
    expect(sorted.map((r) => r.ri)).toEqual([1, 2, 0]);
    // sheet row 1 (value 30, source index 0) is last once sorted: position 2
    expect(mustShowIndexes(sorted, 1, new Set([1]), null)).toEqual([2]);
    expect(rowsToDraw(3, 1, mustShowIndexes(sorted, 1, new Set([1]), null))).toBe(3);
  });
  it("the selected cell's row is found by its source index, drawn at its sorted position", () => {
    const sorted = sortRows(rows.map((r) => ({ ...r })), 0, 1);
    expect(mustShowIndexes(sorted, -1, new Set(), [0, 0])).toEqual([2]);
  });
  it("with no focus rows or cell nothing is forced", () => {
    expect(mustShowIndexes(rows, 1, new Set(), null)).toEqual([]);
  });
});
