// cg355 - the "Network" view of the Projects map: pure helpers (no DOM, no store).
//   sizes, activity, line thickness, line geometry (every one-way line has its arrowhead), label and kind-name
//   placement, "Arrange around" and the words. The screen is screens/Projects.svelte.
//
// A project is a circle drawn at the middle of the card the Cards view draws at the same saved position, so
// the two views share ONE layout. Nothing here writes anything; nothing here knows how a link is made.

import { CARD_H, CARD_W, snap, isWalled, isClosed, type MapGroup, type MapProject, type Pt, type View } from "./projectmap";

// ── size ────────────────────────────────────────────────────────────────────────────────────────
export const R_MIN = 7;
export const R_MAX = 24;

/** Radius by document count, on a square-root scale: 12 documents about 7.5, 1,500 about 22. Never outside R_MIN..R_MAX. */
export function radiusFor(documents: number | null | undefined): number {
  const d = typeof documents === "number" && documents > 0 ? documents : 0;
  return Math.min(R_MAX, Math.max(R_MIN, 6.05 + 0.42 * Math.sqrt(d)));
}

/** Zoomed out, circles and names keep the size they have at 100% so 60 projects stay readable; zoomed in they grow with the map. */
export function quantK(k: number): number {
  return Math.exp(Math.round(Math.log(Math.max(0.05, k)) * 8) / 8);
}
/** How much bigger than their map size circles are drawn when zoomed out (at most 2.6), so 60 projects keep room between them. */
export const sizeFactor = (k: number): number => (k < 1 ? Math.min(2.6, 1 / quantK(k)) : 1);
/** The same for names: they keep their size on screen however far out the map is zoomed. */
export const textFactor = (k: number): number => (k < 1 ? 1 / quantK(k) : 1);

// ── activity ────────────────────────────────────────────────────────────────────────────────────
export const RECENT_DAYS = 7;
export const STALE_DAYS = 90;
export type Activity = "recent" | "normal" | "stale";
const DAY = 86400000;

/** Used in the last 7 days: a halo. Untouched for 90 days or more: faded. No record: neither. */
export function activityOf(lastUsed: string | null | undefined, now: number = Date.now()): Activity {
  const t = lastUsed ? Date.parse(lastUsed) : NaN;
  if (!Number.isFinite(t)) return "normal";
  const days = (now - t) / DAY;
  if (days < RECENT_DAYS) return "recent";
  if (days >= STALE_DAYS) return "stale";
  return "normal";
}

/** "today", "yesterday", "5 days ago", "3 months ago", or "not used yet" with no record. */
export function lastUsedWords(lastUsed: string | null | undefined, now: number = Date.now()): string {
  const t = lastUsed ? Date.parse(lastUsed) : NaN;
  if (!Number.isFinite(t)) return "no record of use yet";
  const days = Math.max(0, Math.floor((now - t) / DAY));
  if (days === 0) return "today";
  if (days === 1) return "yesterday";
  if (days < 60) return `${days} days ago`;
  const months = Math.floor(days / 30);
  return months < 24 ? `${months} months ago` : "over two years ago";
}

// ── colours by kind (existing tokens only) ──────────────────────────────────────────────────────
export const KIND_TOKENS = 10;
/** The order the palette is handed out in: well apart in hue first, the red last (it reads as a warning). */
export const KIND_ORDER = [4, 6, 2, 1, 3, 7, 5, 8, 9, 0];
const NEUTRAL = "var(--text-2)";

/** Each kind in use gets the next colour of the palette, in the order the kinds are listed; more kinds than colours cycle. */
export function kindColours(kindsInOrder: string[], present: string[]): Record<string, string> {
  const have = new Set(present);
  const order = [...kindsInOrder.filter((k) => have.has(k)), ...present.filter((k) => !kindsInOrder.includes(k)).sort((a, b) => a.localeCompare(b))];
  const out: Record<string, string> = {};
  [...new Set(order)].forEach((k, i) => { out[k] = `var(--type-${KIND_ORDER[i % KIND_TOKENS]})`; });
  return out;
}
export const colourOf = (kind: string | null, map: Record<string, string>): string => (kind && map[kind]) || NEUTRAL;
export const tintOf = (colour: string): string => `color-mix(in srgb, ${colour} 22%, var(--bg-1))`;

// ── line thickness ──────────────────────────────────────────────────────────────────────────────
export type Step = 1 | 2 | 3;
export const STEP_FROM: Record<Step, number> = { 1: 0, 2: 10, 3: 40 };
export const STEP_WIDTH: Record<Step, number> = { 1: 1.4, 2: 2.6, 3: 4.2 };

/** Three steps by searches in the last 30 days: under 10, 10 to 39, 40 or more. Unknown counts as the thinnest. */
export function thicknessStep(uses: number | null | undefined): Step {
  const n = typeof uses === "number" && uses > 0 ? uses : 0;
  return n >= STEP_FROM[3] ? 3 : n >= STEP_FROM[2] ? 2 : 1;
}

// ── usage lookups ───────────────────────────────────────────────────────────────────────────────
export interface LinkUse { a: string; b: string; uses_30d: number }
export interface UsageIndex { known: boolean; both: Map<string, number>; one: Map<string, number> }

/** Index the engine's counts: a two-way link by either order, a one-way link by reader then source. */
export function usageIndex(rows: LinkUse[] | null | undefined, since: string | null | undefined, projects: MapProject[]): UsageIndex {
  const two = new Set<string>();
  for (const p of projects) for (const o of p.links) two.add(`${p.name}\u0000${o}`);
  const both = new Map<string, number>(), one = new Map<string, number>();
  for (const r of rows ?? []) {
    if (typeof r?.uses_30d !== "number") continue;
    if (two.has(`${r.a}\u0000${r.b}`)) { both.set(`${r.a}\u0000${r.b}`, r.uses_30d); both.set(`${r.b}\u0000${r.a}`, r.uses_30d); }
    else one.set(`${r.a}\u0000${r.b}`, r.uses_30d);
  }
  return { known: !!since && Array.isArray(rows), both, one };
}

const per = (n: number): string => (n === 0 ? "no searches in the last 30 days" : n === 1 ? "1 search in the last 30 days" : `${n.toLocaleString("en-US")} searches in the last 30 days`);

/** "Linden reads Hawthorn · 86 searches in the last 30 days". With no count, only the first part. */
export function linkLabel(kind: "both" | "one", a: string, b: string, uses: number | null): string {
  const head = kind === "one" ? `${a} reads ${b}` : `${a} and ${b} look in each other`;
  return uses === null ? head : `${head} · ${per(uses)}`;
}

// ── geometry ────────────────────────────────────────────────────────────────────────────────────
export interface Rect { x: number; y: number; w: number; h: number }
export interface Circle { x: number; y: number; r: number }
export const centreOf = (p: Pt): Pt => ({ x: p.x + CARD_W / 2, y: p.y + CARD_H / 2 });

const rectsHit = (a: Rect, b: Rect, m = 0): boolean => a.x < b.x + b.w + m && b.x < a.x + a.w + m && a.y < b.y + b.h + m && b.y < a.y + a.h + m;
function circleHitsRect(c: Circle, r: Rect, m = 0): boolean {
  const nx = Math.max(r.x, Math.min(c.x, r.x + r.w)), ny = Math.max(r.y, Math.min(c.y, r.y + r.h));
  return Math.hypot(c.x - nx, c.y - ny) < c.r + m;
}
function segHitsRect(p: Pt, q: Pt, r: Rect, m = 0): boolean {
  const x0 = r.x - m, x1 = r.x + r.w + m, y0 = r.y - m, y1 = r.y + r.h + m;
  let t0 = 0, t1 = 1;
  const dx = q.x - p.x, dy = q.y - p.y;
  for (const [pp, qq] of [[-dx, p.x - x0], [dx, x1 - p.x], [-dy, p.y - y0], [dy, y1 - p.y]] as [number, number][]) {
    if (pp === 0) { if (qq < 0) return false; continue; }
    const t = qq / pp;
    if (pp < 0) { if (t > t1) return false; if (t > t0) t0 = t; } else { if (t < t0) return false; if (t < t1) t1 = t; }
  }
  return t0 <= t1;
}
const lineHitsRect = (poly: Pt[], r: Rect, m = 0): boolean => { for (let i = 0; i + 1 < poly.length; i++) if (segHitsRect(poly[i], poly[i + 1], r, m)) return true; return false; };

