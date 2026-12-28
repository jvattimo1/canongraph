// cg338 — "This week": pure helpers and the mock's shape.
import { describe, expect, it, vi } from "vitest";

vi.mock("../src/lib/api", () => ({ call: () => Promise.resolve({}) }));

import { copyText, drawn, emptyLine, skippedLine, type WeekView } from "../src/lib/week";
import { weekView } from "../src/mocks/week338";
import { BLOCK_TITLES, DEFAULT_TAB_DEFS, hasContent } from "../src/lib/overview";

describe("This week", () => {
  it("says the quiet sentence for an empty week", () => {
    expect(emptyLine(7)).toBe("Nothing new in the last 7 days.");
    expect(emptyLine(1)).toBe("Nothing new in the last day.");
    const v = weekView("empty");
    expect(v.empty).toBe(true);
    expect(copyText(v)).toContain("Nothing new in the last 7 days.");
  });

  it("draws the counted lines, then 'and N more', and keeps the closing note apart", () => {
    const v = weekView("full");
    const docs = drawn(v.sections[0]);
    expect(docs.lines).toHaveLength(2);
    expect(docs.more).toBe("and 3 more");
    const closed = drawn(v.sections.find((s) => s.key === "closed")!);
    expect(closed.lines).toHaveLength(1);
    expect(closed.notes[0].text).toBe("2 requests are still outstanding.");
    expect(drawn(v.sections[1]).more).toBeNull();
  });

  it("copies the engine's text, and builds the same text when it is missing", () => {
    const v = weekView("skipped");
    expect(copyText(v)).toBe(v.text);
    const bare: WeekView = { ...v, text: "" };
    const made = copyText(bare);
    expect(made).toBe(v.text);
    expect(made).toContain("- and 3 more");
    expect(made).toContain("Could not be read this time: figures.");
    expect(skippedLine(weekView("full"))).toBe("");
  });

  it("uses plain words: no em dashes and no angle brackets in the sample", () => {
    expect(JSON.stringify(weekView("full"))).not.toMatch(/[—<>]/);
  });

  it("is a tab of the Overview that is always there", () => {
    expect(DEFAULT_TAB_DEFS.map((t) => t.id)).toContain("week");
    expect(BLOCK_TITLES.week).toBe("This week");
    expect(hasContent("week", {} as never, { newSince: false, hasAnalysis: false })).toBe(true);
  });
});
