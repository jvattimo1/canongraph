// cg355 - the Network view of the Projects map: sizes, activity, line thickness, arrowheads, label placement,
// Arrange around and its Undo, the remembered view switch, and that everything the Cards canvas does is still wired.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render } from "svelte/server";

vi.mock("../src/lib/api", async (orig) => ({
  ...(await orig<typeof import("../src/lib/api")>()),
  call: () => Promise.resolve({}),
  projectCard: { link: () => Promise.resolve({}) },
  projectMapApi: { get: () => Promise.resolve({}), set: () => Promise.resolve({}) },
}));

import * as L from "../src/lib/projectmap";
import * as N from "../src/lib/network";
import { many, wide } from "../src/mocks/projectmapScenarios";
import Screen from "../src/screens/Projects.svelte";
import { projectMap as M } from "../src/lib/stores/projectmap.svelte";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
const P = (name: string, o: Partial<L.MapProject> = {}): L.MapProject => ({ name, kind: null, status: "active", note: "", share: "linked", links: [], active: false, ...o });
const NOW = Date.parse("2026-12-01T12:00:00Z");
const daysAgo = (d: number): string => new Date(NOW - d * 86400000).toISOString();

// ── size ────────────────────────────────────────────────────────────────────────────────────────
describe("size by documents", () => {
  it("12 and 1,500 documents are both usable: inside the mock-up's range and clearly different", () => {
    const a = N.radiusFor(12), b = N.radiusFor(1500);
    expect(a).toBeGreaterThanOrEqual(N.R_MIN);
    expect(b).toBeLessThanOrEqual(N.R_MAX);
    expect(b - a).toBeGreaterThan(10);
    expect(a).toBeCloseTo(7.5, 0);
    expect(b).toBeCloseTo(22.3, 0);
  });
  it("grows with the count, never leaves the range, and copes with nothing", () => {
    let last = 0;
    for (const d of [0, 1, 12, 60, 120, 480, 1500, 20000, 10 ** 9]) {
      const r = N.radiusFor(d);
      expect(r).toBeGreaterThanOrEqual(last);
      expect(r).toBeGreaterThanOrEqual(N.R_MIN);
      expect(r).toBeLessThanOrEqual(N.R_MAX);
      last = r;
    }
    for (const bad of [undefined, null, -5, NaN]) expect(N.radiusFor(bad as number)).toBe(N.R_MIN);
  });
  it("zoomed out, circles keep room (at most 2.6 times) and names keep their size on screen; zoomed in, nothing is scaled", () => {
    expect(N.sizeFactor(1)).toBe(1);
    expect(N.sizeFactor(2)).toBe(1);
    expect(N.sizeFactor(0.2)).toBeCloseTo(2.6, 5);
    expect(N.textFactor(0.5) * 0.5).toBeCloseTo(1, 0);
    expect(N.textFactor(2)).toBe(1);
  });
});

// ── activity ────────────────────────────────────────────────────────────────────────────────────
describe("activity", () => {
  it("a halo within 7 days, normal between, faded from 90 days; no record is neither", () => {
    expect(N.activityOf(daysAgo(0), NOW)).toBe("recent");
    expect(N.activityOf(daysAgo(6.9), NOW)).toBe("recent");
    expect(N.activityOf(daysAgo(7), NOW)).toBe("normal");
    expect(N.activityOf(daysAgo(89), NOW)).toBe("normal");
    expect(N.activityOf(daysAgo(90), NOW)).toBe("stale");
    expect(N.activityOf(daysAgo(400), NOW)).toBe("stale");
    expect(N.activityOf(null, NOW)).toBe("normal");
    expect(N.activityOf(undefined, NOW)).toBe("normal");
    expect(N.activityOf("not a date", NOW)).toBe("normal");
  });
  it("says when in plain words", () => {
    expect(N.lastUsedWords(daysAgo(0.3), NOW)).toBe("today");
    expect(N.lastUsedWords(daysAgo(1.2), NOW)).toBe("yesterday");
    expect(N.lastUsedWords(daysAgo(5), NOW)).toBe("5 days ago");
    expect(N.lastUsedWords(daysAgo(95), NOW)).toBe("3 months ago");
    expect(N.lastUsedWords(null, NOW)).toBe("no record of use yet");
  });
});

// ── colours ─────────────────────────────────────────────────────────────────────────────────────
describe("colours by kind use existing tokens only", () => {
  it("lists only the kinds present, in the order of the kind list, and cycles past the palette", () => {
    const kinds = Array.from({ length: 14 }, (_, i) => `Kind ${i}`);
    const c = N.kindColours(kinds, kinds.slice(2, 13));
    expect(Object.keys(c)).toEqual(kinds.slice(2, 13));
    for (const v of Object.values(c)) expect(v).toMatch(/^var\(--type-[0-9]\)$/);
    expect(c["Kind 2"]).toBe(c["Kind 12"]);                      // 11 kinds, 10 colours: the first colour comes round again
    expect(new Set(Object.values(c)).size).toBe(N.KIND_TOKENS);
  });
  it("a kind the list no longer has still gets a colour; no kind is neutral; the tint is derived with color-mix", () => {
    expect(Object.keys(N.kindColours(["A"], ["A", "Old"]))).toEqual(["A", "Old"]);
    expect(N.colourOf(null, {})).toBe("var(--text-2)");
    expect(N.tintOf("var(--type-4)")).toBe("color-mix(in srgb, var(--type-4) 22%, var(--bg-1))");
  });
});