export interface NetLink {
  key: string;
  kind: "both" | "one";
  /** both: the pair in the order listed. one: `from` is the project that is read (the source), `to` the one that reads. */
  from: string;
  to: string;
  uses: number | null;
  step: Step;
  width: number;
  muted: boolean;
  curved: boolean;
  /** the line bends round a third project's circle that it would otherwise pass under */
  bent: boolean;
  /** SVG path of the line, ending where the arrowhead (if any) starts. */
  d: string;
  /** every one-way line has one; a two-way line has none */
  head: { tip: Pt; angle: number; size: number } | null;
  /** the line as a polyline, for keeping labels off it */
  poly: Pt[];
  mid: Pt;
  label: string;
}

const HEAD = 9;
const GAP = 3;

/** Every link to draw: two-way as a plain line, one-way with an arrowhead at the reader (never missing), a link to a
 *  project that is not used by other projects dashed and muted, thickness by searches, the top step gently curved. */
export function buildLinks(
  projects: MapProject[], shown: Set<string>, centres: Record<string, Pt>, radii: Record<string, number>, usage: UsageIndex, scale = 1,
): NetLink[] {
  const by = new Map(projects.map((p) => [p.name, p]));
  const out: NetLink[] = [];
  const seen = new Set<string>();
  const make = (kind: "both" | "one", from: string, to: string): void => {
    const A = centres[from], B = centres[to];
    if (!A || !B || !shown.has(from) || !shown.has(to)) return;
    const uses = !usage.known ? null : (kind === "both" ? usage.both.get(`${from}\u0000${to}`) : usage.one.get(`${to}\u0000${from}`)) ?? 0;
    const step = thicknessStep(uses);
    const width = STEP_WIDTH[step] * Math.max(1, scale * 0.8);
    const curved = step === 3;
    const dx = B.x - A.x, dy = B.y - A.y, dist = Math.hypot(dx, dy);
    const ra = (radii[from] ?? R_MIN) + GAP * scale, rb = (radii[to] ?? R_MIN) + GAP * scale;
    const head = kind === "one" ? HEAD * scale * (0.8 + 0.1 * step) : 0;
    if (dist < ra + rb + head + 4) return;
    const ux = dx / dist, uy = dy / dist;
    const nx = -uy, ny = ux;
    const base = curved ? Math.min(60 * scale, dist * 0.14) : 0;
    const mid0 = { x: (A.x + B.x) / 2, y: (A.y + B.y) / 2 };
    // the line for one amount of bend (0 = straight); a quadratic curve bulges half as far as its control point
    const route = (bend: number) => {
      const ctl = { x: mid0.x + nx * bend * 2, y: mid0.y + ny * bend * 2 };
      const dirA = bend ? unit(ctl.x - A.x, ctl.y - A.y) : { x: ux, y: uy };
      const dirB = bend ? unit(B.x - ctl.x, B.y - ctl.y) : { x: ux, y: uy };
      const s = { x: A.x + dirA.x * ra, y: A.y + dirA.y * ra };
      const tip = { x: B.x - dirB.x * rb, y: B.y - dirB.y * rb };
      const e = { x: tip.x - dirB.x * head * 0.78, y: tip.y - dirB.y * head * 0.78 };
      const poly: Pt[] = [];
      for (let i = 0; i <= 10; i++) {
        const t = i / 10;
        poly.push(bend
          ? { x: (1 - t) * (1 - t) * s.x + 2 * (1 - t) * t * ctl.x + t * t * e.x, y: (1 - t) * (1 - t) * s.y + 2 * (1 - t) * t * ctl.y + t * t * e.y }
          : { x: s.x + (e.x - s.x) * t, y: s.y + (e.y - s.y) * t });
      }
      return { ctl, dirB, s, tip, e, poly, bend };
    };
    // a line that would pass under a third project's circle bends round it: one gentle curve, the smallest that clears
    const others: Circle[] = [];
    for (const q of shown) if (q !== from && q !== to && centres[q]) others.push({ x: centres[q].x, y: centres[q].y, r: (radii[q] ?? R_MIN) + 5 * scale });
    const crossed = (poly: Pt[]): number => others.reduce((n, o) => n + (polyDistance(poly, o) < o.r ? 1 : 0), 0);
    const blocked = (poly: Pt[]): boolean => crossed(poly) > 0;
    let rt = route(base), bent = false;
    if (others.length && blocked(rt.poly)) {
      // away from the circle in the way (that side needs the smaller bend), the smallest bend that clears
      const first = others.find((o) => polyDistance(rt.poly, o) < o.r)!;
      const away = ((first.x - A.x) * nx + (first.y - A.y) * ny) > 0 ? -1 : 1;
      let least = crossed(rt.poly);                                    // a crowded map may have no clear route: then the one that crosses fewest
      for (const f of [0.05, 0.1, 0.16, 0.24, 0.34, 0.42]) {
        for (const r of [away * f * dist, -away * f * dist].map(route)) { const n = crossed(r.poly); if (n < least) { least = n; rt = r; bent = true; } }
        if (least === 0) break;
      }
    }
    const { ctl, dirB, s, tip, e, poly } = rt;
    const d = rt.bend ? `M${r1(s.x)} ${r1(s.y)} Q${r1(ctl.x)} ${r1(ctl.y)} ${r1(e.x)} ${r1(e.y)}` : `M${r1(s.x)} ${r1(s.y)} L${r1(e.x)} ${r1(e.y)}`;
    const reader = kind === "one" ? to : from, source = kind === "one" ? from : to;
    out.push({
      key: kind === "one" ? `${from}>${to}` : `${from}|${to}`, kind, from, to, uses, step, width,
      muted: isWalled(by.get(from)) || isWalled(by.get(to)),
      curved, bent, d, poly, mid: poly[5],
      head: kind === "one" ? { tip, angle: Math.atan2(dirB.y, dirB.x) * 180 / Math.PI, size: head } : null,
      label: kind === "one" ? linkLabel("one", reader, source, uses) : linkLabel("both", from, to, uses),
    });
  };
  for (const p of projects) for (const o of p.links) {
    if (!by.has(o) || o === p.name) continue;
    const [a, b] = p.name.localeCompare(o) <= 0 ? [p.name, o] : [o, p.name];
    const k = `${a}\u0000${b}`;
    if (!seen.has(k)) { seen.add(k); make("both", a, b); }
  }
  for (const p of projects) for (const s of p.reads ?? []) {
    if (!by.has(s) || s === p.name || p.links.includes(s)) continue;
    const k = `${s}\u0000>${p.name}`;
    if (!seen.has(k)) { seen.add(k); make("one", s, p.name); }
  }
  return out.sort((x, y) => x.key.localeCompare(y.key));
}
function unit(x: number, y: number): Pt { const l = Math.hypot(x, y) || 1; return { x: x / l, y: y / l }; }
/** The shortest distance from a circle's centre to a polyline. */
export function polyDistance(poly: Pt[], c: Pt): number {
  let best = Infinity;
  for (let i = 0; i + 1 < poly.length; i++) {
    const p = poly[i], q = poly[i + 1], vx = q.x - p.x, vy = q.y - p.y, l2 = vx * vx + vy * vy;
    const t = l2 ? Math.max(0, Math.min(1, ((c.x - p.x) * vx + (c.y - p.y) * vy) / l2)) : 0;
    best = Math.min(best, Math.hypot(c.x - (p.x + vx * t), c.y - (p.y + vy * t)));
  }
  return best;
}
const r1 = (n: number): number => Math.round(n * 10) / 10;

