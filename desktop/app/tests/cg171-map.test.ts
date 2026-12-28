// cg171 — the Locations map: bundled data, a projection that fits the sites, a row for every site.
import { describe, expect, it } from "vitest";
import { boxOf, countries, dotRadius, drawCountries, fitProjection, MIN_SPAN, place, sameCountry } from "../src/lib/geo";
import * as MOCK from "../src/mocks/overview";

const W = 640, H = 440, PAD = 54;

describe("the map", () => {
  it("is drawn from bundled data: the 110m countries are in the package, nothing is fetched", () => {
    const c = countries();
    expect(c.length).toBeGreaterThan(150);
    expect(c.some((f) => f.properties.name === "Denmark")).toBe(true);
  });
  it("fits invented sites inside the box with padding", () => {
    for (const s of ["full", "longtext", "general"] as const) {
      const sites = MOCK.scenarioOverview(s).locations;
      const proj = fitProjection(sites, W, H, PAD);
      for (const site of sites) {
        const p = place(proj, site)!;
        expect(p, site.name).not.toBeNull();
        expect(p[0]).toBeGreaterThanOrEqual(PAD - 1);
        expect(p[0]).toBeLessThanOrEqual(W - PAD + 1);
        expect(p[1]).toBeGreaterThanOrEqual(PAD - 1);
        expect(p[1]).toBeLessThanOrEqual(H - PAD + 1);
      }
    }
  });
  it("one site does not zoom to a pixel, and a world spread uses the world view", () => {
    const one = [{ lat: 55.4, lon: 10.39 }];
    const b = boxOf(one);
    expect(b.east - b.west).toBeGreaterThanOrEqual(MIN_SPAN);
    expect(place(fitProjection(one, W, H, PAD), one[0])).not.toBeNull();
    const wide = [{ lat: 55, lon: 10 }, { lat: -33, lon: 151 }, { lat: 40, lon: -74 }];
    const proj = fitProjection(wide, W, H, PAD);
    for (const s of wide) expect(place(proj, s)).not.toBeNull();
    expect(drawCountries(proj, W, H).length).toBeGreaterThan(100);
  });
  it("every site has a list row, and a dot", () => {
    const sites = MOCK.scenarioOverview("longtext").locations;
    expect(sites).toHaveLength(35);
    const comp = require("node:fs").readFileSync(new URL("../src/components/overview/Locations.svelte", import.meta.url), "utf8") as string;
    expect(comp).toMatch(/\{#snippet siteRow\(s: Site\)\}\s*(<!--.*-->\s*)?<li class="row"/);
    expect(comp).toMatch(/sites\.flatMap/);
    expect(new Set(sites.map((s) => s.id)).size).toBe(sites.length);
  });
  it("matches a site's country to the atlas, and sizes dots by headcount", () => {
    expect(sameCountry("USA", "United States of America")).toBe(true);
    expect(sameCountry("denmark", "Denmark")).toBe(true);
    expect(sameCountry("Sweden", "Denmark")).toBe(false);
    expect(dotRadius(null, 600)).toBe(5);
    expect(dotRadius(600, 600)).toBe(14);
    expect(dotRadius(150, 600)).toBeLessThan(dotRadius(600, 600));
  });
});