// ── thickness and words ─────────────────────────────────────────────────────────────────────────
describe("line thickness has three steps", () => {
  it("under 10, 10 to 39, 40 or more; unknown is the thinnest", () => {
    for (const [n, step] of [[0, 1], [9, 1], [10, 2], [39, 2], [40, 3], [86, 3], [5000, 3], [null, 1], [undefined, 1], [-3, 1]] as [number | null | undefined, N.Step][]) expect(N.thicknessStep(n), String(n)).toBe(step);
    expect(N.STEP_WIDTH[1]).toBeLessThan(N.STEP_WIDTH[2]);
    expect(N.STEP_WIDTH[2]).toBeLessThan(N.STEP_WIDTH[3]);
  });
  it("the hover label in the words of the brief", () => {
    expect(N.linkLabel("one", "Linden", "Hawthorn", 86)).toBe("Linden reads Hawthorn · 86 searches in the last 30 days");
    expect(N.linkLabel("both", "Larch", "Alder", 12)).toBe("Larch and Alder look in each other · 12 searches in the last 30 days");
    expect(N.linkLabel("one", "Linden", "Hawthorn", 1)).toBe("Linden reads Hawthorn · 1 search in the last 30 days");
    expect(N.linkLabel("one", "Linden", "Hawthorn", 0)).toBe("Linden reads Hawthorn · no searches in the last 30 days");
    expect(N.linkLabel("one", "Linden", "Hawthorn", null)).toBe("Linden reads Hawthorn");
    expect(N.linkLabel("both", "Larch", "Alder", null)).toBe("Larch and Alder look in each other");
  });
});

// ── the links ───────────────────────────────────────────────────────────────────────────────────
function geometry(projects: L.MapProject[], positions: Record<string, L.Pt>, k = 1) {
  const sf = N.sizeFactor(k);
  const centres = Object.fromEntries(projects.map((p) => [p.name, N.centreOf(positions[p.name])]));
  const radii = Object.fromEntries(projects.map((p) => [p.name, N.radiusFor(p.documents) * sf]));
  return { sf, centres, radii };
}
const W = wide();
const wideUse = N.usageIndex(W.use, "2026-10-20", W.projects);