/** The arrowhead as an SVG path in its own coordinates (tip at 0,0, pointing along +x); move it with translate and rotate. */
export const headPath = (size: number): string => `M0 0 L${-size} ${-size * 0.5} L${-size * 0.72} 0 L${-size} ${size * 0.5} Z`;

// ── names and where they go ─────────────────────────────────────────────────────────────────────
export const NAME_MAX = 18;
/** A long name cut with an ellipsis; the whole name is on hover, on focus and in the side panel. */
export function truncateName(name: string, max: number = NAME_MAX): string {
  const s = String(name ?? "");
  return s.length <= max ? s : s.slice(0, Math.max(1, max - 1)).trimEnd() + "…";
}
/** Width of a text in map units at a font size. The page passes one that measures with the font actually in use (lib/measure.ts); the
 *  estimate below (a proportional font) is the default and what tests use unless they inject their own. */
export type Measure = (s: string, fontSize: number, bold?: boolean) => number;
export const textWidth: Measure = (s: string, fontSize: number, bold = false): number => s.length * fontSize * (bold ? 0.6 : 0.55);

/** A name can be drawn in steps, biggest first: the whole name with its document count; then without the count; then a
 *  smaller size cut to about 12 characters; then smaller still. Shrinking comes before hiding. */
export interface LabelVariant { w: number; h: number }
export interface LabelIn { id: string; cx: number; cy: number; r: number; w: number; h: number; priority: number; variants?: LabelVariant[] }
export type Anchor = "start" | "middle" | "end";
export interface Placed { rect: Rect; anchor: Anchor; x: number; tier?: number }
export interface Blockers { circles: Circle[]; rects?: Rect[]; lines?: Pt[][] }
export interface Tier { chars: number; font: number; sub: boolean }
// A name is cut only as the last step, for a name that has no free room at any size: while there is room beside the circle the whole name is drawn.
export const TIERS: Tier[] = [
  { chars: Infinity, font: 1, sub: true },
  { chars: Infinity, font: 1, sub: false },
  { chars: Infinity, font: 0.85, sub: false },
  { chars: Infinity, font: 0.72, sub: false },
  { chars: 12, font: 0.85, sub: false },
  { chars: 12, font: 0.72, sub: false },
];

const clear = (r: Rect, placed: Rect[], b: Blockers, m: number): boolean =>
  !placed.some((p) => rectsHit(r, p, m)) && !b.circles.some((c) => circleHitsRect(c, r, m)) && !(b.rects ?? []).some((q) => rectsHit(r, q, m)) && !(b.lines ?? []).some((l) => lineHitsRect(l, r, m));

/** Where each project's name goes: beside the circle (right, below, left, above, then the corners, then farther out),
 *  never on another name, a circle, a box or a line. A name with no free place gets none (null): the circle stays and the
 *  name is on hover. Biggest and most used first, so the names that matter keep the best places. Pure and deterministic.
 *  `opts.tier` uses that step of each name's `variants` (default: the item's own w and h); `opts.taken` are names already placed. */
export function placeLabels(items: LabelIn[], b: Blockers, pad = 6, margin = 2, opts: { tier?: number; taken?: Rect[] } = {}): Map<string, Placed | null> {
  const out = new Map<string, Placed | null>();
  const taken: Rect[] = [...(opts.taken ?? [])];
  const order = [...items].sort((p, q) => q.priority - p.priority || q.r - p.r || p.id.localeCompare(q.id));
  for (const raw of order) {
    const v = opts.tier !== undefined ? raw.variants?.[Math.min(opts.tier, (raw.variants?.length ?? 1) - 1)] : undefined;
    const it = v ? { ...raw, w: v.w, h: v.h } : raw;
    let got: Placed | null = null;
    for (const mult of [1, 2.2, 4]) {
      const g = pad * mult, d = (it.r + g) * 0.72;
      const cands: [Rect, Anchor, number][] = [
        [{ x: it.cx + it.r + g, y: it.cy - it.h / 2, w: it.w, h: it.h }, "start", it.cx + it.r + g],
        [{ x: it.cx - it.w / 2, y: it.cy + it.r + g, w: it.w, h: it.h }, "middle", it.cx],
        [{ x: it.cx - it.r - g - it.w, y: it.cy - it.h / 2, w: it.w, h: it.h }, "end", it.cx - it.r - g],
        [{ x: it.cx - it.w / 2, y: it.cy - it.r - g - it.h, w: it.w, h: it.h }, "middle", it.cx],
        [{ x: it.cx + d, y: it.cy + d, w: it.w, h: it.h }, "start", it.cx + d],
        [{ x: it.cx - d - it.w, y: it.cy + d, w: it.w, h: it.h }, "end", it.cx - d],
        [{ x: it.cx + d, y: it.cy - d - it.h, w: it.w, h: it.h }, "start", it.cx + d],
        [{ x: it.cx - d - it.w, y: it.cy - d - it.h, w: it.w, h: it.h }, "end", it.cx - d],
      ];
      for (const [rect, anchor, x] of cands) if (clear(rect, taken, b, margin)) { got = { rect, anchor, x, tier: opts.tier }; break; }
      if (got) break;
    }
    out.set(it.id, got);
    if (got) taken.push(got.rect);
  }
  return out;
}

export interface KindIn { kind: string; pts: Pt[]; w: number; h: number; /** projects of other kinds: a name is never put nearer one of them than to a project of its own kind */ others?: Pt[] }
/** Where the quiet name of each kind goes: near the middle of the projects of that kind, above them if it can, else
 *  below or beside, never on a project, a name, a box or a line, and inside `within` when given (so it is never cut off by the
 *  edge of the picture). A kind whose projects are spread far apart, or with no free place near them, gets none. */
