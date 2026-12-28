// s8 Q4: the Calls list and the To-sort list no longer read once per DOCUMENTS_CHANGED; a burst
// folds into one read that still runs after the last event (nothing is left stale).
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetFlights } from "../src/lib/api";
import { bus, EVENTS } from "../src/lib/bus";
import { setTransport } from "../src/lib/transport";
import { CallListStore } from "../src/lib/stores/callList.svelte";
import { SortingStore } from "../src/lib/stores/sorting.svelte";

let seen: string[] = [];
let title = "Call one";
function rig() {
  seen = [];
  setTransport({
    kind: "mock", listen() {}, onDragDrop() {},
    async invoke<T>(_c: string, args?: Record<string, unknown>) {
      const p = String(args?.path ?? "").split("?")[0];
      seen.push(p);
      if (p === "/api/v1/calls/all") return { calls: [{ id: "a", key: "@a", doc_id: null, job_id: "a", title, started: "2026-12-03T09:15:00Z", duration_s: 60, source: "recorded", participants: [], participants_total: 0, project: null, filed: false, state: "ready", has_summary: false, action_items_open: null }], total: 1, not_filed: 1, offset: 0, limit: 50 } as T;
      if (p === "/api/v1/calls/jobs") return { jobs: [] } as T;
      return {} as T;
    },
  });
}
const count = (p: string) => seen.filter((x) => x === p).length;

describe("s8 Q4 folded DOCUMENTS_CHANGED reads", () => {
  beforeEach(() => { vi.useFakeTimers(); resetFlights(); rig(); });
  afterEach(() => { vi.useRealTimers(); });

  it("twenty events in a row are far fewer than twenty /calls/all reads, and the last state is drawn", async () => {
    const L = new CallListStore();
    L.start();
    await vi.advanceTimersByTimeAsync(50);
    const before = count("/api/v1/calls/all");
    for (let i = 0; i < 20; i++) { title = `Call v${i}`; bus.emit(EVENTS.DOCUMENTS_CHANGED, {}); resetFlights(); await vi.advanceTimersByTimeAsync(100); }
    await vi.advanceTimersByTimeAsync(10000);
    const reads = count("/api/v1/calls/all") - before;
    expect(reads).toBeLessThan(5);
    expect(reads).toBeGreaterThanOrEqual(1);
    expect(L.rows[0]?.title).toBe("Call v19");
  });

  it("the to-sort list folds the same way and still reads after the last event", async () => {
    const S = new SortingStore();
    S.start();
    await vi.advanceTimersByTimeAsync(50);
    const before = count("/api/v1/calls/jobs");
    for (let i = 0; i < 20; i++) { bus.emit(EVENTS.DOCUMENTS_CHANGED, {}); resetFlights(); await vi.advanceTimersByTimeAsync(100); }
    await vi.advanceTimersByTimeAsync(10000);
    const reads = count("/api/v1/calls/jobs") - before;
    expect(reads).toBeLessThan(5);
    expect(reads).toBeGreaterThanOrEqual(1);
    S.stop();
  });
});
