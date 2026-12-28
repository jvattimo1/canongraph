// cg344 - the project map: pure helpers (no DOM, no store). The screen is screens/Projects.svelte, the
// store is lib/stores/projectmap.svelte.ts, the engine side is canongraph/projectmap.py.
//
// THE RULE: a line is a permission, a group is a picture. Nothing in this file about groups
// (`dropCard`, `moveGroup`, `resizeGroup`, `renameGroup`, `removeGroup`) produces a link; links come
// only from the two confirmed actions in the screen (`linkQuestion` / `unlinkQuestion`).

import type { ProjectShare } from "./api";

export interface MapProject {
  name: string;
  kind: string | null;
  kind_by?: "reading" | "person" | null;
  status: "active" | "closed";
  note: string;
  share: ProjectShare;
  links: string[];
  /** cg348: one-way links as in force (both cards agree). `reads`: projects this one reads; `read_by`: projects that read it. */
  reads?: string[];
  read_by?: string[];
  /** A one-sided leftover: `side` "reads" = this project says it reads `name`; "read_by" = it says `name` reads it. */
  broken?: { name: string; side: "reads" | "read_by" }[];
  active: boolean;
  read?: boolean;
  documents?: number;
  /** cg355: when the project was last asked something (a UTC time), or null when nothing is recorded. */
  last_used?: string | null;
}
export interface MapGroup { id: string; name: string; x: number; y: number; w: number; h: number; members: string[] }
export interface Pt { x: number; y: number }
export interface MapData {
  projects: MapProject[];
  positions: Record<string, Pt>;
  placed?: string[];
  groups: MapGroup[];
  kinds: string[];
  starter_kinds: string[];
  statuses: string[];
  active: string | null;
  /** cg355: searches in the last 30 days that crossed each link (a < b for two-way; `a` reads `b` for one-way). */
  link_use?: { a: string; b: string; uses_30d: number }[];
  /** the first day anything was counted, or null: with null there are no counts to show */
  link_use_since?: string | null;
}

export const CARD_W = 200;
export const CARD_H = 104;
export const SNAP = 8;
export const STEP = 16;
export const BIG_STEP = 80;
export const MIN_GROUP = 120;
export const WALLED = "Not used by other projects";
export const NOTE_MAX = 280;
export const KIND_MAX = 60;

export const snap = (v: number): number => Math.round(v / SNAP) * SNAP;

/** One line, at most `cap` characters: what the engine keeps (it cleans again). */
export function oneLine(s: string, cap: number): string {
  return String(s ?? "").replace(/[\u0000-\u001f\u007f-\u009f\u2028\u2029]+/g, " ").replace(/ {2,}/g, " ").trim().slice(0, cap).trim();
}

export const isWalled = (p: MapProject | undefined | null): boolean => !!p && p.share === "off";
export const isClosed = (p: MapProject | undefined | null): boolean => !!p && p.status === "closed";

/** May a line be drawn from `a` to `b`? The engine refuses too; this says why before asking. */
export function canLink(a: string, b: string, projects: MapProject[]): { ok: true } | { ok: false; reason: string } {
  const A = projects.find((p) => p.name === a);
  const B = projects.find((p) => p.name === b);
  if (!A || !B) return { ok: false, reason: "That project is not on the map." };
  if (a === b) return { ok: false, reason: "A project cannot be linked to itself." };
  if (isWalled(A)) return { ok: false, reason: `${a} is set to "${WALLED}", so it cannot be linked. Change its sharing first.` };
  if (isWalled(B)) return { ok: false, reason: `${b} is set to "${WALLED}", so it cannot be linked. Change its sharing first.` };
  if (linkChoices(a, b, projects).length === 0) return { ok: false, reason: `${a} and ${b} are already linked that way.` };
  return { ok: true };
}