export const KIND_SPREAD = 560;
/** Projects of one kind within this distance of each other (or of each other's neighbours) count as one group for the kind's name. */
export const KIND_LINK = 460;
/** The biggest group of points that are each within "gap" of another in it (the first found on a tie). */
export function largestGroup(pts: Pt[], gap: number = KIND_LINK): Pt[] {
  const seen = new Set<number>();
  let best: Pt[] = [];
  for (let i = 0; i < pts.length; i++) {
    if (seen.has(i)) continue;
    const comp: Pt[] = [], todo = [i];
    seen.add(i);
    while (todo.length) {
      const j = todo.pop()!;
      comp.push(pts[j]);
      for (let m = 0; m < pts.length; m++) if (!seen.has(m) && Math.hypot(pts[m].x - pts[j].x, pts[m].y - pts[j].y) <= gap) { seen.add(m); todo.push(m); }
    }
    if (comp.length > best.length) best = comp;
  }
  return best;
}
export function placeKindLabels(kinds: KindIn[], b: Blockers, placedNames: Rect[], margin = 4, within?: Rect): Map<string, Rect | null> {
  const inside = (r: Rect): boolean => !within || (r.x >= within.x && r.y >= within.y && r.x + r.w <= within.x + within.w && r.y + r.h <= within.y + within.h);
  const out = new Map<string, Rect | null>();
  const taken = [...placedNames];
  const apart: Rect[] = [];
  for (const k of [...kinds].sort((p, q) => q.pts.length - p.pts.length || p.kind.localeCompare(q.kind))) {
    if (!k.pts.length) { out.set(k.kind, null); continue; }
    // one name serves the biggest group of projects of the kind that sit together; a stray one far away does not pull it off
    const pts = largestGroup(k.pts, KIND_LINK);
    const xs = pts.map((p) => p.x), ys = pts.map((p) => p.y);
    const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
    const mx = (x0 + x1) / 2, my = (y0 + y1) / 2;
    // projects of one kind that are scattered over the map have no "where they sit": no name is better than a misleading one
    if (pts.reduce((a, p) => a + Math.hypot(p.x - mx, p.y - my), 0) / pts.length > KIND_SPREAD) { out.set(k.kind, null); continue; }
    const cands: Rect[] = [];
    for (const off of [0, 14, 30, 52, 80, 120, 170, 240]) {
      for (const sh of [0, -0.3, 0.3, -0.6, 0.6]) {                    // above and below, slid sideways when the middle is taken
        cands.push({ x: mx - k.w / 2 + sh * k.w, y: y0 - 46 - off - k.h, w: k.w, h: k.h });
        cands.push({ x: mx - k.w / 2 + sh * k.w, y: y1 + 46 + off, w: k.w, h: k.h });
      }
      cands.push({ x: x0 - 46 - off - k.w, y: my - k.h / 2, w: k.w, h: k.h });
      cands.push({ x: x1 + 46 + off, y: my - k.h / 2, w: k.w, h: k.h });
    }
    // of the places that are free, the one nearest the middle of its projects (above them a little preferred)
    let got: Rect | null = null, best = Infinity;
    for (const r of cands) {
      if (k.others?.length) {
        const mx2 = r.x + r.w / 2, my2 = r.y + r.h / 2, near = (ps: Pt[]): number => Math.min(...ps.map((p) => Math.hypot(p.x - mx2, p.y - my2)));
        if (near(k.others) < near(pts)) continue;
      }
      if (!inside(r) || !clear(r, taken, b, margin) || apart.some((q) => rectsHit(r, q, 22 * (k.h / 12)))) continue;      // kind names never crowd each other
      const score = Math.hypot(r.x + r.w / 2 - mx, r.y + r.h / 2 - my) + (r.y + r.h <= y0 ? 0 : 400);        // above its own cluster; below or beside only when nothing above is free
      if (score < best - 1e-9) { best = score; got = r; }
    }
    out.set(k.kind, got);
    if (got) { taken.push(got); apart.push(got); }
  }
  return out;
}

// ── what the page draws at one zoom ─────────────────────────────────────────────────────────────
export const subLineOf = (p: MapProject): string =>
  [typeof p.documents === "number" ? p.documents.toLocaleString("en-US") : "", isClosed(p) ? "closed" : "", p.active ? "open now" : ""].filter(Boolean).join(" · ");

/** The box round a project that is not used by other projects: set apart, with a lock and the words. */
export function wallRect(c: Pt, r: number, name: string, sf: number, fs: number, fs2: number, measure: Measure = textWidth): Rect {
  const w = Math.max(measure("other projects", fs2, false) + 20 * sf, measure(truncateName(name), fs, true) + 20 * sf, 2 * r + 30 * sf);
  return { x: c.x - w / 2, y: c.y - r - 14 * sf, w, h: 14 * sf + 2 * r + 10 * sf + fs + fs2 * 2.6 + 8 * sf };
}

export interface NetIn {
  /** every project (link relations come from all of them) */
  projects: MapProject[];
  /** the ones the filters let through */
  shown: MapProject[];
  positions: Record<string, Pt>;
  groups: MapGroup[];
  usage: UsageIndex;
  selected: string | null;
  inUse: string[];
  /** how wide a text is in the font in use (default: the proportional estimate) */
  measure?: Measure;
}
export interface NamePlan {
  labels: Map<string, Placed | null>;
  /** the step of TIERS every name is drawn in */
  tier: number;
  kinds: { kind: string; rect: Rect }[];
  hidden: number;
  hiddenNames: string[];
}
export interface NetLayout {
  sf: number; tf: number; fs: number; fs2: number;
  centres: Record<string, Pt>; radii: Record<string, number>;
  links: NetLink[]; walls: Record<string, Rect>; plan: NamePlan;
  /** the people's group regions with the room their name pill needs */
  regions: Rect[];
}

/** Circles, lines, boxes and names for the zoom `k` (only its quantized step matters). Pure. */
export function layoutAt(inp: NetIn, k: number): NetLayout {
  const mw: Measure = inp.measure ?? textWidth;
  const sf = sizeFactor(k), tf = textFactor(k), fs = 12.5 * tf, fs2 = 10.5 * tf;
  const live = inp.shown.filter((p) => inp.positions[p.name]);
  const centres: Record<string, Pt> = {}, radii: Record<string, number> = {};
  for (const p of live) { centres[p.name] = centreOf(inp.positions[p.name]); radii[p.name] = radiusFor(p.documents) * sf; }
  const links = buildLinks(inp.projects, new Set(live.map((p) => p.name)), centres, radii, inp.usage, sf);
  const walls: Record<string, Rect> = {};
  for (const p of live) if (isWalled(p)) walls[p.name] = wallRect(centres[p.name], radii[p.name], p.name, sf, fs, fs2, mw);
  const regions: Rect[] = inp.groups.map((g) => ({ x: g.x, y: g.y - 16 * tf, w: g.w, h: g.h + 16 * tf }));
  const open = live.filter((p) => !isWalled(p));
  const circles: Circle[] = open.map((p) => ({ x: centres[p.name].x, y: centres[p.name].y, r: radii[p.name] + 4 * sf }));
  const rects: Rect[] = [...Object.values(walls), ...inp.groups.map((g) => ({ x: g.x, y: g.y - 16 * tf, w: Math.min(g.w, mw(g.name, 12 * tf, true) + 60 * tf), h: 32 * tf }))];
  const lines = links.map((l) => l.poly);
  // the ones used most recently keep their names longest
  const stamp = (p: MapProject): number => { const t = p.last_used ? Date.parse(p.last_used) : NaN; return Number.isFinite(t) ? t : -Infinity; };
  const byUse = [...open].sort((a, b) => stamp(b) - stamp(a) || a.name.localeCompare(b.name));
  const rank = new Map(byUse.map((p, i) => [p.name, i]));
  const items: LabelIn[] = open.map((p) => {
    const variants = TIERS.map((t) => {
      const f = t.font, w1 = mw(truncateName(p.name, t.chars), fs * f, true), w2 = t.sub ? mw(subLineOf(p), fs2 * f, false) : 0;
      return { w: Math.max(w1, w2), h: fs * f + (t.sub ? fs2 * f * 1.3 : 0) + fs * f * 0.25 };
    });
    const recency = Number.isFinite(stamp(p)) ? 300 * (1 - (rank.get(p.name) ?? 0) / Math.max(1, open.length)) : 0;
    return {
      id: p.name, cx: centres[p.name].x, cy: centres[p.name].y, r: radii[p.name] + (inp.selected === p.name ? 5 * sf : 0),
      w: variants[0].w, h: variants[0].h, variants,
      priority: (inp.selected === p.name ? 1000 : 0) + (p.active ? 500 : 0) + recency + radii[p.name] / 100,
    };
  });
  const pad = 6 * sf, mg = 2 * sf;
  // shrink before hiding: the least shrinking that shows every name; if none does, the step that hides the fewest
  let best: { labels: Map<string, Placed | null>; tier: number; hidden: number } | null = null;
  for (let t = 0; t < TIERS.length; t++) {
    const labels = placeLabels(items, { circles, rects, lines }, pad, mg, { tier: t });
    const hidden = items.filter((i) => !labels.get(i.id)).length;
    if (!best || hidden < best.hidden) best = { labels, tier: t, hidden };
    if (hidden === 0) break;
  }
  const chosen = best!;
  // a name that has no free place anywhere may sit over a thin line rather than be hidden (its outline keeps it readable)
  const missing = items.filter((i) => !chosen.labels.get(i.id));
  if (missing.length) {
    const taken = [...chosen.labels.values()].filter((x): x is Placed => !!x).map((x) => x.rect);
    const again = placeLabels(missing, { circles, rects }, pad, mg, { tier: chosen.tier, taken });
    for (const [id, v] of again) if (v) chosen.labels.set(id, v);
  }
  const taken = [...chosen.labels.values()].filter((x): x is Placed => !!x).map((x) => x.rect);
  const ks = inp.inUse.map((kd) => ({ kind: kd, pts: open.filter((p) => p.kind === kd).map((p) => centres[p.name]), w: mw(kd, fs2, true) + 6 * tf, h: fs2 * 1.2, others: open.filter((p) => p.kind !== kd).map((p) => centres[p.name]) })).filter((x) => x.pts.length);
  const ext = open.map((p) => inp.positions[p.name]);
  let within: Rect | undefined;
  if (ext.length) {
    const m = 48 * tf, x0 = Math.min(...ext.map((q) => q.x)), y0 = Math.min(...ext.map((q) => q.y));
    within = { x: x0 - m, y: y0 - m, w: Math.max(...ext.map((q) => q.x + CARD_W)) - x0 + 2 * m, h: Math.max(...ext.map((q) => q.y + CARD_H)) - y0 + 2 * m };
  }
  const kp = placeKindLabels(ks, { circles, rects, lines }, taken, 4 * sf, within);
  const hiddenNames = items.filter((i) => !chosen.labels.get(i.id)).map((i) => i.id);
  return {
    sf, tf, fs, fs2, centres, radii, links, walls, regions,
    plan: { labels: chosen.labels, tier: chosen.tier, kinds: ks.flatMap((x) => (kp.get(x.kind) ? [{ kind: x.kind, rect: kp.get(x.kind)! }] : [])), hidden: hiddenNames.length, hiddenNames },
  };
}

