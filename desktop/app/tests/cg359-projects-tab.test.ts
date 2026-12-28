// cg359 - Projects has its own place on the rail; the Network view measures names in the font in use, never cuts a name that has room,
// puts the hover name clear of the circle and its label, opens a fresh map by kind without saving it, and its toolbar wraps instead of
// overprinting. (The toolbar at 760 / 900 / 1100 in the monospace world is checked in a real browser: node scripts/cg359-check.mjs.)
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

import * as L from "../src/lib/projectmap";
import * as N from "../src/lib/network";
import { makeMeasure } from "../src/lib/measure";
import { PLACES, placeOf } from "../src/lib/places";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
const P = (name: string, o: Partial<L.MapProject> = {}): L.MapProject => ({ name, kind: null, status: "active", note: "", share: "linked", links: [], reads: [], read_by: [], broken: [], active: false, read: true, documents: 12, ...o });
const none = N.usageIndex([], null, []);
const inp = (ps: L.MapProject[], pos: Record<string, L.Pt>, measure?: N.Measure): N.NetIn => ({ projects: ps, shown: ps, positions: pos, groups: [], usage: none, selected: null, inUse: L.kindsInUse(ps), measure });

describe("Projects in the rail", () => {
  it("is the last place, with the map icon, and opens the Projects screen", () => {
    expect(PLACES[PLACES.length - 1]).toMatchObject({ id: "projects", label: "Projects", icon: "map" });
    expect(PLACES[PLACES.length - 1].tabs.map((t) => t.screen)).toEqual(["projects"]);
    expect(placeOf("projects")?.id).toBe("projects");
  });
  it("has a shortcut and a palette entry like the other screens, and the small button beside the project name stays", () => {
    expect(src("App.svelte")).toContain('"0": "projects"');
    expect(src("components/Shortcuts.svelte")).toContain('[["⌘", "0"], "Projects"]');
    expect(src("components/Rail.svelte")).toContain('projects: "0"');
    expect(src("components/CommandPalette.svelte")).toContain('s: "projects"');
    expect(src("components/TopBar.svelte")).toContain('ui.go("projects")');
  });
});

describe("names are measured, not guessed", () => {
  it("uses the measure function it is given, and never cuts a name that has room beside it", () => {
    const wide = (s: string, size: number) => s.length * size * 0.9;                       // a monospace-like, wide font
    const name = "Juniper Carve-out Programme";
    let calls = 0;
    const m: N.Measure = (s, size, bold) => { calls++; return wide(s, size) + (bold ? 0 : 0); };
    const ps = [P(name), P("Larch")];
    const lay = N.layoutAt(inp(ps, { [name]: { x: 0, y: 0 }, Larch: { x: 900, y: 0 } }, m), 1);
    const got = lay.plan.labels.get(name)!;
    expect(calls).toBeGreaterThan(0);
    expect(got).toBeTruthy();
    expect(N.truncateName(name, N.TIERS[got.tier ?? 0].chars)).toBe(name);
    expect(got.rect.w).toBeCloseTo(wide(name, lay.fs * N.TIERS[got.tier ?? 0].font), 3);   // the room reserved is the measured width
  });
  it("a name is cut only as the last step", () => {
    const cuts = N.TIERS.map((t) => t.chars);
    expect(cuts.slice(0, 4).every((c) => c === Infinity)).toBe(true);
    expect(cuts.slice(4).every((c) => c === 12)).toBe(true);
  });
  it("a wider font gives wider names (the placement follows the measure)", () => {
    const ps = [P("Larch")];
    const narrow = N.layoutAt(inp(ps, { Larch: { x: 0, y: 0 } }, (s, z) => s.length * z * 0.4), 1).plan.labels.get("Larch")!;
    const broad = N.layoutAt(inp(ps, { Larch: { x: 0, y: 0 } }, (s, z) => s.length * z * 1.2), 1).plan.labels.get("Larch")!;
    expect(broad.rect.w).toBeGreaterThan(narrow.rect.w * 2);
  });
  it("makeMeasure caches per font and measures again when the font changes", () => {
    let family = "A", draws = 0;
    const ctx = { font: "", measureText: (s: string) => { draws++; return { width: s.length * (ctx.font.includes("mono") ? 9 : 6) }; } };
    const m = makeMeasure(() => ctx, () => family);
    expect(m("Larch", 10, true)).toBe(30);
    expect(m("Larch", 10, true)).toBe(30);
    expect(draws).toBe(1);
    family = "mono";
    expect(m("Larch", 10, true)).toBe(45);
    expect(draws).toBe(2);
  });
  it("falls back to the proportional estimate with no canvas", () => {
    expect(makeMeasure(() => null, () => "x")("Larch", 10, false)).toBe(N.textWidth("Larch", 10, false));
  });
});

