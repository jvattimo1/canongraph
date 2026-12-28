// s8 b4b L1: two overlapping decisions: a refused one puts back ONLY itself, and a later one keeps its busy mark.
import { beforeEach, describe, expect, it } from "vitest";
import { resetFlights } from "../src/lib/api";
import { setTransport } from "../src/lib/transport";
import { conflictsStore } from "../src/lib/stores/conflicts.svelte";
import { putBackIssue, type Issue, type IssueListing } from "../src/lib/conflicts";

const deferred = <T,>() => { let resolve!: (v: T) => void; let reject!: (e: unknown) => void; const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; }); return { promise, resolve, reject }; };
const issue = (id: string): Issue => ({
  id, entity_id: "e1", entity: "Larch", aspect: "revenue", measure: "Revenue", headline: id, values: [], difference: null, same_in: 0, rank: 1, conflict_ids: [id], checked: null,
});
const listing = (ids: string[]): IssueListing => {
  const issues = ids.map(issue);
  return { status: "open", count: issues.length, shown: issues.length, open: issues.length, checked: 0, explained: 0, headline: "", companies: [{ entity_id: "e1", entity: "Larch", top: 1, issues }], issues };
};

describe("s8 L1 overlapping conflict decisions", () => {
  beforeEach(() => { resetFlights(); });

  it("putBackIssue re-inserts one issue at its place and counts it open again", () => {
    const l = putBackIssue(listing(["i1", "i3"]), issue("i2"), 1)!;
    expect(l.issues.map((i) => i.id)).toEqual(["i1", "i2", "i3"]);
    expect(l.open).toBe(3);
    expect(l.companies[0].issues.map((i) => i.id)).toContain("i2");
  });

  it("A refused after B was recorded: B stays out of the open list, A is back, B's busy mark survives", async () => {
    const a = deferred<unknown>();
    const b = deferred<unknown>();
    let n = 0;
    setTransport({
      kind: "mock", listen() {}, onDragDrop() {},
      async invoke<T>(_c: string, args?: Record<string, unknown>) {
        const p = String(args?.path ?? "");
        if (p.startsWith("/api/v1/conflicts/check")) return (await (++n === 1 ? a.promise : b.promise)) as T;
        return (await new Promise(() => {})) as T; // the reload a success starts never answers here
      },
    });
    conflictsStore.issues = listing(["iA", "iB", "iC"]);
    conflictsStore.checkedIssues = null;
    const pa = conflictsStore.check(issue("iA"), "both");
    const pb = conflictsStore.check(issue("iB"), "both");
    b.resolve({ batch_id: "b1" });
    await pb;
    a.reject(new Error("engine refused"));
    await pa;
    expect(conflictsStore.issues!.issues.map((i) => i.id).sort()).toEqual(["iA", "iC"]);
    expect(conflictsStore.busy).toBeNull();
  });

  it("A finishing while B is still in flight leaves B marked busy", async () => {
    const a = deferred<unknown>();
    const b = deferred<unknown>();
    let n = 0;
    setTransport({
      kind: "mock", listen() {}, onDragDrop() {},
      async invoke<T>(_c: string, args?: Record<string, unknown>) {
        const p = String(args?.path ?? "");
        if (p.startsWith("/api/v1/conflicts/check")) return (await (++n === 1 ? a.promise : b.promise)) as T;
        return (await new Promise(() => {})) as T; // the reload a success starts never answers here
      },
    });
    conflictsStore.issues = listing(["iA", "iB"]);
    const pa = conflictsStore.check(issue("iA"), "both");
    const pb = conflictsStore.check(issue("iB"), "both");
    a.resolve({ batch_id: "a1" });
    await pa;
    expect(conflictsStore.busy).toBe("iB");
    b.resolve({ batch_id: "b1" });
    await pb;
    expect(conflictsStore.busy).toBeNull();
  });
});
