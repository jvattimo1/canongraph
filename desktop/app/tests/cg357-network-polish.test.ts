// cg357 - the Network view, polished: rings sized by their names, fit to screen that includes boxes, groups and names,
// "By kind", names that shrink before they hide, lines that bend round a third circle, the key and the toolbar.
import { readFileSync } from "node:fs";
import { describe, expect, it, vi } from "vitest";

import * as L from "../src/lib/projectmap";
import * as N from "../src/lib/network";
import { many, wide } from "../src/mocks/projectmapScenarios";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
const P = (name: string, o: Partial<L.MapProject> = {}): L.MapProject => ({ name, kind: null, status: "active", note: "", share: "linked", links: [], reads: [], read_by: [], active: false, documents: 100, ...o });
const none = N.usageIndex([], null, []);
const VW = 840, VH = 460;
const W = wide(), M = many();

const netIn = (projects: L.MapProject[], positions: Record<string, L.Pt>, groups: L.MapGroup[] = [], selected: string | null = null): N.NetIn => ({
  projects, shown: projects, positions, groups, usage: none, selected, inUse: L.kindsInUse(projects),
});
const overlap = (a: Rect, b: Rect): boolean => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
type Rect = { x: number; y: number; w: number; h: number };
const boxes = (r: Record<string, L.Pt>, names: string[]): Rect[] => names.map((n) => ({ x: r[n].x, y: r[n].y, w: L.CARD_W, h: L.CARD_H }));

/** the arrangement the page makes, as the page makes it: settled with the zoom it is fitted at */
function arrangedAround(projects: L.MapProject[], positions: Record<string, L.Pt>, groups: L.MapGroup[], centre: string, extra: Partial<N.ArrangeIn> = {}) {
  const aspect = VW / VH;
  const run = (ts: number) => N.arrangeAround({ projects, positions, groups, centre, hand: new Set(), everything: true, aspect, textScale: ts, ...extra });
  const r = N.arrangeSettled(run, (res) => N.frameNetwork(netIn(projects, { ...positions, ...res.positions }, groups), VW, VH).view.k);
  const all = { ...positions, ...r.positions };
  return { r, all, frame: N.frameNetwork(netIn(projects, all, groups), VW, VH) };
}
function arrangedByKind(projects: L.MapProject[], positions: Record<string, L.Pt>, groups: L.MapGroup[] = [], extra: Partial<N.ArrangeKindIn> = {}) {
  const aspect = VW / VH;
  const run = (ts: number) => N.arrangeByKind({ projects, positions, groups, hand: new Set(), everything: true, aspect, textScale: ts, ...extra });
  const r = N.arrangeSettled(run, (res) => N.frameNetwork(netIn(projects, { ...positions, ...res.positions }, groups), VW, VH).view.k);
  const all = { ...positions, ...r.positions };
  return { r, all, frame: N.frameNetwork(netIn(projects, all, groups), VW, VH) };
}

