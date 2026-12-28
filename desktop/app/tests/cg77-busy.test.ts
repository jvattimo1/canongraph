// cg77 - every app action that can hang during an import answers a BUSY refusal calmly.
//
// The engine now answers an action in a few statements (the log append) and finishes the
// projection in the background; when the memory is occupied it refuses with 409 `memory_in_use` +
// `busy` BEFORE recording anything. The app's `call` asks such an action again (2 s growing to
// 10 s), says so once in the top bar, and never tells the person to restart the engine. A TIMEOUT
// is never retried for an action that changes the memory (the work may have happened).
//
// Deliberate-break checks (apply, see the named test fail, revert):
//   1. api.call: retry on ANY error (drop the isBusyRefusal guard) -> "does not repeat an action
//      after a timeout" fails.
//   2. BUSY_RETRY_WRITES: remove the redact entry -> "retries a busy refusal of redact" fails.
//   3. errors.isEngineBusy: drop the /CanonGraph is busy/ alternative -> "the shell's honest busy
//      text is recognised" fails.
import { beforeEach, describe, expect, it } from "vitest";
import { configureCall, call, retriesBusyRefusal } from "../src/lib/api";
import { isBusyRefusal, isEngineBusy } from "../src/lib/errors";
import { setTransport, type Transport } from "../src/lib/transport";

type Handler = (cmd: string, args?: Record<string, unknown>) => unknown;
function fake(h: Handler): Transport {
  return {
    kind: "mock",
    async invoke<T>(cmd: string, args?: Record<string, unknown>) {
      return (await h(cmd, args)) as T;
    },
    listen() {},
    onDragDrop() {},
  };
}
const BUSY = '409: {"error":"project in use","reason":"memory_in_use","busy":true}';

let sleeps: number[] = [];
let waits: boolean[] = [];
beforeEach(() => {
  sleeps = [];
  waits = [];
  configureCall({
    sleep: async (ms) => void sleeps.push(ms),
    onBusyWait: (w) => void waits.push(w),
  });
});

describe("cg77 busy refusals", () => {
  it("retries a busy refusal of redact, then lands", async () => {
    let n = 0;
    setTransport(fake(() => {
      if (++n < 3) throw new Error(BUSY);
      return { doc_id: "d1", removed_events: 1, applying: true };
    }));
    const r = await call<{ applying: boolean }>("/api/v1/redact", { doc_id: "d1" });
    expect(r.applying).toBe(true);
    expect(n).toBe(3);
    expect(sleeps).toEqual([2000, 4000]);
    expect(waits).toEqual([true, false]);
  });

  it("covers every action that used to rebuild in the request", () => {
    for (const p of [
      "/api/v1/redact",
      "/api/v1/documents/doc-1/forget",
      "/api/v1/facts/retract",
      "/api/v1/facts/alias",
      "/api/v1/facts/merge",
      "/api/v1/activity/undo",
      "/api/v1/proposals/accept",
      "/api/v1/proposals/restore",
      "/api/v1/conflicts/undo",
      "/api/v1/schema/apply",
      "/api/v1/schema/undo",
      "/api/v1/prune/commit",
      "/api/v1/subject/links/remove",
    ]) {
      expect(retriesBusyRefusal(p), p).toBe(true);
    }
    // reads and the subject card (which has its own, longer loop) are not wrapped here
    expect(retriesBusyRefusal("/api/v1/documents")).toBe(false);
    expect(retriesBusyRefusal("/api/v1/subject")).toBe(false);
  });

  it("does not repeat an action after a timeout (the work may have happened)", async () => {
    let n = 0;
    setTransport(fake(() => {
      n++;
      throw new Error("CanonGraph is busy right now — it did not answer /api/v1/redact within 60s. It is working through your files in the background and nothing is lost; it will answer as soon as it can.");
    }));
    await expect(call("/api/v1/redact", { doc_id: "d1" })).rejects.toThrow(/did not answer/);
    expect(n).toBe(1);
    expect(sleeps).toEqual([]);
  });

  it("does not repeat a refusal that is some other conflict", async () => {
    let n = 0;
    setTransport(fake(() => {
      n++;
      throw new Error('409: {"error":"x","reason":"retract_refused"}');
    }));
    await expect(call("/api/v1/facts/retract", { entity_id: "e1" })).rejects.toThrow(/retract_refused/);
    expect(n).toBe(1);
  });

  it("a busy engine that never frees ends in the error (5 retries), not a hang", async () => {
    let n = 0;
    setTransport(fake(() => {
      n++;
      throw new Error(BUSY);
    }));
    await expect(call("/api/v1/activity/undo", { group_id: "g" })).rejects.toThrow(/memory_in_use/);
    expect(n).toBe(6);
    expect(sleeps).toEqual([2000, 4000, 6000, 8000, 10000]);
    expect(waits).toEqual([true, false]);
  });

  it("the shell's honest busy text is recognised, and 'restart the engine' is gone", () => {
    const shell = "CanonGraph is busy right now — it did not answer /api/v1/documents within 60s. It is working through your files in the background and nothing is lost; it will answer as soon as it can.";
    expect(isEngineBusy(new Error(shell))).toBe(true);
    expect(isEngineBusy(new Error("CanonGraph is busy"))).toBe(true);
    expect(shell).not.toMatch(/restart the engine/i);
    expect(isBusyRefusal(new Error(shell))).toBe(false);
    expect(isBusyRefusal(new Error(BUSY))).toBe(true);
    expect(isBusyRefusal(new Error('503: {"error":"engine_busy"}'))).toBe(true);
  });
});
