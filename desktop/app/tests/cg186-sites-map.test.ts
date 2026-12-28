// cg186 — the Locations map: fits countries too, the whole world when empty, zoom and pan, dot size by
// rows, the list grouped by country. Invented places only.
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { boxOf, clampView, countryPoints, dotSize, FIT, fitProjection, groupByCountry, MAX_ZOOM, nothingToPlace, panBy, pinchFactor, place, zoomAt } from "../src/lib/geo";
import * as MOCK from "../src/mocks/overview";

const W = 640, H = 440, PAD = 54;

describe("fit", () => {
  it("shows the whole world, not Europe, when nothing can be placed", () => {
    const b = boxOf([]);
    expect(b.east - b.west).toBeGreaterThanOrEqual(360);
    expect(nothingToPlace([{ lat: null, lon: null }], [])).toBe(true);
    const proj = fitProjection([], W, H, PAD);
    for (const pt of [{ lat: 55, lon: 10 }, { lat: -33, lon: 151 }, { lat: 40, lon: -74 }]) expect(place(proj, pt)).not.toBeNull();
  });
  it("fits a country that is present without a city, with the dots", () => {
    const pts = countryPoints(["Brazil", "usa"]);
    expect(pts).toHaveLength(2);
    expect(nothingToPlace([], ["Brazil"])).toBe(false);
    const dots = [{ lat: 55.4, lon: 10.39 }];
    const proj = fitProjection(dots, W, H, PAD, pts);
    for (const p of [...dots, ...pts]) {
      const xy = place(proj, p)!;
      expect(xy[0]).toBeGreaterThanOrEqual(PAD - 1);
      expect(xy[0]).toBeLessThanOrEqual(W - PAD + 1);
    }
  });
  it("a country with no dot alone is not 'nothing to place'", () => {
    expect(countryPoints(["Atlantis"])).toHaveLength(0);
    expect(nothingToPlace([], ["Atlantis"])).toBe(true);
  });
});

describe("zoom and pan", () => {
  it("zooms about a point and keeps it still", () => {
    const v = zoomAt(FIT, 2, 400, 200, W, H);
    expect(v.k).toBe(2);
    expect(v.x).toBeCloseTo(400 - 400 * 2, 6);
    expect(v.y).toBeCloseTo(200 - 200 * 2, 6);
    expect(400 * v.k + v.x).toBeCloseTo(400, 6);
  });
  it("never zooms out past the fit or in past the limit", () => {
    expect(zoomAt(FIT, 0.2, 100, 100, W, H)).toEqual(FIT);
    expect(zoomAt(FIT, 1e6, 100, 100, W, H).k).toBe(MAX_ZOOM);
  });
  it("pans, and cannot drag the map off the frame", () => {
    const v = zoomAt(FIT, 3, 0, 0, W, H);
    expect(panBy(v, 50, 50, W, H)).toEqual(v);               // already at the top-left edge
    const moved = panBy(v, -100, -80, W, H);
    expect(moved.x).toBe(-100);
    expect(moved.y).toBe(-80);
    expect(panBy(v, -1e5, -1e5, W, H)).toEqual({ k: 3, x: W * (1 - 3), y: H * (1 - 3) });
    expect(panBy(FIT, 30, 30, W, H)).toEqual(FIT);
    expect(clampView({ k: 0.5, x: 9, y: 9 }, W, H)).toEqual(FIT);
  });
  it("a pinch is the ratio of the distances", () => {
    expect(pinchFactor(100, 200)).toBe(2);
    expect(pinchFactor(0, 200)).toBe(1);
  });
});

describe("dots and the list", () => {
  it("sizes by headcount, else by rows, else a small ring", () => {
    expect(dotSize(600, 3, 600, 10)).toEqual({ r: 14, basis: "headcount" });
    expect(dotSize(null, 10, 600, 10)).toEqual({ r: 14, basis: "rows" });
    const small = dotSize(null, 1, 600, 10);
    expect(small.basis).toBe("rows");
    expect(small.r).toBeLessThan(14);
    expect(small.r).toBeGreaterThan(5);
    expect(dotSize(null, 0, 600, 10)).toEqual({ r: 5, basis: "none" });
  });
  it("groups sites by country, the busiest site first", () => {
    const g = groupByCountry([
      { country: "Sweden", name: "Umeå", rows: 1 },
      { country: "Denmark", name: "Aalborg", rows: 1 },
      { country: "Denmark", name: "Odense", rows: 9 },
    ]);
    expect(g.map((x) => x.country)).toEqual(["Denmark", "Sweden"]);
    expect(g[0].sites.map((s) => s.name)).toEqual(["Odense", "Aalborg"]);
    expect(g[0].rows).toBe(10);
  });
});

