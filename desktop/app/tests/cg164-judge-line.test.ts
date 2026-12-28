// cg164 — the Briefing's one quiet line about Claude's checking, and no "N possible" count while
// the judge is on (the owner read "224 possible disagreements not yet sure enough to list" as noise).
import { describe, expect, it } from "vitest";
import { judgeText, showPossible, type Briefing } from "../src/lib/briefing";
import { scenarioBriefing } from "../src/mocks/briefing";

const base = (): Briefing => scenarioBriefing("up-to-date");

describe("cg164 the judge's progress line", () => {
  it("says how far it got while it runs", () => {
    expect(judgeText(scenarioBriefing("judging"))).toBe("Checking 30 possible disagreements: 12 done");
  });
  it("says plainly when nothing is confirmed", () => {
    expect(judgeText(scenarioBriefing("none-confirmed"))).toBe("Checked 30 of 226 possible disagreements: none confirmed so far");
  });
  it("is a plain count when lines were confirmed", () => {
    const b = scenarioBriefing("nothing-new");
    const j = { ...b, header: { ...b.header, rules_only: false, judge: { checked: 30, of: 226, running: false } } };
    expect(judgeText(j)).toBe("Checked 30 of 226 possible disagreements");
  });
  it("is silent when rules-only, not judged yet, or not ready", () => {
    const b = base();
    expect(judgeText(b)).toBeNull();
    expect(judgeText({ ...b, header: { ...b.header, rules_only: true, judge: { checked: 3, of: 9, running: false } } })).toBeNull();
    expect(judgeText({ ...b, header: { ...b.header, judge: { checked: 0, of: 9, running: false } } })).toBeNull();
    expect(judgeText({ ...b, header: { ...b.header, state: "preparing", judge: { checked: 3, of: 9, running: false } } })).toBeNull();
  });
  it("never shows the possible count while the judge is on", () => {
    expect(showPossible(scenarioBriefing("none-confirmed"))).toBe(false);
    expect(showPossible(scenarioBriefing("judging"))).toBe(false);
    const b = base();
    expect(showPossible({ ...b, possible: 3, header: { ...b.header, rules_only: true } })).toBe(true);
  });
});

describe("cg164b: nothing open is said only when the judge has read everything", () => {
  it("stillChecking while candidates wait or the judge runs; not when rules only or done", async () => {
    const { stillChecking } = await import("../src/lib/briefing");
    const { scenarioBriefing } = await import("../src/mocks/briefing");
    expect(stillChecking(scenarioBriefing("none-confirmed"))).toBe(true);
    expect(stillChecking(scenarioBriefing("judging"))).toBe(true);
    expect(stillChecking(scenarioBriefing("rules-only"))).toBe(false);
    expect(stillChecking(scenarioBriefing("up-to-date"))).toBe(false);
    const done = scenarioBriefing("none-confirmed");
    done.header.judge = { checked: 226, of: 226, running: false };
    expect(stillChecking(done)).toBe(false);
  });
});