describe("links", () => {
  const g = geometry(W.projects, W.positions);
  const links = N.buildLinks(W.projects, new Set(W.projects.map((p) => p.name)), g.centres, g.radii, wideUse, g.sf);
  it("every one-way line has its arrowhead, at the reader; a two-way line has none", () => {
    const one = links.filter((l) => l.kind === "one");
    expect(one.length).toBe(W.projects.flatMap((p) => p.reads ?? []).length);
    for (const l of one) {
      expect(l.head, l.key).not.toBeNull();
      expect(Number.isFinite(l.head!.tip.x) && Number.isFinite(l.head!.tip.y) && Number.isFinite(l.head!.angle)).toBe(true);
      const reader = g.centres[l.to], c = g.centres[l.from];
      // the tip is on the reader's side: nearer the reader than the source
      expect(Math.hypot(l.head!.tip.x - reader.x, l.head!.tip.y - reader.y)).toBeLessThan(Math.hypot(l.head!.tip.x - c.x, l.head!.tip.y - c.y));
      expect(N.headPath(l.head!.size)).toMatch(/^M0 0 L/);
    }
    for (const l of links.filter((x) => x.kind === "both")) expect(l.head).toBeNull();
  });
  it("every one-way line in a 60-project map, at any zoom, has its arrowhead", () => {
    const M = many();
    for (const k of [0.25, 0.5, 1, 2]) {
      const gg = geometry(M.projects, M.positions, k);
      const ls = N.buildLinks(M.projects, new Set(M.projects.map((p) => p.name)), gg.centres, gg.radii, N.usageIndex(M.use, "2026-10-20", M.projects), gg.sf);
      const one = ls.filter((l) => l.kind === "one");
      expect(one.length).toBeGreaterThan(5);
      expect(one.every((l) => l.head !== null)).toBe(true);
    }
  });
  it("thickness by questions, and only the top step is curved", () => {
    const by = Object.fromEntries(links.map((l) => [l.key, l]));
    expect(by["Hawthorn>Linden"].uses).toBe(86);
    expect(by["Hawthorn>Linden"].step).toBe(3);
    expect(by["Hawthorn>Linden"].curved).toBe(true);
    expect(by["Hawthorn>Linden"].d).toContain("Q");
    expect(by["Hawthorn>Rowan"].step).toBe(2);
    expect(by["Hawthorn>Aspen"].step).toBe(1);
    for (const l of links) expect(l.curved).toBe(l.step === 3);
    expect(by["Hawthorn>Linden"].width).toBeGreaterThan(by["Hawthorn>Rowan"].width);
    expect(by["Hawthorn>Rowan"].width).toBeGreaterThan(by["Hawthorn>Aspen"].width);
  });
  it("the label is the hover words, with the reader first", () => {
    const by = Object.fromEntries(links.map((l) => [l.key, l]));
    expect(by["Hawthorn>Linden"].label).toBe("Linden reads Hawthorn · 86 searches in the last 30 days");
    const two = links.find((l) => l.kind === "both" && l.from === "Alder" && l.to === "Larch") ?? links.find((l) => l.kind === "both" && l.key === "Alder|Larch");
    expect(two!.label).toBe("Alder and Larch look in each other · 47 searches in the last 30 days");
  });
  it("a link to a project that is not used by other projects is dashed (muted)", () => {
    const sor = links.find((l) => l.key.includes("Sorrel"))!;
    expect(sor.muted).toBe(true);
    expect(links.filter((l) => !l.key.includes("Sorrel")).every((l) => !l.muted)).toBe(true);
  });
  it("with no counts at all there is no thickness and no count in the label", () => {
    const none = N.usageIndex([], null, W.projects);
    const ls = N.buildLinks(W.projects, new Set(W.projects.map((p) => p.name)), g.centres, g.radii, none, g.sf);
    for (const l of ls) { expect(l.uses).toBeNull(); expect(l.step).toBe(1); expect(l.curved).toBe(false); expect(l.label).not.toContain("question"); }
    expect(ls.filter((l) => l.kind === "one").every((l) => l.head)).toBe(true);
  });
  it("a hidden project takes its lines with it", () => {
    const shown = new Set(W.projects.map((p) => p.name).filter((n) => n !== "Hawthorn"));
    expect(N.buildLinks(W.projects, shown, g.centres, g.radii, wideUse, g.sf).some((l) => l.key.includes("Hawthorn"))).toBe(false);
  });
  it("lines start and end at the circles' edges, never inside them", () => {
    for (const l of links) {
      const [s, e] = [l.poly[0], l.poly[l.poly.length - 1]];
      const a = g.centres[l.kind === "one" ? l.from : l.from], b = g.centres[l.to];
      expect(Math.hypot(s.x - a.x, s.y - a.y)).toBeGreaterThanOrEqual(g.radii[l.from] - 0.5);
      expect(Math.hypot(e.x - b.x, e.y - b.y)).toBeGreaterThanOrEqual(g.radii[l.to] - 0.5);
    }
  });
});

// ── names ───────────────────────────────────────────────────────────────────────────────────────
describe("names", () => {
  it("a long name is cut with an ellipsis, a short one is left alone", () => {
    expect(N.truncateName("Hawthorn")).toBe("Hawthorn");
    const t = N.truncateName("Operating model and organisation design for the retail client");
    expect(t.length).toBeLessThanOrEqual(N.NAME_MAX);
    expect(t.endsWith("…")).toBe(true);
    expect(t).not.toContain("—");
  });
});

/** An independent check: does any placed name touch a circle, a line or another name? */
function overlaps(labels: Map<string, N.Placed | null>, circles: N.Circle[], lines: L.Pt[][]): string[] {
  const out: string[] = [];
  const placed = [...labels.entries()].filter((e): e is [string, N.Placed] => !!e[1]);
  for (let i = 0; i < placed.length; i++) for (let j = i + 1; j < placed.length; j++) {
    const a = placed[i][1].rect, b = placed[j][1].rect;
    if (a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h) out.push(`${placed[i][0]} x ${placed[j][0]}`);
  }
  for (const [id, p] of placed) {
    const r = p.rect;
    for (const c of circles) {
      const nx = Math.max(r.x, Math.min(c.x, r.x + r.w)), ny = Math.max(r.y, Math.min(c.y, r.y + r.h));
      if (Math.hypot(c.x - nx, c.y - ny) < c.r) out.push(`${id} on a circle`);
    }
    for (const l of lines) for (let i = 0; i + 1 < l.length; i++) for (let t = 0; t <= 1; t += 0.05) {
      const x = l[i].x + (l[i + 1].x - l[i].x) * t, y = l[i].y + (l[i + 1].y - l[i].y) * t;
      if (x > r.x && x < r.x + r.w && y > r.y && y < r.y + r.h) { out.push(`${id} on a line`); t = 2; i = l.length; }
    }
  }
  return out;
}

