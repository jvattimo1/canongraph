// Layout modes beyond Force: Clusters (communities packed), Radial by type, Timeline. PURE — each
// takes plain node records and returns target positions; the canvas tweens to them. Coordinates are
// in graph space (sigma normalises to the viewport), sized so the result reads at "fit".

export interface ModeNode {
  id: string;
  type: string;
  degree: number;
  community?: number;
  /** when the memory first learned it — any sortable number (ms since epoch, or a document's rank
   * in learned order); equal values share a column */
  learned?: number | null;
}

export type Positions = Map<string, [number, number]>;

const GOLDEN = Math.PI * (3 - Math.sqrt(5));

/** Phyllotaxis disc: n points evenly filling radius ~ spacing·√n, most-connected at the centre. */
function disc(ids: string[], cx: number, cy: number, spacing: number, out: Positions) {
  ids.forEach((id, i) => {
    const r = spacing * Math.sqrt(i + 0.5);
    const a = i * GOLDEN;
    out.set(id, [cx + r * Math.cos(a), cy + r * Math.sin(a)]);
  });
}

const byDegree = (a: ModeNode, b: ModeNode) => b.degree - a.degree || a.id.localeCompare(b.id);

/** Communities as packed discs, biggest first, laid out on a shelf-packed spiral. */
export function clusterLayout(nodes: ModeNode[], spacing = 10): Positions {
  const out: Positions = new Map();
  const groups = new Map<number, ModeNode[]>();
  let lone = -1;
  for (const n of nodes) {
    const c = n.community ?? lone--;
    const k = groups.get(c) ?? [];
    k.push(n);
    groups.set(c, k);
  }
  // singletons (isolated nodes / no community) pooled into one "unclustered" disc
  const big = [...groups.values()].filter((g) => g.length > 1).sort((a, b) => b.length - a.length);
  const singles = [...groups.values()].filter((g) => g.length === 1).flat();
  if (singles.length) big.push(singles);
  const radius = (g: ModeNode[]) => spacing * Math.sqrt(g.length + 0.5) + spacing * 1.2;
  // place discs on an outward spiral, each far enough from those already placed
  const placed: { x: number; y: number; r: number }[] = [];
  big.forEach((g, gi) => {
    const r = radius(g);
    let x = 0;
    let y = 0;
    if (gi > 0) {
      for (let step = 0; step < 4000; step++) {
        const a = step * 0.35;
        const d = 2.2 * spacing * Math.sqrt(step + 1) * 1.6;
        x = Math.cos(a) * d;
        y = Math.sin(a) * d;
        if (placed.every((p) => Math.hypot(p.x - x, p.y - y) > p.r + r + spacing)) break;
      }
    }
    placed.push({ x, y, r });
    disc(g.sort(byDegree).map((n) => n.id), x, y, spacing, out);
  });
  return out;
}

/** One wedge per type around a centre; within a wedge, more connected = closer in. */
export function radialLayout(nodes: ModeNode[], spacing = 10): Positions {
  const out: Positions = new Map();
  const types = new Map<string, ModeNode[]>();
  for (const n of nodes) {
    const k = types.get(n.type) ?? [];
    k.push(n);
    types.set(n.type, k);
  }
  const order = [...types.entries()].sort((a, b) => b[1].length - a[1].length || a[0].localeCompare(b[0]));
  const total = nodes.length || 1;
  let start = -Math.PI / 2;
  const gap = order.length > 1 ? 0.06 : 0;
  for (const [, list] of order) {
    const span = Math.max(0.18, ((Math.PI * 2 - gap * order.length) * list.length) / total);
    list.sort(byDegree);
    // fill the wedge row by row: row k holds ~ proportional to its arc length
    let i = 0;
    for (let ring = 1; i < list.length; ring++) {
      const r = spacing * 2.2 * (ring + 1);
      const cap = Math.max(1, Math.floor((r * span) / (spacing * 1.35)));
      for (let j = 0; j < cap && i < list.length; j++, i++) {
        const a = start + span * ((j + 0.5) / cap);
        out.set(list[i].id, [Math.cos(a) * r, Math.sin(a) * r]);
      }
    }
    start += span + gap;
  }
  return out;
}

/** x = when it was learned (earliest citing document), y = spread by type in lanes. */
export function timelineLayout(nodes: ModeNode[], spacing = 10): Positions & { axis?: { t: number; x: number }[] } {
  const out = new Map() as Positions & { axis?: { t: number; x: number }[] };
  const known = nodes.filter((n) => typeof n.learned === "number");
  const times = [...new Set(known.map((n) => n.learned as number))].sort((a, b) => a - b);
  // equal-width columns per distinct moment keep a batch import readable; the axis carries the dates
  const colOf = new Map(times.map((t, i) => [t, i]));
  const cols = Math.max(1, times.length);
  const width = Math.max(cols - 1, 1) * spacing * 12;
  const types = [...new Set(nodes.map((n) => n.type))].sort();
  const colOfNode = (n: ModeNode) => (typeof n.learned === "number" ? colOf.get(n.learned)! : cols); // unknown → a trailing column
  // cells stack vertically (labels run to the right, so side-by-side would collide); a lane is as
  // tall as its fullest cell
  const cellCount = new Map<string, number>();
  for (const n of nodes) {
    const k = `${colOfNode(n)}:${types.indexOf(n.type)}`;
    cellCount.set(k, (cellCount.get(k) ?? 0) + 1);
  }
  const perRow = 3;
  const laneRows = types.map((_, lane) => Math.max(1, ...[...cellCount].filter(([k]) => k.endsWith(`:${lane}`)).map(([, c]) => Math.ceil(c / perRow))));
  const rowH = spacing * 1.7;
  const laneTop: number[] = [];
  let acc = 0;
  for (const r of laneRows) {
    laneTop.push(acc);
    acc += r * rowH + spacing * 2.5;
  }
  const perCell = new Map<string, number>();
  for (const n of [...nodes].sort(byDegree)) {
    const col = colOfNode(n);
    const lane = types.indexOf(n.type);
    const key = `${col}:${lane}`;
    const k = perCell.get(key) ?? 0;
    perCell.set(key, k + 1);
    const inCell = cellCount.get(key) ?? 1;
    const across = Math.min(perRow, inCell);
    const x = (cols > 1 ? (col / (cols - 1)) * width : 0) + ((k % across) - (across - 1) / 2) * spacing * 1.2 - width / 2;
    const y = laneTop[lane] + Math.floor(k / across) * rowH - acc / 2;
    out.set(n.id, [x, y]);
  }
  out.axis = times.map((t, i) => ({ t, x: (cols > 1 ? (i / (cols - 1)) * width : 0) - width / 2 }));
  return out;
}

/** PURE. Ease-in-out cubic. */
export function ease(t: number): number {
  return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
}
