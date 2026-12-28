// cg324 — where the boxes of a diagram go. PURE and deterministic: the same diagram always gives the same
// drawing; no box overlaps another; every arrow has a path. The page draws the result as SVG (no outside
// library, nothing fetched). Tested in tests/cg324-diagram-layout.test.ts.
//
//   flow      layered left to right: a box sits one layer after the boxes that point at it; a cycle's back arrow
//             is drawn underneath, so a cycle is allowed and still readable
//   swimlane  the same columns, one row per lane; two boxes of one lane never share a column
//   matrix    a square: x across, y up; boxes are pushed apart (never off the square) so none overlaps

import type { DEdge, Diagram, DItem, DNode } from "./workspace";

export interface Box {
  id: string;
  label: string;
  lines: string[];
  x: number;
  y: number;
  w: number;
  h: number;
  /** index in the diagram (the box that cites a source is the one that opens it) */
  at: number;
}
export interface Arrow {
  from: string;
  to: string;
  label?: string;
  /** SVG path data */
  d: string;
  /** where the label sits */
  lx: number;
  ly: number;
  back: boolean;
}
export interface LaneBand {
  id: string;
  label: string;
  y: number;
  h: number;
}
export interface Drawing {
  type: Diagram["type"];
  width: number;
  height: number;
  boxes: Box[];
  arrows: Arrow[];
  lanes: LaneBand[];
  /** the matrix's square, when it is one */
  square?: { x: number; y: number; side: number };
}

export const BOX_H = 44;
const GAP_X = 72;
const GAP_Y = 28;
const PAD = 24;
const LANE_LABEL_W = 120;
const LANE_H = 92;
const ITEM_H = 26;
export const MATRIX_MIN = 440;

/** PURE. A label broken into at most three lines of about 22 characters; the last is cut with an ellipsis. */
export function wrap(label: string, per = 22, max = 3): string[] {
  const words = String(label || "").split(/\s+/).filter(Boolean);
  const lines: string[] = [];
  let cur = "";
  for (let w of words) {
    while (w.length > per) {
      if (cur) (lines.push(cur), (cur = ""));
      lines.push(w.slice(0, per));
      w = w.slice(per);
    }
    if (!cur) cur = w;
    else if ((cur + " " + w).length <= per) cur += " " + w;
    else (lines.push(cur), (cur = w));
  }
  if (cur) lines.push(cur);
  if (lines.length > max) {
    const cut = lines.slice(0, max);
    cut[max - 1] = cut[max - 1].slice(0, Math.max(1, per - 1)).trimEnd() + "…";
    return cut;
  }
  return lines.length ? lines : [""];
}

const widthOf = (lines: string[], min = 104, per = 7) => Math.max(min, Math.min(176, Math.max(...lines.map((l) => l.length)) * per + 24));

/** PURE. Layers for a graph that may have cycles: depth-first, an arrow to a box still being visited is a back arrow
 *  and does not count, so the rest is acyclic. Longest path from the roots. */
export function layers(ids: string[], edges: { from: string; to: string }[]): { layer: Map<string, number>; back: Set<number> } {
  const out = new Map<string, number[]>(ids.map((i) => [i, []]));
  edges.forEach((e, k) => {
    if (out.has(e.from) && out.has(e.to)) out.get(e.from)!.push(k);
  });
  const state = new Map<string, 0 | 1 | 2>();
  const back = new Set<number>();
  const visit = (id: string) => {
    state.set(id, 1);
    for (const k of out.get(id)!) {
      const t = edges[k].to;
      const s = state.get(t) ?? 0;
      if (s === 1) back.add(k);
      else if (s === 0) visit(t);
    }
    state.set(id, 2);
  };
  // roots first (nothing points at them), then whatever is left, in the diagram's own order
  const hasIn = new Set(edges.filter((e) => e.from !== e.to && out.has(e.from)).map((e) => e.to));
  for (const id of ids) if (!hasIn.has(id) && !state.get(id)) visit(id);
  for (const id of ids) if (!state.get(id)) visit(id);
  edges.forEach((e, k) => {
    if (e.from === e.to) back.add(k);
  });
  const layer = new Map<string, number>(ids.map((i) => [i, 0]));
  // relax along the acyclic arrows until nothing moves (at most `ids.length` rounds)
  for (let round = 0; round <= ids.length; round++) {
    let moved = false;
    edges.forEach((e, k) => {
      if (back.has(k) || !layer.has(e.from) || !layer.has(e.to)) return;
      const want = layer.get(e.from)! + 1;
      if (layer.get(e.to)! < want) (layer.set(e.to, want), (moved = true));
    });
    if (!moved) break;
  }
  return { layer, back };
}

function mkBox(n: { id: string; label: string }, at: number, x = 0, y = 0): Box {
  const lines = wrap(n.label);
  return { id: n.id, label: n.label, lines, x, y, w: widthOf(lines), h: BOX_H, at };
}

/** PURE. The order of the boxes inside each layer: by the average place of what points at them (two sweeps), ties by
 *  the diagram's own order. */