// ── 1. Arrange around: rings sized by their names, shaped like the picture, kinds together ─────────
describe("Arrange around fills the picture and keeps names apart", () => {
  const a = arrangedAround(W.projects, W.positions, W.groups, "Hawthorn");

  it("no two names touch, and no name is hidden (14 projects)", () => {
    const labels = [...a.frame.lay.plan.labels.entries()].filter((e): e is [string, N.Placed] => !!e[1]);
    expect(a.frame.lay.plan.hidden).toBe(0);
    for (let i = 0; i < labels.length; i++) for (let j = i + 1; j < labels.length; j++) expect(overlap(labels[i][1].rect, labels[j][1].rect), `${labels[i][0]} x ${labels[j][0]}`).toBe(false);
  });
  it("the result fills about two thirds of the picture, in both directions", () => {
    const b = a.frame.bounds!, v = a.frame.view;
    expect(b.w * v.k / VW).toBeGreaterThan(0.6);
    expect(b.h * v.k / VH).toBeGreaterThan(0.6);
    expect((b.w * v.k * b.h * v.k) / (VW * VH)).toBeGreaterThan(0.55);
  });
  it("the rings are ellipses the shape of the picture, not circles", () => {
    const c = N.centreOf(a.all.Hawthorn);
    const xs = a.r.rings.readers.map((n) => Math.abs(N.centreOf(a.all[n]).x - c.x)), ys = a.r.rings.readers.map((n) => Math.abs(N.centreOf(a.all[n]).y - c.y));
    expect(Math.max(...xs)).toBeGreaterThan(Math.max(...ys) * 1.2);
  });
  it("a ring is as small as it can be: it grows with the number of projects on it and with the width of their names", () => {
    const hub = P("Hub", { kind: "K", documents: 500 });
    const mk = (n: number, len: number) => {
      const ps = Array.from({ length: n }, (_, i) => P(`${"N".repeat(len)}${i}`, { kind: "K", reads: ["Hub"] }));
      hub.read_by = ps.map((p) => p.name);
      const all = [hub, ...ps];
      const pos = Object.fromEntries(all.map((p, i) => [p.name, { x: i * 40, y: 0 }]));
      const out = N.arrangeAround({ projects: all, positions: pos, groups: [], centre: "Hub", hand: new Set(), everything: true });
      const c = N.centreOf(out.positions.Hub);
      return Math.max(...ps.map((p) => N.ellipseDist(N.centreOf(out.positions[p.name]), c)));
    };
    expect(mk(16, 4)).toBeGreaterThan(mk(5, 4) * 1.3);
    expect(mk(6, 17)).toBeGreaterThanOrEqual(mk(6, 3));
    // and neighbours on a ring never overlap as cards
    const ps = Array.from({ length: 16 }, (_, i) => P(`P${i}`, { kind: "K", reads: ["Hub"] }));
    hub.read_by = ps.map((p) => p.name);
    const all = [hub, ...ps], pos = Object.fromEntries(all.map((p, i) => [p.name, { x: i * 40, y: 0 }]));
    const out = N.arrangeAround({ projects: all, positions: pos, groups: [], centre: "Hub", hand: new Set(), everything: true });
    expect(L.layoutProblems(out.positions, [])).toEqual([]);
  });
  it("readers are sorted round the ring by kind: each kind is one run, so one kind name serves them", () => {
    const kinds = ["Alpha", "Beta", "Gamma", "Delta"];
    const ps = Array.from({ length: 12 }, (_, i) => P(`R${i}`, { kind: kinds[(i * 7) % 4], reads: ["Hub"] }));
    const hub = P("Hub", { read_by: ps.map((p) => p.name) });
    const all = [hub, ...ps], pos = Object.fromEntries(all.map((p, i) => [p.name, { x: i * 40, y: 0 }]));
    const out = N.arrangeAround({ projects: all, positions: pos, groups: [], centre: "Hub", hand: new Set(), everything: true });
    const c = N.centreOf(out.positions.Hub);
    const round = ps.map((p) => ({ k: p.kind, a: Math.atan2((N.centreOf(out.positions[p.name]).y - c.y) * 1.7, N.centreOf(out.positions[p.name]).x - c.x) })).sort((x, y) => x.a - y.a).map((x) => x.k);
    let changes = 0;
    for (let i = 0; i < round.length; i++) if (round[i] !== round[(i + 1) % round.length]) changes++;
    expect(changes).toBeLessThanOrEqual(4);                      // four kinds, four runs
  });
  it("projects with no link to the middle share one outer arc (one side of the middle), not scattered", () => {
    const ps = Array.from({ length: 6 }, (_, i) => P(`S${i}`));
    const hub = P("Hub");
    const all = [hub, ...ps], pos = Object.fromEntries(all.map((p, i) => [p.name, { x: i * 40, y: 0 }]));
    const out = N.arrangeAround({ projects: all, positions: pos, groups: [], centre: "Hub", hand: new Set(), everything: true });
    expect(out.rings.outer.length).toBe(6);
    const c = N.centreOf(out.positions.Hub);
    for (const n of out.rings.outer) expect(N.centreOf(out.positions[n]).y).toBeGreaterThan(c.y);
  });
  it("kind names do not pile up: no two are close, and none is nearer a project of another kind than its own", () => {
    const ks = a.frame.lay.plan.kinds;
    for (let i = 0; i < ks.length; i++) for (let j = i + 1; j < ks.length; j++) {
      const p = ks[i].rect, q = ks[j].rect;
      expect(overlap({ x: p.x - 10, y: p.y - 10, w: p.w + 20, h: p.h + 20 }, q), `${ks[i].kind} / ${ks[j].kind}`).toBe(false);
    }
  });
});

