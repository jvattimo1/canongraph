// cg228 — closed groups (systems not in use, sites closed or planned), a comparison document set aside,
// the other names of one system and a person's older titles (invented names).
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { closedLine, setAsideLine, technologyTable, peopleTable, type Person, type System } from "../src/lib/overview";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
const source = { document: "d.xlsx", doc_id: "d1", where: "A1", quote: "q", char_start: null, char_end: null };

describe("cg228 page", () => {
  it("the closed lines say what they hold and that nothing is counted", () => {
    expect(closedLine("systems", 1)).toBe("1 system is not in use today: not counted");
    expect(closedLine("systems", 3)).toBe("3 systems are not in use today: not counted");
    expect(closedLine("sites", 2)).toBe("2 sites are closed or planned: not counted");
  });
  it("a comparison document has its own set-aside line", () => {
    const c = { name: "several companies", compares: true, documents: [{ doc_id: "a", name: "Peers.xlsx" }] };
    expect(setAsideLine(c, { name: "Larch Parking" })).toBe("1 document compares several companies, not only Larch Parking: not used on this page");
    expect(setAsideLine({ ...c, documents: [...c.documents, { doc_id: "b", name: "Study.pdf" }] }, null)).toBe("2 documents compare several companies: not used on this page");
  });
  it("cg242: published market research is set aside as about the market, not the company", () => {
    const c = { name: "the market", market: true, documents: [{ doc_id: "a", name: "Sector report.pdf" }] };
    expect(setAsideLine(c, { name: "Larch Parking" })).toBe("1 document is about the market, not Larch Parking: not used on this page");
    expect(setAsideLine({ ...c, documents: [...c.documents, { doc_id: "b", name: "Cost structure.xlsx" }] }, null)).toBe("2 documents are about the market, not the company: not used on this page");
  });
  it("one system shows the other names it is written as", () => {
    const s: System = { id: "s1", category: "finance", name: "Rowanix Ledger Suite", hosting: null, notes: "Rowanix", source, also_written: ["Rowanix Ledger"], sources: [source] };
    const t = technologyTable([s]);
    expect(JSON.stringify(t.rows[0].cells.notes)).toContain("also written Rowanix Ledger");
  });
  it("a person's older titles are shown beside the newest", () => {
    const p: Person = { id: "p0", name: "Mara Quist", role: "CIO", organisation: "Larch", appears: [], also_roles: ["Head of IT"] };
    expect(JSON.stringify(peopleTable([p]).rows[0].cells.role)).toContain("CIO (also: Head of IT)");
  });
  it("the page draws each closed group as a closed line under its table, with the way back for a comparison", () => {
    const ov = src("screens/Overview.svelte");
    expect(ov).toContain('<ClosedGroup kind="systems" items={ov.technology_closed} ');   // cg270: its rows open their page
    expect(ov).toContain('<ClosedGroup kind="sites" items={ov.location_more.closed} />');
    const c = src("components/overview/ClosedGroup.svelte");
    expect(c).toContain("<details");
    expect(c).not.toContain("{@html");
    expect(src("components/overview/SetAside.svelte")).toContain("Use it anyway");
  });
});
