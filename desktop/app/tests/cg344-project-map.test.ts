// cg344 - the project map page: pure helpers, the store, the screen's server render and its source rules.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render } from "svelte/server";

const calls: { path: string; body?: unknown }[] = [];
let reply: (path: string, body?: unknown) => unknown = () => ({});
vi.mock("../src/lib/api", async (orig) => ({
  ...(await orig<typeof import("../src/lib/api")>()),
  call: (path: string, body?: unknown) => {
    calls.push({ path, body });
    try { return Promise.resolve(reply(path, body)); } catch (e) { return Promise.reject(e); }
  },
  projectCard: {
    link: (other: string, linked: boolean, from?: string) => {
      calls.push({ path: "/api/v1/reading/card", body: from ? { link: other, linked, from } : { link: other, linked } });
      return Promise.resolve({});
    },
  },
  projectMapApi: {
    get: () => { calls.push({ path: "/api/v1/projects/map" }); return Promise.resolve(reply("/api/v1/projects/map")); },
    set: (body: unknown) => { calls.push({ path: "/api/v1/projects/map", body }); return Promise.resolve(reply("/api/v1/projects/map", body)); },
  },
}));

import * as L from "../src/lib/projectmap";
import { SCREENS, parseHash } from "../src/lib/stores/ui.svelte";
import { TITLES, placeOf } from "../src/lib/places";
import { projectMap } from "../src/lib/stores/projectmap.svelte";
import { memory } from "../src/lib/stores/memory.svelte";
import * as PMK from "../src/mocks/projectmap";

const P = (name: string, o: Partial<L.MapProject> = {}): L.MapProject => ({ name, kind: null, status: "active", note: "", share: "linked", links: [], active: false, ...o });
const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");

describe("the screen is registered", () => {
  it("is a route, has a title, belongs to no rail place", () => {
    expect(SCREENS).toContain("projects");
    expect(parseHash("#/projects").screen).toBe("projects");
    expect(TITLES.projects).toBe("Projects");
    expect(placeOf("projects")?.id).toBe("projects");   // cg359
  });
  it("is reachable beside the project dropdown and from the palette", () => {
    expect(src("components/TopBar.svelte")).toContain('ui.go("projects")');
    expect(src("components/CommandPalette.svelte")).toContain('s: "projects"');
    expect(src("App.svelte")).toContain("<Projects />");
  });
});

describe("a line is a permission", () => {
  const ps = [P("Larch"), P("Alder"), P("Sorrel", { share: "off" }), P("Linden", { links: ["Larch"] }), P("Larch2")];
  ps[0].links = ["Linden"];
  it("cannot start from or end on a project that is not used by other projects", () => {
    const a = L.canLink("Larch", "Sorrel", ps), b = L.canLink("Sorrel", "Larch", ps);
    for (const r of [a, b]) {
      expect(r.ok).toBe(false);
      expect((r as { reason: string }).reason).toContain("Not used by other projects");
    }
  });
  it("refuses itself and strangers, and allows the rest (a pair already linked both ways may be turned one-way: cg348)", () => {
    expect(L.canLink("Larch", "Larch", ps).ok).toBe(false);
    expect(L.canLink("Larch", "Nobody", ps).ok).toBe(false);
    expect(L.canLink("Larch", "Linden", ps).ok).toBe(true);
    expect(L.linkChoices("Larch", "Linden", ps).map((c) => c.direction)).toEqual(["reads", "reads"]);   // never "both" again
    expect(L.canLink("Larch", "Alder", ps).ok).toBe(true);
  });
  it("asks once, in the words the brief gives", () => {
    expect(L.linkQuestion("Larch", "Alder")).toBe("Link Larch and Alder? Searches in each will also look in the other.");
    expect(L.unlinkQuestion("Larch", "Alder")).toMatch(/^Remove the link between Larch and Alder\?/);
  });
  it("draws each linked pair once, whichever side lists it", () => {
    expect(L.pairs([P("B", { links: ["A"] }), P("A", { links: ["B"] }), P("C", { links: ["A", "Gone"] })])).toEqual([["A", "B"], ["A", "C"]]);
  });
});

