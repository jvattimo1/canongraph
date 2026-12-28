// CG 2.3 Conflicts view: request shapes and the pure helpers the screens share.
import { beforeEach, describe, expect, it } from "vitest";
import { setTransport, type Transport } from "../src/lib/transport";
import { conflictedEntities, conflictsApi, conflictsPath, markValue, reliabilityLine, reliabilityTone, resolutionsFor } from "../src/lib/conflicts";
import { choiceToRequest, forDocument } from "../src/lib/stores/conflicts.svelte";
import { applyFilters } from "../src/lib/stores/graph.svelte";

const calls: Record<string, unknown>[] = [];
beforeEach(() => {
  calls.length = 0;
  setTransport({ kind: "mock", async invoke<T>(_c: string, a?: Record<string, unknown>) { calls.push(a ?? {}); return {} as T; }, listen() {}, onDragDrop() {} } as Transport);
});

const side = (doc: string, value: string) => ({ claim_id: doc + value, value, doc_id: doc });
const c = (id: string, ent: string, docs: [string, string], status: "open" | "resolved" = "open") => ({ id, detector: "property", entity_id: ent, entity: ent, aspect: "role", verdict: "conflict" as const, reason: "", materiality: 0.5, status, sides: [side(docs[0], "CFO"), side(docs[1], "COO")] as [ReturnType<typeof side>, ReturnType<typeof side>] });

describe("conflicts contract", () => {
  it("builds the list query and sends resolutions the engine accepts", async () => {
    expect(conflictsPath()).toBe("/api/v1/conflicts?limit=200");
    expect(conflictsPath({ verdict: "change_over_time", entity: "Dana W", status: "resolved", minMateriality: 0.3, limit: 5 })).toBe("/api/v1/conflicts?verdict=change_over_time&entity=Dana%20W&status=resolved&min_materiality=0.3&limit=5");
    await conflictsApi.resolve("cf:1", "pick", { pick: 1 });
    await conflictsApi.undo("cf:1");
    await conflictsApi.consistency("a b.md");
    expect(calls).toEqual([
      { path: "/api/v1/conflicts/resolve", body: { id: "cf:1", resolution: "pick", pick: 1 } },
      { path: "/api/v1/conflicts/undo", body: { id: "cf:1" } },
      { path: "/api/v1/documents/a%20b.md/consistency" },
    ]);
    expect(choiceToRequest("pick0")).toEqual({ resolution: "pick", pick: 0 });
    expect(choiceToRequest("outdated1")).toEqual({ resolution: "source_outdated", outdated: 1 });
    expect(choiceToRequest("both_valid")).toEqual({ resolution: "both_valid" });
  });
  it("marks the value in its quote, case-insensitively, and leaves a quote without it whole", () => {
    expect(markValue("Dana serves as Chief Financial Officer here.", "chief financial officer")).toEqual({ before: "Dana serves as ", hit: "Chief Financial Officer", after: " here." });
    expect(markValue("no value", "CFO")).toEqual({ before: "no value", hit: "", after: "" });
  });
  it("labels only sources people have judged", () => {
    expect(reliabilityTone({ reliability: 0.5, confirmed: 0, contradicted: 0, weight: 1 })).toBeNull();
    expect(reliabilityTone({ reliability: 0.25, confirmed: 0, contradicted: 2, weight: 0.5 })).toBe("questioned");
    expect(reliabilityTone({ reliability: 0.75, confirmed: 2, contradicted: 0, weight: 1 })).toBe("reliable");
    expect(reliabilityLine({ reliability: 0.25, confirmed: 0, contradicted: 2, weight: 0.5 })).toMatch(/wrong or outdated 2×/);
  });
  it("offers the likely resolution first for each verdict", () => {
    expect(resolutionsFor("change_over_time")[0].id).toBe("history");
    expect(resolutionsFor("different_scope")[0].id).toBe("both_valid");
    expect(resolutionsFor("conflict")[0].id).toBe("pick0");
  });
  it("narrows to a document and collects the open conflicts' entities", () => {
    const l = { groups: [{ entity_id: "p1", conflicts: [c("a", "p1", ["d1", "d2"]), c("b", "p1", ["d3", "d4"])], max_materiality: 0.5 }, { entity_id: "p2", conflicts: [c("x", "p2", ["d5", "d6"], "resolved")], max_materiality: 0.5 }], count: 3, total: 3, by_verdict: {} };
    const f = forDocument(l, "d3")!;
    expect(f.groups.map((g) => g.conflicts.map((x) => x.id))).toEqual([["b"]]);
    expect(f.total).toBe(1);
    expect([...conflictedEntities(l)]).toEqual(["p1"]);
  });
  it("Show conflicts keeps the conflicted entities and their neighbours", () => {
    const n = (id: string) => ({ id, type: "person", label: id });
    const r = applyFilters([n("a"), n("b"), n("c")], [{ from: "a", to: "b", rel: "x", kind: "rel" }] as never, new Map(), { hiddenTypes: [], hideIsolated: false, minDegree: 0, conflictIds: ["a"] });
    expect(r.nodes.map((x) => x.id)).toEqual(["a", "b"]);
  });
});
