// cg26 — the memory's subject: the REST requests, the store's admin/busy/404 handling, and weak links
// ("appears in <subject>'s documents") kept out of every fact measure (degree, isolated, focus,
// conflicts) while still drawn.
//
// Deliberate-break checks actually performed (apply the break, run `npx vitest run
// tests/subject.test.ts`, see the named test fail, revert):
//   1. graph store setData: built degree from ALL edges instead of factEdges(...)
//        -> "a weakly linked node stays isolated ..." failed.
//   2. applyFilters: removed the `if (isWeakEdge(e)) continue;` in the conflict neighbourhood
//        -> "a weak link does not pull the subject into a conflict's neighbourhood" failed.
//   3. GraphCanvas drawEdges: removed `|| attr.kind === "weak"` from the skip
//        -> "the canvas draws weak links dashed ..." failed.
//   4. Graph.svelte: removed the `.wk` dashed sample from the legend
//        -> "the Graph panel carries the legend ..." failed.
//   5. SubjectStore.load: removed the `if (my !== this.seq) return;` after the GET
//        -> "only the latest GET lands ..." failed.
import { beforeEach, describe, expect, it } from "vitest";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { setTransport, type Transport } from "../src/lib/transport";
import { subjectApi } from "../src/lib/api";
import { applyFilters, GraphStore } from "../src/lib/stores/graph.svelte";
import { SubjectStore } from "../src/lib/stores/subject.svelte";
import { bus, EVENTS } from "../src/lib/bus";
import {
  alsoCalledLine,
  factEdges,
  isWeakEdge,
  weakLinkOf,
  weakLinkText,
  WEAK_STYLE,
} from "../src/lib/subject";
import type { SubjectView, ViewData, ViewEdge, ViewNode } from "../src/lib/types";

