// cg257 — the side panel's keyed lists: Svelte throws on a repeated key (in production too), and two
// corrections or two questions can read the same. Lists whose items can repeat are keyed by position.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const panel = readFileSync(new URL("../src/components/overview/SubjectPage.svelte", import.meta.url), "utf8");

describe("the subject page's lists", () => {
  it("corrections and questions are not keyed by their text", () => {
    expect(panel).not.toMatch(/as c \(c\.label \+ c\.value\)/);
    expect(panel).not.toMatch(/as a \(a\.session \+ a\.when \+ a\.question\)/);
    expect(panel).toMatch(/page\.asked \?\? \[\] as a, i \(i\)/);
  });
});
