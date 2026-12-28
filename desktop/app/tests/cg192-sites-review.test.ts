// cg192 — review of cg186: a country named by the gazetteer's spelling is found on the map's atlas.
import { describe, expect, it } from "vitest";
import { countryPoints, sameCountry } from "../src/lib/geo";

describe("country tint and fit by name", () => {
  it("finds the atlas shape for the gazetteer's spelling of common countries", () => {
    const pairs: [string, string][] = [
      ["Bosnia and Herzegovina", "Bosnia and Herz."], ["Dominican Republic", "Dominican Rep."],
      ["Congo (Kinshasa)", "Dem. Rep. Congo"], ["Congo (Brazzaville)", "Congo"], ["Ivory Coast", "Côte d'Ivoire"],
      ["North Macedonia", "Macedonia"], ["The Bahamas", "Bahamas"], ["The Gambia", "Gambia"],
      ["Central African Republic", "Central African Rep."], ["East Timor", "Timor-Leste"],
      ["South Sudan", "S. Sudan"], ["Equatorial Guinea", "Eq. Guinea"], ["Guinea Bissau", "Guinea-Bissau"],
    ];
    for (const [g, a] of pairs) expect(sameCountry(g, a), g).toBe(true);
    expect(countryPoints(pairs.map((p) => p[0]))).toHaveLength(pairs.length);
    expect(sameCountry("Congo (Brazzaville)", "Dem. Rep. Congo")).toBe(false);
    expect(sameCountry("Sudan", "S. Sudan")).toBe(false);
  });
});

// a closed <details> still renders its rows: 300 names from one table only were 300 rows and
// source chips in the page while nobody had opened the section
describe("names from one table only", () => {
  it("are rendered only once the section is opened", async () => {
    const { readFileSync } = await import("node:fs");
    const src = readFileSync(new URL("../src/components/overview/Locations.svelte", import.meta.url), "utf8");
    const sec = src.slice(src.indexOf('data-testid="sites-named-once"'), src.indexOf("</details>", src.indexOf('data-testid="sites-named-once"')));
    expect(sec).toContain("bind:open={onceOpen}");
    expect(sec).toMatch(/\{#if onceOpen\}<ul class="list">\{#each namedOnce/);
  });
});