describe("a group is a picture", () => {
  const groups: L.MapGroup[] = [{ id: "g1", name: "Pursuits", x: 0, y: 0, w: 500, h: 300, members: [] }];
  it("a card dropped inside joins it, outside leaves it, and no function here mentions a link", () => {
    const inn = L.dropCard(groups, "Larch", { x: 40, y: 40 });
    expect(inn[0].members).toEqual(["Larch"]);
    expect(L.dropCard(inn, "Larch", { x: 900, y: 900 })[0].members).toEqual([]);
    const code = readFileSync(new URL("../src/lib/projectmap.ts", import.meta.url), "utf8");
    const groupPart = code.slice(code.indexOf("groups: pictures only"), code.indexOf("filters, kinds, words"));
    expect(groupPart).not.toMatch(/setShare|projectCard|\.links\b/);
  });
  it("moving a box moves its cards with it; resizing and renaming keep the rest", () => {
    const g = [{ ...groups[0], members: ["Larch"] }];
    const r = L.moveGroup(g, { Larch: { x: 16, y: 16 } }, "g1", 32, 8);
    expect(r.groups[0]).toMatchObject({ x: 32, y: 8 });
    expect(r.positions.Larch).toEqual({ x: 48, y: 24 });
    expect(L.resizeGroup(g, "g1", 10, 10)[0]).toMatchObject({ w: L.MIN_GROUP, h: L.MIN_GROUP });
    expect(L.renameGroup(g, "g1", "A\nB")[0].name).toBe("A B");
    expect(L.removeGroup(g, "g1")).toEqual([]);
  });
  it("group changes in the store write layout only: never the card route, never a link", async () => {
    calls.length = 0;
    reply = () => ({});
    projectMap.data = { projects: [P("Larch")], positions: { Larch: { x: 0, y: 0 } }, groups: [], kinds: [], starter_kinds: [], statuses: [], active: "Larch" };
    projectMap.layout({ groups: [{ id: "g", name: "G", x: 0, y: 0, w: 300, h: 200, members: ["Larch"] }] });
    projectMap.layout({ positions: { Larch: { x: 8, y: 8 } } });
    await projectMap.flush();
    expect(calls.map((c) => c.path)).toEqual(["/api/v1/projects/map"]);
    expect(JSON.stringify(calls)).not.toMatch(/"link"|"share"/);
  });
});

describe("the canvas", () => {
  it("fits every card, zooms about a point and moves a card with the arrow keys", () => {
    const v = L.fitView([{ x: 0, y: 0 }, { x: 1000, y: 600 }], [], 800, 500);
    expect(v.k).toBeLessThan(1);
    expect(v.x + 0 * v.k).toBeGreaterThanOrEqual(0);
    expect(v.x + (1000 + L.CARD_W) * v.k).toBeLessThanOrEqual(800 + 0.5);
    const z = L.zoomAt({ x: 10, y: 10, k: 1 }, 2, 110, 110);
    expect((110 - z.x) / z.k).toBeCloseTo(100);
    expect(L.arrowMove({ x: 0, y: 0 }, "ArrowRight")).toEqual({ x: L.STEP, y: 0 });
    expect(L.arrowMove({ x: 0, y: 0 }, "ArrowUp", true)).toEqual({ x: 0, y: -L.BIG_STEP });
    expect(L.arrowMove({ x: 0, y: 0 }, "a")).toBeNull();
    expect(L.snap(13)).toBe(16);
  });
  it("filters by kind and by status, and keeps the old word of a removed kind", () => {
    const ps = [P("A", { kind: "X" }), P("B", { kind: "Y", status: "closed" }), P("C", { kind: "X", status: "closed" })];
    expect(L.visibleProjects(ps, { kind: "X", status: "all" }).map((p) => p.name)).toEqual(["A", "C"]);
    expect(L.visibleProjects(ps, { kind: "", status: "closed" }).map((p) => p.name)).toEqual(["B", "C"]);
    expect(L.kindOptions(["X"], "Old word")).toEqual(["X", "Old word"]);
    expect(L.kindOptions(["X"], "X")).toEqual(["X"]);
    expect(L.kindsInUse(ps)).toEqual(["X", "Y"]);
  });
  it("keeps one clean line", () => {
    expect(L.oneLine("a\n<b>\r\nc", 60)).toBe("a <b> c");
    expect(L.oneLine("x".repeat(100), 60)).toHaveLength(60);
  });
});

