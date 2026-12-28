// Read links: what Claude found reading two documents together, drawn between document nodes.
import { describe, expect, it } from "vitest";
import { edgeCard, edgeStyleKind, readFaded, readRel } from "../src/lib/graph/edges";
import { inspectTitle } from "../src/lib/graph/inspect";

describe("read links", () => {
  it("have their own style and never look like an extracted fact", () => {
    expect(edgeStyleKind({ kind: "read", rel: "depends_on" })).toBe("read");
    expect(edgeStyleKind({ kind: "read", rel: "depends_on", trust: "tentative" })).toBe("read");
  });

  it("say how the documents relate, in words", () => {
    expect(readRel("depends_on")).toBe("depends on");
    expect(readRel("conflict")).toBe("disagree");
    expect(readRel("same_event")).toBe("describe the same thing");
    expect(inspectTitle({ kind: "read", rel: "contradicts" })).toBe("Contradicts");
    expect(inspectTitle({ kind: "read", rel: "conflict" })).toBe("Disagree");
  });

  it("carry Claude's sentence on the hover card", () => {
    const c = edgeCard({ kind: "read", rel: "depends_on", statement: "The analysis builds on the schedule." }, "Analysis.docx", "Schedule.xlsx");
    expect(c.relation).toBe("depends on");
    expect(c.note).toBe("The analysis builds on the schedule.");
    expect(c.direction).toBe("Analysis.docx → Schedule.xlsx");
    const d = edgeCard({ kind: "read", rel: "conflict" }, "A.pdf", "B.pdf");
    expect(d.direction).toBe("A.pdf ↔ B.pdf");
    expect(d.note).toMatch(/Claude/);
  });

  it("fade what reading set aside, and nothing else", () => {
    expect(readFaded({ "noise (reading)": true })).toBe(true);
    expect(readFaded({ "same as (reading)": "Omega Mills" })).toBe(true);
    expect(readFaded({ "about (reading)": "The supplier." })).toBe(false);
    expect(readFaded(null)).toBe(false);
    expect(readRel("discusses")).toBe("discusses");
  });
});
