// cg184: while the first overview is prepared and no question has been asked yet, the page does not
// say "0 of 0 questions answered"; and the rail's two round buttons sit on its centre line.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const page = readFileSync(new URL("../src/screens/Overview.svelte", import.meta.url), "utf8");
const help = readFileSync(new URL("../src/components/tutorial/RailHelp.svelte", import.meta.url), "utf8");

describe("the first overview's banner", () => {
  const banner = page.slice(page.indexOf('data-testid="building"'), page.indexOf("{#if S.editing}"));
  it("counts questions only once some have been asked", () => {
    expect(banner).toContain("o.header.progress && o.header.progress.of > 0");
    expect(banner).toContain("questions answered so far.");
  });
  it("says what it is doing before that", () => {
    expect(banner).toContain("{:else}Reading the key documents first.{/if}");
  });
});

describe("the rail's help buttons", () => {
  it("are centred like the items above and below them", () => {
    const rule = help.slice(help.indexOf("  .rh {"), help.indexOf("  .item {"));
    expect(rule).toContain("flex-direction: column;");
    expect(rule).toContain("align-items: center;");
  });
});
