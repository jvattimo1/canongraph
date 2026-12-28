// The usage card sits ABOVE the two-column grid. It used to be the grid's first child, so auto-placement
// put it in the wide column and pushed the feed into the 340 px column beside it.
// Deliberate break (applied, failed, reverted): moving <UsageCard /> back inside <div class="cols">.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const src = readFileSync(new URL("../src/screens/Activity.svelte", import.meta.url), "utf8");

describe("Activity layout", () => {
  it("renders the usage card before the grid, not inside it", () => {
    const card = src.indexOf("<UsageCard />");
    const cols = src.indexOf('<div class="cols">');
    const feed = src.indexOf('<section class="feed"');
    expect(card).toBeGreaterThan(-1);
    expect(card).toBeLessThan(cols);
    expect(cols).toBeLessThan(feed);
  });
  it("the grid's first child is the feed", () => {
    const afterCols = src.slice(src.indexOf('<div class="cols">') + '<div class="cols">'.length).trimStart();
    expect(afterCols.startsWith('<section class="feed"')).toBe(true);
  });
});