/** Where the full name of a project goes while it is hovered or has the keyboard and its own label is hidden or cut: beside the
 *  circle, above first, then below, right, left, never on the circle or on the label already drawn for it (nor, where it can help
 *  it, on another name). Returns the text's baseline point, its anchor and the rectangle it covers. Pure. */
export function placeHoverName(c: Pt, r: number, w: number, h: number, label: Rect | null, others: Rect[] = [], gap = 8): { x: number; y: number; anchor: Anchor; rect: Rect } {
  const g = r + gap;
  const cands: { rect: Rect; anchor: Anchor; x: number }[] = [
    { rect: { x: c.x - w / 2, y: c.y - g - h, w, h }, anchor: "middle", x: c.x },
    { rect: { x: c.x - w / 2, y: c.y + g, w, h }, anchor: "middle", x: c.x },
    { rect: { x: c.x + g, y: c.y - h / 2, w, h }, anchor: "start", x: c.x + g },
    { rect: { x: c.x - g - w, y: c.y - h / 2, w, h }, anchor: "end", x: c.x - g },
    { rect: { x: c.x - w / 2, y: c.y - g - 2 * h - 4, w, h }, anchor: "middle", x: c.x },
    { rect: { x: c.x - w / 2, y: c.y + g + h + 4, w, h }, anchor: "middle", x: c.x },
  ];
  const ok = (q: Rect): boolean => !(label && rectsHit(q, label, 2)) && !circleHitsRect({ x: c.x, y: c.y, r }, q, 2);
  const pick = cands.find((q) => ok(q.rect) && !others.some((o) => rectsHit(q.rect, o, 1))) ?? cands.find((q) => ok(q.rect)) ?? cands[0];
  return { x: pick.x, y: pick.rect.y + h * 0.8, anchor: pick.anchor, rect: pick.rect };
}

// ── fitting everything on screen ────────────────────────────────────────────────────────────────
/** The smallest rectangle round every rectangle given (null when there are none). */
export function boundsOfRects(rs: Rect[]): Rect | null {
  if (!rs.length) return null;
  const x0 = Math.min(...rs.map((r) => r.x)), y0 = Math.min(...rs.map((r) => r.y));
  return { x: x0, y: y0, w: Math.max(...rs.map((r) => r.x + r.w)) - x0, h: Math.max(...rs.map((r) => r.y + r.h)) - y0 };
}

/** Everything the picture shows: circles (with their ring), boxes round projects not used by other projects, the groups with
 *  their name pill, every name that is shown and every kind name. Fit to screen frames this, not only the circles. */
export function contentBounds(inp: NetIn, lay: NetLayout): Rect | null {
  const rs: Rect[] = [];
  for (const p of inp.shown) {
    const c = lay.centres[p.name];
    if (!c) continue;
    const r = lay.radii[p.name] + 8 * lay.sf;
    rs.push({ x: c.x - r, y: c.y - r, w: 2 * r, h: 2 * r });
  }
  rs.push(...Object.values(lay.walls), ...lay.regions);
  for (const v of lay.plan.labels.values()) if (v) rs.push(v.rect);
  for (const kd of lay.plan.kinds) rs.push(kd.rect);
  return boundsOfRects(rs);
}

/** A pan and zoom that centre `b` at zoom k. */
export const viewFor = (b: Rect, k: number, w: number, h: number): View => ({ k, x: (w - b.w * k) / 2 - b.x * k, y: (h - b.h * k) / 2 - b.y * k });

/** The zoom at which `b` fits a w by h picture with `margin` to spare on every side (never bigger than `kMax`). */
export function fitRect(b: Rect, w: number, h: number, margin = 32, kMax = 1.25, kMin = 0.12): View {
  const k = Math.max(kMin, Math.min(kMax, (w - 2 * margin) / Math.max(1, b.w), (h - 2 * margin) / Math.max(1, b.h)));
  return viewFor(b, k, w, h);
}

/** Whether `b`, drawn with `v`, lies inside a w by h picture with `margin` to spare. */
export function inside(b: Rect, v: View, w: number, h: number, margin = 0): boolean {
  return b.x * v.k + v.x >= margin - 0.5 && b.y * v.k + v.y >= margin - 0.5 && (b.x + b.w) * v.k + v.x <= w - margin + 0.5 && (b.y + b.h) * v.k + v.y <= h - margin + 0.5;
}

/** Frame the whole network. The names keep their size on screen, so what has to fit depends on the zoom: settle on a zoom
 *  at which the circles, boxes, groups and names all lie inside, with the margin to spare. Pure. */
export function frameNetwork(inp: NetIn, w: number, h: number, margin = 32): { view: View; lay: NetLayout; bounds: Rect | null } {
  const at = (k: number) => { const lay = layoutAt(inp, quantK(k)); return { lay, bounds: contentBounds(inp, lay) }; };
  let cur = at(1);
  if (!cur.bounds || w <= 0 || h <= 0) return { view: { x: 0, y: 0, k: 1 }, lay: cur.lay, bounds: cur.bounds };
  let view = fitRect(cur.bounds, w, h, margin);
  for (let i = 0; i < 6; i++) {
    cur = at(view.k);
    const next = fitRect(cur.bounds!, w, h, margin);
    const settled = Math.abs(next.k - view.k) < 0.004;
    view = next;
    if (settled) break;
  }
  // a final guarantee: shrink a little at a time until nothing is outside
  for (let i = 0; i < 14; i++) {
    cur = at(view.k);
    if (cur.bounds && inside(cur.bounds, view, w, h, margin * 0.5)) break;
    view = viewFor(cur.bounds!, Math.max(0.12, view.k * 0.96), w, h);
  }
  cur = at(view.k);
  return { view: cur.bounds ? viewFor(cur.bounds, view.k, w, h) : view, lay: cur.lay, bounds: cur.bounds };
}

// ── Arrange ─────────────────────────────────────────────────────────────────────────────────────
export const RING_STEP = 248;                    // kept for callers: centres this far apart never let two cards touch (a card is 200 by 104)
const ASPECT = 1.7;
const AIR = 1.18;                                // rings are this much wider than the least that keeps names apart

/** Readers of `p` (projects that read it, and projects linked both ways) - how many projects look in it. */
export const readerCount = (p: MapProject): number => (p.read_by?.length ?? 0) + p.links.length;