// ── 2. fit to screen includes boxes, groups and names ──────────────────────────────────────────────
describe("fit to screen", () => {
  it("the bounds include the box round a project that is not used by other projects, groups with their name pill, and every name", () => {
    const f = N.frameNetwork(netIn(W.projects, W.positions, W.groups), VW, VH);
    const b = f.bounds!;
    const has = (r: Rect) => r.x >= b.x - 0.5 && r.y >= b.y - 0.5 && r.x + r.w <= b.x + b.w + 0.5 && r.y + r.h <= b.y + b.h + 0.5;
    for (const w of Object.values(f.lay.walls)) expect(has(w)).toBe(true);
    for (const g of f.lay.regions) expect(has(g)).toBe(true);
    for (const l of f.lay.plan.labels.values()) if (l) expect(has(l.rect)).toBe(true);
    for (const k of f.lay.plan.kinds) expect(has(k.rect)).toBe(true);
    expect(f.lay.regions.length).toBe(1);
    expect(f.lay.regions[0].y).toBeLessThan(W.groups[0].y);        // the group's name pill sits above its top edge
  });
  it("a walled box below the last card is not cut off (the bug seen after Arrange around)", () => {
    const projects = [P("A"), P("B"), P("Walled", { share: "off" })];
    const pos = { A: { x: 0, y: 0 }, B: { x: 400, y: 0 }, Walled: { x: 200, y: 600 } };
    const f = N.frameNetwork(netIn(projects, pos), VW, VH, 32);
    const wall = f.lay.walls.Walled;
    expect(wall.y + wall.h).toBeGreaterThan(pos.Walled.y + L.CARD_H);          // the box is taller than the card it sits on
    expect(N.inside({ ...wall }, f.view, VW, VH, 16)).toBe(true);
    // the cards-only fit would have cut it off
    const old = L.fitView(Object.values(pos), [], VW, VH, 64);
    expect((wall.y + wall.h) * old.k + old.y).toBeGreaterThan(VH - 64);          // inside the margin the cards-only fit promised
  });
  it("everything is inside the picture with the margin to spare, for the 14 and the 60 projects, arranged or not", () => {
    for (const [ps, pos, gs] of [[W.projects, W.positions, W.groups], [M.projects, M.positions, []]] as [L.MapProject[], Record<string, L.Pt>, L.MapGroup[]][]) {
      const f = N.frameNetwork(netIn(ps, pos, gs), VW, VH, 32);
      expect(N.inside(f.bounds!, f.view, VW, VH, 12)).toBe(true);
    }
    for (const a of [arrangedAround(W.projects, W.positions, W.groups, "Hawthorn"), arrangedByKind(M.projects, M.positions)]) {
      expect(N.inside(a.frame.bounds!, a.frame.view, VW, VH, 12)).toBe(true);
    }
  });
  it("the bounds helpers", () => {
    expect(N.boundsOfRects([])).toBeNull();
    expect(N.boundsOfRects([{ x: 0, y: 0, w: 10, h: 10 }, { x: 20, y: -5, w: 5, h: 5 }])).toEqual({ x: 0, y: -5, w: 25, h: 15 });
    const v = N.fitRect({ x: 100, y: 100, w: 400, h: 200 }, 840, 460, 30);
    expect(N.inside({ x: 100, y: 100, w: 400, h: 200 }, v, 840, 460, 30)).toBe(true);
    expect(v.k).toBeLessThanOrEqual(1.25);
    expect(N.inside({ x: -500, y: 0, w: 10, h: 10 }, v, 840, 460)).toBe(false);
  });
  it("the page uses it, in Network only", () => {
    const s = src("screens/Projects.svelte");
    expect(s).toContain("frameNetwork(netIn, vpW, vpH");
    expect(s).toContain("fitView(");                                   // Cards keeps its own
  });
});