export const linkQuestion = (a: string, b: string): string => `Link ${a} and ${b}? Searches in each will also look in the other.`;
export const unlinkQuestion = (a: string, b: string): string => `Remove the link between ${a} and ${b}? Searches in each will no longer look in the other.`;

/** Every linked pair once, in a stable order. A link is two-way, so a pair listed from either side counts. */
export function pairs(projects: MapProject[]): [string, string][] {
  const have = new Set(projects.map((p) => p.name));
  const seen = new Set<string>();
  const out: [string, string][] = [];
  for (const p of projects) {
    for (const o of p.links) {
      if (!have.has(o) || o === p.name) continue;
      const [a, b] = p.name.localeCompare(o) <= 0 ? [p.name, o] : [o, p.name];
      const key = `${a}\u0000${b}`;
      if (!seen.has(key)) { seen.add(key); out.push([a, b]); }
    }
  }
  return out.sort((x, y) => x[0].localeCompare(y[0]) || x[1].localeCompare(y[1]));
}

export const center = (p: Pt): Pt => ({ x: p.x + CARD_W / 2, y: p.y + CARD_H / 2 });

export type Side = "top" | "bottom" | "left" | "right";
const sideMid = (p: Pt, s: Side): Pt =>
  s === "top" ? { x: p.x + CARD_W / 2, y: p.y } : s === "bottom" ? { x: p.x + CARD_W / 2, y: p.y + CARD_H }
  : s === "left" ? { x: p.x, y: p.y + CARD_H / 2 } : { x: p.x + CARD_W, y: p.y + CARD_H / 2 };
const SIDES: Side[] = ["top", "right", "bottom", "left"];

/** Does the segment pass through the inside of the card at `card` (touching its edge does not count)? */
function crossesCard(p1: Pt, p2: Pt, card: Pt): boolean {
  const e = 1;
  const x0 = card.x + e, x1 = card.x + CARD_W - e, y0 = card.y + e, y1 = card.y + CARD_H - e;
  let t0 = 0, t1 = 1;
  const dx = p2.x - p1.x, dy = p2.y - p1.y;
  for (const [pp, qq] of [[-dx, p1.x - x0], [dx, x1 - p1.x], [-dy, p1.y - y0], [dy, y1 - p1.y]] as [number, number][]) {
    if (pp === 0) { if (qq < 0) return false; continue; }
    const r = qq / pp;
    if (pp < 0) { if (r > t1) return false; if (r > t0) t0 = r; }
    else { if (r < t0) return false; if (r < t1) t1 = r; }
  }
  return t0 < t1;
}

/** Where a line between two cards starts and ends: the middle of the side of each card nearest the other,
 *  never a corner. Of the side pairs, the shortest one that does not cross either card is used. */
export function linkAnchors(a: Pt, b: Pt): { from: Pt; to: Pt; fromSide: Side; toSide: Side } {
  let best: { from: Pt; to: Pt; fromSide: Side; toSide: Side; d: number; clear: boolean } | null = null;
  for (const sa of SIDES) for (const sb of SIDES) {
    const from = sideMid(a, sa), to = sideMid(b, sb);
    const d = Math.hypot(from.x - to.x, from.y - to.y);
    const clear = !crossesCard(from, to, a) && !crossesCard(from, to, b);
    if (!best || (clear && !best.clear) || (clear === best.clear && d < best.d - 0.001)) best = { from, to, fromSide: sa, toSide: sb, d, clear };
  }
  return { from: best!.from, to: best!.to, fromSide: best!.fromSide, toSide: best!.toSide };
}

export function linePath(a: Pt, b: Pt): { x1: number; y1: number; x2: number; y2: number } {
  const { from, to } = linkAnchors(a, b);
  return { x1: from.x, y1: from.y, x2: to.x, y2: to.y };
}