describe("the store", () => {
  beforeEach(() => { calls.length = 0; });
  it("draws a line through the existing card route, from the first project named", async () => {
    reply = () => ({ projects: [], positions: {}, groups: [], kinds: [], starter_kinds: [], statuses: [], active: null });
    expect(await projectMap.link("Larch", "Alder", true)).toBe(true);
    expect(calls[0]).toEqual({ path: "/api/v1/reading/card", body: { link: "Alder", linked: true, from: "Larch" } });
  });
  it("leaves a closed project out of the dropdown list but not out of the data", async () => {
    memory.memories = [{ name: "Larch", entities: 1, relationships: 1, documents: 1 }, { name: "Birch", entities: 1, relationships: 1, documents: 1 }];
    reply = () => ({ projects: [P("Larch"), P("Birch", { status: "closed" })], positions: {}, groups: [], kinds: [], starter_kinds: [], statuses: [], active: "Larch" });
    await projectMap.setFacts("Birch", { status: "closed" });
    expect(memory.memories.find((m) => m.name === "Birch")?.status).toBe("closed");
    expect(src("components/TopBar.svelte")).toContain('m.status !== "closed" || m.name === memory.active');
    await projectMap.setFacts("Birch", { status: "active" });
    expect(memory.memories.find((m) => m.name === "Birch")?.status).toBeUndefined();
  });
  it("sends a cleaned kind and note", async () => {
    reply = () => ({ projects: [], positions: {}, groups: [], kinds: [], starter_kinds: [], statuses: [], active: null });
    await projectMap.setFacts("Larch", { kind: "A\nB", note: "x".repeat(400) });
    const f = (calls.find((c) => c.body)!.body as { projects: { Larch: { kind: string; note: string } } }).projects.Larch;
    expect(f.kind).toBe("A B");
    expect(f.note).toHaveLength(L.NOTE_MAX);
  });
});

describe("the mock engine mirrors the rules", () => {
  it("refuses a link to a project with sharing off, in words", () => {
    expect(() => PMK.link("Larch", "Sorrel", true)).toThrow(/Not used by other projects/);
    expect(() => PMK.link("Larch", "Juniper", true)).not.toThrow();
    PMK.link("Larch", "Juniper", false);
  });
});

describe("lines start at the middle of the nearest sides", () => {
  const mids = (p: L.Pt) => [
    { x: p.x + L.CARD_W / 2, y: p.y }, { x: p.x + L.CARD_W / 2, y: p.y + L.CARD_H },
    { x: p.x, y: p.y + L.CARD_H / 2 }, { x: p.x + L.CARD_W, y: p.y + L.CARD_H / 2 },
  ];
  const isMid = (q: L.Pt, p: L.Pt) => mids(p).some((m) => m.x === q.x && m.y === q.y);
  it("never starts at a corner, whichever way the other card lies", () => {
    const a = { x: 0, y: 340 };
    for (const b of [{ x: 240, y: 190 }, { x: 240, y: 340 }, { x: 0, y: 100 }, { x: -300, y: 200 }, { x: 40, y: 200 }, { x: 260, y: 500 }]) {
      const r = L.linkAnchors(a, b);
      expect(isMid(r.from, a)).toBe(true);
      expect(isMid(r.to, b)).toBe(true);
    }
  });
  it("one card above and to the right of the other: side to side, clear of both cards", () => {
    const low = { x: 0, y: 340 }, high = { x: 240, y: 190 };
    const r = L.linkAnchors(low, high);
    expect(r.from.y).toBeGreaterThanOrEqual(low.y - 0.001);
    expect(r.from.y).toBeLessThanOrEqual(low.y + L.CARD_H);
    // the line leaves the lower card by its top or right side and enters the upper one by its left or bottom side
    expect(["top", "right"]).toContain(r.fromSide);
    expect(["left", "bottom"]).toContain(r.toSide);
    // no point of the line is inside either card
    for (let i = 1; i < 20; i++) {
      const t = i / 20, x = r.from.x + (r.to.x - r.from.x) * t, y = r.from.y + (r.to.y - r.from.y) * t;
      for (const c of [low, high]) expect(x > c.x + 1 && x < c.x + L.CARD_W - 1 && y > c.y + 1 && y < c.y + L.CARD_H - 1).toBe(false);
    }
  });
  it("side by side: right side to left side, level", () => {
    const r = L.linkAnchors({ x: 0, y: 0 }, { x: 300, y: 0 });
    expect([r.fromSide, r.toSide]).toEqual(["right", "left"]);
    expect(r.from.y).toBe(r.to.y);
  });
});