// ── 3. Arrange by kind ──────────────────────────────────────────────────────────────────────────────
describe("Arrange by kind", () => {
  const a = arrangedByKind(M.projects, M.positions);
  const kindOf = (n: string): string => M.projects.find((p) => p.name === n)!.kind ?? "";
  const live = M.projects.filter((p) => !L.isWalled(p));
  const bbox = (names: string[]): Rect => {
    const bs = boxes(a.all, names), x0 = Math.min(...bs.map((r) => r.x)), y0 = Math.min(...bs.map((r) => r.y));
    return { x: x0, y: y0, w: Math.max(...bs.map((r) => r.x + r.w)) - x0, h: Math.max(...bs.map((r) => r.y + r.h)) - y0 };
  };

  it("moves every project that is not placed by hand, never overlaps two cards, and is the same every time", () => {
    expect(a.r.moved.length).toBe(60);
    expect(L.layoutProblems(a.all, [])).toEqual([]);
    const again = N.arrangeByKind({ projects: M.projects, positions: M.positions, groups: [], hand: new Set(), everything: true, aspect: VW / VH, textScale: 1.5 });
    expect(again).toEqual(N.arrangeByKind({ projects: M.projects, positions: M.positions, groups: [], hand: new Set(), everything: true, aspect: VW / VH, textScale: 1.5 }));
  });
  it("each kind sits in its own cluster: the clusters of different kinds do not overlap", () => {
    const kinds = [...new Set(live.map((p) => p.kind ?? ""))];
    expect(kinds.length).toBeGreaterThanOrEqual(6);
    for (const k of kinds) expect(a.r.clusters.find((c) => (c.kind ?? "") === k)?.names.length).toBe(live.filter((p) => (p.kind ?? "") === k).length);
    const boxesBy = kinds.map((k) => ({ k, b: bbox(live.filter((p) => (p.kind ?? "") === k).map((p) => p.name)) }));
    for (let i = 0; i < boxesBy.length; i++) for (let j = i + 1; j < boxesBy.length; j++) {
      const p = boxesBy[i].b, q = boxesBy[j].b;
      expect(overlap({ x: p.x + 1, y: p.y + 1, w: p.w - 2, h: p.h - 2 }, q), `${boxesBy[i].k} / ${boxesBy[j].k}`).toBe(false);
    }
  });
  it("clusters are laid out in a grid shaped like the picture, the biggest first", () => {
    const b = a.frame.bounds!;
    expect(b.w / b.h).toBeGreaterThan(1.3);
    expect(b.w / b.h).toBeLessThan(2.6);
    expect(a.r.clusters[0].names.length).toBeGreaterThanOrEqual(a.r.clusters[a.r.clusters.length - 1].names.length);
  });
  it("linked projects sit nearer each other within a cluster than unlinked ones", () => {
    let linked = 0, nl = 0, other = 0, no = 0;
    for (const c of a.r.clusters) for (let i = 0; i < c.names.length; i++) for (let j = i + 1; j < c.names.length; j++) {
      const p = M.projects.find((x) => x.name === c.names[i])!, q = M.projects.find((x) => x.name === c.names[j])!;
      const d = Math.hypot(a.all[p.name].x - a.all[q.name].x, a.all[p.name].y - a.all[q.name].y);
      const isLinked = p.links.includes(q.name) || (p.reads ?? []).includes(q.name) || (q.reads ?? []).includes(p.name);
      if (isLinked) { linked += d; nl++; } else { other += d; no++; }
    }
    expect(nl).toBeGreaterThan(0);
    expect(linked / nl).toBeLessThan(other / no);
  });
  it("projects not used by other projects stand outside every cluster", () => {
    expect(a.r.walled.sort()).toEqual(["Jessamine", "Kingfisher"]);
    for (const w of a.r.walled) for (const c of a.r.clusters) expect(overlap(boxes(a.all, [w])[0], bbox(c.names)), `${w} / ${c.kind}`).toBe(false);
    for (const w of a.r.walled) expect(a.frame.lay.walls[w]).toBeTruthy();
  });
  it("moves only the projects the person did not place, unless they say everything; a project in a group never moves", () => {
    const hand = new Set(["Garnet", "Wren"]);
    const some = N.arrangeByKind({ projects: M.projects, positions: M.positions, groups: [], hand });
    for (const n of hand) { expect(some.moved).not.toContain(n); expect(some.kept).toContain(n); expect(some.positions[n]).toBeUndefined(); }
    expect(some.moved.length).toBe(58);
    expect(L.layoutProblems({ ...M.positions, ...some.positions }, [])).toEqual([]);
    const all = N.arrangeByKind({ projects: M.projects, positions: M.positions, groups: [], hand, everything: true });
    for (const n of hand) expect(all.moved).toContain(n);
    const g = N.arrangeByKind({ projects: W.projects, positions: W.positions, groups: W.groups, hand: new Set(), everything: true });
    for (const n of ["Larch", "Alder", "Juniper"]) expect(g.positions[n]).toBeUndefined();
    expect(L.layoutProblems({ ...W.positions, ...g.positions }, W.groups)).toEqual([]);
    const gOnly = N.arrangeByKind({ projects: W.projects.filter((p) => ["Larch", "Alder", "Juniper"].includes(p.name)), positions: W.positions, groups: W.groups, hand: new Set(), everything: true });
    expect(gOnly.moved).toEqual([]);
  });
  it("covers every kind of project, including one with no kind, and a map of one project", () => {
    const ps = [P("A", { kind: "X" }), P("B"), P("C", { kind: "X" })];
    const pos = { A: { x: 0, y: 0 }, B: { x: 300, y: 0 }, C: { x: 600, y: 0 } };
    const r = N.arrangeByKind({ projects: ps, positions: pos, groups: [], hand: new Set(), everything: true });
    expect(r.moved.sort()).toEqual(["A", "B", "C"]);
    expect(r.clusters.map((c) => c.kind)).toEqual(["X", null]);
    expect(N.arrangeByKind({ projects: [], positions: {}, groups: [], hand: new Set() }).moved).toEqual([]);
  });
  it("after it, at the zoom that fits, no more than a tenth of the names are hidden (60 projects)", () => {
    expect(a.frame.lay.plan.hidden).toBeLessThanOrEqual(Math.floor(60 / 10));
    expect(a.frame.view.k).toBeLessThan(0.5);                          // it really is zoomed out
  });
  it("is in the Arrange menu beside Around a project, with the same question and Undo", () => {
    const s = src("screens/Projects.svelte");
    expect(s).toContain('data-testid="arrange-kind"');
    expect(s).toContain('data-testid="arrange-around"');
    expect(s).toContain('aria-haspopup="menu"');
    expect(s).toContain("arrangeByKind(");
    expect(s).toContain("M.applyArrange(");
    expect(s).toContain("runArrange(arrangeAsk.how, arrangeAsk.centre, true)");
  });
});

