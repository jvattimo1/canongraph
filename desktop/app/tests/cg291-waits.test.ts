// cg291 — an unfiled call that waits for its project shows the one line; the person's own button stays.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { writeButton } from "../src/lib/recorder";

const page = readFileSync("src/components/CallSummary.svelte", "utf8");

describe("a call that waits for its project", () => {
  it("shows the engine's line under the summary", () => {
    expect(page).toMatch(/w\.waits\) && w\.note/);
  });
  it("still offers Write summary, because the engine keeps will_send for the person's click", () => {
    const w = { will_send: true, provider: "claude-code", label: "Claude Code", code: "waits-for-project", waits: true, note: "x", choose: false, retry: false, disclosure: null, builtin_label: "Built-in" } as never;
    expect(writeButton({ engine: "rules", writer: w, note: null, running: false } as never)).toBe("Write summary");
  });
});