function labelling(projects: L.MapProject[], positions: Record<string, L.Pt>, k: number, selected: string | null = null) {
  const g = geometry(projects, positions, k);
  const tf = N.textFactor(k), fs = 12.5 * tf, fs2 = 10.5 * tf;
  const use = N.usageIndex(wideUse.known ? W.use : [], "2026-10-20", projects);
  const links = N.buildLinks(projects, new Set(projects.map((p) => p.name)), g.centres, g.radii, use, g.sf);
  const live = projects.filter((p) => !L.isWalled(p));
  const circles = live.map((p) => ({ x: g.centres[p.name].x, y: g.centres[p.name].y, r: g.radii[p.name] + 4 * g.sf }));
  const items = live.map((p) => ({
    id: p.name, cx: g.centres[p.name].x, cy: g.centres[p.name].y, r: g.radii[p.name] + (selected === p.name ? 5 * g.sf : 0),
    w: Math.max(N.textWidth(N.truncateName(p.name), fs, true), N.textWidth(String(p.documents ?? ""), fs2)), h: fs + fs2 * 1.3 + fs * 0.25, priority: g.radii[p.name],
  }));
  const lines = links.map((l) => l.poly);
  return { g, items, circles, lines, labels: N.placeLabels(items, { circles, lines }, 6 * g.sf, 2 * g.sf) };
}

describe("label placement", () => {
  it("no name overlaps another name, a circle or a line (14 projects, every zoom)", () => {
    for (const k of [0.3, 0.45, 0.7, 1, 1.6]) {
      const r = labelling(W.projects, W.positions, k, "Linden");
      expect(overlaps(r.labels, r.circles, r.lines), `k=${k}`).toEqual([]);
      const placed = [...r.labels.values()].filter(Boolean).length;
      expect(placed, `k=${k}`).toBeGreaterThanOrEqual(k >= 1 ? 12 : 8);
    }
  });
  it("no name overlaps anything in a 60-project map, and the selected and open-now ones keep their names", () => {
    const M = many();
    for (const k of [0.25, 0.33, 0.6, 1, 2]) {
      const r = labelling(M.projects, M.positions, k);
      expect(overlaps(r.labels, r.circles, r.lines), `k=${k}`).toEqual([]);
    }
    const r = labelling(M.projects, M.positions, 0.33, "Garnet");
    expect(r.labels.get("Garnet")).not.toBeNull();
  });
  it("a name sits beside its own circle, close to it", () => {
    const r = labelling(W.projects, W.positions, 1);
    for (const it of r.items) {
      const p = r.labels.get(it.id);
      if (!p) continue;
      const nx = Math.max(p.rect.x, Math.min(it.cx, p.rect.x + p.rect.w)), ny = Math.max(p.rect.y, Math.min(it.cy, p.rect.y + p.rect.h));
      expect(Math.hypot(it.cx - nx, it.cy - ny), it.id).toBeLessThan(it.r + 40);
    }
  });
  it("is the same every time, and a name with no free place gets none instead of a bad one", () => {
    const a = labelling(W.projects, W.positions, 1), b = labelling(W.projects, W.positions, 1);
    expect([...a.labels.entries()]).toEqual([...b.labels.entries()]);
    const boxed = N.placeLabels([{ id: "x", cx: 0, cy: 0, r: 10, w: 60, h: 28, priority: 1 }], { circles: [], rects: [{ x: -400, y: -400, w: 800, h: 800 }] });
    expect(boxed.get("x")).toBeNull();
  });
  it("kind names never overlap a project, a name or a line, stay near their projects and inside the picture", () => {
    const k = 0.6;
    const r = labelling(W.projects, W.positions, k);
    const tf = N.textFactor(k), fs2 = 10.5 * tf;
    const inUse = L.kindsInUse(W.projects);
    const live = W.projects.filter((p) => !L.isWalled(p));
    const ks = inUse.map((kind) => ({ kind, pts: live.filter((p) => p.kind === kind).map((p) => r.g.centres[p.name]), w: N.textWidth(kind.toUpperCase(), fs2) * 1.18, h: fs2 * 1.2 }));
    const taken = [...r.labels.values()].filter((x): x is N.Placed => !!x).map((x) => x.rect);
    const ext = Object.values(W.positions);
    const m = 48 * tf;
    const within = { x: Math.min(...ext.map((q) => q.x)) - m, y: Math.min(...ext.map((q) => q.y)) - m, w: 0, h: 0 };
    within.w = Math.max(...ext.map((q) => q.x + L.CARD_W)) + m - within.x; within.h = Math.max(...ext.map((q) => q.y + L.CARD_H)) + m - within.y;
    const out = N.placeKindLabels(ks, { circles: r.circles, lines: r.lines }, taken, 4, within);
    expect([...out.values()].filter(Boolean).length).toBeGreaterThanOrEqual(3);
    for (const [kind, rect] of out) {
      if (!rect) continue;
      const as = new Map([[kind, { rect, anchor: "start" as const, x: rect.x }]]);
      expect(overlaps(as, r.circles, r.lines), kind).toEqual([]);
      for (const t of taken) expect(rect.x < t.x + t.w && t.x < rect.x + rect.w && rect.y < t.y + t.h && t.y < rect.y + rect.h, `${kind} on a name`).toBe(false);
      expect(rect.x >= within.x && rect.x + rect.w <= within.x + within.w && rect.y >= within.y && rect.y + rect.h <= within.y + within.h, `${kind} outside`).toBe(true);
      const pts = ks.find((q) => q.kind === kind)!.pts;
      const cx = pts.reduce((s, q) => s + q.x, 0) / pts.length, cy = pts.reduce((s, q) => s + q.y, 0) / pts.length;
      expect(Math.hypot(rect.x + rect.w / 2 - cx, rect.y + rect.h / 2 - cy)).toBeLessThan(900);
    }
  });
});

