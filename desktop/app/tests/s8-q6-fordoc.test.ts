// s8 Q6: tablesStore.forDoc is one grouping per list, not a filter of the whole list per call.
import { describe, expect, it } from "vitest";
import { tablesStore } from "../src/lib/stores/tables.svelte";
import type { TableInfo } from "../src/lib/types";

const t = (n: number, doc: string): TableInfo => ({ sql_name: `t${n}`, table_id: `i${n}`, doc_id: doc, source: "x", title: `T${n}`, sheet: null, page: null, columns: [], row_count: 1, truncated: false } as TableInfo);

describe("s8 Q6 forDoc", () => {
  it("returns the same tables, in order, and the same array until the list changes", () => {
    tablesStore.list = [t(1, "a"), t(2, "b"), t(3, "a")];
    expect(tablesStore.forDoc("a").map((x) => x.sql_name)).toEqual(["t1", "t3"]);
    expect(tablesStore.forDoc("a")).toBe(tablesStore.forDoc("a"));
    expect(tablesStore.forDoc("zz")).toEqual([]);
    expect(tablesStore.forDoc(null)).toEqual([]);
    tablesStore.list = [t(4, "a")];
    expect(tablesStore.forDoc("a").map((x) => x.sql_name)).toEqual(["t4"]);
  });
});