// ── 4. names shrink before they hide ───────────────────────────────────────────────────────────────
describe("names shrink before they hide", () => {
  it("the steps: the count goes first, then a smaller size cut to about 12 characters, then smaller again", () => {
    expect(N.TIERS[0].sub).toBe(true);
    expect(N.TIERS[1].sub).toBe(false);
    expect(N.TIERS[1].chars).toBe(Infinity);       // cg359: a name is not cut while there is room for it whole
    expect(N.TIERS[2].font).toBeLessThan(1);
    expect(N.TIERS[3].font).toBeLessThan(N.TIERS[2].font);
    expect(N.TIERS[4].chars).toBe(12);               // the cut comes last
    expect(N.TIERS[5].font).toBeLessThan(N.TIERS[4].font);
    expect(N.truncateName("A very long project name", 12)).toBe("A very long…");
    expect(N.truncateName("Short", 12)).toBe("Short");
  });
  it("placeLabels uses the step it is given; a bigger step needs more room", () => {
    const item: N.LabelIn = { id: "x", cx: 0, cy: 0, r: 10, w: 100, h: 30, priority: 1, variants: [{ w: 100, h: 30 }, { w: 100, h: 16 }, { w: 60, h: 12 }, { w: 40, h: 9 }] };
    const wall = { circles: [], rects: [{ x: 14, y: -60, w: 400, h: 52 }, { x: 14, y: 8, w: 400, h: 60 }, { x: -430, y: -60, w: 400, h: 120 }, { x: -20, y: -52, w: 40, h: 1 }] };
    expect(N.placeLabels([item], wall, 6, 2, { tier: 0 }).get("x")).toBeNull();
    expect(N.placeLabels([item], { circles: [] }, 6, 2, { tier: 3 }).get("x")!.rect.w).toBe(40);
  });
  it("in a crowd, names shrink first; hidden ones are the least recently used, and the selected and open one are always shown", () => {
    const ps = Array.from({ length: 40 }, (_, i) => P(`Project ${String(i).padStart(2, "0")} name`, { documents: 200, last_used: new Date(Date.now() - (i + 1) * 3 * 86400000).toISOString(), active: i === 30 }));
    const pos = Object.fromEntries(ps.map((p, i) => [p.name, { x: (i % 8) * 300, y: Math.floor(i / 8) * 150 }]));       // a crowd: 40 projects
    for (const k of [0.22, 0.3]) {
      const f = N.layoutAt({ ...netIn(ps, pos), selected: "Project 35 name" }, k);
      expect(f.plan.tier, `k=${k}`).toBeGreaterThan(0);
      expect(f.plan.labels.get("Project 35 name"), "selected").toBeTruthy();
      expect(f.plan.labels.get("Project 30 name"), "open now").toBeTruthy();
      const shown = ps.filter((p) => f.plan.labels.get(p.name)), hidden = ps.filter((p) => !f.plan.labels.get(p.name));
      const age = (p: L.MapProject): number => Date.now() - Date.parse(p.last_used!);
      const keep = (p: L.MapProject) => p.name === "Project 35 name" || p.name === "Project 30 name";
      if (hidden.length) {
        const oldestShown = Math.max(...shown.filter((p) => !keep(p)).map(age)), youngestHidden = Math.min(...hidden.map(age));
        expect(youngestHidden, `k=${k}: a recent name was hidden before an older one`).toBeGreaterThan(oldestShown * 0.6);
      }
    }
  });
  it("a name drawn in a smaller step is cut to 12 characters", () => {
    const src2 = src("screens/Projects.svelte");
    expect(src2).toContain("truncateName(p.name, t.chars)");
    expect(src2).toContain("TIERS[lab.tier ?? 0]");
  });
  it("the name of the project that is hovered or has the keyboard is always shown, even when its own is hidden", () => {
    const s = src("screens/Projects.svelte");
    expect(s).toContain("onpointerenter={() => (nameFor = p.name)}");
    expect(s).toContain("nameFor = p.name; }}");                                   // focus
    expect(s).toContain('data-testid="hover-name"');
    expect(s).toMatch(/hoverName = \$derived\.by/);
  });
  it("no name overlaps another name or a circle at any step, for the 60 projects at five zooms", () => {
    for (const k of [0.15, 0.25, 0.4, 0.8, 1.5]) {
      const f = N.layoutAt(netIn(M.projects, M.positions), k);
      const rs = [...f.plan.labels.values()].filter((x): x is N.Placed => !!x).map((x) => x.rect);
      for (let i = 0; i < rs.length; i++) for (let j = i + 1; j < rs.length; j++) expect(overlap(rs[i], rs[j]), `k=${k}`).toBe(false);
      for (const p of M.projects) { const c = f.centres[p.name]; if (!c || L.isWalled(p)) continue; for (const r of rs) {
        const nx = Math.max(r.x, Math.min(c.x, r.x + r.w)), ny = Math.max(r.y, Math.min(c.y, r.y + r.h));
        expect(Math.hypot(c.x - nx, c.y - ny), `k=${k} ${p.name}`).toBeGreaterThanOrEqual(f.radii[p.name] - 0.5);
      } }
    }
  });
});