// ── Arrange around ──────────────────────────────────────────────────────────────────────────────
describe("Arrange around", () => {
  const base = { projects: W.projects, positions: W.positions, groups: W.groups };
  const merged = (r: N.ArrangeOut) => ({ ...W.positions, ...r.positions });
  const dist = (a: L.Pt, b: L.Pt) => Math.hypot(a.x - b.x, a.y - b.y);

  it("with no choice, the project read by the most others is the middle", () => {
    expect(N.defaultCentre(W.projects)).toBe("Hawthorn");
    expect(N.defaultCentre([])).toBeNull();
    expect(N.defaultCentre([P("A", { share: "off" })])).toBeNull();
  });
  it("readers on a ring, projects linked to them on a second ring, the rest outside, walled projects outermost", () => {
    const r = N.arrangeAround({ ...base, centre: "Hawthorn", hand: new Set(), everything: true });
    expect(new Set(r.rings.readers)).toEqual(new Set(["Aspen", "Linden", "Rowan", "Tamarisk", "Willow"]));
    expect(new Set(r.rings.second)).toEqual(new Set(["Elder", "Sorrel"].filter((n) => n !== "Sorrel")));   // Sorrel is walled: outermost
    expect(r.rings.walled).toEqual(["Sorrel"]);
    expect(r.rings.outer).toContain("Hazel");
    const all = merged(r);
    const c = N.centreOf(all.Hawthorn);
    const d = (n: string) => N.ellipseDist(N.centreOf(all[n]), c);          // rings are ellipses the shape of the picture
    const maxReader = Math.max(...r.rings.readers.map(d)), minSecond = Math.min(...r.rings.second.map(d));
    const outer = r.rings.outer.filter((n) => r.moved.includes(n));         // the group's three projects stay where they are
    const maxOuter = Math.max(...outer.map(d)), minOuter = Math.min(...outer.map(d));
    expect(maxReader).toBeLessThan(minSecond);
    expect(maxReader).toBeLessThan(minOuter);
    expect(d("Sorrel")).toBeGreaterThanOrEqual(maxOuter - 1);
    // the readers sit on one ring: the same distance (within snapping)
    const ds = r.rings.readers.map(d);
    expect(Math.max(...ds) - Math.min(...ds)).toBeLessThan(0.1 * Math.max(...ds));
  });
  it("cards never overlap each other or a group", () => {
    for (const everything of [true, false]) for (const centre of ["Hawthorn", "Alder", "Cedar"]) {
      const r = N.arrangeAround({ ...base, centre, hand: new Set(["Hazel", "Cedar"]), everything });
      expect(L.layoutProblems(merged(r), W.groups), `${centre} ${everything}`).toEqual([]);
    }
    const M = many();
    const r = N.arrangeAround({ projects: M.projects, positions: M.positions, groups: [], centre: N.defaultCentre(M.projects)!, hand: new Set(), everything: true });
    expect(r.moved.length).toBe(60);
    expect(L.layoutProblems(r.positions, [])).toEqual([]);
  });
  it("moves only projects the person did not place, unless they say rearrange everything", () => {
    const hand = new Set(["Hazel", "Cedar", "Birch"]);
    const some = N.arrangeAround({ ...base, centre: "Hawthorn", hand });
    for (const n of hand) { expect(some.moved).not.toContain(n); expect(some.positions[n]).toBeUndefined(); expect(some.kept).toContain(n); }
    const all = N.arrangeAround({ ...base, centre: "Hawthorn", hand, everything: true });
    for (const n of hand) expect(all.moved).toContain(n);
  });
  it("a project inside a group stays in it, even when everything is rearranged", () => {
    const r = N.arrangeAround({ ...base, centre: "Hawthorn", hand: new Set(), everything: true });
    for (const n of ["Larch", "Alder", "Juniper"]) expect(r.positions[n]).toBeUndefined();
  });
  it("a centre that is placed by hand stays where it is, and the ring forms round it", () => {
    const r = N.arrangeAround({ ...base, centre: "Hawthorn", hand: new Set(["Hawthorn"]) });
    expect(r.positions.Hawthorn).toBeUndefined();
    const c = N.centreOf(W.positions.Hawthorn);
    const readers = r.rings.readers.map((n) => N.ellipseDist(N.centreOf(r.positions[n]), c));
    expect(Math.max(...readers) - Math.min(...readers)).toBeLessThan(0.1 * Math.max(...readers));
  });
  it("is the same every time; an unknown centre moves nothing", () => {
    const a = N.arrangeAround({ ...base, centre: "Hawthorn", hand: new Set() }), b = N.arrangeAround({ ...base, centre: "Hawthorn", hand: new Set() });
    expect(a).toEqual(b);
    const none = N.arrangeAround({ ...base, centre: "Nobody", hand: new Set() });
    expect(none.moved).toEqual([]);
    expect(none.positions).toEqual({});
  });
  it("knows which projects the person placed by hand", () => {
    expect([...N.placedByHand(["A", "B", "C", "D"], ["A"], new Set(["B"]))]).toEqual(["C", "D"]);
    expect([...N.placedByHand(["A"], undefined, new Set())]).toEqual(["A"]);
  });
});

