import { describe, expect, it } from "vitest";
import { compact, msText, savedText, trendBars, usageEmptyText } from "../src/lib/usage";

describe("usage card", () => {
  it("reads numbers the way a person does", () => {
    expect([compact(1240), compact(12400), compact(1_200_000)]).toEqual(["1,240", "12k", "1.2M"]);
    expect([msText(140), msText(2300), msText(null)]).toEqual(["140 ms", "2.3 s", "—"]);
  });
  it("explains an empty card instead of hiding it", () => {
    expect(usageEmptyText({ coverage: { documents: 1240, notes: 2 } })).toContain("1,240 documents covered");
    expect(usageEmptyText({ coverage: { documents: 1, notes: 0 } })).toContain("1 document covered");
  });
  it("claims no saving before anything was answered from the cache", () => {
    expect(savedText({ tokens_saved: 0, repeats_answered: 0 })).toBe("Nothing yet");
    expect(savedText({ tokens_saved: 12400, repeats_answered: 3 })).toBe("about 12k");
  });
  it("scales bars to the busiest day and keeps an idle month flat", () => {
    const d = (q: number) => ({ day: "d", questions: q, tokens: 0 });
    expect(trendBars([d(1), d(4), d(0)])).toEqual([25, 100, 0]);
    expect(trendBars([d(0), d(0)])).toEqual([0, 0]);
  });
});

import { sentText, toolLine } from "../src/lib/usage";

describe("what was sent, and what each tool did (cg115, review F6)", () => {
  it("says per tool in plain words, most used first, and names a tool it does not know as it is", () => {
    expect(toolLine({ read: 5, search: 12, map: 1 })).toBe("Searched 12 times · opened a page or document 5 times · looked at how things connect once");
    expect(toolLine({ future_tool: 3 })).toBe("Future_tool 3 times");
    expect(toolLine({ search: 0 })).toBe("");
    expect(toolLine(undefined)).toBe("");
  });
  it("claims only what the engine counts: replies to searches and written answers", () => {
    expect(sentText({ tokens_sent: 12400, questions: 40 })).toBe("Sent to your AI tools: about 12k tokens of replies, across 40 searches and answers.");
    expect(sentText({ tokens_sent: 300, questions: 1 })).toContain("across 1 search or answer");
    expect(sentText({ tokens_sent: 0, questions: 0 })).toBe("");
  });
});