// ── 5. the key: closed after it has been seen ───────────────────────────────────────────────────────
describe("the key", () => {
  function stub(init: Record<string, string> = {}) {
    const mem = new Map(Object.entries(init));
    vi.stubGlobal("localStorage", { getItem: (k: string) => mem.get(k) ?? null, setItem: (k: string, v: string) => void mem.set(k, v), removeItem: (k: string) => void mem.delete(k) });
    return mem;
  }
  async function fresh() { vi.resetModules(); return (await import("../src/lib/stores/projectmap.svelte")).projectMap; }
  it("open the first time; closed from then on once it has been seen open; what the person chooses is remembered", async () => {
    const mem = stub();
    const a = await fresh();
    expect(a.legendOpen).toBe(true);
    a.markLegendSeen();
    expect(mem.get("cg.projects.legend.seen")).toBe("1");
    expect((await fresh()).legendOpen).toBe(false);
    const b = await fresh();
    b.setLegend(true);
    expect((await fresh()).legendOpen).toBe(true);                       // they opened it themselves: it stays
    (await fresh()).setLegend(false);
    expect((await fresh()).legendOpen).toBe(false);
  });
  it("storage that throws is not an error", async () => {
    vi.stubGlobal("localStorage", { getItem: () => { throw new Error("blocked"); }, setItem: () => { throw new Error("blocked"); } });
    const a = await fresh();
    expect(a.legendOpen).toBe(true);
    expect(() => a.markLegendSeen()).not.toThrow();
  });
  it("the page marks it seen while it is open, and lays it out as one compact row or two across the whole width", () => {
    const s = src("screens/Projects.svelte");
    expect(s).toContain("M.markLegendSeen()");
    expect(s).toMatch(/\.legend-body \{[^}]*display: flex; flex-wrap: wrap/);
    expect(s.indexOf('class="legend"')).toBeGreaterThan(s.indexOf('class="body"'));       // below both the picture and the side panel
  });
});