// ── the store: the remembered switch, and Undo ──────────────────────────────────────────────────
function stubStorage(init: Record<string, string> = {}) {
  const mem = new Map(Object.entries(init));
  vi.stubGlobal("localStorage", { getItem: (k: string) => mem.get(k) ?? null, setItem: (k: string, v: string) => void mem.set(k, v), removeItem: (k: string) => void mem.delete(k) });
  return mem;
}
async function freshStore() {
  vi.resetModules();
  return (await import("../src/lib/stores/projectmap.svelte")).projectMap;
}
const data = (): L.MapData => ({ projects: W.projects, positions: { ...W.positions }, groups: W.groups, kinds: [], starter_kinds: [], statuses: ["active", "closed"], active: "Larch", placed: W.projects.map((p) => p.name) });

describe("the view switch is remembered", () => {
  beforeEach(() => vi.unstubAllGlobals());
  it("Network is the default; the choice is kept beside Map / List and read back after a restart", async () => {
    const mem = stubStorage();
    const a = await freshStore();
    expect(a.layoutMode).toBe("network");
    a.setLayoutMode("cards");
    expect(mem.get("cg.projects.layout")).toBe("cards");
    expect((await freshStore()).layoutMode).toBe("cards");
    (await freshStore()).setLayoutMode("network");
    expect((await freshStore()).layoutMode).toBe("network");
  });
  it("the legend's open or closed state is remembered too; open to begin with", async () => {
    const mem = stubStorage();
    const a = await freshStore();
    expect(a.legendOpen).toBe(true);
    a.setLegend(false);
    expect(mem.get("cg.projects.legend")).toBe("closed");
    expect((await freshStore()).legendOpen).toBe(false);
  });
  it("storage that throws is not an error", async () => {
    vi.stubGlobal("localStorage", { getItem: () => { throw new Error("blocked"); }, setItem: () => { throw new Error("blocked"); } });
    const a = await freshStore();
    expect(a.layoutMode).toBe("network");
    expect(() => a.setLayoutMode("cards")).not.toThrow();
  });
});

describe("Arrange around can be undone", () => {
  it("puts every moved project back where it was, and the arranged ones are not 'placed by hand'", async () => {
    stubStorage();
    const s = await freshStore();
    s.data = data();
    const before = { ...s.data!.positions };
    const r = N.arrangeAround({ ...base2(), centre: "Hawthorn", hand: new Set() });
    const prev: Record<string, L.Pt> = {};
    for (const n of r.moved) prev[n] = before[n];
    s.applyArrange("Hawthorn", r.positions, prev, []);
    for (const n of r.moved) expect(s.data!.positions[n]).toEqual(r.positions[n]);
    expect(s.arranged.sort()).toEqual([...r.moved].sort());
    expect(s.data!.placed).not.toContain("Hawthorn");
    expect(s.undoArrange()).toBe(true);
    expect(s.data!.positions).toEqual(before);
    expect(s.lastArrange).toBeNull();
    expect(s.undoArrange()).toBe(false);
    // not placed by hand before, still not by hand after the undo
    expect([...N.placedByHand(W.projects.map((p) => p.name), [], new Set(s.arranged))].sort()).toEqual(["Alder", "Juniper", "Larch"]);   // only the group's, which never moved
  });
  it("a project the person had placed, moved on request, is theirs again after Undo; moving one by hand takes it off the arranged list", async () => {
    stubStorage();
    const s = await freshStore();
    s.data = { ...data(), placed: W.projects.map((p) => p.name).filter((n) => n !== "Hazel") };
    const r = N.arrangeAround({ ...base2(), centre: "Hawthorn", hand: new Set(["Hazel"]), everything: true });
    const prev: Record<string, L.Pt> = {};
    for (const n of r.moved) prev[n] = s.data!.positions[n];
    s.applyArrange("Hawthorn", r.positions, prev, ["Hazel"]);
    expect(s.arranged).toContain("Hazel");
    s.undoArrange();
    expect(s.arranged).not.toContain("Hazel");
    s.applyArrange("Hawthorn", r.positions, prev, []);
    s.layout({ positions: { Linden: { x: 5, y: 5 } } });                   // the person drags Linden
    expect(s.arranged).not.toContain("Linden");
    expect(s.arranged).toContain("Rowan");
  });
});
const base2 = () => ({ projects: W.projects, positions: W.positions, groups: W.groups });