function ordered(ids: string[], layer: Map<string, number>, edges: DEdge[], back: Set<number>): string[][] {
  const top = Math.max(0, ...layer.values());
  const cols: string[][] = Array.from({ length: top + 1 }, () => []);
  ids.forEach((id) => cols[layer.get(id)!].push(id));
  const index = new Map(ids.map((id, i) => [id, i]));
  for (let sweep = 0; sweep < 2; sweep++) {
    for (let c = 1; c <= top; c++) {
      const pos = new Map(cols[c - 1].map((id, i) => [id, i]));
      const score = (id: string) => {
        const ps = edges.filter((e, k) => !back.has(k) && e.to === id && pos.has(e.from)).map((e) => pos.get(e.from)!);
        return ps.length ? ps.reduce((a, b) => a + b, 0) / ps.length : Number.POSITIVE_INFINITY;
      };
      cols[c] = [...cols[c]].sort((a, b) => score(a) - score(b) || index.get(a)! - index.get(b)!);
    }
  }
  return cols;
}

function arrowPath(a: Box, b: Box, back: boolean, under: number): { d: string; lx: number; ly: number } {
  if (a.id === b.id) {
    const x = a.x + a.w;
    const y = a.y + a.h / 2;
    return { d: `M ${x} ${y - 8} C ${x + 36} ${y - 30}, ${x + 36} ${y + 30}, ${x} ${y + 8}`, lx: x + 30, ly: y };
  }
  if (back || b.x <= a.x) {
    const x1 = a.x + a.w / 2;
    const y1 = a.y + a.h;
    const x2 = b.x + b.w / 2;
    const y2 = b.y + b.h;
    const low = Math.max(y1, y2) + 26 + under * 10;
    return { d: `M ${x1} ${y1} C ${x1} ${low}, ${x2} ${low}, ${x2} ${y2 + 2}`, lx: (x1 + x2) / 2, ly: low - 6 };
  }
  const x1 = a.x + a.w;
  const y1 = a.y + a.h / 2;
  const x2 = b.x;
  const y2 = b.y + b.h / 2;
  const mx = (x1 + x2) / 2;
  return { d: `M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${x2 - 2} ${y2}`, lx: mx, ly: (y1 + y2) / 2 - 6 };
}

function arrows(boxes: Box[], edges: DEdge[], back: Set<number>): Arrow[] {
  const by = new Map(boxes.map((b) => [b.id, b]));
  let under = 0;
  return edges.flatMap((e, k) => {
    const a = by.get(e.from);
    const b = by.get(e.to);
    if (!a || !b) return [];
    const isBack = back.has(k) || b.x <= a.x;
    const p = arrowPath(a, b, isBack, isBack ? under++ : 0);
    return [{ from: e.from, to: e.to, ...(e.label ? { label: e.label } : {}), ...p, back: isBack }];
  });
}

/** PURE. A flow, left to right. */
export function layoutFlow(d: Diagram): Drawing {
  const nodes = d.nodes ?? [];
  const edges = d.edges ?? [];
  const ids = nodes.map((n) => n.id);
  const { layer, back } = layers(ids, edges);
  const cols = ordered(ids, layer, edges, back);
  const byId = new Map(nodes.map((n, i) => [n.id, mkBox(n, i)]));
  let x = PAD;
  let height = PAD;
  for (const col of cols) {
    const w = Math.max(104, ...col.map((id) => byId.get(id)!.w));
    col.forEach((id, row) => {
      const b = byId.get(id)!;
      b.x = x + (w - b.w) / 2;
      b.y = PAD + row * (BOX_H + GAP_Y);
      height = Math.max(height, b.y + b.h);
    });
    x += w + GAP_X;
  }
  const boxes = nodes.map((n) => byId.get(n.id)!);
  const hasBack = [...back].length > 0;
  return { type: "flow", width: Math.max(x - GAP_X + PAD, 2 * PAD), height: height + PAD + (hasBack ? 14 * (back.size + 2) : 0), boxes, arrows: arrows(boxes, edges, back), lanes: [] };
}

