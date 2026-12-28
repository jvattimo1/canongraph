// cg153 — six places in a labelled rail. Screen ids and routes are unchanged; a place maps to
// one or more screens (shown as tabs) and remembers the last tab used.
// Deliberate breaks (applied, failed, reverted): dropping `this.noteTab(screen)` from ui.go →
// "a place reopens on its last tab" failed; removing `activity: "History"` from TITLES →
// "every screen has a title" failed.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { PLACES, TITLES, placeOf, placeTarget, rememberTab, screenTitle } from "../src/lib/places";
import { SCREENS, parseHash, ui } from "../src/lib/stores/ui.svelte";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");

describe("screen → place", () => {
  it("has the approved places, in order, with Home left out", () => {
    // cg171: Overview is first (the Briefing route stays, off the rail)
    expect(PLACES.map((p) => p.label)).toEqual(["Overview", "Documents", "Ask", "Findings", "Templates", "Calls", "Projects"]);
    expect(PLACES.map((p) => p.id)).not.toContain("home");
  });
  it("puts each existing screen in its place", () => {
    const of = (s: (typeof SCREENS)[number]) => placeOf(s)?.id ?? null;
    expect(of("overview")).toBe("overview");
    expect(of("briefing")).toBeNull();                 // cg171: route works, no rail entry
    expect(of("library")).toBe("documents");
    expect(of("ask")).toBe("ask");
    expect(of("conflicts")).toBeNull();                // cg164b: off the rail, reached from links
    expect(of("graph")).toBe("findings");
    expect(of("activity")).toBe("findings");
    expect(of("templates")).toBe("outputs");
    expect(of("panels")).toBeNull();                   // cg324: the Panels screen is part of the Overview
    expect(of("calls")).toBe("calls");
    expect(of("projects")).toBe("projects");             // cg359: Projects has its own place on the rail
    expect(of("settings")).toBeNull();
    expect(of("schema")).toBeNull();
  });
  it("names the tabs Links · History and the one Templates tab", () => {
    expect(PLACES.find((p) => p.id === "findings")!.tabs.map((t) => t.label)).toEqual(["Findings", "Links", "History"]);
    expect(PLACES.find((p) => p.id === "outputs")!.tabs.map((t) => t.label)).toEqual(["Templates"]);
  });
  it("every screen but Settings and Schema is in exactly one place, and every tab is a real screen", () => {
    for (const s of SCREENS) {
      const n = PLACES.filter((p) => p.tabs.some((t) => t.screen === s)).length;
      expect(n, s).toBe(s === "settings" || s === "schema" || s === "conflicts" || s === "briefing" || s === "panels" ? 0 : 1);
    }
    for (const p of PLACES) for (const t of p.tabs) expect(SCREENS).toContain(t.screen);
  });
  it("every screen has a title (no blank crumb), a tab says its place", () => {
    for (const s of SCREENS) {
      expect(TITLES[s], s).toBeTruthy();
      expect(screenTitle(s).trim(), s).not.toBe("");
    }
    expect(screenTitle("graph")).toBe("Findings › Links");
    expect(screenTitle("panels")).toBe("Panels");
    expect(screenTitle("library")).toBe("Documents");
    expect(screenTitle("settings")).toBe("Settings");
  });
  it("old screen ids and deep links still route", () => {
    for (const s of ["overview", "briefing", "ask", "activity", "library", "calls", "templates", "graph", "conflicts", "schema", "settings"]) {
      expect(parseHash(`#/${s}`).screen).toBe(s);
    }
    expect(parseHash("#/panels")).toEqual({ screen: "overview", param: "panels" }); // cg324: the old address lands on the Overview tab
    expect(parseHash("#/library/doc-a").param).toBe("doc-a");
  });
});

