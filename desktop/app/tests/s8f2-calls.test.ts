// s8 review L3 + L4: the calls store clears on a project switch even when nobody watches it; filing calls yourself is one read.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetFlights } from "../src/lib/api";
import { setTransport } from "../src/lib/transport";
import { bus, EVENTS } from "../src/lib/bus";
import { callsStore } from "../src/lib/stores/calls.svelte";
import { CallListStore } from "../src/lib/stores/callList.svelte";

let seen: string[] = [];
function rig() {
  seen = [];
  setTransport({ kind: "mock", listen() {}, onDragDrop() {}, async invoke<T>(_c: string, args?: Record<string, unknown>) {
    const p = String(args?.path ?? "").split("?")[0];
    seen.push(p);
    if (p === "/api/v1/calls/all") return { calls: [], total: 0, not_filed: 0, offset: 0, limit: 50 } as T;
    if (p === "/api/v1/calls") return { calls: [{ doc_id: "doc-larch-1", title: "Larch call" }], total: 1 } as T;
    return { failed: 0, filed: 1, results: [] } as T;
  } });
}

describe("s8 review L3 the unwatched calls store hears project switches", () => {
  beforeEach(() => { resetFlights(); rig(); });
  it("a MEMORY_SWITCHED clears a list that was read earlier, and reads nothing if nobody watches", async () => {
    // an earlier read happened (a What changed click), then nothing watches
    callsStore.calls = [{ doc_id: "doc-old", title: "Old" } as never];
    (callsStore as unknown as { listWanted: boolean }).listWanted = false;
    await Promise.all(bus.emit(EVENTS.MEMORY_SWITCHED, { from: "Larch", to: "Alder" }));
    expect(callsStore.calls).toEqual([]);
    expect(seen.filter((p) => p === "/api/v1/calls")).toHaveLength(0);
  });
});

describe("s8 review L4 own filing", () => {
  beforeEach(() => { vi.useFakeTimers(); resetFlights(); rig(); });
  afterEach(() => { vi.useRealTimers(); });
  it("one file() costs one list read", async () => {
    const L = new CallListStore();
    L.start();
    await vi.advanceTimersByTimeAsync(50);
    const before = seen.filter((p) => p === "/api/v1/calls/all").length;
    await L.file("Larch", ["k1"]);
    await vi.advanceTimersByTimeAsync(10_000);
    expect(seen.filter((p) => p === "/api/v1/calls/all").length - before).toBe(1);
  });
  it("an outside change still reads the list once the burst is over", async () => {
    const L = new CallListStore();
    L.start();
    await vi.advanceTimersByTimeAsync(50);
    const before = seen.filter((p) => p === "/api/v1/calls/all").length;
    bus.emit(EVENTS.DOCUMENTS_CHANGED, { source: "import" });
    bus.emit(EVENTS.DOCUMENTS_CHANGED, { source: "import" });
    await vi.advanceTimersByTimeAsync(10_000);
    expect(seen.filter((p) => p === "/api/v1/calls/all").length - before).toBe(1);
  });
});