describe("a line to a project the filters hide", () => {
  const ps = [P("Larch", { links: ["Birch", "Alder"] }), P("Alder", { links: ["Larch"] }), P("Birch", { status: "closed", links: ["Larch"] })];
  it("counts the hidden ends and says so in plain words", () => {
    const shown = new Set(L.visibleProjects(ps, { kind: "", status: "active" }).map((p) => p.name));
    expect(L.hiddenLinkCount(ps[0], ps, shown)).toBe(1);
    expect(L.hiddenLinkCount(ps[1], ps, shown)).toBe(0);
    expect(L.hiddenLinkNote(1)).toBe("Also linked to 1 project not shown");
    expect(L.hiddenLinkNote(3)).toBe("Also linked to 3 projects not shown");
    expect(L.hiddenLinkCount(ps[0], ps, new Set(ps.map((p) => p.name)))).toBe(0);
  });
  it("ignores a link to a project that no longer exists", () => {
    expect(L.hiddenLinkCount(P("Larch", { links: ["Gone"] }), [P("Larch")], new Set(["Larch"]))).toBe(0);
  });
});

describe("a line whose sharing is off", () => {
  const ps = [P("Larch", { links: ["Sorrel"] }), P("Sorrel", { share: "off", links: ["Larch"] }), P("Alder")];
  it("is muted from either end and says why beside the project", () => {
    expect(L.lineIsMuted("Larch", "Sorrel", ps)).toBe(true);
    expect(L.lineIsMuted("Sorrel", "Larch", ps)).toBe(true);
    expect(L.lineIsMuted("Larch", "Alder", ps)).toBe(false);
    expect(L.notInUseNote("Larch", "Sorrel", ps)).toBe("not in use: sharing is off for Sorrel");
    expect(L.notInUseNote("Sorrel", "Larch", ps)).toBe("not in use: sharing is off for Sorrel");
    expect(L.notInUseNote("Larch", "Alder", ps)).toBeNull();
  });
});

describe("the layout", () => {
  const d = PMK.route("/api/v1/projects/map", undefined) as L.MapData;
  it("the mock has no overlaps and every group holds its cards", () => {
    expect(L.layoutProblems(d.positions, d.groups)).toEqual([]);
  });
  it("a new card and a new group are put clear of everything", () => {
    const spot = L.freeCardSpot({ x: 0, y: 40 }, d.positions, d.groups);
    const pos = { ...d.positions, New: spot };
    expect(L.layoutProblems(pos, d.groups)).toEqual([]);
    const gs = L.freeGroupSpot({ x: 0, y: 0 }, 480, 280, pos, d.groups);
    const g = { id: "n", name: "New group", x: gs.x, y: gs.y, w: 480, h: 280, members: [] };
    expect(L.layoutProblems(pos, [...d.groups, g])).toEqual([]);
  });
  it("finds a card across a group edge and grows a group to hold its card", () => {
    const g = [{ id: "g", name: "G", x: 0, y: 0, w: 300, h: 200, members: ["A"] }];
    const pos = { A: { x: 150, y: 60 } };
    expect(L.layoutProblems(pos, g).length).toBeGreaterThan(0);
    expect(L.layoutProblems(pos, L.containMembers(g, pos))).toEqual([]);
  });
});

