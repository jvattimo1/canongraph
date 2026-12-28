// cg237 — review of the key measures: the footer says the new things left out (invented names).
import { describe, expect, it } from "vitest";
import { keyMeasuresFooter, type KeyMeasures } from "../src/lib/overview";

const km = (left_out: KeyMeasures["left_out"]): KeyMeasures => ({
  periods: [], rows: [], tables: [{ document: "rowan.xlsx", doc_id: "rowan.xlsx", sheet: "KPI", rows: 2, role: "named" }], left_out,
});

describe("cg237 key measures footer", () => {
  it("says how many figures were assumptions, targets or other companies' and how many labels repeated", () => {
    expect(keyMeasuresFooter(km({ not_measures: 2, repeated_rows: 1 }))).toBe(
      "From 1 document. 2 figures are assumptions, targets, covenants or other companies', not measures. 1 row repeats a label of its table (another site or segment) and is not shown.",
    );
  });
});
