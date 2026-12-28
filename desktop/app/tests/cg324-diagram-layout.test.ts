// cg324 — the diagram layout is a pure function: no two boxes overlap, every arrow is drawn, the same input gives the same drawing.
import { describe, expect, it } from "vitest";
import { layoutDiagram, overlaps, wrap } from "../src/lib/diagramLayout";
import type { Diagram } from "../src/lib/workspace";

const nodes = (n: number) => Array.from({ length: n }, (_, i) => ({ id: `n${i + 1}`, label: `Step number ${i + 1} of the process` }));
const flow = (n: number, extra: [string, string][] = []): Diagram => ({
  type: "flow",
  nodes: nodes(n),
  edges: [...Array.from({ length: n - 1 }, (_, i): [string, string] => [`n${i + 1}`, `n${i + 2}`]), ...extra].map(([from, to]) => ({ from, to })),
});
const swim: Diagram = {
  type: "swimlane",
  lanes: [{ id: "a", label: "Sales" }, { id: "b", label: "Finance" }, { id: "c", label: "IT" }],
  nodes: [
    { id: "n1", label: "Quote", lane: "a" }, { id: "n2", label: "Approve", lane: "b" }, { id: "n3", label: "Invoice", lane: "b" },
    { id: "n4", label: "Provision", lane: "c" }, { id: "n5", label: "Second step in sales", lane: "a" },
  ],
  edges: [{ from: "n1", to: "n2" }, { from: "n2", to: "n3" }, { from: "n3", to: "n4" }, { from: "n1", to: "n5" }],
};
const matrix: Diagram = {
  type: "matrix",
  x: { label: "Effort", low: "Low", high: "High" },
  y: { label: "Value", low: "Low", high: "High" },
  items: Array.from({ length: 30 }, (_, i) => ({ label: `Idea ${i + 1}`, x: (i % 3) / 2, y: 0.5 })),
};

describe("diagram layout", () => {
  it("no two boxes overlap, in all three kinds, at the caps", () => {
    for (const d of [flow(3), flow(40), swim, matrix, { type: "flow", nodes: nodes(12), edges: [] } as Diagram]) {
      const dr = layoutDiagram(d);
      expect(dr.boxes.length).toBe((d.nodes ?? d.items ?? []).length);
      expect(overlaps(dr.boxes), d.type).toEqual([]);
    }
  });
  it("draws every edge, cycles and self-joined included", () => {
    const d = flow(5, [["n5", "n1"], ["n3", "n3"]]);
    expect(layoutDiagram(d).arrows.length).toBe(d.edges!.length);
    expect(layoutDiagram(swim).arrows.length).toBe(swim.edges!.length);
  });
  it("is deterministic", () => {
    for (const d of [flow(9, [["n9", "n2"]]), swim, matrix]) expect(JSON.stringify(layoutDiagram(d))).toBe(JSON.stringify(layoutDiagram(JSON.parse(JSON.stringify(d)))));
  });
  it("reads left to right, in lanes, and as a square", () => {
    const f = layoutDiagram(flow(3));
    expect(f.boxes[0].x).toBeLessThan(f.boxes[1].x);
    expect(f.boxes[1].x).toBeLessThan(f.boxes[2].x);
    const s = layoutDiagram(swim);
    expect(s.lanes.length).toBe(3);
    const y = (id: string) => s.boxes.find((b) => b.id === id)!.y;
    expect(y("n1")).toBeLessThan(y("n2"));
    expect(y("n2")).toBeLessThan(y("n4"));
    const m = layoutDiagram(matrix);
    expect(m.square!.side).toBeGreaterThan(0);
  });
  it("every box lies inside the drawing", () => {
    for (const d of [flow(20), swim, matrix]) {
      const dr = layoutDiagram(d);
      for (const b of dr.boxes) {
        expect(b.x).toBeGreaterThanOrEqual(0);
        expect(b.y).toBeGreaterThanOrEqual(0);
        expect(b.x + b.w).toBeLessThanOrEqual(dr.width);
        expect(b.y + b.h).toBeLessThanOrEqual(dr.height);
      }
    }
  });
  it("breaks a long label into at most three lines", () => {
    expect(wrap("A very long label that goes on and on and on and on and on and on and on").length).toBeLessThanOrEqual(3);
  });
});

// cg331 — the size rule: a drawing is shown at scale 1 (its units are screen pixels), so the label sizes in the page are
// what people read; the matrix is a 440 square at most (for a normal count of boxes).
import { readFileSync } from "node:fs";
import { MATRIX_MIN } from "../src/lib/diagramLayout";
describe("cg331 diagram size rule", () => {
  const view = readFileSync(new URL("../src/components/overview/DiagramView.svelte", import.meta.url), "utf8");
  it("the matrix square is at most about 440 for a normal diagram", () => {
    expect(MATRIX_MIN).toBeLessThanOrEqual(440);
    expect(layoutDiagram(matrix).square!.side).toBeLessThanOrEqual(440);
  });
  it("the page draws the SVG at its own size (no shrinking to the column) and scrolls inside its card", () => {
    expect(view).toMatch(/<svg[^>]*width=\{d\.width\}[^>]*height=\{d\.height\}/);
    const css = view.slice(view.indexOf("<style>"));
    expect(css).not.toMatch(/svg\s*\{[^}]*max-width/);
    expect(css).toMatch(/\.sc\s*\{[^}]*overflow:\s*auto/);
  });
  it("every label size is 12 or 13 px", () => {
    const css = view.slice(view.indexOf("<style>"));
    const sizes = [...css.matchAll(/font-size:\s*(\d+)px/g)].map((m) => Number(m[1]));
    expect(sizes.length).toBeGreaterThan(4);
    for (const s of sizes) expect([12, 13]).toContain(s);
  });
  it("a wide flow is wider than a column, which is why it scrolls", () => {
    expect(layoutDiagram(flow(12)).width).toBeGreaterThan(900);
  });
});