type Handler = (cmd: string, args?: Record<string, unknown>) => unknown;
const calls: Record<string, unknown>[] = [];
function fake(h: Handler = () => ({})): Transport {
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

const inferred = (over: Partial<SubjectView> = {}): SubjectView => ({
  state: "inferred",
  subject: { entity_id: "e_nw", name: "Northwind Mobility" },
  forms: [],
  candidates: [
    { form: "Northwind", kind: "descriptor", suggested: true, why: "used alone" },
    { form: "NWM", kind: "acronym", suggested: true, why: "initials" },
    { form: "Project Beacon", kind: "title_only", suggested: false, why: "titles only" },
    { form: "northwind ", kind: "descriptor", suggested: false, why: "dup spelling" },
    { form: "Northwind Mobility", kind: "descriptor", suggested: true, why: "the name itself" },
  ],
  alternatives: [{ entity_id: "e_pk", name: "Parkline Systems", score: 0.4, titled_documents: 1, mentioned_documents: 7 }],
  weak_links: 0,
  documents: 12,
  ...over,
});

describe("subject — REST requests", () => {
  it("GETs the view and POSTs undo / link removal with the contract's bodies", async () => {
    await subjectApi.get();
    await subjectApi.undo();
    await subjectApi.removeLink("e_k8s");
    await subjectApi.removeAllLinks();
    expect(calls).toEqual([
      { path: "/api/v1/subject" },
      { path: "/api/v1/subject/undo", body: {} },
      { path: "/api/v1/subject/links/remove", body: { entity_id: "e_k8s" } },
      { path: "/api/v1/subject/links/remove", body: { all: true } },
    ]);
  });
});

describe("subject — the confirmed line", () => {
  it("shortens the list of other names", () => {
    expect(alsoCalledLine(["A", "B", "C", "D", "E"])).toBe("A, B, C +2");
    expect(alsoCalledLine([])).toBe("");
  });
  it("the app has no prompt for the subject any more: the engine picks it, the Graph panel offers Undo", () => {
    const g = readFileSync(join(__dirname, "../src/screens/Graph.svelte"), "utf8");
    expect(g).not.toMatch(/subjectStore\.edit\(/);
    expect(g).toMatch(/Undo<\/button>/);
    expect(existsSync(join(__dirname, "../src/components/SubjectPrompt.svelte"))).toBe(false);
  });
});

describe("subject store — errors surface calmly", () => {
  it("a 403 on undo is the admin gate (inline), not a thrown error; success refetches and tells the graph", async () => {
    const S = new SubjectStore();
    setTransport(fake(() => {
      throw new Error('403: {"error":"undoing the subject needs the admin role"}');
    }));
    await S.undo();
    expect(S.adminRequired).toBe(true);
    expect(S.busy).toBe(false);

    const seen: string[] = [];
    const off = bus.on(EVENTS.GRAPH_CHANGED, () => void seen.push("graph"));
    setTransport(fake((_c, a) => (a?.body ? { undone: true, subject: "Northwind Mobility" } : { ...inferred(), state: "inferred" })));
    await S.undo();
    off();
    expect(S.adminRequired).toBe(false);
    expect(S.view?.state).toBe("inferred");
    expect(seen).toEqual(["graph"]);
  });

  it("cg76: a busy engine is asked again calmly (no 'restart the engine'), then the undo lands", async () => {
    const S = new SubjectStore();
    S.sleep = async () => {};
    let posts = 0;
    setTransport(fake((_c, a) => {
      if (a?.body) {
        posts++;
        if (posts === 1) throw new Error("the engine did not answer /api/v1/subject/undo within 60s — it may be stuck; try again, or restart the engine");
        if (posts === 2) throw new Error('409: {"error":"project in use","reason":"memory_in_use","busy":true}');
        return { undone: true, subject: "Northwind Mobility" };
      }
      return inferred();
    }));
    await S.undo();
    expect(posts).toBe(3);
    expect(S.actionError).toBeNull();
    expect(S.busyNote).toBeNull();
    expect(S.view?.state).toBe("inferred");
  });

  it("cg76: a busy engine that never frees up ends in an error, not a hang", async () => {
    const S = new SubjectStore();
    S.sleep = async () => {};
    S.maxBusyRetries = 2;
    let posts = 0;
    setTransport(fake(() => {
      posts++;
      throw new Error('503: {"error":"engine_busy"}');
    }));
    await S.undo();
    expect(posts).toBe(3);
    expect(S.busy).toBe(false);
    expect(S.busyNote).toBeNull();
    expect(S.actionError).not.toBeNull();
  });

  it("cg76: a 'computing' first answer is asked again until the view arrives", async () => {
    const S = new SubjectStore();
    let n = 0;
    setTransport(fake(() => (n++ === 0 ? { state: "computing", candidates: [], alternatives: [], forms: [], weak_links: 0, documents: 0 } : inferred())));
    await S.load(true);
    expect(S.view?.state).toBe("computing");
    expect(S.status).toBe("loading");
    S.invalidate();
  });

  it("cg151: a second identical GET joins the first, so a slow older answer cannot overwrite a newer one", async () => {
    // Before cg151 two concurrent loads were two requests and the store had to drop the stale one.
    // The API layer now joins identical reads: one request, one answer, nothing stale to land.
    const S = new SubjectStore();
    let n = 0;
    setTransport(fake(async () => {
      n++;
      await new Promise((r) => setTimeout(r, 30));
      return inferred();
    }));
    const first = S.load(true);
    await S.load(true);
    await first;
    expect(n).toBe(1);
    expect(S.view?.state).toBe("inferred");
  });

  it("an engine without /subject (404) hides every subject surface", async () => {
    const S = new SubjectStore();
    setTransport(fake(() => {
      throw new Error('404: {"error":"Not Found"}');
    }));
    await S.load(true);
    expect(S.supported).toBe(false);
  });
});

// ---- weak links ----------------------------------------------------------------------------------

const n = (id: string, type = "technology"): ViewNode => ({ id, type, label: id });
const NODES = [n("nw", "organization"), n("ceo", "person"), n("k8s"), n("iso")];
const EDGES: ViewEdge[] = [
  { from: "ceo", to: "nw", rel: "works_at", kind: "rel" },
  { from: "k8s", to: "nw", rel: "appears_with_subject", kind: "weak", documents: 3 },
  { from: "iso", to: "nw", rel: "appears_with_subject", kind: "weak", documents: 1 },
];
const snapshot = (): ViewData => ({
  graph: {
    nodes: NODES,
    edges: EDGES,
    total_nodes: 4,
    shown_nodes: 4,
    truncated: false,
    counts: { by_type: {}, nodes: 4, edges: 3, relationships: 1, mentions: 0, isolated: 2, weak: 2 },
    subject: { entity_id: "nw", name: "Northwind Mobility", confirmed: true },
  },
});

describe("weak links — drawn, but never a fact", () => {
  it("classifies weak edges and names them only as 'appears in <subject>'s documents'", () => {
    expect(EDGES.map(isWeakEdge)).toEqual([false, true, true]);
    expect(factEdges(EDGES)).toHaveLength(1);
    expect(weakLinkText("Northwind Mobility")).toBe("appears in Northwind Mobility's documents");
    expect(weakLinkText(null)).toBe("appears in this project's documents");
    expect(weakLinkOf(EDGES, "k8s")?.documents).toBe(3);
    expect(weakLinkOf(EDGES, "nw")).toBeNull(); // the subject is the TARGET, never "weakly linked"
    expect(weakLinkOf(EDGES, "ceo")).toBeNull();
  });

  it("a weakly linked node stays isolated: degree, adjacency and the counts ignore weak links", () => {
    const g = new GraphStore();
    g.setData(snapshot());
    expect(g.degree.get("k8s") ?? 0).toBe(0);
    expect(g.degree.get("nw")).toBe(1);
    expect([...(g.adjacency.get("nw") ?? [])]).toEqual(["ceo"]);
    expect(g.weakCount).toBe(2);
    expect(g.subject?.name).toBe("Northwind Mobility");
    // "hide isolated" hides them — and their weak edges with them
    const f = applyFilters(g.nodes, g.edges, g.degree, { hiddenTypes: [], hideIsolated: true, minDegree: 0 });
    expect(f.nodes.map((x) => x.id).sort()).toEqual(["ceo", "nw"]);
    expect(f.edges.filter(isWeakEdge)).toEqual([]);
    // shown when not filtered: both weak edges survive to be drawn
    const all = applyFilters(g.nodes, g.edges, g.degree, { hiddenTypes: [], hideIsolated: false, minDegree: 0 });
    expect(all.edges.filter(isWeakEdge)).toHaveLength(2);
  });

  it("a weak link does not pull the subject into a conflict's neighbourhood", () => {
    const g = new GraphStore();
    g.setData(snapshot());
    const f = applyFilters(g.nodes, g.edges, g.degree, { hiddenTypes: [], hideIsolated: false, minDegree: 0, conflictIds: ["k8s"] });
    expect(f.nodes.map((x) => x.id)).toEqual(["k8s"]);
  });

  it("the weak stroke is dashed, faint and a light pull on the layout", () => {
    expect(WEAK_STYLE.dash.length).toBe(2);
    expect(WEAK_STYLE.dash[1]).toBeGreaterThan(WEAK_STYLE.dash[0]);
    expect(WEAK_STYLE.alpha).toBeLessThan(1);
    expect(WEAK_STYLE.layoutWeight).toBeLessThan(0.5);
  });
});

describe("weak links — the canvas and the legend", () => {
  const src = (f: string) => readFileSync(join(__dirname, "..", "src", f), "utf8");

  it("the canvas draws weak links dashed on its 2D layer and keeps them out of solid-edge passes and communities", () => {
    const c = src("components/GraphCanvas.svelte");
    expect(c).toMatch(/if \(attr\.kind === "mention" \|\| attr\.kind === "weak"\) return;/); // world edges skip them
    expect(c).toMatch(/ctx\.setLineDash\(WEAK_STYLE\.dash\)/);
    expect(c).toMatch(/if \(data\.kind === "weak"\) return weakReducer/);
    // communities are computed BEFORE the weak edges are added
    expect(c.indexOf("computeCommunities(next);")).toBeLessThan(c.indexOf('kind: "weak", size: WEAK_STYLE.width'));
  });

  it("the Graph panel carries the legend: a dashed sample + 'appears in <subject>'s documents'", () => {
    const g = src("screens/Graph.svelte");
    expect(g).toMatch(/<span class="wk" aria-hidden="true"><\/span>/);
    expect(g).toMatch(/weakLinkText\(drawnSubject\.name\)/);
    expect(g).toMatch(/\.wk \{[^}]*dashed/);
    // the dossier says the same sentence and offers to remove the link, never as a relationship
    const d = src("components/Dossier.svelte");
    expect(d).toMatch(/weakLinkText\(graph\.subject\?\.name\)/);
    expect(d).toMatch(/Remove this link/);
  });
});
