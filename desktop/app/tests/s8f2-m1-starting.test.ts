// s8 review M1: while the engine is starting the window says so; a second rail read joins the running one;
// the 90 s cap still ends in the failure panel.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetFlights } from "../src/lib/api";
import { setTransport } from "../src/lib/transport";
import { memory, STARTING_MAX_MS } from "../src/lib/stores/memory.svelte";

let engineUp = false;
let shellStatus = "starting";
let statusReads = 0;

function rig() {
  statusReads = 0;
  setTransport({
    kind: "mock", onDragDrop() {}, listen() {},
    async invoke<T>(c: string, args?: Record<string, unknown>) {
      if (c === "cg_engine_status") return { status: shellStatus } as T;
      const p = String(args?.path ?? "");
      if (p.startsWith("/api/v1/memory_status")) {
        statusReads++;
        if (!engineUp) throw new Error("sidecar unreachable");
        return { profile: { name: "Larch" }, memories: [{ name: "Larch", status: "open" }] } as T;
      }
      return {} as T;
    },
  });
}

describe("s8 review M1 starting engine", () => {
  beforeEach(() => {
    vi.useFakeTimers(); resetFlights(); engineUp = false; shellStatus = "starting";
    memory.engineReachable = null; memory.bootError = null; memory.engine = null;
    (memory as unknown as { railKnown: boolean; railFailures: number }).railKnown = false;
  });
  afterEach(() => { vi.useRealTimers(); });

  it("engineStarting is true only while nothing has answered and the shell says starting", async () => {
    rig();
    expect(memory.engineStarting).toBe(false);
    memory.applyEngineStatus({ status: "starting" });
    expect(memory.engineStarting).toBe(true);
    memory.engineReachable = true;
    expect(memory.engineStarting).toBe(false);
    memory.engineReachable = false;
    expect(memory.engineStarting).toBe(false);
  });

  it("a second read while one is running joins it instead of starting another probe", async () => {
    rig();
    const a = memory.loadRail();
    const b = memory.loadRail();
    expect(b).toBe(a);
    await vi.advanceTimersByTimeAsync(5_000);
    const reads = statusReads;
    // one probe polls every 500 ms: about ten reads in 5 s; two probes would be about twenty
    expect(reads).toBeLessThanOrEqual(12);
    engineUp = true;
    await vi.advanceTimersByTimeAsync(1_000);
    await a;
    expect(memory.engineReachable).toBe(true);
  });

  it("after a read ends, the next one starts a new read", async () => {
    rig();
    engineUp = true;
    await memory.loadRail();
    const first = statusReads;
    await memory.loadRail();
    expect(statusReads).toBeGreaterThan(first);
  });

  it("still ends in the failure panel at the 90 s cap, not before", async () => {
    rig();
    const done = memory.loadRail();
    await vi.advanceTimersByTimeAsync(STARTING_MAX_MS - 5_000);
    expect(memory.engineReachable).toBeNull();
    expect(memory.engineStarting).toBe(true);
    await vi.advanceTimersByTimeAsync(10_000);
    await done;
    expect(memory.engineReachable).toBe(false);
    expect(memory.bootError).toBeTruthy();
  });
});
