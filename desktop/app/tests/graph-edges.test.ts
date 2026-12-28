// CG 2.7 — edges: the style class each edge is drawn in (normal / tentative / ended = history / weak),
// the hover card's words per kind, the hit-testing math, the weak-link removal a card sends, and the
// HUD's current-vs-ended relation counts.
//
// Deliberate-break checks actually performed (apply the break, run `npx vitest run
// tests/graph-edges.test.ts`, see the named test fail, revert):
//   1. edgeStyleKind: moved the `if (e.ended)` test below the tentative one
//        → "an ended edge is HISTORY, never the normal or tentative style" failed.
//   2. GraphCanvas edgeReducer: dropped `style === "ended"` from the 2D-layer hide
//        → "the canvas draws ended edges on the 2D layer …" failed.
//   3. pickEdge: removed the end-node exclusion (`s.ra` / `s.rb`)
//        → "a point on an end node belongs to the node, not the edge" failed.
//   4. weakRemoveTarget: returned `e.to` (the subject)
//        → "Remove link names the linked node, never the subject" failed.
import { beforeEach, describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { setTransport, type Transport } from "../src/lib/transport";
import {
  dashFor,
  distToSegment,
  edgeCard,
  edgeStyleKind,
  endCap,
  endedLine,
  endedText,
  ENDED_STYLE,
  SUPERSEDES_STYLE,
  humanRel,
  pickEdge,
  segVisible,
  sourceLine,
  TENTATIVE_STYLE,
  weakRemoveTarget,
} from "../src/lib/graph/edges";
import { WEAK_STYLE } from "../src/lib/subject";
import { relationCounts } from "../src/lib/stores/graph.svelte";
import { SubjectStore } from "../src/lib/stores/subject.svelte";

const calls: Record<string, unknown>[] = [];
function fake(h: (cmd: string, args?: Record<string, unknown>) => unknown = () => ({})): Transport {
  return {
    kind: "mock",
    async invoke<T>(cmd: string, args?: Record<string, unknown>) {
      calls.push(args ?? {});
      return (await h(cmd, args)) as T;
    },
    listen() {},
    onDragDrop() {},
  };
}
beforeEach(() => {
  calls.length = 0;
  setTransport(fake());
});

const src = (f: string) => readFileSync(join(__dirname, "..", "src", f), "utf8");

describe("edge styles", () => {
  it("an ended edge is HISTORY, never the normal or tentative style", () => {
    expect(edgeStyleKind({ kind: "rel", trust: "auto" })).toBe("normal");
    expect(edgeStyleKind({ kind: "rel", trust: "tentative" })).toBe("tentative");
    expect(edgeStyleKind({ kind: "rel", trust: "confirmed", ended: { text: "former" } })).toBe("ended");
    // a tentative fact that is also stated as over is history first
    expect(edgeStyleKind({ kind: "rel", trust: "tentative", ended: { text: "until 2023", until: "2023" } })).toBe("ended");
    expect(edgeStyleKind({ kind: "weak" })).toBe("weak");
    expect(edgeStyleKind({ kind: "weak", ended: { text: "former" } })).toBe("weak");
    expect(edgeStyleKind({ kind: "mention" })).toBe("mention");
  });

  it("the four drawn styles are visibly distinct: solid, even dash, dash-dot with an end bar, sparse dots", () => {
    const ended = dashFor("ended", WEAK_STYLE.dash);
    const tent = dashFor("tentative", WEAK_STYLE.dash);
    const weak = dashFor("weak", WEAK_STYLE.dash);
    expect(dashFor("normal", WEAK_STYLE.dash)).toBeNull();
    expect(ended).not.toBeNull();
    expect(ended).not.toEqual(tent);
    expect(ended).not.toEqual(weak);
    expect(tent).toEqual(TENTATIVE_STYLE.dash);
    expect(weak).toEqual(WEAK_STYLE.dash);
    expect(ENDED_STYLE.dash.length).toBe(4); // dash-dot
    expect(ENDED_STYLE.mute).toBeGreaterThan(0.3); // muted toward the canvas
  });

  it("the ended cap is a short bar across the line, just outside the target node", () => {
    const cap = endCap({ x: 0, y: 0 }, { x: 100, y: 0 }, 6)!;
    const back = 100 - 6 - ENDED_STYLE.capGap;
    expect(cap[0].x).toBeCloseTo(back);
    expect(cap[1].x).toBeCloseTo(back);
    expect(Math.abs(cap[0].y - cap[1].y)).toBeCloseTo(ENDED_STYLE.capHalf * 2);
    expect(endCap({ x: 0, y: 0 }, { x: 8, y: 0 }, 6)).toBeNull(); // too short to carry one
  });

  it("the canvas draws ended edges on the 2D layer with their own dash and cap, never as a plain WebGL line", () => {
    const c = src("components/GraphCanvas.svelte");
    expect(c).toMatch(/if \(\(style === "tentative" \|\| style === "ended" \|\| style === "supersedes"\) && dashEdges\(\)\) res\.hidden = true;/);
    expect(c).toMatch(/ctx\.setLineDash\(ENDED_STYLE\.dash\)/);
    expect(c).toMatch(/endCap\(ps, pt,/);
    // the tentative pass skips ended edges (history is not drawn twice, nor as tentative)
    expect(c).toMatch(/if \(\(style !== "tentative" && style !== "supersedes"\) \|\| gradientEdges\(\)\) return;/);
    // the world gradient pass leaves them to the history layer
    expect(c).toMatch(/if \(attr\.ended && dashEdges\(\)\) return;/);
  });

  it("the Graph panel's legend carries 'ended — history' with the same dash-dot + bar sample", () => {
    const g = src("screens/Graph.svelte");
    expect(g).toMatch(/<span>ended — history<\/span>/);
    expect(g).toMatch(/\.en::after \{/);
  });
});

describe("edge wording", () => {
  it("humanises relations, ended states and source lines", () => {
    expect(humanRel("works_at")).toBe("works at");
    expect(humanRel("rel:customer_of")).toBe("customer of");
    expect(endedText({ text: "former" })).toBe("former");
    expect(endedText({ text: "until 2023", until: "2023" })).toBe("until 2023");
    expect(endedText({ text: "left", until: "2023" })).toBe("left · 2023");
    expect(endedLine({ text: "until 2023", until: "2023", as_of: "Mar 2026" })).toBe("until 2023 · as of Mar 2026");
    expect(endedLine(null)).toBe("");
    expect(sourceLine("Mar 2026", 2)).toBe("as of Mar 2026 · 2 sources");
    expect(sourceLine(null, 1)).toBe("1 source");
    expect(sourceLine(null, 0)).toBe("");
  });

  it("the hover card says what each edge kind is", () => {
    const normal = edgeCard({ kind: "rel", rel: "works_at", trust: "confirmed", as_of: "May 2026", source_count: 2 }, "Omar Lindqvist", "Globex");
    expect(normal).toMatchObject({ style: "normal", relation: "works at", direction: "Omar Lindqvist → Globex", trust: "confirmed", ended: "", sources: "as of May 2026 · 2 sources", note: "", removable: false });

    const tent = edgeCard({ kind: "rel", rel: "customer_of", trust: "tentative", as_of: "Mar 2026", source_count: 1 }, "A", "B");
    expect(tent).toMatchObject({ style: "tentative", trust: "tentative", sources: "as of Mar 2026 · 1 source", removable: false });

    const ended = edgeCard({ kind: "rel", rel: "works_at", trust: "agent", ended: { text: "former", as_of: "Mar 2026" }, as_of: "Mar 2026", source_count: 1 }, "Dana Reyes", "Harbor Analytics");
    expect(ended).toMatchObject({ style: "ended", relation: "works at", direction: "Dana Reyes → Harbor Analytics", trust: "agent", ended: "former · as of Mar 2026" });
    expect(ended.note).toMatch(/history/);

    const weak = edgeCard({ kind: "weak", rel: "appears_in_documents_of", as_of: "Feb 2026", documents: 3 }, "Oceanfeed AIS", "Tern Ocean Analytics", "Tern Ocean Analytics");
    expect(weak.style).toBe("weak");
    expect(weak.relation).toBe("appears in Tern Ocean Analytics's documents");
    expect(weak.note).toMatch(/not a fact/);
    expect(weak.trust).toBeNull(); // never presented as an accepted fact
    expect(weak.sources).toBe("as of Feb 2026 · 3 documents");
    expect(weak.removable).toBe(true);
    // an unknown trust string is not shown as a badge
    expect(edgeCard({ kind: "rel", rel: "x", trust: "proposed" }, "a", "b").trust).toBeNull();
  });

  it("names stay plain text (the card renders text nodes, never markup)", () => {
    const c = edgeCard({ kind: "rel", rel: "owns" }, "<img src=x onerror=alert(1)>", "B");
    expect(c.direction).toBe("<img src=x onerror=alert(1)> → B");
    const g = src("components/GraphCanvas.svelte");
    expect(g).not.toMatch(/\{@html/);
    expect(g).not.toMatch(/innerHTML/);
  });
});

describe("edge hit-testing", () => {
  it("measures the distance to a segment, clamped at its ends", () => {
    expect(distToSegment({ x: 5, y: 3 }, { x: 0, y: 0 }, { x: 10, y: 0 })).toBeCloseTo(3);
    expect(distToSegment({ x: -4, y: 3 }, { x: 0, y: 0 }, { x: 10, y: 0 })).toBeCloseTo(5);
    expect(distToSegment({ x: 13, y: 4 }, { x: 0, y: 0 }, { x: 10, y: 0 })).toBeCloseTo(5);
    expect(distToSegment({ x: 1, y: 1 }, { x: 0, y: 0 }, { x: 0, y: 0 })).toBeCloseTo(Math.SQRT2);
  });

  it("picks the nearest edge within the tolerance, and nothing outside it", () => {
    const segs = [
      { id: "h", a: { x: 0, y: 0 }, b: { x: 100, y: 0 } },
      { id: "d", a: { x: 0, y: 10 }, b: { x: 100, y: 10 } },
    ];
    expect(pickEdge({ x: 50, y: 2 }, segs, 5)).toBe("h");
    expect(pickEdge({ x: 50, y: 7 }, segs, 5)).toBe("d");
    expect(pickEdge({ x: 50, y: 30 }, segs, 5)).toBeNull();
    expect(pickEdge({ x: 150, y: 0 }, segs, 5)).toBeNull(); // bbox reject past the end
  });

  it("a point on an end node belongs to the node, not the edge", () => {
    const segs = [{ id: "e", a: { x: 0, y: 0 }, b: { x: 100, y: 0 }, ra: 8, rb: 8 }];
    expect(pickEdge({ x: 3, y: 1 }, segs, 5)).toBeNull();
    expect(pickEdge({ x: 97, y: 0 }, segs, 5)).toBeNull();
    expect(pickEdge({ x: 50, y: 1 }, segs, 5)).toBe("e");
  });

  it("only visible segments are tested", () => {
    expect(segVisible({ x: -50, y: 10 }, { x: -20, y: 40 }, 800, 600)).toBe(false);
    expect(segVisible({ x: -50, y: 10 }, { x: 20, y: 40 }, 800, 600)).toBe(true);
    expect(segVisible({ x: 900, y: 10 }, { x: 1000, y: 40 }, 800, 600)).toBe(false);
  });

  it("the canvas hit-tests once per animation frame, not during a drag, and node hover wins", () => {
    const c = src("components/GraphCanvas.svelte");
    expect(c).toMatch(/if \(!hitRaf\) hitRaf = requestAnimationFrame\(runHit\);/);
    expect(c).toMatch(/if \(ev\.buttons\) \{/);
    expect(c).toMatch(/if \(hoveredNode\) return hideEdgeCard\(\);/);
    // the card stays while the pointer is on it
    expect(c).toMatch(/onmouseenter=\{\(\) => \{\s*overCard = true;/);
  });
});

describe("removing a weak link from its card", () => {
  it("Remove link names the linked node, never the subject", () => {
    expect(weakRemoveTarget({ kind: "weak", from: "e_k8s", to: "e_subject" })).toBe("e_k8s");
    expect(weakRemoveTarget({ kind: "rel", from: "a", to: "b" })).toBeNull();
  });

  it("posts {entity_id} to the links route (sticky on the engine's side)", async () => {
    setTransport(fake(() => ({ removed: 1 })));
    const S = new SubjectStore();
    const ok = await S.removeLink(weakRemoveTarget({ kind: "weak", from: "e_k8s", to: "e_subject" })!, "Kubernetes");
    expect(ok).toBe(true);
    expect(calls[0]).toEqual({ path: "/api/v1/subject/links/remove", body: { entity_id: "e_k8s" } });
  });
});

describe("relation counts", () => {
  it("the HUD counts current relations; ended ones apart", () => {
    expect(relationCounts({ relationships: 10, ended: 3 })).toEqual({ current: 7, ended: 3 });
    expect(relationCounts({ relationships: 10 })).toEqual({ current: 10, ended: 0 }); // an older engine
    expect(relationCounts(null)).toBeNull();
    const g = src("screens/Graph.svelte");
    expect(g).toMatch(/<span class="num">\{RC\.current\.toLocaleString\(\)\}<\/span> relations/);
  });
});

describe("a version edge (A6)", () => {
  it("a supersedes edge is its own style, not a trusted relationship, whatever else it carries", () => {
    expect(edgeStyleKind({ kind: "supersedes" })).toBe("supersedes");
    expect(edgeStyleKind({ kind: "supersedes", trust: "tentative" })).toBe("supersedes");
    expect(edgeStyleKind({ kind: "supersedes", ended: { text: "former" } })).toBe("supersedes");
    expect(edgeStyleKind({ kind: "rel", rel: "supersedes" })).toBe("normal");
  });

  it("it draws dashed and muted, apart from tentative, ended and weak", () => {
    const d = dashFor("supersedes", [1, 6]);
    expect(d).not.toBeNull();
    expect(d).not.toEqual(dashFor("tentative", [1, 6]));
    expect(d).not.toEqual(dashFor("ended", [1, 6]));
    expect(d).not.toEqual([1, 6]);
    expect(SUPERSEDES_STYLE.mute).toBeGreaterThan(0);
  });

  it("the hover card says a newer version replaces an older one, not a fact", () => {
    const c = edgeCard({ kind: "supersedes" }, "Plan v2", "Plan v1");
    expect(c.style).toBe("supersedes");
    expect(c.relation).toBe("replaces");
    expect(c.direction).toBe("Plan v2 → Plan v1");
    expect(c.trust).toBeNull();
    expect(c.note).toMatch(/version/i);
  });

  it("the canvas draws version edges on the 2D layer, in their own style", () => {
    const s = src("components/GraphCanvas.svelte");
    expect(s).toContain("SUPERSEDES_STYLE");
    expect(s).toMatch(/style === "supersedes"/);
    expect(s).toMatch(/style !== "tentative" && style !== "supersedes"/);
    expect(s).toMatch(/setLineDash\(style === "supersedes" \? SUPERSEDES_STYLE\.dash/);
  });
});
