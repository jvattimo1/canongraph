// s8 review M2 + L1: a refused decision is put back only into the list it was decided under, and at its old place.
import { beforeEach, describe, expect, it } from "vitest";
import { resetFlights } from "../src/lib/api";
import { setTransport } from "../src/lib/transport";
import { conflictsStore } from "../src/lib/stores/conflicts.svelte";
import { issuePlace, putBackIssue, type Issue, type IssueListing } from "../src/lib/conflicts";

const deferred = <T,>() => { let resolve!: (v: T) => void; let reject!: (e: unknown) => void; const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; }); return { promise, resolve, reject }; };
const issue = (id: string, ent = "e1"): Issue => ({ id, entity_id: ent, entity: ent, aspect: "revenue", measure: "Revenue", headline: id, values: [], difference: null, same_in: 0, rank: 1, conflict_ids: [id], checked: null });
const listing = (groups: Record<string, string[]>): IssueListing => {
  const companies = Object.entries(groups).map(([ent, ids]) => ({ entity_id: ent, entity: ent, top: 1, issues: ids.map((i) => issue(i, ent)) }));
  const issues = companies.flatMap((c) => c.issues);
  return { status: "open", count: issues.length, shown: issues.length, open: issues.length, checked: 0, explained: 0, headline: "", companies, issues };
};
function refusing() {
  const a = deferred<unknown>();
  setTransport({ kind: "mock", listen() {}, onDragDrop() {}, async invoke<T>(_c: string, args?: Record<string, unknown>) {
    const p = String(args?.path ?? "");
    if (p.startsWith("/api/v1/conflicts/check")) return (await a.promise) as T;
    return (await new Promise(() => {})) as T;
  } });
  return a;
}

describe("s8 review M2 refused decision and its context", () => {
  beforeEach(() => { resetFlights(); conflictsStore.entity = null; });

  it("a project switch during the decision: the old project's issue is not put into the new list", async () => {
    const a = refusing();
    conflictsStore.issues = listing({ eX: ["xA", "xB"] });
    const pa = conflictsStore.check(issue("xA", "eX"), "both");
    conflictsStore.forgetProject(); // what MEMORY_SWITCHED does first
    conflictsStore.issues = listing({ eY: ["yC"] }); // the new project's list arrives
    a.reject(new Error("refused"));
    await pa;
    expect(conflictsStore.issues!.issues.map((i) => i.id)).toEqual(["yC"]);
    expect(conflictsStore.issues!.open).toBe(1);
  });

  it("an entity filter change during the decision: the issue is not put into the filtered list", async () => {
    const a = refusing();
    conflictsStore.issues = listing({ e1: ["i1", "i2"] });
    const pa = conflictsStore.check(issue("i1", "e1"), "both");
    conflictsStore.entity = "e2"; // the person narrowed the list meanwhile
    conflictsStore.issues = listing({ e2: ["z9"] });
    a.reject(new Error("refused"));
    await pa;
    expect(conflictsStore.issues!.issues.map((i) => i.id)).toEqual(["z9"]);
  });

  it("the same project and filter: it still goes back", async () => {
    const a = refusing();
    conflictsStore.issues = listing({ e1: ["i1", "i2"] });
    const pa = conflictsStore.check(issue("i1", "e1"), "both");
    a.reject(new Error("refused"));
    await pa;
    expect(conflictsStore.issues!.issues.map((i) => i.id)).toEqual(["i1", "i2"]);
  });
});

describe("s8 review L1 put-back keeps its place in the card", () => {
  it("goes back to its place inside its company card", () => {
    const l = listing({ e1: ["i1", "i3"], e2: ["j1"] });
    const place = { within: 1, company: 0 };
    const back = putBackIssue(l, issue("i2", "e1"), 1, place)!;
    expect(back.companies[0].issues.map((i) => i.id)).toEqual(["i1", "i2", "i3"]);
  });
  it("a company that had emptied goes back to its old position, not the end", () => {
    const l = listing({ e2: ["j1"], e3: ["k1"] });
    const back = putBackIssue(l, issue("i1", "e1"), 0, { within: 0, company: 0 })!;
    expect(back.companies.map((c) => c.entity_id)).toEqual(["e1", "e2", "e3"]);
  });
  it("issuePlace reads where an issue sits", () => {
    const l = listing({ e1: ["i1", "i2"], e2: ["j1", "j2"] });
    expect(issuePlace(l, issue("j2", "e2"))).toEqual({ within: 1, company: 1 });
  });
  it("end to end: a refused check lands back in the middle of its card", async () => {
    resetFlights();
    const a = refusing();
    conflictsStore.entity = null;
    conflictsStore.issues = listing({ e1: ["i1", "i2", "i3"] });
    const pa = conflictsStore.check(issue("i2", "e1"), "both");
    a.reject(new Error("refused"));
    await pa;
    expect(conflictsStore.issues!.companies[0].issues.map((i) => i.id)).toEqual(["i1", "i2", "i3"]);
  });
});