// ── the screen ──────────────────────────────────────────────────────────────────────────────────
const mapData = (): L.MapData => ({ ...data(), placed: [], link_use: W.use, link_use_since: "2026-10-20" });

describe("the screen draws the network", () => {
  beforeEach(() => vi.unstubAllGlobals());
  async function html(opts: { selected?: string | null; mode?: "network" | "cards"; d?: L.MapData } = {}) {
    M.data = opts.d ?? mapData();
    M.status = "loaded";
    M.selected = opts.selected ?? null;
    M.view = "map";
    M.layoutMode = opts.mode ?? "network";
    M.legendOpen = true;
    return render(Screen, { props: {} }).body;
  }
  it("a circle for each project, a line for each link, an arrowhead on every one-way line", async () => {
    const h = await html();
    expect((h.match(/data-testid="network-node"/g) ?? []).length).toBe(14);
    expect((h.match(/data-testid="line"/g) ?? []).length).toBe(4);
    const oneWay = (h.match(/data-testid="line-one-way"/g) ?? []).length;
    expect(oneWay).toBe(5);
    expect((h.match(/data-testid="arrowhead"/g) ?? []).length).toBe(oneWay);
    expect(h).toContain("Linden reads Hawthorn · 86 searches in the last 30 days. Press Enter to remove it.");
    expect(h).toContain("Alder and Larch look in each other");
    expect(h).not.toContain('data-testid="project-card"');
  });
  it("glow for the recently used, nothing for the rest; a closed project is dashed; the open one has its marker", async () => {
    const h = await html();
    const halos = (h.match(/data-testid="halo"/g) ?? []).length;
    expect(halos).toBeGreaterThan(5);
    expect(halos).toBeLessThan(14);
    expect(h).toContain('data-activity="stale"');
    expect((h.match(/data-testid="open-now"/g) ?? []).length).toBe(1);
    expect(h).toMatch(/class="pnode[^"]*closed[^"]*"/);
    expect(h).toContain("640 · open now");
  });
  it("a project not used by other projects: set apart in a hatched box with its words, and it cannot be linked", async () => {
    const h = await html();
    expect((h.match(/data-testid="wall-box"/g) ?? []).length).toBe(1);
    expect(h).toContain("Not used by other projects.");                 // in its accessible name
    expect(h).toContain("Not used by");
    expect(h).toContain("other projects");
    const sorrel = h.slice(h.indexOf('data-card="Sorrel"'));
    expect(sorrel.slice(0, sorrel.indexOf("</g>")).includes('data-testid="handle"')).toBe(false);
    expect((h.match(/data-testid="handle"/g) ?? []).length).toBe(13);
  });
  it("groups are drawn as regions with their name; kind names and the legend are there", async () => {
    const h = await html();
    expect(h).toContain("Retail client");
    expect(h).toContain('data-testid="kind-name"');
    expect(h).toContain('data-testid="legend-body"');
    for (const w of ["Size:", "Glow:", "line:", "Arrow:", "Dashed circle:", "Hatched box:", "Colour:"]) expect(h).toContain(w);
    const kinds = h.slice(h.indexOf('data-testid="legend-kinds"'));
    for (const k of ["Technology due diligence", "Carve-out / separation", "Cost take-out", "Methods and playbooks"]) expect(kinds).toContain(k);
    expect(kinds).not.toContain("Merger integration");                    // the legend lists only kinds present
  });
  it("the legend can be closed", async () => {
    await html();
    M.legendOpen = false;
    const h = render(Screen, { props: {} }).body;
    expect(h).not.toContain('data-testid="legend-body"');
    expect(h).toContain("Show legend");
  });
  it("the side panel says what the project holds and the questions across each link", async () => {
    const h = await html({ selected: "Linden" });
    expect(h).toContain("480 documents · last used");
    expect(h).toContain("86 searches in the last 30 days");
    expect(h).toContain("Reads");
  });
  it("Cards is today's canvas, unchanged: cards, no circles, no key", async () => {
    const h = await html({ mode: "cards" });
    expect((h.match(/data-testid="project-card"/g) ?? []).length).toBe(14);
    expect(h).not.toContain('data-testid="network-node"');
    expect(h).not.toContain('data-testid="legend"');
    expect(h).not.toContain('data-testid="arrange"');
    expect(h).toContain('marker-end="url(#pm-arrow)"');
  });
  it("the switch is there beside Map / List, and Arrange around is only in Network", async () => {
    const h = await html();
    expect(h).toContain('data-testid="layout-network"');
    expect(h).toContain('data-testid="layout-cards"');
    expect(h).toContain('data-testid="view-map"');
    expect(h).toContain('data-testid="arrange"');
  });
  it("list view is unchanged", async () => {
    await html();
    M.view = "list";
    expect((render(Screen, { props: {} }).body.match(/data-testid="list-row"/g) ?? []).length).toBe(14);
  });
  it("renders with no counts at all (older engine): no counts, no thickness note", async () => {
    const h = await html({ d: { ...mapData(), link_use: undefined, link_use_since: undefined }, selected: "Linden" });
    expect(h).not.toContain("searches in the last 30 days");
    expect(h).toContain("Linden reads Hawthorn. Press Enter to remove it.");
    expect(h).toContain("None counted yet");
  });
  it("a single project says what to do", async () => {
    const h = await html({ d: { ...mapData(), projects: [P("Larch")], positions: { Larch: { x: 0, y: 0 } }, groups: [] } });
    expect(h).toContain(L.ONE_PROJECT);
  });
});

