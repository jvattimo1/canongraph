// cg289: scrolling up in the live transcript during a recording is not undone by the next line.
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { atBottom } from "../src/lib/recorder";

const panel = readFileSync(new URL("../src/components/RecordPanel.svelte", import.meta.url), "utf8");

describe("the live transcript follows only while the person is at the bottom", () => {
  it("at the bottom, or within a line of it, it follows", () => {
    expect(atBottom(1000, 660, 340)).toBe(true);
    expect(atBottom(1000, 640, 340)).toBe(true);
    expect(atBottom(120, 0, 340)).toBe(true);          // shorter than its box
  });
  it("scrolled up to read, it does not", () => {
    expect(atBottom(1000, 400, 340)).toBe(false);
    expect(atBottom(1000, 0, 340)).toBe(false);
  });
  it("the panel moves to the newest line only while following, and offers the way back", () => {
    expect(panel).toMatch(/onscroll=\{onScroll\}/);
    expect(panel).toMatch(/if \(scroller && untrack\(\(\) => following\)\) scroller\.scrollTop = scroller\.scrollHeight/);
    expect(panel).not.toMatch(/if \(scroller\) scroller\.scrollTop = scroller\.scrollHeight;\n  \}\);/);
    expect(panel).toMatch(/\{#if !following\}<button[^>]*data-testid="jump-to-latest"/);
  });
});
