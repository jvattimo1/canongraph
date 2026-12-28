// s8 b4 M5: a long Findings kind draws its first page and offers "Show more"; every item stays reachable, in order.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { FINDINGS_PAGE, pageItems } from "../src/lib/findings";

describe("s8 M5 findings paging", () => {
  it("first page is at least 200, order kept, every item reachable by more pages", () => {
    expect(FINDINGS_PAGE).toBeGreaterThanOrEqual(200);
    const all = Array.from({ length: 1500 }, (_, i) => ({ id: `r${i}` }));
    const first = pageItems(all);
    expect(first.shown.map((x) => x.id)).toEqual(all.slice(0, FINDINGS_PAGE).map((x) => x.id));
    expect(first.hidden).toBe(1500 - FINDINGS_PAGE);
    let limit = FINDINGS_PAGE; let guard = 0;
    while (pageItems(all, limit).hidden > 0 && guard++ < 50) limit += FINDINGS_PAGE;
    expect(pageItems(all, limit).shown).toEqual(all);
  });
  it("a short list has nothing hidden", () => {
    expect(pageItems([1, 2, 3]).hidden).toBe(0);
  });
  it("the screen draws through pageItems and has a Show more button", () => {
    const src = readFileSync("src/screens/Findings.svelte", "utf8");
    expect(src).toMatch(/pageItems\(g\.items, limitOf\(g\.kind\)\)\.shown/);
    expect(src).toMatch(/data-testid="show-more-/);
  });
});
