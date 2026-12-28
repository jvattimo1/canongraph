// cg213 — segments the documents name are not customers. cg306: they are their own block ("Customer types"),
// not a footer line under the customers table (it was drawn only when there was a named customer).
import { describe, expect, it } from "vitest";
import { customersTable, customerTypesTable, DEFAULT_TAB_DEFS, hasContent, type Customer, type Overview } from "../src/lib/overview";

const src = { document: "d.docx", doc_id: "d", where: null, quote: "q", char_start: null, char_end: null };
const c = (id: string, name: string): Customer => ({ id, name, what: null, basis: null, share: null, source: src } as unknown as Customer);

describe("customer segments", () => {
  it("are never rows of the customers table and never a footer of it", () => {
    const t = customersTable([c("c1", "Marlow GmbH")]);
    expect(t.rows.map((r) => r.id)).toEqual(["c1"]);
    expect(t.footer).toBeUndefined();
  });
  it("have a block of their own, above the products, drawn only when there are some", () => {
    const tab = DEFAULT_TAB_DEFS.find((d) => d.id === "customers")!;
    expect(tab.blocks.map((b) => b.key)).toEqual(["customers", "customer_types", "products"]);
    const o = (segs: unknown[]) => ({ customers: [], products: [], customer_segments: segs }) as unknown as Overview;
    expect(hasContent("customer_types", o([]))).toBe(false);
    expect(hasContent("customer_types", o([{ id: "s", name: "Retailers", source: src }]))).toBe(true);
    expect(hasContent("customer_types", { customers: [], products: [] } as unknown as Overview)).toBe(false);
  });
  it("are a table of cited names", () => {
    const t = customerTypesTable([{ id: "s1", name: "Rental fleets", source: src }, { id: "s2", name: "the public sector", source: src }]);
    expect(t.rows.map((r) => r.id)).toEqual(["s1", "s2"]);
    expect(t.rows[0].cells.name).toMatchObject({ kind: "text", text: "Rental fleets" });
    expect(t.rows[0].cells.source).toMatchObject({ kind: "source" });
  });
});