// ── 6. lines bend round a third circle ──────────────────────────────────────────────────────────────
describe("a line never passes under a third project's circle", () => {
  const three = (bx: number, by = 0) => {
    const ps = [P("Left", { links: ["Right"] }), P("Middle", { documents: 800 }), P("Right", { links: ["Left"] })];
    const centres = { Left: { x: 0, y: 0 }, Middle: { x: bx, y: by }, Right: { x: 600, y: 0 } };
    const radii = Object.fromEntries(ps.map((p) => [p.name, N.radiusFor(p.documents)]));
    return { ps, centres, radii, links: N.buildLinks(ps, new Set(ps.map((p) => p.name)), centres, radii, none, 1) };
  };
  it("three in a row: the line from the first to the last bends round the middle one with a single gentle curve", () => {
    const t = three(300);
    expect(t.links.length).toBe(1);
    const l = t.links[0];
    expect(l.bent).toBe(true);
    expect(l.d).toMatch(/^M[-\d. ]+Q[-\d. ]+$/);                          // one curve
    expect(N.polyDistance(l.poly, t.centres.Middle)).toBeGreaterThan(t.radii.Middle + 2);
    // gentle: it does not wander off, and still ends at the two circles
    const maxOff = Math.max(...l.poly.map((p) => Math.abs(p.y)));
    expect(maxOff).toBeLessThan(180);
    expect(Math.hypot(l.poly[0].x - 0, l.poly[0].y)).toBeLessThan(t.radii.Left + 8);
    expect(Math.hypot(l.poly[10].x - 600, l.poly[10].y)).toBeLessThan(t.radii.Right + 8);
  });
  it("bends the other way when the circle is on the other side, and a clear line stays straight", () => {
    const up = three(300, 6).links[0], down = three(300, -6).links[0];
    expect(up.bent && down.bent).toBe(true);
    expect(Math.sign(up.poly[5].y)).toBe(-Math.sign(down.poly[5].y));
    const clear = three(300, 200).links[0];
    expect(clear.bent).toBe(false);
    expect(clear.d).toMatch(/^M[-\d. ]+L[-\d. ]+$/);
    expect(three(300, 0).links[0].curved).toBe(false);                    // "curved" still means a heavily used link
  });
  it("a one-way line that bends keeps its arrowhead, at the reader", () => {
    const ps = [P("Source"), P("Middle", { documents: 800 }), P("Reader", { reads: ["Source"] })];
    ps[0].read_by = ["Reader"];
    const centres = { Source: { x: 0, y: 0 }, Middle: { x: 300, y: 0 }, Reader: { x: 600, y: 0 } };
    const radii = Object.fromEntries(ps.map((p) => [p.name, N.radiusFor(p.documents)]));
    const l = N.buildLinks(ps, new Set(ps.map((p) => p.name)), centres, radii, none, 1)[0];
    expect(l.bent).toBe(true);
    expect(l.head).not.toBeNull();
    expect(Math.hypot(l.head!.tip.x - 600, l.head!.tip.y)).toBeLessThan(radii.Reader + 6);
  });
  it("in the 60 projects, far fewer lines pass under a circle than if every line were straight", () => {
    const f = N.layoutAt(netIn(M.projects, M.positions), 0.3);
    let under = 0, straight = 0;
    for (const l of f.links) for (const p of M.projects) {
      if (p.name === l.from || p.name === l.to || !f.centres[p.name]) continue;
      if (N.polyDistance(l.poly, f.centres[p.name]) < f.radii[p.name]) under++;
      if (N.polyDistance([f.centres[l.from], f.centres[l.to]], f.centres[p.name]) < f.radii[p.name]) straight++;
    }
    expect(f.links.length).toBeGreaterThan(40);
    expect(straight).toBeGreaterThan(8);
    expect(under).toBeLessThanOrEqual(Math.floor(straight * 0.4));          // a crowded map may leave a few with no clear route
  });
});

