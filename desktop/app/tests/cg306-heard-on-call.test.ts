// cg306 — a row whose name only a call gives carries a visible mark; a document's row does not.
import { describe, expect, it } from "vitest";
import { HEARD_ON_CALL, customersTable, headcountTable, productsTable, technologyTable, vendorsTable, type ProductLine } from "../src/lib/overview";

const src = { document: "d.docx", doc_id: "d", where: null, quote: "q", char_start: null, char_end: null };

describe("heard on a call", () => {
  it("says so on the product row and only on that row", () => {
    const lines = [{ id: "products", label: "Products and services", items: [
      { id: "p1", name: "ALS", detail: "Enrollment platform", source: src, heard_only: true },
      { id: "p2", name: "Broker portal", detail: null, source: src }] }] as unknown as ProductLine[];
    const t = productsTable(lines);
    expect(t.rows.map((r) => r.note)).toEqual([HEARD_ON_CALL, undefined]);
    expect(HEARD_ON_CALL).toBe("Heard on a call; spelling not checked against a document");
  });
  it("marks customers, systems, team and vendors too", () => {
    const base = { id: "x", source: src, heard_only: true };
    expect(customersTable([{ ...base, name: "Alder", what: null, basis: null, share: null }] as never).rows[0].note).toBe(HEARD_ON_CALL);
    expect(technologyTable([{ ...base, name: "Quillwort", category: "erp", hosting: null, notes: null }] as never).rows[0].note).toBe(HEARD_ON_CALL);
    expect(headcountTable([{ id: "h", label: "Platform team", count: null, heard_only: true }] as never).rows[0].note).toBe(HEARD_ON_CALL);
    expect(vendorsTable([{ ...base, name: "Reedmace", purpose: "", annual_cost: null, renewal: null }] as never).rows[0].note).toBe(HEARD_ON_CALL);
  });
});