/** How many of a project's links lead to a project the filters are hiding. */
export function hiddenLinkCount(p: MapProject, all: MapProject[], shownNames: Set<string>): number {
  const have = new Set(all.map((x) => x.name));
  return allLinkedNames(p).filter((o) => o !== p.name && have.has(o) && !shownNames.has(o)).length;
}
export const hiddenLinkNote = (n: number): string => `Also linked to ${n} ${n === 1 ? "project" : "projects"} not shown`;

/** A line is kept but reads nothing when either end has sharing off. Returns the names that have it off. */
export function sharingOffNames(a: string, b: string, projects: MapProject[]): string[] {
  return [a, b].filter((n) => isWalled(projects.find((p) => p.name === n)));
}
export const lineIsMuted = (a: string, b: string, projects: MapProject[]): boolean => sharingOffNames(a, b, projects).length > 0;
/** The words beside a linked project in the side panel, or null when the link is in use. */
export function notInUseNote(self: string, other: string, projects: MapProject[]): string | null {
  const off = sharingOffNames(self, other, projects);
  return off.length ? `not in use: sharing is off for ${off.join(" and ")}` : null;
}

// ── layout: nothing overlaps, a group holds all its cards ───────────────────────────────────────

export const GROUP_HEAD = 36;
export const GAP = 16;
interface Box { x: number; y: number; w: number; h: number }
const cardBox = (p: Pt): Box => ({ x: p.x, y: p.y, w: CARD_W, h: CARD_H });
const hit = (a: Box, b: Box, gap = 0): boolean => a.x < b.x + b.w + gap && b.x < a.x + a.w + gap && a.y < b.y + b.h + gap && b.y < a.y + a.h + gap;
const inside = (inner: Box, outer: Box): boolean => inner.x >= outer.x && inner.y >= outer.y && inner.x + inner.w <= outer.x + outer.w && inner.y + inner.h <= outer.y + outer.h;

/** Every problem in a layout, in words: two cards overlapping, two groups overlapping, a group not holding a
 *  member card (below its title), a card sitting across the edge of a group it is not in. */
export function layoutProblems(positions: Record<string, Pt>, groups: MapGroup[]): string[] {
  const out: string[] = [];
  const names = Object.keys(positions).sort();
  for (let i = 0; i < names.length; i++) for (let j = i + 1; j < names.length; j++)
    if (hit(cardBox(positions[names[i]]), cardBox(positions[names[j]]))) out.push(`cards ${names[i]} and ${names[j]} overlap`);
  for (let i = 0; i < groups.length; i++) for (let j = i + 1; j < groups.length; j++)
    if (hit(groups[i], groups[j])) out.push(`groups ${groups[i].name} and ${groups[j].name} overlap`);
  for (const g of groups) {
    const body: Box = { x: g.x, y: g.y + GROUP_HEAD, w: g.w, h: g.h - GROUP_HEAD };
    for (const m of g.members) if (positions[m] && !inside(cardBox(positions[m]), body)) out.push(`group ${g.name} does not hold ${m}`);
    for (const n of names) if (!g.members.includes(n) && hit(cardBox(positions[n]), g)) out.push(`card ${n} overlaps group ${g.name}`);
  }
  return out;
}