describe("form styles", () => {
  it("every select, input and note field on the page uses the app's field classes", () => {
    const s = src("screens/Projects.svelte");
    const tags = s.slice(0, s.indexOf("<style>")).match(/<(select|input|textarea)\b[^>]*>/g) ?? [];
    expect(tags.length).toBeGreaterThan(8);
    for (const t of tags) expect(t, t).toMatch(/class="input( sm)?"/);
  });
});

describe("the screen", () => {
  it("draws the cards, the lines, the groups and the side panel as text", async () => {
    const Screen = (await import("../src/screens/Projects.svelte")).default;
    const d = PMK.route("/api/v1/projects/map", undefined) as L.MapData;
    projectMap.data = d;
    projectMap.status = "loaded";
    projectMap.selected = "Sorrel";
    projectMap.view = "map";
    projectMap.layoutMode = "cards";                     // cg355: Network is the default; these checks are of the Cards canvas
    const html = render(Screen, { props: {} }).body;
    for (const n of ["Larch", "Alder", "Sorrel", "Birch", "Rowan"]) expect(html).toContain(n);
    expect(html).toContain("Not used by other projects");
    expect(html).toContain("Retail client");
    expect(html).toContain("9 projects");
    expect((html.match(/data-testid="line"/g) ?? []).length).toBe(5);
    expect(html).toContain("Open this project");
    projectMap.view = "list";
    const list = render(Screen, { props: {} }).body;
    expect((list.match(/data-testid="list-row"/g) ?? []).length).toBe(9);
    expect(list).toContain("Add a kind…");
  });
  it("says what to do with one project", async () => {
    const Screen = (await import("../src/screens/Projects.svelte")).default;
    projectMap.data = { ...(PMK.route("/api/v1/projects/map", undefined) as L.MapData), projects: [P("Larch")], positions: { Larch: { x: 0, y: 0 } }, groups: [] };
    projectMap.view = "map";
    expect(render(Screen, { props: {} }).body).toContain(L.ONE_PROJECT);
  });
});

describe("page rules", () => {
  const files = ["screens/Projects.svelte", "lib/projectmap.ts", "lib/stores/projectmap.svelte.ts", "mocks/projectmap.ts"];
  it("never builds markup from text, and uses no em dash", () => {
    for (const f of files) {
      const s = src(f);
      expect(s, f).not.toMatch(/innerHTML|\{@html|insertAdjacentHTML|outerHTML/);
      expect(s, f).not.toContain("—");
    }
  });
  it("uses only the existing colours", () => {
    const s = src("screens/Projects.svelte");
    expect(s).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    expect(s).not.toMatch(/rgba?\(/);
  });
  it("never names the engine's words on screen", () => {
    const s = src("screens/Projects.svelte");
    const markup = s.slice(s.indexOf('<div class="pm"'), s.indexOf("<style>"));
    const text = markup.replace(/<!--[\s\S]*?-->/g, "").replace(/\{[^}]*\}/g, " ").replace(/\b(data-testid|class|aria-label|title|id|for)="[^"]*"/g, " ");
    expect(text).not.toMatch(/\b(node|nodes|edge|edges|graph|profile|memory)\b/i);
  });
  it("links go through the one existing route and no second route", () => {
    const s = src("lib/stores/projectmap.svelte.ts");
    expect(s).toContain("projectCard.link(b, on, a)");
    expect(s).not.toMatch(/linked\s*:/);
  });
  it("the project panel keeps sharing and points to the map", () => {
    const p = src("components/ProjectPanel.svelte");
    expect(p).toContain("projectCard.setShare(v)");
    expect(p).toContain("Link projects on the map");
    expect(p).not.toContain('type="checkbox"');
  });
});
