// cg165b — the Graph 2.0 card and the engine's "building" count (cg165: the first decisions-at-risk
// count after a start is made behind the answer). The card keeps what it showed, asks again after
// the given delay, and never drops the Undo warning because of it.
import { describe, expect, it } from "vitest";
import { countBuilding, mergeStatus, pollDelay, undoWarning, type Graph2Status } from "../src/lib/graph2";

const migrated: Graph2Status = {
  offer: false, state: "migrated", reason: "", documents: 40, data_room_documents: 12,
  migrated: true, can_undo: true, run: { run_id: "r1", state: "switching" }, decisions_at_risk: 4,
};
const building: Graph2Status = { ...migrated, decisions_at_risk: null, decisions_at_risk_state: "building", retry_after: 5 };

describe("a building count", () => {
  it("is recognised", () => {
    expect(countBuilding(building)).toBe(true);
    expect(countBuilding(migrated)).toBe(false);
    expect(countBuilding(null)).toBe(false);
  });

  it("keeps the count the card already showed, so the Undo warning stays", () => {
    const shown = mergeStatus(migrated, building);
    expect(shown.decisions_at_risk).toBe(4);
    expect(undoWarning(shown)).toBe("Undo also removes 4 decisions you made on findings since the upgrade.");
  });

  it("with nothing shown before, says calmly that it is still counting", () => {
    const shown = mergeStatus(null, building);
    expect(shown.decisions_at_risk).toBeNull();
    expect(undoWarning(shown)).toMatch(/^Still counting the decisions Undo would also remove/);
  });

  it("a real answer replaces the kept count, even a smaller one", () => {
    const shown = mergeStatus(mergeStatus(migrated, building), { ...migrated, decisions_at_risk: 0 });
    expect(shown.decisions_at_risk).toBe(0);
    expect(undoWarning(shown)).toBe("");
  });

  it("asks again after the engine's delay, and stops once the count is in", () => {
    expect(pollDelay(building, false)).toBe(5000);
    expect(pollDelay({ ...building, retry_after: undefined }, false)).toBe(5000);
    expect(pollDelay({ ...building, retry_after: 0 }, false)).toBe(1000);
    expect(pollDelay(building, true)).toBe(3000);
    expect(pollDelay(migrated, false)).toBeNull();
  });
});
