// cg31 — the Conflicts view at hundreds of items: one decision per near-duplicate cluster (a pick
// is by VALUE, since each copy may list the sides in either order) and "by kind" facets.
// Deliberate break (applied, failed, reverted): clusterRequest picking by side index
// (`keep_value: c.sides[0].value` regardless of `pick`) -> the "keeps the chosen value" test fails.
import { describe, expect, it } from "vitest";
import { clusterRequest, conflictsPath, topAspects, type Conflict } from "../src/lib/conflicts";

const c = {
  id: "cf:1",
  sides: [{ claim_id: "a", value: "$31.2m" }, { claim_id: "b", value: "$31.4m" }],
  similar_ids: ["cf:2", "cf:3"],
} as unknown as Conflict;

describe("conflict clusters", () => {
  it("resolves every copy with one request", () => {
    expect(clusterRequest(c, "not_a_conflict")).toEqual({ ids: ["cf:1", "cf:2", "cf:3"], resolution: "not_a_conflict" });
  });
  it("keeps the chosen value, not a side index", () => {
    expect(clusterRequest(c, "pick", 1)).toEqual({ ids: ["cf:1", "cf:2", "cf:3"], resolution: "pick", keep_value: "$31.4m" });
    expect(clusterRequest(c, "pick", 0)?.keep_value).toBe("$31.2m");
  });
  it("never batches a one-sided decision", () => {
    expect(clusterRequest(c, "source_outdated")).toBeNull();
    expect(clusterRequest(c, "pick")).toBeNull();
  });
  it("asks the engine for clusters and one kind", () => {
    expect(conflictsPath({ verdict: "conflict", aspect: "arr growth", collapse: true, limit: 300 }))
      .toBe("/api/v1/conflicts?verdict=conflict&aspect=arr%20growth&collapse=1&limit=300");
  });
  it("offers the biggest kinds first", () => {
    expect(topAspects({ by_aspect: { role: 3, status: 9, arr: 3, hour: 1 } }, 3)).toEqual([
      { aspect: "status", count: 9 }, { aspect: "arr", count: 3 }, { aspect: "role", count: 3 }]);
    expect(topAspects(null)).toEqual([]);
  });
});
