// cg285 — "write it again" never claims "Written again." when no ending was kept, and a poll that fails
// while it writes (CanonGraph restarted, a time-out) gives the controls back with a plain sentence.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { NO_ENDING_LINE, writeOutcomeText } from "../src/lib/recorder";

const page = readFileSync("src/components/CallSummary.svelte", "utf8");

describe("write it again tells the truth", () => {
  it("no ending kept is not a success", () => {
    expect(writeOutcomeText(null, "Claude Code")).toEqual({ ok: false, text: NO_ENDING_LINE });
    expect(writeOutcomeText(undefined, "Claude Code").ok).toBe(false);
    expect(page).not.toMatch(/text: "Written again\."/);
  });

  it("a failed poll during a write ends the write", () => {
    const catchBlock = page.slice(page.indexOf("} catch (e) {"), page.indexOf("$effect("));
    expect(catchBlock).toMatch(/quiet && pending\) finishWrite\(null\)/);
  });
});
