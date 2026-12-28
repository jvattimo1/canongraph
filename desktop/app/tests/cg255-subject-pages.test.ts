// cg255 — subject pages in the Overview's "Vendors and contracts" tab (invented names).
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { contractRows, nameWords, pageForVendor, placesWord, sections, type PageRow, type SubjectPage } from "../src/lib/pages";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
const row = (id: string, kind: "vendor" | "contract", title: string): PageRow => ({ id, kind, title, facts: 1, documents: 1, questions: 0 });
const page = (over: Partial<SubjectPage> = {}): SubjectPage => ({ id: "vendor:acme", kind: "vendor", title: "Acme", names: ["Acme"], facts: [], documents: [], quotes: [], yours: {}, ...over });
const source = { document: "d.xlsx", doc_id: "d.xlsx", where: "Contracts!C2", quote: "4200" };

describe("which page a supplier row opens", () => {
  const rows = [row("vendor:acme-software", "vendor", "Acme Software GmbH"), row("vendor:birch", "vendor", "Birch Cloud Ltd"), row("contract:x", "contract", "Acme MSA")];
  it("the same vendor under another spelling opens the one page", () => {
    expect(pageForVendor("Acme Software", rows)?.id).toBe("vendor:acme-software");
    expect(pageForVendor("ACME SOFTWARE AG", rows)?.id).toBe("vendor:acme-software");
  });
  it("another vendor, or a contract, is not matched", () => {
    expect(pageForVendor("Acme Tractors", rows)).toBeNull();
    expect(pageForVendor("Acme MSA", rows)).toBeNull();
    expect(nameWords("Birch Cloud Ltd")).toEqual(["birch", "cloud"]);
  });
  it("contract rows are listed apart", () => {
    expect(contractRows(rows).map((r) => r.id)).toEqual(["contract:x"]);
  });
});

describe("sections", () => {
  it("an empty section is absent", () => {
    expect(sections(page())).toEqual([]);
    expect(sections(page({ facts: [{ id: "f", role: "annual_cost", label: "Annual cost", value: "1", source }], asked: [{ when: "w", app: "a", question: "q", session: "s" }] })).map((s) => s.key)).toEqual(["facts", "asked"]);
    expect(sections(page({ yours: { notes: [{ id: "notes/x", first_line: "l" }] } })).map((s) => s.key)).toEqual(["yours"]);
  });
  it("places", () => {
    expect(placesWord(1)).toBe("1 place");
    expect(placesWord(3)).toBe("3 places");
  });
});

describe("the page's source", () => {
  const panel = src("components/overview/SubjectPage.svelte");
  it("builds no HTML from a document, a question or a note", () => {
    expect(panel).not.toMatch(/\{@html/);
    expect(src("screens/Overview.svelte")).not.toMatch(/\{@html[^}]*(page|vendor)/i);
  });
  it("facts use the Overview's source chip; documents open the library; asked opens the session in Activity", () => {
    expect(panel).toMatch(/SourceChip source=\{f\.source\}/);
    expect(panel).toMatch(/ui\.go\("library"/);
    expect(panel).toMatch(/ui\.go\("activity", a\.session\)/);
  });
  it("the tab opens a supplier's page and lists contract pages", () => {
    const ov = src("screens/Overview.svelte");
    expect(ov).toMatch(/onopen=\{\(id\) => \(openPage = vendorPage\(id\)\?\.id \?\? null\)\}/);
    expect(ov).toMatch(/data-testid="contract-pages"/);
  });
  it("asks the engine only for the two page routes", () => {
    const api = src("lib/pages.ts");
    expect(api).toMatch(/\/api\/v1\/pages"/);
    expect(api).toMatch(/\/api\/v1\/pages\/\$\{encodeURIComponent\(id\)\}/);
  });
});