describe("the table-sites scenario and the component", () => {
  const o = MOCK.scenarioOverview("table-sites");
  it("has sites on three continents, a country with no city and two unplaced values", () => {
    expect(o.locations.map((s) => s.country)).toContain("India");
    expect(o.location_more!.countries).toHaveLength(1);
    expect(o.location_more!.unplaced).toHaveLength(2);
    expect(o.tiles.find((t) => t.key === "sites")).toMatchObject({ value: "7", goto: "locations" });
  });
  it("draws the list passes, the empty sentence, the buttons and the pointer handlers", () => {
    const comp = readFileSync(new URL("../src/components/overview/Locations.svelte", import.meta.url), "utf8");
    expect(comp).toContain("No location could be placed on the map yet.");
    expect(comp).toMatch(/<button type="button" class="zb"[^>]*data-testid="zoom-in"/);
    expect(comp).toContain('data-testid="zoom-out"');
    expect(comp).toContain('data-testid="zoom-fit"');
    expect(comp).toContain("onpointerdown");
    expect(comp).toContain('passive: false');
    expect(comp).toContain("Countries without a city");
    expect(comp).toMatch(/could not be placed/);
    expect(comp).toContain("prefers-reduced-motion");
    expect(comp).not.toMatch(/innerHTML/);
  });
  it("the Sites tile opens the Locations tab", () => {
    const tiles = readFileSync(new URL("../src/components/overview/Tiles.svelte", import.meta.url), "utf8");
    expect(tiles).toContain("ongo(t.goto!)");
    const ov = readFileSync(new URL("../src/screens/Overview.svelte", import.meta.url), "utf8");
    expect(ov).toContain("ongo={(id) => S.setTab(id)}");
  });
});

describe("cg186b: named sites, the note and the exclude control", () => {
  const o = MOCK.scenarioOverview("table-sites");
  const comp = readFileSync(new URL("../src/components/overview/Locations.svelte", import.meta.url), "utf8");
  it("the scenario has named sites, one placed by its name, each with the column behind it", () => {
    const named = o.locations.filter((s) => s.named);
    expect(named).toHaveLength(3);
    expect(named.filter((s) => s.placed_by === "name")).toHaveLength(1);
    expect(named.every((s) => s.exclude?.[0].column === "Site")).toBe(true);
    expect(o.tiles.find((t) => t.key === "sites")!.value).toBe(String(o.locations.length));
    expect(o.location_more!.left_out!.excluded).toHaveLength(1);
  });
  it("lists named sites as their own group and says how a dot was placed", () => {
    expect(comp).toContain("Sites named in the tables");
    expect(comp).toContain("Placed by the city in its name");
    expect(comp).toMatch(/filter\(\(s\) => !s\.named\)/);
  });
  it("has the exclude control on sites, countries and values, and the foot with Undo", () => {
    expect(comp).toContain("Not one of our locations: leave the");
    expect(comp.match(/@render leave\(/g)!.length).toBeGreaterThanOrEqual(3);
    expect(comp).toContain('data-testid="undo-left-out"');
    expect(comp).toContain("left out");
    expect(comp).toMatch(/onexclude\?\.\(c, false\)/);
    const ov = readFileSync(new URL("../src/screens/Overview.svelte", import.meta.url), "utf8");
    expect(ov).toContain("onexclude={(c, x) => void S.excludeColumn(c, x)}");
    const st = readFileSync(new URL("../src/lib/stores/overview.svelte.ts", import.meta.url), "utf8");
    expect(st).toContain("/api/v1/overview/sites/exclude");
    const routes = readFileSync(new URL("../../src-tauri/allowed_routes.txt", import.meta.url), "utf8");
    expect(routes).toContain("POST /api/v1/overview/sites/exclude");
  });
});

// cg186c: a name only ONE table uses may be any category of that column: listed apart, not counted
describe("names from one table only", () => {
  const src = readFileSync(new URL("../src/components/overview/Locations.svelte", import.meta.url), "utf8");
  it("are kept out of the counted list and the total", () => {
    expect(src).toContain('sites.filter((s) => s.named && s.support !== "one")');
    expect(src).toContain('sites.filter((s) => s.named && s.support === "one")');
    expect(src).toContain("sites.length - namedOnce.length");
  });
  it("sit in a closed section that says why", () => {
    const sec = src.slice(src.indexOf('data-testid="sites-named-once"'));
    expect(sec.slice(0, 700)).toContain("from one table only");
    expect(sec.slice(0, 700)).toContain("not counted above");
  });
});