describe("the hover name", () => {
  it("sits clear of the circle and of the label already drawn", () => {
    const c = { x: 100, y: 100 }, r = 10, label = { x: 114, y: 92, w: 80, h: 16 };
    const at = N.placeHoverName(c, r, 150, 16, label);
    expect(at.rect.x < label.x + label.w && label.x < at.rect.x + at.rect.w && at.rect.y < label.y + label.h && label.y < at.rect.y + at.rect.h).toBe(false);
    const d = Math.hypot(Math.max(at.rect.x, Math.min(c.x, at.rect.x + at.rect.w)) - c.x, Math.max(at.rect.y, Math.min(c.y, at.rect.y + at.rect.h)) - c.y);
    expect(d).toBeGreaterThanOrEqual(r);
  });
});

describe("a fresh map opens by kind, drawn and not saved", () => {
  const s = src("screens/Projects.svelte");
  it("chooses By kind only when nothing was placed by hand, with no store write in the derivations", () => {
    expect(s).toMatch(/const autoOn = \$derived\.by\(\(\) => netOn && all\.length >= 2 && handSet\.size === 0/);
    expect(s).toMatch(/const positions = \$derived\.by\(\(\) => \(autoOn \? \{ \.\.\.basePositions, \.\.\.autoPos \} : basePositions\)\)/);
    const block = s.slice(s.indexOf("const autoPos"), s.indexOf("function commitAuto"));
    expect(block).not.toMatch(/M\.(applyArrange|layout)\(/);
    expect(block).toContain("arrangeByKind(");
  });
  it("keeps what the person saw when they first move something (a move, a key, a new group)", () => {
    expect(s).toMatch(/if \(!d\.moved\) commitAuto\(\)/);
    expect(s).toMatch(/const m = arrowMove\([^\n]*\n    if \(m\) \{\n      commitAuto\(\);/);
    expect(s).toMatch(/function addGroup\(\) \{\n    commitAuto\(\);/);
  });
  it("by-kind arrangement groups kinds apart (pure)", () => {
    const ps = [P("Larch", { kind: "due diligence" }), P("Alder", { kind: "due diligence" }), P("Sorrel", { kind: "carve-out" }), P("Birch", { kind: "carve-out" })];
    const pos = Object.fromEntries(ps.map((p, i) => [p.name, { x: i * 240, y: 40 }]));
    const r = N.arrangeByKind({ projects: ps, positions: pos, groups: [], hand: new Set(), everything: true, aspect: 1.7, textScale: 1.5 });
    expect(Object.keys(r.positions).sort()).toEqual(["Alder", "Birch", "Larch", "Sorrel"]);
    const d = (a: string, b: string) => Math.hypot(r.positions[a].x - r.positions[b].x, r.positions[a].y - r.positions[b].y);
    expect(d("Larch", "Alder")).toBeLessThan(d("Larch", "Sorrel"));
  });
  it("kind labels are drawn as typed, above their cluster", () => {
    expect(s).not.toContain("k.kind.toUpperCase()");
    expect(s).toContain("{k.kind}</text>");
  });
});

describe("the toolbar wraps instead of overprinting", () => {
  const s = src("screens/Projects.svelte");
  it("lets the head and the tools wrap", () => {
    expect(s).toMatch(/\.head \{[^}]*flex-wrap: wrap/);
    expect(s).toMatch(/\.tools \{[^}]*flex-wrap: wrap/);
  });
  it("has the browser check for 760, 900 and 1100 in the monospace world", () => {
    const c = readFileSync(new URL("../scripts/cg359-check.mjs", import.meta.url), "utf8");
    expect(c).toContain('"matrix"');
    expect(c).toMatch(/\[760, 900, 1100, 1280\]/);
  });
});

describe("words", () => {
  it("no 'question' about link use is left in the page source", () => {
    for (const f of ["screens/Projects.svelte", "lib/network.ts", "lib/projectmap.ts", "lib/stores/projectmap.svelte.ts", "mocks/projectmap.ts"]) {
      const lines = src(f).split("\n").filter((l) => /question/i.test(l) && !/linkQuestion|unlinkQuestion|unreadQuestion|LINK_QUESTION|"How should these be linked\?"/.test(l));
      expect(lines.filter((l) => /questions? (in|here|about|counted)|more questions/i.test(l)), f).toEqual([]);
    }
    expect(src("screens/Projects.svelte")).toContain("thicker will mean more searches. None counted yet");
  });
});