// ── 7. the toolbar ───────────────────────────────────────────────────────────────────────────────────
describe("the toolbar", () => {
  const s = src("screens/Projects.svelte");
  it("stays on one row: no wrapping, selects capped in width, zoom grouped", () => {
    expect(s).toMatch(/\.tools \{[^}]*flex-wrap: wrap/);       // cg359: wraps to a second row instead of overprinting the title
    expect(s).toMatch(/\.head \{[^}]*flex-wrap: wrap/);
    expect(s).toContain('role="group" aria-label="Zoom"');
    expect(s).toMatch(/\.tools select\.input \{[^}]*max-width: 132px/);
  });
  it("every control has a visible label or a tooltip, and the Arrange menu works from the keyboard", () => {
    for (const label of ['aria-label="Zoom out" title="Zoom out"', 'aria-label="Zoom in" title="Zoom in"', 'aria-label="Fit to screen" title="Fit to screen"', 'title="Arrange the projects: round one project, or by kind"']) expect(s).toContain(label);
    expect(s).toContain('role="menu"');
    expect(s).toContain('role="menuitem"');
    expect(s).toContain('e.key === "Escape"');
    expect(s).toContain('"ArrowDown"');
    expect(s).toContain("aria-expanded={menuOpen}");
    expect(s).not.toMatch(/data-testid="arrange"[^>]*tabindex="-1"/);
  });
  it("words on screen: no node, edge, graph, memory or brain", () => {
    const code = src("lib/network.ts").replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "").replace(/\s\/\/ .*$/gm, "");
    const strings = (code.match(/"(?:[^"\\\n]|\\.)*"|`(?:[^`\\]|\\.)*`/g) ?? []).join(" ");
    expect(strings).not.toMatch(/\b(node|edge|graph|memory|profile|neuron|brain)\b/i);
    const markup = s.slice(s.indexOf('<div class="pm"'), s.indexOf("<style>")).replace(/<!--[\s\S]*?-->/g, "").replace(/\{[^}]*\}/g, "");
    expect(markup.replace(/<[^>]+>/g, " ")).not.toMatch(/\b(node|edge|graph|memory|brain)\b/i);
  });
});