/** PURE. A swimlane: columns as in a flow, one row per lane. */
export function layoutSwimlane(d: Diagram): Drawing {
  const nodes = d.nodes ?? [];
  const edges = d.edges ?? [];
  const lanes = d.lanes ?? [];
  const ids = nodes.map((n) => n.id);
  const { layer, back } = layers(ids, edges);
  const laneOf = (n: DNode) => Math.max(0, lanes.findIndex((l) => l.id === n.lane));
  // a column for each box: after what points at it, and never shared with another box of its lane
  const col = new Map<string, number>();
  const taken = new Set<string>();
  const order = nodes.map((n, i) => ({ n, i })).sort((a, b) => layer.get(a.n.id)! - layer.get(b.n.id)! || a.i - b.i);
  for (const { n } of order) {
    let c = layer.get(n.id)!;
    for (const [k, e] of edges.entries()) if (e.to === n.id && !back.has(k) && col.has(e.from)) c = Math.max(c, col.get(e.from)! + 1);
    while (taken.has(`${laneOf(n)}:${c}`)) c++;
    col.set(n.id, c);
    taken.add(`${laneOf(n)}:${c}`);
  }
  const boxesBy = new Map(nodes.map((n, i) => [n.id, mkBox(n, i)]));
  const top = Math.max(0, ...col.values());
  const widths = Array.from({ length: top + 1 }, (_, c) => Math.max(104, ...nodes.filter((n) => col.get(n.id) === c).map((n) => boxesBy.get(n.id)!.w)));
  const xs: number[] = [];
  let x = LANE_LABEL_W + PAD;
  widths.forEach((w) => (xs.push(x), (x += w + GAP_X)));
  for (const n of nodes) {
    const b = boxesBy.get(n.id)!;
    const c = col.get(n.id)!;
    b.x = xs[c] + (widths[c] - b.w) / 2;
    b.y = laneOf(n) * LANE_H + (LANE_H - BOX_H) / 2;
  }
  const boxes = nodes.map((n) => boxesBy.get(n.id)!);
  const bands = lanes.map((l, i) => ({ id: l.id, label: l.label, y: i * LANE_H, h: LANE_H }));
  return { type: "swimlane", width: Math.max(x - GAP_X + PAD, LANE_LABEL_W + 2 * PAD), height: Math.max(1, lanes.length) * LANE_H + (back.size ? 28 : 0), boxes, arrows: arrows(boxes, edges, back), lanes: bands };
}

const hit = (a: { x: number; y: number; w: number; h: number }, b: { x: number; y: number; w: number; h: number }, pad = 3) =>
  a.x < b.x + b.w + pad && b.x < a.x + a.w + pad && a.y < b.y + b.h + pad && b.y < a.y + a.h + pad;

/** PURE. A matrix: a square with x across and y up (1 is the top). Boxes keep as near their place as they can without
 *  touching; when the square is too crowded it grows. */
export function layoutMatrix(d: Diagram): Drawing {
  const items: DItem[] = d.items ?? [];
  const mk = (it: DItem, i: number): Box => {
    const lines = wrap(it.label, 20, 1);
    return { id: `i${i}`, label: it.label, lines, x: 0, y: 0, w: widthOf(lines, 72, 6.6), h: ITEM_H, at: i };
  };
  const base = items.map(mk);
  for (let side = MATRIX_MIN; side <= MATRIX_MIN * 4; side = Math.round(side * 1.25)) {
    const placed: Box[] = [];
    let ok = true;
    // boxes in a fixed order (by their wish, top to bottom then left to right) take their place or the nearest free one
    const wish = (b: Box) => ({ x: Math.min(side - b.w, Math.max(0, items[b.at].x * (side - b.w))), y: Math.min(side - b.h, Math.max(0, (1 - items[b.at].y) * (side - b.h))) });
    const order = [...base].sort((a, b) => wish(a).y - wish(b).y || wish(a).x - wish(b).x || a.at - b.at);
    for (const b of order) {
      const w = wish(b);
      const spots: { x: number; y: number }[] = [];
      for (let r = 0; r <= side / (ITEM_H + 4); r++) {
        for (const dy of r === 0 ? [0] : [r * (ITEM_H + 4), -r * (ITEM_H + 4)]) spots.push({ x: w.x, y: w.y + dy });
      }
      const spot = spots.find((s) => s.y >= 0 && s.y + b.h <= side && !placed.some((p) => hit({ ...b, ...s }, p)));
      if (!spot) {
        ok = false;
        break;
      }
      placed.push({ ...b, ...spot });
    }
    if (ok) {
      const boxes = base.map((b) => ({ ...placed.find((p) => p.id === b.id)!, x: placed.find((p) => p.id === b.id)!.x + 40, y: placed.find((p) => p.id === b.id)!.y + 12 }));
      return { type: "matrix", width: side + 40 + 12, height: side + 12 + 40, boxes, arrows: [], lanes: [], square: { x: 40, y: 12, side } };
    }
  }
  // 30 boxes always fit a 440-wide square in a column, so this is only the last resort: a plain column
  const side = Math.max(MATRIX_MIN, items.length * (ITEM_H + 4) + 8);
  const boxes = base.map((b, i) => ({ ...b, x: 40 + 8, y: 12 + 4 + i * (ITEM_H + 4) }));
  return { type: "matrix", width: side + 52, height: side + 52, boxes, arrows: [], lanes: [], square: { x: 40, y: 12, side } };
}

/** PURE. The drawing of any diagram. */
export function layoutDiagram(d: Diagram): Drawing {
  return d.type === "matrix" ? layoutMatrix(d) : d.type === "swimlane" ? layoutSwimlane(d) : layoutFlow(d);
}

/** PURE. Do any two boxes overlap? (the test's own check) */
export function overlaps(boxes: Box[]): [string, string][] {
  const out: [string, string][] = [];
  for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) if (hit(boxes[i], boxes[j], 0)) out.push([boxes[i].id, boxes[j].id]);
  return out;
}
