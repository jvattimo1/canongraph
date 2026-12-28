// cg268 — system pages in the Overview's Technology tab (invented names).
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { KIND_LABEL, pageForPerson, pageForSystem, sections, STATE_LABEL, systemWords, type PageRow, type SubjectPage } from "../src/lib/pages";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
const row = (id: string, title: string, names?: string[], kind: PageRow["kind"] = "system"): PageRow => ({ id, kind, title, facts: 1, documents: 1, questions: 0, ...(names ? { names } : {}) });
const source = { document: "r.xlsx", doc_id: "r.xlsx", where: "Systems!H2", quote: "Live" };
const page = (over: Partial<SubjectPage> = {}): SubjectPage => ({ id: "system:a", kind: "system", title: "Alderline Ledger Suite", names: ["Alderline Ledger Suite"], facts: [], documents: [], quotes: [], yours: {}, ...over });

describe("which page a system row opens", () => {
  const rows = [row("system:ledger", "Alderline Ledger Suite", ["Alderline Ledger Suite", "Ledger"]), row("system:module", "Alderline Ledger Suite Treasury Module"),
                row("vendor:alderline", "Alderline", undefined, "vendor"), row("system:q4", "Quillfield Planner v4"), row("system:q5", "Quillfield Planner v5")];
  it("a long name, or a name it is also written as, opens the one page", () => {
    expect(pageForSystem("Alderline Ledger Suite", rows)?.id).toBe("system:ledger");
    expect(pageForSystem("Ledger", rows)?.id).toBe("system:ledger");
    expect(pageForSystem("alderline  ledger-suite", rows)?.id).toBe("system:ledger");
  });
  it("a suite and its module, two versions, a vendor: never one another's", () => {
    expect(pageForSystem("Alderline Ledger Suite Treasury Module", rows)?.id).toBe("system:module");
    expect(pageForSystem("Quillfield Planner v4", rows)?.id).toBe("system:q4");
    expect(pageForSystem("Quillfield Planner", rows)).toBeNull();
    expect(pageForSystem("Alderline", rows)).toBeNull();
  });
  it("two pages that go by one name open neither", () => {
    expect(pageForSystem("Ledger", [...rows, row("system:other", "Ledger")])).toBeNull();
    expect(systemWords("  ")).toBe("");
  });
});

describe("the system page", () => {
  const panel = src("components/overview/SubjectPage.svelte");
  it("shows its state first, the model mark, the vendor link and no HTML", () => {
    expect(panel).not.toMatch(/\{@html/);
    expect(panel).toMatch(/data-testid="page-state"/);
    expect(panel).toMatch(/read by a model/);
    expect(panel).toMatch(/data-testid="page-links"/);
    expect(KIND_LABEL.system).toBe("System");
    expect(STATE_LABEL.retired).toBe("Retired");
  });
  it("an empty section is absent; the vendor link and a vendor's systems are one section", () => {
    expect(sections(page())).toEqual([]);
    expect(sections(page({ vendors: [{ id: "vendor:alderline", title: "Alderline" }], facts: [{ id: "f", role: "status", label: "Status", value: "Live", source }] })).map((s) => s.key)).toEqual(["facts", "links"]);
    expect(sections(page({ kind: "vendor", systems: [{ id: "system:a", title: "A" }] })).map((s) => s.title)).toEqual(["Systems"]);
  });
  it("the Technology tab opens a system's page in the same side panel", () => {
    const o = src("screens/Overview.svelte");
    expect(o).toMatch(/b\.key === "technology"\}<DataTable model=\{technologyTable\(ov\.technology\)\} canOpen=\{\(id\) => systemPage\(id\) !== null\}/);
    expect(o).toMatch(/pageForSystem\(v\.name, pageRows\)/);
  });
});

describe("the person page", () => {
  const rows = [row("person:dune-ash-linden", "Dune Ash", ["Dune Ash", "D. Ash"], "person"), row("person:dune-ash-sorrel", "Dune Ash", undefined, "person"), row("person:fir", "Fir Lane", undefined, "person")]
    .map((r, i) => ({ ...r, org: ["Linden", "Sorrel Partners", ""][i] }));
  it("opens by name AND organisation: two people of one name in two organisations are two pages", () => {
    expect(pageForPerson("Dune Ash", "Linden", rows)?.id).toBe("person:dune-ash-linden");
    expect(pageForPerson("D. Ash", "Linden", rows)?.id).toBe("person:dune-ash-linden");
    expect(pageForPerson("Dune Ash", "Sorrel Partners", rows)?.id).toBe("person:dune-ash-sorrel");
    expect(pageForPerson("Dune Ash", "", rows)).toBeNull();
    expect(pageForPerson("Fir Lane", "", rows)?.id).toBe("person:fir");
    expect(pageForPerson("Fir Lane", "Linden", rows)).toBeNull();
  });
  it("shows the calls attended and the People tab opens the panel", () => {
    expect(sections(page({ kind: "person", calls: [{ id: "c1", date: "6 May 2026", title: "Sync" }] })).map((s) => s.key)).toEqual(["calls"]);
    expect(src("components/overview/SubjectPage.svelte")).toMatch(/data-testid="page-calls"/);
    expect(src("screens/Overview.svelte")).toMatch(/b\.key === "people"\}<DataTable model=\{peopleTable\(ov\.people\)\} canOpen=\{\(id\) => personPage\(id\) !== null\}/);
  });
});