/** The project read by the most others (ties: more documents, then name), or null with no projects. */
export function defaultCentre(projects: MapProject[]): string | null {
  const live = projects.filter((p) => !isWalled(p));
  if (!live.length) return null;
  return [...live].sort((a, b) => readerCount(b) - readerCount(a) || (b.documents ?? 0) - (a.documents ?? 0) || a.name.localeCompare(b.name))[0].name;
}

export interface ArrangeIn {
  projects: MapProject[];
  positions: Record<string, Pt>;
  groups: MapGroup[];
  centre: string;
  /** projects the person placed by hand: they stay unless `everything` */
  hand: Set<string>;
  everything?: boolean;
  /** width over height of the picture the result will be shown in (an ellipse is fine): default 1.7 */
  aspect?: number;
  /** how many times bigger than at 100% a name will be drawn (names keep their screen size when the map is zoomed out): default 1.5 */
  textScale?: number;
  /** how wide a text is in the font in use (default: the proportional estimate) */
  measure?: Measure;
}
export interface ArrangeOut { positions: Record<string, Pt>; moved: string[]; kept: string[]; rings: { readers: string[]; second: string[]; outer: string[]; walled: string[] } }
export interface ArrangeKindIn extends Omit<ArrangeIn, "centre"> { centre?: string }
export interface ArrangeKindOut { positions: Record<string, Pt>; moved: string[]; kept: string[]; clusters: { kind: string | null; names: string[] }[]; walled: string[] }

/** The distance of `p` from `c` on the ellipse family used by Arrange around (the same number all the way round a ring). */
export const ellipseDist = (p: Pt, c: Pt, aspect: number = ASPECT): number => Math.hypot(p.x - c.x, (p.y - c.y) * aspect);

const norm = (a: number): number => ((a % (2 * Math.PI)) + 2 * Math.PI) % (2 * Math.PI);

/** The room a project and its name need on a ring or in a cluster, in map units. Names keep their screen size, so
 *  `ts` (how many times bigger than at 100% they are drawn) widens the room; a big map shrinks its names first. */
function roomFor(p: MapProject, ts: number, compact: boolean, mw: Measure = textWidth): { bw: number; bh: number } {
  const t = TIERS[compact ? 2 : 0], fs = 12.5 * t.font * ts, fs2 = 10.5 * t.font * ts;
  const f = Math.min(2.6, Math.max(1, ts)), r = radiusFor(p.documents) * f;
  if (isWalled(p)) {
    const w = wallRect({ x: 0, y: 0 }, r, p.name, f, 12.5 * ts, 10.5 * ts, mw);
    return { bw: Math.max(CARD_W + 16, w.w * 1.12 + 16), bh: Math.max(CARD_H + 16, w.h * 1.08 + 16) };
  }
  // a big map is packed by its cards: names are small there and find their places between the circles (they shrink before they hide)
  if (compact) return { bw: CARD_W + 16, bh: CARD_H + 16 };
  const lw = Math.max(mw(truncateName(p.name, Math.min(t.chars, 32)), fs, true), t.sub ? mw(subLineOf(p), fs2, false) : 0);
  const lh = fs + (t.sub ? fs2 * 1.3 : 0) + fs * 0.25;
  return { bw: Math.max(CARD_W + 16, Math.max(2 * r, lw) + 28), bh: Math.max(CARD_H + 16, 2 * r + lh + 28) };
}

function prepare(inp: { projects: MapProject[]; positions: Record<string, Pt>; groups: MapGroup[]; hand: Set<string>; everything?: boolean; aspect?: number; textScale?: number; measure?: Measure }) {
  const { projects, positions, groups } = inp;
  const ts = Math.max(1, Math.min(4, inp.textScale ?? 1.5)), A = inp.aspect && inp.aspect > 0.3 ? inp.aspect : ASPECT;
  const compact = projects.length > 20;
  const by = new Map(projects.map((p) => [p.name, p]));
  const inGroup = new Set(groups.flatMap((g) => g.members));
  const fixed = new Set<string>(projects.filter((p) => inGroup.has(p.name) || (!inp.everything && inp.hand.has(p.name))).map((p) => p.name));
  const placedAt = (n: string): Pt => positions[n] ?? { x: 0, y: 0 };
  const room = new Map(projects.map((p) => [p.name, roomFor(p, ts, compact, inp.measure)]));
  const boxAt = (c: Pt, n: string): Rect => { const r = room.get(n)!; return { x: c.x - r.bw / 2, y: c.y - r.bh / 2, w: r.bw, h: r.bh }; };
  // what new projects must keep clear of: the projects that stay and the groups
  const taken: Rect[] = [...fixed].map((n) => boxAt(centreOf(placedAt(n)), n));
  for (const g of groups) taken.push({ x: g.x, y: g.y, w: g.w, h: g.h });
  const nStay = taken.length;                                           // the first nStay of them never move: a ring steps round them
  const topLeft = (c: Pt): Pt => ({ x: snap(c.x - CARD_W / 2), y: snap(c.y - CARD_H / 2) });
  const hits = (r: Rect, m = 8): boolean => taken.some((q) => rectsHit(r, q, -m));
  return { projects, positions, groups, ts, A, compact, by, fixed, placedAt, room, boxAt, taken, nStay, topLeft, hits };
}

/** `n` points spaced evenly by length along an ellipse (width 2a, height 2a/A) from angle th0 through `span`. */
function arcPoints(c: Pt, a: number, A: number, n: number, th0: number, span: number, full: boolean): Pt[] {
  const M = 360, b = a / A, th: number[] = [], len: number[] = [0];
  for (let j = 0; j <= M; j++) {
    th.push(th0 + (span * j) / M);
    if (j) len.push(len[j - 1] + Math.hypot(a * (Math.cos(th[j]) - Math.cos(th[j - 1])), b * (Math.sin(th[j]) - Math.sin(th[j - 1]))));
  }
  const total = len[M], out: Pt[] = [];
  for (let i = 0; i < n; i++) {
    const t = ((full ? i : i + 0.5) * total) / n;
    let j = 1;
    while (j < M && len[j] < t) j++;
    const f = len[j] > len[j - 1] ? (t - len[j - 1]) / (len[j] - len[j - 1]) : 0;
    const q = th[j - 1] + (th[j] - th[j - 1]) * f;
    out.push({ x: c.x + a * Math.cos(q), y: c.y + b * Math.sin(q) });
  }
  return out;
}

/** Lay the projects out round `centre`: the projects that read it on a ring (an ellipse the shape of the picture), those
 *  linked to them on a second ring, everything else in an outer arc, projects not used by other projects outermost. Each ring
 *  is as small as it can be while no two names on it touch: the room each project needs (its name at the size it will be drawn)
 *  sets how far apart neighbours are, so rings grow with the number of projects and the width of their names. Readers are
 *  sorted by kind, so projects of one kind sit together. Only projects not placed by hand move (unless `everything`); a project
 *  inside a group always stays in it. Cards never overlap. Returns the new positions of the projects that moved only. Pure. */
