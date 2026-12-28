import { describe, expect, it } from "vitest";
import { buildAdjacency, degreeMap, litEdges, neighborhood, nodeSize } from "../src/lib/graph/focus";
import { convexHull } from "../src/lib/graph/hull";
import { coverage, deserialize, serialize } from "../src/lib/graph/layoutCache";
import { applyFilters } from "../src/lib/stores/graph.svelte";

// a — b — c — d, plus e — a
const edges = [
  { from: "a", to: "b" },
  { from: "b", to: "c" },
  { from: "c", to: "d" },
  { from: "e", to: "a" },
  { from: "a", to: "a" },
];

describe("focus neighbourhood", () => {
  const adj = buildAdjacency(edges);

  it("ignores self-loops and is undirected", () => {
    expect([...adj.get("a")!].sort()).toEqual(["b", "e"]);
    expect(adj.get("d")!.has("c")).toBe(true);
  });

  it("rings nodes by hop distance", () => {
    const n = neighborhood(adj, ["a"], 2);
    expect(Object.fromEntries(n)).toEqual({ a: 0, b: 1, e: 1, c: 2 });
  });

  it("zero hops lights only the seeds, and keeps seeds the graph lacks", () => {
    expect([...neighborhood(adj, ["a", "ghost"], 0).keys()]).toEqual(["a", "ghost"]);
  });

  it("keeps only edges with both ends lit", () => {
    const lit = neighborhood(adj, ["a"], 1);
    expect(litEdges(edges.slice(0, 4), lit)).toEqual([edges[0], edges[3]]);
  });

  it("sizes nodes by sqrt(degree), clamped", () => {
    expect(nodeSize(0)).toBeCloseTo(3.2);
    expect(nodeSize(4)).toBeGreaterThan(nodeSize(1));
    expect(nodeSize(10_000)).toBe(16);
    expect(degreeMap(edges.slice(0, 4)).get("a")).toBe(2);
  });
});

describe("filters", () => {
  const nodes = [
    { id: "a", type: "person", label: "A" },
    { id: "b", type: "document", label: "B" },
    { id: "z", type: "person", label: "Z" },
  ];
  const e = [{ from: "a", to: "b", rel: "mentions", kind: "mention" }];
  const deg = degreeMap(e);

  it("hides types, isolated nodes and low-degree nodes, and drops dangling edges", () => {
    expect(applyFilters(nodes, e, deg, { hiddenTypes: ["document"], hideIsolated: false, minDegree: 0 })).toEqual({ nodes: [nodes[0], nodes[2]], edges: [] });
    expect(applyFilters(nodes, e, deg, { hiddenTypes: [], hideIsolated: true, minDegree: 0 }).nodes.map((n) => n.id)).toEqual(["a", "b"]);
    expect(applyFilters(nodes, e, deg, { hiddenTypes: [], hideIsolated: false, minDegree: 1 }).edges).toEqual(e);
  });
});

describe("hulls and the layout cache", () => {
  it("computes a convex hull", () => {
    const h = convexHull([[0, 0], [2, 0], [1, 1], [2, 2], [0, 2], [1, 0.5]]);
    expect(h).toHaveLength(4);
  });

  it("round-trips positions and rejects garbage", () => {
    const pos = deserialize(serialize({ a: [1.234, -5.67], b: [NaN, 1] }));
    expect(pos).toEqual({ a: [1.2, -5.7] });
    expect(deserialize("{nope")).toEqual({});
    expect(coverage(pos, ["a", "b"])).toBe(0.5);
  });
});
