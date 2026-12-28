// cg166 - after an update that changes how disagreements are grouped, the engine keeps serving the
// last saved briefing (marked `updating`) until the new conflicts base exists, instead of
// "Preparing" with nothing. The page says so in one quiet line.
//
// Deliberate-break check (apply, see the named test fail, revert): make `updatingText` ignore
// `index_pending` -> "says nothing on an ordinary ready briefing" fails.
import { describe, expect, it } from "vitest";
import { updatingText, type Briefing } from "../src/lib/briefing";

function briefing(over: Partial<Briefing> = {}, state = "ready"): Briefing {
  return {
    header: { project: "Larch Carve-out", since: null, as_of: "2026-11-30T13:52:00Z",
      coverage: { read: 40, total: 40 }, state, rules_only: true } as Briefing["header"],
    arrived: [], disagrees: [], still_open: [], more_open: 0, possible: 0, earlier: null,
    working: null, ...over,
  };
}

describe("cg166 briefing updating line", () => {
  it("says the shown briefing is the last one while a newer one is prepared", () => {
    expect(updatingText(briefing({ updating: true, index_pending: true }))).toMatch(/last briefing/);
  });
  it("says nothing on an ordinary ready briefing", () => {
    expect(updatingText(briefing())).toBeNull();
    expect(updatingText(briefing({ updating: false }))).toBeNull();
    expect(updatingText(briefing({ updating: true }))).toBeNull();     // an ordinary rebuild
  });
  it("says nothing while preparing (that screen has its own words)", () => {
    expect(updatingText(briefing({ updating: true, index_pending: true }, "preparing"))).toBeNull();
  });
});
