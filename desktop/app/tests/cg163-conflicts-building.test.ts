// cg163b — the Conflicts page while the engine is still building its conflicts base.
// The engine (canongraph/conflicts/rest.py `_screen`) answers `building: true` (empty, with
// `retry_after`) when it has no base yet, and `updating: true` when the list was made from an older
// base. An empty `building` answer is "not known yet" — never "Your documents agree".
// Invented names only.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetFlights } from "../src/lib/api";
import { setTransport, type Transport } from "../src/lib/transport";
import { NOTE_UPDATING, QuietRetry } from "../src/lib/calm";
import { buildingDelayMs, isBuilding, type IssueListing } from "../src/lib/conflicts";
import { conflictsStore as C } from "../src/lib/stores/conflicts.svelte";

const BUILDING = (status: "open" | "checked") => ({
  status, count: 0, shown: 0, open: 0, checked: 0, explained: 0, headline: "Looking for disagreements",
  companies: [], issues: [], building: true, retry_after: 5,
});
const ISSUE = {
  id: "q:1", entity_id: "e:fern", entity: "Fernhollow Labs", aspect: "arr", measure: "arr", headline: "Fernhollow Labs ARR: $4.1M or $4.4M",
  values: [], difference: null, documents: 2, same_in: 2, klass: "genuine", rank: 1, conflict_ids: ["cf:1"], checked: null,
};
const LISTED = (status: "open" | "checked", extra: Record<string, unknown> = {}) => ({
  status, count: status === "open" ? 1 : 0, shown: status === "open" ? 1 : 0, open: 1, checked: 0, explained: 0,
  headline: status === "open" ? "1 disagreement worth checking" : "0 checked",
  companies: status === "open" ? [{ entity_id: "e:fern", entity: "Fernhollow Labs", top: 1, issues: [ISSUE] }] : [],
  issues: status === "open" ? [ISSUE] : [], ...extra,
});

let answer: (path: string) => unknown;
const asked: string[] = [];
const fake: Transport = {
  kind: "mock",
  async invoke<T>(cmd: string, args?: Record<string, unknown>) {
    if (cmd !== "cg_call") return {} as T;
    const path = String(args?.path);
    asked.push(path);
    return answer(path) as T;
  },
  listen() {},
  onDragDrop() {},
};
const status = (p: string): "open" | "checked" => (p.includes("status=checked") ? "checked" : "open");

beforeEach(() => {
  vi.useFakeTimers();
  resetFlights();
  setTransport(fake);
  asked.length = 0;
  C.retryNow(); // cancel any timer left from another test (its promise is ignored)
  C.issues = null;
  C.checkedIssues = null;
  C.openIssues = null;
  C.open = null;
  C.updates = null;
  C.updatesLoad = "idle";
  C.issuesLoad = "idle";
  C.waiting = false;
  C.note = null;
  C.supported = null;
  C.tab = "conflicts";
  asked.length = 0;
});
afterEach(() => {
  vi.useRealTimers();
});

describe("the pure helpers", () => {
  it("isBuilding reads only an explicit building flag", () => {
    expect(isBuilding(BUILDING("open"))).toBe(true);
    expect(isBuilding(LISTED("open"))).toBe(false);
    expect(isBuilding(null)).toBe(false);
    expect(isBuilding({ building: "yes" })).toBe(false);
  });
  it("buildingDelayMs follows retry_after, kept between 2 s and 30 s", () => {
    expect(buildingDelayMs({ retry_after: 5 })).toBe(5000);
    expect(buildingDelayMs({ retry_after: 0 })).toBe(2000);
    expect(buildingDelayMs({ retry_after: 900 })).toBe(30000);
    expect(buildingDelayMs({})).toBe(5000);
  });
  it("QuietRetry.schedule(ms) waits exactly ms", () => {
    let n = 0;
    const r = new QuietRetry(() => n++);
    r.schedule(1234);
    vi.advanceTimersByTime(1233);
    expect(n).toBe(0);
    vi.advanceTimersByTime(1);
    expect(n).toBe(1);
  });
});

describe("a building answer on the Conflicts page", () => {
  it("with nothing shown yet: waits calmly (never an empty 'agree' list) and asks again after retry_after", async () => {
    answer = (p) => BUILDING(status(p));
    await C.load();
    expect(C.issues).toBeNull();
    expect(C.waiting).toBe(true);
    expect(C.issuesLoad).toBe("loading");
    expect(C.error).toBeNull();
    const before = asked.filter((p) => p.includes("/conflicts/issues")).length;
    answer = (p) => LISTED(status(p));
    await vi.advanceTimersByTimeAsync(4999);
    expect(asked.filter((p) => p.includes("/conflicts/issues")).length).toBe(before);
    await vi.advanceTimersByTimeAsync(1);
    await vi.waitFor(() => expect(C.issues?.issues.length).toBe(1));
    expect(C.waiting).toBe(false);
    expect(C.note).toBeNull();
  });

  it("with a list shown: keeps it, with the quiet updating note", async () => {
    answer = (p) => LISTED(status(p));
    await C.load();
    expect(C.issues?.issues.length).toBe(1);
    answer = (p) => BUILDING(status(p));
    await C.load();
    expect(C.issues?.issues.length).toBe(1);
    expect(C.note).toBe(NOTE_UPDATING);
    expect(C.issuesLoad).toBe("loaded");
  });

  it("an answer marked updating shows the note and asks again by itself until it is current", async () => {
    answer = (p) => LISTED(status(p), { updating: true, as_of_event: 7 });
    await C.load();
    expect(C.note).toBe(NOTE_UPDATING);
    answer = (p) => LISTED(status(p));
    await vi.advanceTimersByTimeAsync(5000);
    await vi.waitFor(() => expect(C.note).toBeNull());
  });

  it("the rail badge and graph markers are not zeroed by a building answer", async () => {
    C.openIssues = { open: 3, headline: "3 disagreements worth checking" };
    const kept = { groups: [{ entity_id: "e:fern", entity: "Fernhollow Labs", conflicts: [], max_materiality: 1 }], count: 1, total: 1, by_verdict: {} };
    C.open = kept as never;
    answer = (p) => (p.includes("/conflicts/issues") ? BUILDING(status(p)) : { groups: [], count: 0, total: 0, by_verdict: {}, building: true, retry_after: 5 });
    await C.loadOpen();
    expect(C.openIssues?.open).toBe(3);
    expect(C.open).toBe(kept);
  });

  it("the Updated tab never says 'Nothing updated' from a building answer", async () => {
    answer = () => ({ groups: [], count: 0, total: 0, by_verdict: {}, building: true, retry_after: 5 });
    await C.loadUpdates();
    expect(C.updates).toBeNull();
    expect(C.updatesLoad).toBe("loading");
  });

  it("the page treats a building listing as waiting, not as 'Your documents agree'", () => {
    const src = readFileSync(join(__dirname, "../src/screens/Conflicts.svelte"), "utf8");
    expect(src).toMatch(/\(C\.waiting && !C\.issues\) \|\| L\?\.building\}\s*\n(?:.*\n)?\s*<Waiting/);
    const listing: IssueListing = BUILDING("open") as IssueListing;
    expect(isBuilding(listing)).toBe(true);
  });
});