export function arrangeAround(inp: ArrangeIn): ArrangeOut {
  const { projects, centre } = inp;
  const P = prepare(inp);
  const { by, fixed, placedAt, room, boxAt, taken, nStay, topLeft, A } = P;
  const C = by.get(centre);
  const empty: ArrangeOut = { positions: {}, moved: [], kept: projects.map((p) => p.name), rings: { readers: [], second: [], outer: [], walled: [] } };
  if (!C) return empty;

  // where the centre is: where it is, if it stays; else the middle of what is already there
  let anchor: Pt;
  if (fixed.has(centre)) anchor = centreOf(placedAt(centre));
  else {
    const stay = [...fixed].map((n) => centreOf(placedAt(n)));
    const all = stay.length ? stay : projects.map((p) => centreOf(placedAt(p.name)));
    const xs = all.map((p) => p.x), ys = all.map((p) => p.y);
    anchor = all.length ? { x: (Math.min(...xs) + Math.max(...xs)) / 2, y: (Math.min(...ys) + Math.max(...ys)) / 2 } : { x: 0, y: 0 };
    if (stay.length) {
      // beside what stays, clear of it: the rings (laid out once in free space) must fit between the right edge of what stays and the middle
      const dry = arrangeAround({ ...inp, groups: [], hand: new Set(), everything: true });
      const dc = centreOf(dry.positions[centre] ?? placedAt(centre));
      let reach = 0;
      for (const n of dry.moved) { const q = centreOf(dry.positions[n]); reach = Math.max(reach, dc.x - (q.x - room.get(n)!.bw / 2)); }
      anchor = { x: Math.max(...taken.map((q) => q.x + q.w)) + reach + 40, y: anchor.y };
    }
  }

  const links = (n: string): string[] => { const p = by.get(n)!; return [...new Set([...p.links, ...(p.reads ?? []), ...(p.read_by ?? [])])].filter((o) => by.has(o)); };
  const readers = projects.filter((p) => p.name !== centre && !isWalled(p) && ((C.read_by ?? []).includes(p.name) || C.links.includes(p.name))).map((p) => p.name);
  const rset = new Set(readers);
  const second = projects.filter((p) => p.name !== centre && !isWalled(p) && !rset.has(p.name) && readers.some((r) => links(r).includes(p.name))).map((p) => p.name);
  const sset = new Set(second);
  const walled = projects.filter((p) => p.name !== centre && isWalled(p)).map((p) => p.name);
  const wset = new Set(walled);
  const outer = projects.filter((p) => p.name !== centre && !rset.has(p.name) && !sset.has(p.name) && !wset.has(p.name)).map((p) => p.name);
  const kindOf = (n: string): string => by.get(n)!.kind ?? "￿";
  const byKind = (a: string, b: string): number => kindOf(a).localeCompare(kindOf(b)) || a.localeCompare(b);

  const out: Record<string, Pt> = {};
  const moved: string[] = [];
  const put = (n: string, tl: Pt): void => { out[n] = tl; moved.push(n); taken.push(boxAt({ x: tl.x + CARD_W / 2, y: tl.y + CARD_H / 2 }, n)); };
  if (!fixed.has(centre)) put(centre, topLeft(anchor));
  const centrePt = centreOf(out[centre] ?? placedAt(centre));
  const cRoom = room.get(centre)!;
  let prevA = 0;

  const ring = (names: string[], order: (a: string, b: string) => number, o: { th0: number; span: number; full: boolean; angleOf?: (n: string) => number }): void => {
    const todo = names.filter((n) => !fixed.has(n)).sort(order);
    if (!todo.length) return;
    const maxBw = Math.max(...todo.map((n) => room.get(n)!.bw)), maxBh = Math.max(...todo.map((n) => room.get(n)!.bh));
    const mine = [...todo];
    if (o.angleOf) mine.sort((x, y) => o.angleOf!(x) - o.angleOf!(y) || order(x, y));
    // every project on the ring at ring size `a`, or null when two of them (or one and something that stays) would touch
    const attempt = (a: number): { n: string; tl: Pt }[] | null => {
      const slots = arcPoints(centrePt, a, A, todo.length, o.th0, o.span, o.full).map((p) => ({ p, ang: norm(Math.atan2((p.y - centrePt.y) * A, p.x - centrePt.x)) }));
      if (o.angleOf) slots.sort((x, y) => x.ang - y.ang);
      const placed: { n: string; tl: Pt; box: Rect }[] = [];
      for (let i = 0; i < mine.length; i++) {
        const n = mine[i], rm = room.get(n)!;
        let c = slots[i].p, tl = topLeft(c), box = boxAt({ x: tl.x + CARD_W / 2, y: tl.y + CARD_H / 2 }, n);
        const stays = (): boolean => taken.slice(0, nStay).some((q) => rectsHit(box, q, -8));
        const clashes = (): boolean => stays() || taken.slice(nStay).some((q) => rectsHit(box, q, -8)) || placed.some((q) => rectsHit(box, q.box, -4));
        for (let s = 0; s < 8 && stays(); s++) {                         // something stays here: step outward along the ring's spoke
          const dx = c.x - centrePt.x, dy = (c.y - centrePt.y) * A, l = Math.hypot(dx, dy) || 1;
          c = { x: c.x + (dx / l) * rm.bh * 0.12, y: c.y + (dy / l / A) * rm.bh * 0.12 };
          tl = topLeft(c); box = boxAt({ x: tl.x + CARD_W / 2, y: tl.y + CARD_H / 2 }, n);
        }
        if (clashes()) return null;
        placed.push({ n, tl, box });
      }
      return placed;
    };
    // the smallest ring that keeps every name clear of its neighbours; then some air, so the picture is a constellation and not a knot
    let a = prevA ? prevA + 0.45 * A * maxBh : Math.max((cRoom.bw + maxBw) / 2, (A * (cRoom.bh + maxBh)) / 2) * 0.85;
    let got = attempt(a);
    for (let guard = 0; !got && guard < 400; guard++) { a *= 1.035; got = attempt(a); }
    if (!got) return;
    for (const f of [AIR, AIR + 0.06, AIR + 0.12, AIR + 0.2]) {
      const airy = attempt(a * f);
      if (airy) { got = airy; a *= f; break; }
    }
    for (const q of got) put(q.n, q.tl);
    prevA = a;
  };
  const angleAround = (n: string): number => {
    const parent = readers.find((r) => links(r).includes(n) && out[r]) ?? readers.find((r) => links(r).includes(n));
    const p = parent ? centreOf(out[parent] ?? placedAt(parent)) : centrePt;
    return norm(Math.atan2((p.y - centrePt.y) * A, p.x - centrePt.x));
  };

  ring(readers, byKind, { th0: -Math.PI / 2, span: 2 * Math.PI, full: true });
  ring(second, byKind, { th0: -Math.PI / 2 + 0.5, span: 2 * Math.PI, full: true, angleOf: angleAround });
  // unlinked projects in one outer arc (the lower half) rather than scattered; a long list takes the whole ring
  if (outer.length > 8) ring(outer, byKind, { th0: -Math.PI / 2 + 0.2, span: 2 * Math.PI, full: true });
  else ring(outer, byKind, { th0: 0.1 * Math.PI, span: 0.8 * Math.PI, full: false });
  ring(walled, byKind, { th0: -Math.PI / 2 + 0.3, span: 2 * Math.PI, full: true });
  const kept = projects.map((p) => p.name).filter((n) => !moved.includes(n));
  return { positions: out, moved, kept, rings: { readers, second, outer, walled } };
}

/** Gather the projects of each kind into their own loose cluster, the kind's name above it, the clusters in a grid sized by
 *  how many projects each holds. Inside a cluster, projects that are linked sit next to each other. Projects not used by
 *  other projects stand outside, in a row below. Only projects not placed by hand move (unless `everything`); a project in a
 *  group stays. Cards never overlap. Pure and deterministic. */
