// W1 + W2 — documents drawn by default with a density cap, and the link inspector.
//
// Deliberate-break checks, 1 and 2 performed (apply, run `npx vitest run tests/w12-graph-inspector.test.ts`, see the
// named test fail, revert):
//   1. GraphStore filters default: put "document" back in hiddenTypes
//        → "documents are drawn by default" failed.
//   2. GraphStore.openEdge: dropped the stale-answer key check
//        → "an answer for a link the person has left is ignored" failed.
//   3. GraphCanvas.edgeAt: restored `if (attr.kind === "mention") return;`
//        → "the canvas can pick a document link …" failed.
import { beforeEach, describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { setTransport, type Transport } from "../src/lib/transport";
import { GraphStore } from "../src/lib/stores/graph.svelte";
import { basisLine, cellLine, conflictLine, edgeKey, inspectTitle, supportLine, trustLine, whoLine } from "../src/lib/graph/inspect";
import type { EdgeInspect } from "../src/lib/types";

const calls: string[] = [];
function fake(h: (path: string) => unknown): Transport {
  return {
    kind: "mock",
    async invoke<T>(_cmd: string, args?: Record<string, unknown>) {
      calls.push(String(args?.path));
      return (await h(String(args?.path))) as T;
    },
    listen() {},
    onDragDrop() {},
  };
}
const src = (rel: string) => readFileSync(join(__dirname, "..", "src", rel), "utf8");

const answer = (over: Partial<EdgeInspect> = {}): EdgeInspect => ({
  kind: "rel", rel: "works_at", supports: 1, truncated: false, trust: "confirmed",
  from: { id: "p", type: "person", name: "Dana Reyes" }, to: { id: "o", type: "organization", name: "Harbor Analytics" },
  conflicts: { open: 0, items: [] },
  sources: [{ doc_id: "x.md", document: "x.md", quote: "Dana Reyes is the CFO", added_by: { kind: "person", label: "You" }, added_at: "2026-10-18T17:26:01+00:00", trust: "confirmed" }],
  ...over,
});

beforeEach(() => {
  calls.length = 0;
});

describe("W1 — documents in the graph", () => {
  it("documents are drawn by default and the toggle moves them in and out of the server query", () => {
    const g = new GraphStore();
    expect(g.showDocuments).toBe(true);
    expect(g.filters.hiddenTypes).toEqual([]);
    g.setShowDocuments(false);
    expect(g.showDocuments).toBe(false);
    expect(g.filters.hiddenTypes).toEqual(["document"]);
    g.setShowDocuments(true);
    expect(g.filters.hiddenTypes).toEqual([]);
  });

  it("the graph screen has the toggle and says how many weak links the cap folded", () => {
    const s = src("screens/Graph.svelte");
    expect(s).toContain('data-testid="show-documents"');
    expect(s).toContain("graph.setShowDocuments");
    expect(s).toContain("clustered");
    expect(src("lib/types.ts")).toContain("more_docs");
  });

  it("the canvas can pick a document link (not only relations) and opens the inspector on a click", () => {
    const c = src("components/GraphCanvas.svelte");
    expect(c).not.toMatch(/attr\.kind === "mention"\) return;\s*\n\s*const da/);
    expect(c).toContain("inspectHovered()");
    expect(c).toContain("store.openEdge(");
  });
});

describe("W2 — the link inspector", () => {
  it("asks the engine for exactly the clicked link", async () => {
    setTransport(fake(() => answer()));
    const g = new GraphStore();
    await g.openEdge({ kind: "rel", from: "p", to: "o", rel: "works_at" });
    expect(calls).toEqual(["/api/v1/graph/edge?kind=rel&from=p&to=o&rel=works_at"]);
    expect(g.inspector?.status).toBe("loaded");
    expect(g.inspector?.data?.sources[0].quote).toContain("CFO");
    g.closeEdge();
    expect(g.inspector).toBeNull();
  });

  it("an answer for a link the person has left is ignored", async () => {
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    setTransport({
      kind: "mock",
      async invoke<T>(_c: string, args?: Record<string, unknown>) {
        if (String(args?.path).includes("from=a")) {
          await gate;
          return answer({ rel: "stale" }) as T;
        }
        return answer({ rel: "fresh" }) as T;
      },
      listen() {},
      onDragDrop() {},
    });
    const g = new GraphStore();
    const first = g.openEdge({ kind: "rel", from: "a", to: "b", rel: "r" });
    await g.openEdge({ kind: "rel", from: "c", to: "d", rel: "r" });
    release();
    await first;
    expect(g.inspector?.data?.rel).toBe("fresh");
  });

  it("a failure is said, never shown as an empty source", async () => {
    setTransport(fake(() => { throw new Error("404: no source"); }));
    const g = new GraphStore();
    await g.openEdge({ kind: "rel", from: "a", to: "b", rel: "r" });
    expect(g.inspector?.status).toBe("error");
    expect(g.inspector?.data).toBeNull();
    expect(g.inspector?.error).toContain("no source");
  });

  it("the words: title, who, cell, trust, conflicts, support", () => {
    expect(inspectTitle({ kind: "rel", rel: "works_at" })).toBe("works at");
    expect(inspectTitle({ kind: "mention", rel: "mentions" })).toBe("Mentions");
    expect(inspectTitle({ kind: "supersedes", rel: "supersedes" })).toBe("Replaces");
    expect(whoLine({ added_by: { kind: "person", label: "You" }, added_at: "2026-10-18T10:00:00+00:00" })).toBe("Confirmed by you · 18 Oct 2026");
    expect(whoLine({ added_by: { kind: "extraction", label: "x" }, added_at: null })).toBe("Read by the extractor");
    expect(whoLine({ added_by: { kind: "claude", label: "Claude (linking)" }, added_at: null })).toBe("Added by Claude");
    expect(cellLine({ sheet: "Scorecard", row: 11, col: "A", address: "Scorecard!A11" })).toBe("Sheet Scorecard · row 11 · column A");
    expect(cellLine(undefined)).toBe("");
    expect(trustLine("tentative")).toContain("Tentative");
    expect(trustLine(null)).toBe("No acceptance recorded for this link");
    expect(conflictLine({ open: 0, items: [] })).toBe("No open conflict");
    expect(conflictLine({ open: 2, items: [{ id: "c", entity: "e", measure: "revenue", verdict: "conflict" }] })).toBe("2 open conflicts · revenue");
    expect(supportLine({ kind: "mention", supports: 31, truncated: true, sources: new Array(8) as never })).toBe("Showing 8 of 31 passages");
    expect(supportLine({ kind: "rel", supports: 1, truncated: false, sources: [] })).toBe("1 source");
    expect(basisLine({ basis: "linked", reason: "" })).toBe("found as “linked”");
    expect(edgeKey({ kind: "rel", from: "a", to: "b", rel: "r" })).not.toBe(edgeKey({ kind: "rel", from: "b", to: "a", rel: "r" }));
  });

  it("the panel renders engine text as text, never markup; the dossier's relations open it", () => {
    const p = src("components/EdgeInspector.svelte");
    expect(p).not.toContain("{@html");
    expect(p).toContain('data-testid="inspector-conflicts"');
    expect(src("components/Dossier.svelte")).toContain("graph.openEdge(");
    expect(src("screens/Graph.svelte")).toContain("<EdgeInspector");
  });
});