describe("everything Cards does is wired in Network", () => {
  const s = src("screens/Projects.svelte");
  const node = s.slice(s.indexOf('<g class="pnode"'), s.indexOf("</svg>", s.indexOf('<g class="pnode"')));
  it("select, open, drag, draw a link, key moves and L, as on a card", () => {
    expect(node).toContain("onpointerdown={(e) => startCard(e, p)}");
    expect(node).toContain("M.selected = p.name;");
    expect(node).toContain("onkeydown={(e) => cardKey(e, p)}");
    expect(node).toContain("ondblclick={() => void openProject(p.name)}");
    expect(node).toContain("tryLink(f, p.name)");
    expect(node).toContain("onpointerdown={(e) => startLine(e, p)}");
    expect(node).toContain("data-card={p.name}");
    expect(node).toContain('role="button" tabindex="0"');
  });
  it("a line can be removed from the picture (Enter or click) and from the side panel", () => {
    expect(s).toMatch(/tryUnread\(l\.to, l\.from\)/);
    expect(s).toMatch(/tryUnlink\(l\.from, l\.to\)/);
    expect(s).toContain("onclick={() => tryUnread(sel.name, o)}");
    expect(s).toContain("onclick={() => tryUnlink(sel.name, o)}");
  });
  it("groups are added, moved, renamed and deleted in both pictures with the same code; filters, zoom and fit are shared", () => {
    expect(s.match(/data-testid="group-rename"/g)?.length).toBe(1);
    expect(s.match(/data-testid="group-delete"/g)?.length).toBe(1);
    expect(s).toContain("onclick={addGroup}");
    expect(s).toContain('data-testid="fit"');
    expect(s).toContain('data-testid="kind-filter"');
    expect(s).toContain('data-testid="status-filter"');
  });
  it("positions are one saved layout: the circle's middle is the card's middle", () => {
    expect(N.centreOf({ x: 0, y: 0 })).toEqual({ x: L.CARD_W / 2, y: L.CARD_H / 2 });
    expect(src("lib/network.ts")).not.toMatch(/projectMapApi|\.layout\(/);
  });
  it("Arrange around goes through the store (one write of positions), never touches a link", () => {
    const n = src("lib/network.ts");
    expect(n).not.toMatch(/projectCard|\.link\(/);
    expect(s).toContain("M.applyArrange(");
  });
});

describe("page rules for the network", () => {
  const files = ["screens/Projects.svelte", "lib/network.ts", "lib/stores/projectmap.svelte.ts", "mocks/projectmap.ts", "mocks/projectmapScenarios.ts"];
  it("text is text, no em dash, no new colours, no motion", () => {
    for (const f of files) {
      const s = src(f);
      expect(s, f).not.toMatch(/innerHTML|\{@html|insertAdjacentHTML|outerHTML/);
      expect(s, f).not.toContain("—");
    }
    for (const f of ["screens/Projects.svelte", "lib/network.ts"]) {
      const s = src(f);
      expect(s, f).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
      expect(s, f).not.toMatch(/rgba?\(|hsla?\(/);
      expect(s, f).not.toMatch(/@keyframes|animation:|transition:/);
    }
  });
  it("the words on screen are project, link, group, map, reads (never node, edge, graph, memory, profile, neuron, brain)", () => {
    const s = src("screens/Projects.svelte");
    const markup = s.slice(s.indexOf('<div class="pm"'), s.indexOf("<style>"));
    const text = markup.replace(/<!--[\s\S]*?-->/g, "").replace(/\{[^}]*\}/g, " ").replace(/\b(data-testid|class|aria-label|title|id|for|data-[a-z-]+|aria-controls)="[^"]*"/g, " ");
    expect(text).not.toMatch(/\b(node|nodes|edge|edges|graph|memory|profile|neuron|neurons|brain)\b/i);
    const n = src("lib/network.ts");
    const code = n.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "").replace(/\s\/\/ .*$/gm, "");
    const strings = (code.match(/"(?:[^"\\\n]|\\.)*"|`(?:[^`\\]|\\.)*`/g) ?? []).join(" ");
    expect(strings).not.toMatch(/\b(node|edge|graph|memory|profile|neuron|brain)\b/i);
  });
  it("the one-way arrowhead and the hover label come from the same pure code the tests above check", () => {
    const s = src("screens/Projects.svelte");
    expect(s).toContain("layoutAt(");
    expect(src("lib/network.ts")).toContain("buildLinks(");
    expect(s).toContain("headPath(l.head.size)");
    expect(s).toContain("{#if l.head}");
  });
});