describe("cg164b: Conflicts is off the rail, reachable from links", () => {
  it("no rail entry, tab or badge for Conflicts; the route and the Briefing's link stay", () => {
    expect(PLACES.flatMap((p) => p.tabs.map((t) => t.screen))).not.toContain("conflicts");
    expect(src("components/Rail.svelte")).not.toContain("conflicts-badge");
    expect(src("components/Rail.svelte")).not.toContain("conflictsStore");
    expect(src("components/PlaceTabs.svelte")).not.toContain("Open conflicts");
    expect(parseHash("#/conflicts").screen).toBe("conflicts");
    expect(screenTitle("conflicts")).toBe("Conflicts");
    expect(src("screens/Briefing.svelte")).toContain('ui.go("conflicts")');
  });
});

describe("tab memory", () => {
  it("opens a place on its first tab the first time", () => {
    const f = PLACES.find((p) => p.id === "findings")!;
    expect(placeTarget(f, {})).toBe("findings");
  });
  it("remembers the last tab, per place, and ignores a stale one", () => {
    const f = PLACES.find((p) => p.id === "findings")!;
    const o = PLACES.find((p) => p.id === "outputs")!;
    let m = rememberTab({}, "graph");
    m = rememberTab(m, "templates");
    expect(placeTarget(f, m)).toBe("graph");
    expect(placeTarget(o, m)).toBe("templates");
    expect(placeTarget(f, { findings: "calls" })).toBe("findings");
    const same = rememberTab(m, "settings");
    expect(same).toBe(m);
  });
  it("a place reopens on its last tab (the store)", () => {
    ui.go("activity");
    ui.go("ask");
    ui.goPlace("findings");
    expect(ui.route.screen).toBe("activity");
    ui.go("templates");
    ui.go("library");
    ui.goPlace("outputs");
    expect(ui.route.screen).toBe("templates");
    ui.go("panels");
    expect(ui.route).toEqual({ screen: "overview", param: "panels" });
    ui.goPlace("documents");
    expect(ui.route.screen).toBe("library");
    ui.go("settings");
    expect(ui.placeTabs.findings).toBe("activity");
  });
});

describe("the rail and its tabs", () => {
  const rail = src("components/Rail.svelte");
  it("shows an icon and a text label for every place and for Settings, not hover-only", () => {
    expect(rail).toMatch(/\{#each PLACES as p/);
    expect(rail).toMatch(/<span class="name">\{p\.label\}<\/span>/);
    expect(rail).toMatch(/<span class="name">Settings<\/span>/);
    expect(rail).not.toMatch(/class="tip"/);
    expect(rail).not.toMatch(/\.name \{[^}]*opacity: 0/);
    expect(rail).toContain("ui.goPlace(p.id)");
  });
  it("Schema stays off the rail; reachable from Settings → Advanced", () => {
    expect(rail).not.toMatch(/"schema"\)/);
    expect(src("screens/Settings.svelte")).toMatch(/ui\.go\("schema"\)/);
  });
  it("a place with several screens draws a tab strip above the content", () => {
    const tabs = src("components/PlaceTabs.svelte");
    expect(tabs).toMatch(/place\.tabs\.length > 1/);
    expect(tabs).toMatch(/onclick=\{\(\) => ui\.go\(t\.screen\)\}/);
    expect(src("App.svelte")).toMatch(/<TopBar \/><\/Guard>\s*<Guard [^\n]*><PlaceTabs \/><\/Guard>\s*<main/); // s2: each part sits in its own Guard
  });
  it("palette and shortcuts use the new names; screen shortcuts are unchanged", () => {
    const pal = src("components/CommandPalette.svelte");
    expect(pal).toContain('{ s: "graph", label: "Links"');
    expect(pal).toContain('{ s: "activity", label: "History"');
    expect(pal).toContain('{ s: "library", label: "Documents"');
    const sc = src("components/Shortcuts.svelte");
    expect(sc).toContain('[["⌘", "4"], "Findings › Links"]');
    expect(sc).toContain('[["⌘", "3"], "Documents"]');
    expect(src("App.svelte")).toContain('const KEYS: Record<string, Screen> = { "1": "ask", "2": "activity", "3": "library", "4": "graph", "7": "conflicts", "8": "calls", "9": "templates", "6": "panels", "0": "projects", ",": "settings" }');
  });
});
