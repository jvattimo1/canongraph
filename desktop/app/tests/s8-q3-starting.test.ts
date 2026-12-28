// s8 Q3: while the shell says the engine is still starting, the rail keeps asking instead of
// giving up after about ten seconds with "could not reach the engine".
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetFlights } from "../src/lib/api";
import { setTransport } from "../src/lib/transport";
import { memory } from "../src/lib/stores/memory.svelte";

let engineUp = false;
let shellStatus = "starting";

function rig() {
  setTransport({
    kind: "mock", onDragDrop() {}, listen() {},
    async invoke<T>(c: string, args?: Record<string, unknown>) {
      if (c === "cg_engine_status") return { status: shellStatus } as T;
      const p = String(args?.path ?? "");
      if (p.startsWith("/api/v1/memory_status")) {
        if (!engineUp) throw new Error("sidecar unreachable");
        return { profile: { name: "Larch" }, memories: [{ name: "Larch", status: "open" }] } as T;
      }
      return {} as T;
    },
  });
}

describe("s8 Q3 slow cold start", () => {
  beforeEach(() => { vi.useFakeTimers(); resetFlights(); engineUp = false; shellStatus = "starting"; memory.engineReachable = null; memory.bootError = null; memory.engine = null; });
  afterEach(() => { vi.useRealTimers(); });

  it("keeps asking past ten seconds while the shell says starting, then connects", async () => {
    rig();
    const done = memory.loadRail();
    await vi.advanceTimersByTimeAsync(30_000);
    expect(memory.engineReachable).not.toBe(false);
    expect(memory.bootError).toBeNull();
    engineUp = true;
    await vi.advanceTimersByTimeAsync(1_000);
    await done;
    expect(memory.engineReachable).toBe(true);
    expect(memory.active).toBe("Larch");
  });

  it("gives up once the shell says stopped", async () => {
    rig();
    shellStatus = "stopped";
    const done = memory.loadRail();
    await vi.advanceTimersByTimeAsync(2_000);
    await done;
    expect(memory.engineReachable).toBe(false);
  });
});
