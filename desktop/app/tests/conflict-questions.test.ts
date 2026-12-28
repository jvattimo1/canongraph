// cg31 — one question per entity and measure: the answers offered and what each does.
// Deliberate break (applied, failed, reverted): questionActions offering the recommendation
// without its value (keepValue undefined) -> "accepts the recommended value" fails.
import { describe, expect, it } from "vitest";
import { conflictsPath, keepAction, questionActions, type ConflictQuestion } from "../src/lib/conflicts";

const q = {
  aspect: "prop:role",
  recommended: 0,
  values: [
    { value: "Principal Consultant", forms: ["Principal Consultant", "Principal"], sources: [], documents: 1 },
    { value: "Chief Business Officer", forms: ["Chief Business Officer", "CBO"], sources: [], documents: 2 },
  ],
} as unknown as ConflictQuestion;

describe("conflict questions", () => {
  it("accepts the recommended value, and offers the rest", () => {
    const { main, more } = questionActions(q);
    expect(main.map((a) => a.label)).toEqual(["Accept recommendation", "Both true (changed over time)", "Not a conflict"]);
    expect(main[0]).toMatchObject({ resolution: "pick", keepValue: "Principal Consultant", primary: true });
    expect(main.every((a) => a.explain.length > 20)).toBe(true);
    expect(more.map((a) => a.resolution)).toEqual(["both_valid"]);
    expect(main[0].explain).toContain("role");
  });
  it("without a recommendation there is no primary answer", () => {
    expect(questionActions({ ...q, recommended: null }).main.map((a) => a.id)).toEqual(["history", "not_a_conflict"]);
  });
  it("keeps another value by value", () => {
    expect(keepAction(q.values[1], q.aspect)).toMatchObject({ resolution: "pick", keepValue: "Chief Business Officer" });
  });
  it("asks the engine for questions", () => {
    expect(conflictsPath({ verdict: "conflict", questions: true, limit: 50 })).toBe("/api/v1/conflicts?verdict=conflict&questions=1&limit=50");
  });
});