/** Grow each group (never shrink it) so it holds every member card below its title. */
export function containMembers(groups: MapGroup[], positions: Record<string, Pt>): MapGroup[] {
  return groups.map((g) => {
    let x0 = g.x, y0 = g.y, x1 = g.x + g.w, y1 = g.y + g.h;
    for (const m of g.members) {
      const p = positions[m];
      if (!p) continue;
      x0 = Math.min(x0, p.x - SNAP); y0 = Math.min(y0, p.y - GROUP_HEAD - SNAP);
      x1 = Math.max(x1, p.x + CARD_W + SNAP); y1 = Math.max(y1, p.y + CARD_H + SNAP);
    }
    return { ...g, x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
  });
}

function firstFree(want: Pt, w: number, h: number, taken: Box[]): Pt {
  const start = { x: snap(want.x), y: snap(want.y) };
  for (let ring = 0; ring < 60; ring++) {
    for (let r = 0; r <= ring; r++) {
      for (const c of [{ x: start.x + ring * STEP * 2, y: start.y + r * STEP * 2 }, { x: start.x + r * STEP * 2, y: start.y + ring * STEP * 2 }]) {
        if (!taken.some((t) => hit({ x: c.x, y: c.y, w, h }, t, GAP))) return c;
      }
    }
  }
  return start;
}

/** A spot for a card that has none yet: clear of every card and group (a card is never put inside a group). */
export function freeCardSpot(want: Pt, positions: Record<string, Pt>, groups: MapGroup[]): Pt {
  return firstFree(want, CARD_W, CARD_H, [...Object.values(positions).map(cardBox), ...groups]);
}

/** A spot for a new group box of w by h: clear of every card and group. */
export function freeGroupSpot(want: Pt, w: number, h: number, positions: Record<string, Pt>, groups: MapGroup[]): Pt {
  return firstFree(want, w, h, [...Object.values(positions).map(cardBox), ...groups]);
}

export interface View { x: number; y: number; k: number }

/** Pan and zoom that show every card and group in a viewport of the given size. */
export function fitView(positions: Pt[], groups: MapGroup[], w: number, h: number, pad = 40): View {
  const xs: number[] = [], ys: number[] = [];
  for (const p of positions) { xs.push(p.x, p.x + CARD_W); ys.push(p.y, p.y + CARD_H); }
  for (const g of groups) { xs.push(g.x, g.x + g.w); ys.push(g.y, g.y + g.h); }
  if (!xs.length || w <= 0 || h <= 0) return { x: 0, y: 0, k: 1 };
  const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
  const k = Math.max(0.2, Math.min(1.25, (w - 2 * pad) / (x1 - x0 || 1), (h - 2 * pad) / (y1 - y0 || 1)));
  return { k, x: (w - (x1 - x0) * k) / 2 - x0 * k, y: (h - (y1 - y0) * k) / 2 - y0 * k };
}

export const clampZoom = (k: number): number => Math.max(0.1, Math.min(2.5, k));

/** Zoom about a point of the viewport, keeping the spot under it still. */
export function zoomAt(v: View, k2: number, px: number, py: number): View {
  const k = clampZoom(k2);
  const wx = (px - v.x) / v.k, wy = (py - v.y) / v.k;
  return { k, x: px - wx * k, y: py - wy * k };
}

/** An arrow key moves a focused card (or box) by a small step, or a big one with Shift. */
export function arrowMove(p: Pt, key: string, big = false): Pt | null {
  const s = big ? BIG_STEP : STEP;
  switch (key) {
    case "ArrowLeft": return { x: p.x - s, y: p.y };
    case "ArrowRight": return { x: p.x + s, y: p.y };
    case "ArrowUp": return { x: p.x, y: p.y - s };
    case "ArrowDown": return { x: p.x, y: p.y + s };
    default: return null;
  }
}

// ── groups: pictures only ───────────────────────────────────────────────────────────────────────

export const newGroup = (at: Pt, n: number): MapGroup => ({
  id: `g${Date.now().toString(36)}${n}`, name: "New group", x: snap(at.x), y: snap(at.y), w: 480, h: 280, members: [],
});

/** The group whose box holds the middle of a card at `pos`, else null (the smallest if several). */
export function groupAt(pos: Pt, groups: MapGroup[]): MapGroup | null {
  const c = center(pos);
  const hit = groups.filter((g) => c.x >= g.x && c.x <= g.x + g.w && c.y >= g.y && c.y <= g.y + g.h);
  return hit.sort((a, b) => a.w * a.h - b.w * b.h)[0] ?? null;
}

/** A card was dropped at `pos`: it belongs to the group it was dropped into, and to no other. */
export function dropCard(groups: MapGroup[], name: string, pos: Pt): MapGroup[] {
  const into = groupAt(pos, groups);
  return groups.map((g) => {
    const without = g.members.filter((m) => m !== name);
    return { ...g, members: into && g.id === into.id ? [...without, name] : without };
  });
}

/** A group moved by (dx, dy): its members move with it. Returns the new box list and positions. */
export function moveGroup(groups: MapGroup[], positions: Record<string, Pt>, id: string, dx: number, dy: number):
  { groups: MapGroup[]; positions: Record<string, Pt> } {
  const g = groups.find((x) => x.id === id);
  if (!g) return { groups, positions };
  const next = { ...positions };
  for (const m of g.members) if (next[m]) next[m] = { x: snap(next[m].x + dx), y: snap(next[m].y + dy) };
  return { groups: groups.map((x) => (x.id === id ? { ...x, x: snap(x.x + dx), y: snap(x.y + dy) } : x)), positions: next };
}

export const resizeGroup = (groups: MapGroup[], id: string, w: number, h: number): MapGroup[] =>
  groups.map((g) => (g.id === id ? { ...g, w: Math.max(MIN_GROUP, snap(w)), h: Math.max(MIN_GROUP, snap(h)) } : g));

export const renameGroup = (groups: MapGroup[], id: string, name: string): MapGroup[] =>
  groups.map((g) => (g.id === id ? { ...g, name: oneLine(name, KIND_MAX) || "Group" } : g));

export const removeGroup = (groups: MapGroup[], id: string): MapGroup[] => groups.filter((g) => g.id !== id);

// ── filters, kinds, words ───────────────────────────────────────────────────────────────────────

export interface Filters { kind: string; status: "all" | "active" | "closed" }
export const NO_FILTER: Filters = { kind: "", status: "all" };

export function visibleProjects(projects: MapProject[], f: Filters): MapProject[] {
  return projects.filter((p) => (!f.kind || (p.kind ?? "") === f.kind) && (f.status === "all" || p.status === f.status));
}

/** The kinds a project's select offers: the list, plus the old word a removed kind left behind. */
export function kindOptions(kinds: string[], current: string | null): string[] {
  return current && !kinds.includes(current) ? [...kinds, current] : kinds;
}

/** The kinds in use, for the filter (a removed kind a project still carries is in it). */
export function kindsInUse(projects: MapProject[]): string[] {
  return [...new Set(projects.map((p) => p.kind).filter((k): k is string => !!k))].sort((a, b) => a.localeCompare(b));
}

export const STATUS_WORD: Record<"active" | "closed", string> = { active: "Active", closed: "Closed" };

export function shareWords(s: ProjectShare): string {
  if (s === "off") return WALLED;
  if (s === "open") return "Any of my projects I have also opened up";
  return "Only the projects linked on the map";
}

export const countLine = (shown: number, all: number): string =>
  shown === all ? `${all} ${all === 1 ? "project" : "projects"}` : `Showing ${shown} of ${all}`;

export const ONE_PROJECT = "You have one project. As you add more, arrange and link them here.";

/** The closed list (a project the person can reopen from the map). */
export const closedNames = (projects: MapProject[]): string[] => projects.filter(isClosed).map((p) => p.name);

// ── cg348: one-way links ("A reads B": B feeds A) ───────────────────────────────────────────────
// A pair is linked both ways, one way (one direction) or not at all. Knowledge flows from the project
// that is read (the source) to the project that reads it; the arrow on the map points the same way.

export type LinkDirection = "both" | "reads";
export interface LinkChoice { direction: LinkDirection; from: string; other: string; text: string }

export const readsLabel = (reader: string, source: string): string => `${reader} reads ${source}`;
export const LINK_QUESTION = "How should these be linked?";

const wordsBoth = "Both ways: searches in each also look in the other";
const wordsReads = (reader: string, source: string): string =>
  `${reader} reads ${source}: searches in ${reader} also look in ${source}. ${source} never looks in ${reader}.`;

/** The ways a line between `a` and `b` may be made, in plain words, given how they are linked now.
 *  Empty when there is nothing to choose (an unknown pair, or the pair is already linked every way offered). */
export function linkChoices(a: string, b: string, projects: MapProject[]): LinkChoice[] {
  const A = projects.find((p) => p.name === a), B = projects.find((p) => p.name === b);
  if (!A || !B || a === b) return [];
  const twoWay = A.links.includes(b);
  const aReadsB = (A.reads ?? []).includes(b), bReadsA = (B.reads ?? []).includes(a);
  const out: LinkChoice[] = [];
  if (!twoWay) out.push({ direction: "both", from: a, other: b, text: wordsBoth });
  // a pair that is already one-way cannot be made one-way the other way round: remove it first
  if (!aReadsB && !bReadsA) {
    out.push({ direction: "reads", from: a, other: b, text: wordsReads(a, b) });
    out.push({ direction: "reads", from: b, other: a, text: wordsReads(b, a) });
  }
  return out;
}

/** What changing the pair replaces, in words, or "" when it replaces nothing. */
export function replacesNote(a: string, b: string, direction: LinkDirection, projects: MapProject[]): string {
  const A = projects.find((p) => p.name === a), B = projects.find((p) => p.name === b);
  if (!A || !B) return "";
  if (direction === "reads" && A.links.includes(b)) return `This replaces the link in both ways between ${a} and ${b}.`;
  if (direction === "both" && ((A.reads ?? []).includes(b) || (B.reads ?? []).includes(a))) {
    const [r, s] = (A.reads ?? []).includes(b) ? [a, b] : [b, a];
    return `This replaces the link where ${r} reads ${s}.`;
  }
  return "";
}

export const unreadQuestion = (reader: string, source: string): string =>
  `Remove the link where ${reader} reads ${source}? Searches in ${reader} will no longer look in ${source}.`;

/** Every one-way link once, as {source, reader}: the arrow points from the source to the reader. A pair also
 *  linked both ways is drawn as the two-way line only. */
export function oneWayPairs(projects: MapProject[]): { source: string; reader: string }[] {
  const have = new Set(projects.map((p) => p.name));
  const out: { source: string; reader: string }[] = [];
  const seen = new Set<string>();
  for (const p of projects) {
    for (const s of p.reads ?? []) {
      if (!have.has(s) || s === p.name || p.links.includes(s)) continue;
      const k = `${s}\u0000${p.name}`;
      if (!seen.has(k)) { seen.add(k); out.push({ source: s, reader: p.name }); }
    }
  }
  return out.sort((x, y) => x.source.localeCompare(y.source) || x.reader.localeCompare(y.reader));
}

/** The "Linked to" cell of the list view, in words. */
export function linkedToWords(p: MapProject): string {
  const parts: string[] = [];
  if (p.links.length) parts.push(`Both ways: ${p.links.join(", ")}`);
  if (p.reads?.length) parts.push(`Reads: ${p.reads.join(", ")}`);
  if (p.read_by?.length) parts.push(`Read by: ${p.read_by.join(", ")}`);
  return parts.join(". ");
}

/** A one-sided leftover, in words, for the side panel (with a Remove beside it). */
export const brokenWords = (self: string, b: { name: string; side: "reads" | "read_by" }): string =>
  b.side === "reads" ? `${self} says it reads ${b.name}, but ${b.name} does not agree. Nothing is shared.`
    : `${b.name} says it reads ${self}, but ${self} does not agree. Nothing is shared.`;

/** Does a one-way link hide at either end of the filters? Counted with the two-way ones. */
export const allLinkedNames = (p: MapProject): string[] => [...new Set([...p.links, ...(p.reads ?? []), ...(p.read_by ?? [])])];
