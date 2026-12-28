// s3a item 1: the calls store polls transcription and the re-check only while a viewer is mounted.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetFlights } from "../src/lib/api";
import { setTransport } from "../src/lib/transport";
import { CallsStore } from "../src/lib/stores/calls.svelte";

describe("s3a the calls poll counts its viewers", () => {
  beforeEach(() => { vi.useFakeTimers(); resetFlights(); });
  afterEach(() => { vi.useRealTimers(); });

  function rig() {
    const seen: string[] = [];
    setTransport({
      kind: "mock", onDragDrop() {}, listen() {},
      async invoke<T>(_c: string, args?: Record<string, unknown>) {
        const p = String(args?.path ?? "");
        seen.push(p);
        if (p.includes("/calls/transcription")) return { enabled: true, installed: true, jobs: [] } as T;
        if (p.includes("/calls/recheck")) return { moved: [], line: null } as T;
        return { calls: [], total: 0 } as T;
      },
    });
    return { n: (part: string) => seen.filter((p) => p.includes(part)).length };
  }

  it("starting the store at launch asks for no transcription status and no re-check, and sets no timer", async () => {
    const r = rig();
    const s = new CallsStore();
    s.start();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(r.n("/calls/transcription")).toBe(0);
    expect(r.n("/calls/recheck")).toBe(0);
  });

  it("a viewer starts the poll; the last viewer leaving stops it", async () => {
    const r = rig();
    const s = new CallsStore();
    s.start();
    s.watch("calls-screen");
    s.watch("settings-calls");
    await vi.advanceTimersByTimeAsync(100);
    s.unwatch("calls-screen");
    const mid = r.n("/calls/transcription");
    await vi.advanceTimersByTimeAsync(17_000);
    expect(r.n("/calls/transcription")).toBeGreaterThan(mid);
    s.unwatch("settings-calls");
    const last = r.n("/calls/transcription");
    const lastRecheck = r.n("/calls/recheck");
    await vi.advanceTimersByTimeAsync(120_000);
    expect(r.n("/calls/transcription")).toBe(last);
    expect(r.n("/calls/recheck")).toBe(lastRecheck);
  });

  it("a one-off read with no viewer (a recording handed over) starts no chain", async () => {
    const r = rig();
    const s = new CallsStore();
    await s.loadTx();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(r.n("/calls/transcription")).toBe(1);
  });
});
