// Focus + context, as pure functions over a plain adjacency map, so the rule "selecting a node lights
// it and its 1–2 hop neighbourhood" is testable without WebGL.

export type Adjacency = Map<string, Set<string>>;

export function buildAdjacency(edges: { from: string; to: string }[]): Adjacency {
  const adj: Adjacency = new Map();
  const add = (a: string, b: string) => {
    let s = adj.get(a);
    if (!s) adj.set(a, (s = new Set()));
    s.add(b);
  };
  for (const e of edges) {
    if (!e || e.from == null || e.to == null || e.from === e.to) continue;
    add(e.from, e.to);
    add(e.to, e.from);
  }
  return adj;
}

/** Breadth-first rings: id → hop distance (seeds are 0). Seeds absent from the graph are kept at 0
 * so a cited entity the snapshot does not contain is still "lit" (and can be fetched). */
export function neighborhood(adj: Adjacency, seeds: Iterable<string>, hops: number): Map<string, number> {
  const dist = new Map<string, number>();
  let frontier: string[] = [];
  for (const s of seeds) {
    if (!dist.has(s)) {
      dist.set(s, 0);
      frontier.push(s);
    }
  }
  for (let h = 1; h <= hops && frontier.length; h++) {
    const next: string[] = [];
    for (const id of frontier) {
      for (const n of adj.get(id) ?? []) {
        if (!dist.has(n)) {
          dist.set(n, h);
          next.push(n);
        }
      }
    }
    frontier = next;
  }
  return dist;
}

/** Edges whose both ends are lit — the ones the answer "draws". */
export function litEdges<E extends { from: string; to: string }>(edges: E[], lit: Map<string, number> | Set<string>): E[] {
  return edges.filter((e) => lit.has(e.from) && lit.has(e.to));
}

export function degreeMap(edges: { from: string; to: string }[]): Map<string, number> {
  const d = new Map<string, number>();
  for (const e of edges) {
    d.set(e.from, (d.get(e.from) ?? 0) + 1);
    d.set(e.to, (d.get(e.to) ?? 0) + 1);
  }
  return d;
}

/** Node size by degree: sqrt so hubs are visible without eclipsing their neighbours. */
export function nodeSize(degree: number, min = 3.2, k = 1.55, max = 16): number {
  return Math.min(max, min + k * Math.sqrt(Math.max(0, degree)));
}