export function arrangeByKind(inp: ArrangeKindIn): ArrangeKindOut {
  const { projects } = inp;
  const P = prepare(inp);
  const { by, fixed, placedAt, room, taken, topLeft, A, ts } = P;
  const movable = projects.filter((p) => !fixed.has(p.name));
  const live = movable.filter((p) => !isWalled(p)), walled = movable.filter(isWalled).map((p) => p.name);
  const none: ArrangeKindOut = { positions: {}, moved: [], kept: projects.map((p) => p.name), clusters: [], walled: [] };
  if (!movable.length) return none;

  // clusters by kind, biggest first; projects with no kind last
  const groupsBy = new Map<string, MapProject[]>();
  for (const p of live) { const k = p.kind ?? ""; groupsBy.set(k, [...(groupsBy.get(k) ?? []), p]); }
  const kinds = [...groupsBy.keys()].sort((a, b) => (a === "" ? 1 : b === "" ? -1 : 0) || groupsBy.get(b)!.length - groupsBy.get(a)!.length || a.localeCompare(b));

  // inside a cluster: a chain that always continues to a linked project when it can, so linked projects are neighbours
  const chain = (ps: MapProject[]): MapProject[] => {
    const names = new Set(ps.map((p) => p.name));
    const nb = (p: MapProject): string[] => [...new Set([...p.links, ...(p.reads ?? []), ...(p.read_by ?? [])])].filter((o) => names.has(o) && o !== p.name);
    const deg = (p: MapProject): number => nb(p).length;
    const left = new Set(ps.map((p) => p.name));
    const order: MapProject[] = [];
    const rank = (a: MapProject, b: MapProject): number => deg(b) - deg(a) || (b.documents ?? 0) - (a.documents ?? 0) || a.name.localeCompare(b.name);
    while (left.size) {
      const last = order[order.length - 1];
      const near = last ? nb(last).filter((o) => left.has(o)).map((o) => by.get(o)!).sort(rank) : [];
      const next = near[0] ?? [...left].map((o) => by.get(o)!).sort(rank)[0];
      order.push(next);
      left.delete(next.name);
    }
    return order;
  };

  type Block = { kind: string; order: MapProject[]; cw: number; ch: number; cols: number; w: number; h: number; lab: number; outside?: boolean };
  const LAB = 22 * ts + 22;
  const blocks: Block[] = kinds.map((k) => {
    const order = chain(groupsBy.get(k)!);
    const cw = Math.max(...order.map((p) => room.get(p.name)!.bw)) + 8, ch = Math.max(...order.map((p) => room.get(p.name)!.bh)) + 6;
    const cols = Math.max(1, Math.min(order.length, Math.round(Math.sqrt((order.length * ch * 1.5) / cw))));
    const rows = Math.ceil(order.length / cols);
    return { kind: k, order, cw, ch, cols, w: cols * cw + (rows > 1 ? cw / 2 : 0), h: LAB + rows * ch, lab: LAB };
  });
  // projects not used by other projects stand outside the clusters: a block of their own, with no kind name, at the end
  if (walled.length) {
    const order = walled.map((n) => by.get(n)!);
    const cw = Math.max(...order.map((p) => room.get(p.name)!.bw)) + 40, ch = Math.max(...order.map((p) => room.get(p.name)!.bh)) + 10;
    const cols = Math.min(order.length, 3), rows = Math.ceil(order.length / cols);
    blocks.push({ kind: "", order, cw, ch, cols, w: cols * cw + (rows > 1 ? cw / 2 : 0), h: rows * ch, lab: 0, outside: true });
  }
  // the clusters in rows, each row about as wide as the picture's shape asks for
  const gapX = 120 + 20 * ts, gapY = 70 + 20 * ts;
  // try every row width that makes a different packing; keep the one whose shape is nearest the picture's
  const pack = (target: number) => {
    const rows: Block[][] = [[]];
    let used = 0;
    for (const b of blocks) {
      if (rows[rows.length - 1].length && used + b.w > target) { rows.push([]); used = 0; }
      rows[rows.length - 1].push(b);
      used += b.w + gapX;
    }
    const w = rows.map((r) => r.reduce((s, b) => s + b.w, 0) + (r.length - 1) * gapX);
    const h = rows.map((r) => Math.max(...r.map((b) => b.h)));
    const W = Math.max(...w), H = h.reduce((s, x) => s + x, 0) + (rows.length - 1) * gapY;
    return { rows, w, h, W, H, off: Math.abs(Math.log(W / H / A)) };
  };
  let best = pack(Math.max(...blocks.map((b) => b.w)));
  for (let i = 1; i <= blocks.length; i++) {
    const c = pack(Math.max(...blocks.map((b) => b.w)) + (i * (blocks.reduce((s, b) => s + b.w, 0) + gapX * blocks.length)) / blocks.length / 2);
    if (c.off < best.off - 1e-9) best = c;
  }
  const rowsOf = best.rows, rowW = best.w, rowH = best.h, totalW = best.W, totalH = best.H;

  const W = totalW, H = totalH;

  // where the whole picture goes: beside what stays, else where the projects were
  let cx: number, cy: number;
  const stay = [...fixed].map((n) => centreOf(placedAt(n)));
  if (stay.length) {
    const xs = stay.map((p) => p.x), ys = stay.map((p) => p.y);
    for (const g of inp.groups) xs.push(g.x + g.w);
    cx = Math.max(...xs) + 200 + W / 2; cy = (Math.min(...ys) + Math.max(...ys)) / 2;
  } else {
    const all = projects.map((p) => centreOf(placedAt(p.name)));
    const xs = all.map((p) => p.x), ys = all.map((p) => p.y);
    cx = (Math.min(...xs) + Math.max(...xs)) / 2; cy = (Math.min(...ys) + Math.max(...ys)) / 2;
  }
  const ox = cx - W / 2, oy = cy - H / 2;

  const out: Record<string, Pt> = {}, moved: string[] = [];
  const clusters: ArrangeKindOut["clusters"] = [];
  const put = (n: string, c: Pt): void => {
    const rm = room.get(n)!;
    let tl = topLeft(c);
    const box = (t: Pt): Rect => ({ x: t.x + CARD_W / 2 - rm.bw / 2, y: t.y + CARD_H / 2 - rm.bh / 2, w: rm.bw, h: rm.bh });
    if (P.hits(box(tl))) {                                              // something stays here: the nearest free spot
      search: for (let ring = 1; ring < 40; ring++) for (let i = 0; i < 16; i++) {
        const a = (i / 16) * 2 * Math.PI, t = topLeft({ x: c.x + Math.cos(a) * ring * 48, y: c.y + Math.sin(a) * ring * 48 });
        if (!P.hits(box(t))) { tl = t; break search; }
      }
    }
    out[n] = tl; moved.push(n); taken.push(box(tl));
  };
  let y = oy;
  rowsOf.forEach((row, ri) => {
    let x = ox + (W - rowW[ri]) / 2;
    for (const b of row) {
      const rows = Math.ceil(b.order.length / b.cols);
      b.order.forEach((p, i) => {
        const r = Math.floor(i / b.cols), c0 = i % b.cols, c = r % 2 ? b.cols - 1 - c0 : c0;
        put(p.name, { x: x + c * b.cw + b.cw / 2 + (r % 2 ? b.cw / 2 : 0) - 0, y: y + b.lab + r * b.ch + b.ch / 2 });
      });
      if (!b.outside) clusters.push({ kind: b.kind || null, names: b.order.map((p) => p.name) });
      x += b.w + gapX;
    }
    y += rowH[ri] + gapY;
  });
  const kept = projects.map((p) => p.name).filter((n) => !moved.includes(n));
  return { positions: out, moved, kept, clusters, walled };
}

/** Arrange, then settle: names keep their screen size, so how much room they need depends on the zoom the result is shown at.
 *  `run(ts)` arranges for names `ts` times their size at 100%; `zoomOf` says the zoom a result is fitted at. */
export function arrangeSettled<T>(run: (textScale: number) => T, zoomOf: (r: T) => number): T {
  let ts = 1.5, r = run(ts);
  for (let i = 0; i < 4; i++) {
    const want = Math.max(1, Math.min(4, 1.08 / Math.max(0.1, quantK(zoomOf(r)))));
    if (Math.abs(want - ts) < ts * 0.12) break;
    ts = want;
    r = run(ts);
  }
  return r;
}

/** The projects the person placed by hand: a saved position that no earlier "Arrange around" wrote. */
export function placedByHand(allNames: string[], engineFree: string[] | undefined, arranged: Set<string>): Set<string> {
  const free = new Set(engineFree ?? []);
  return new Set(allNames.filter((n) => !free.has(n) && !arranged.has(n)));
}
