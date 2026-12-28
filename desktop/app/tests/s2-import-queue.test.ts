// s2 item 4: the import queue. A file dropped while a batch is being sent is sent when it finishes;
// the status poll never runs as two chains; it stops when nothing is queued or active.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ImporterStore } from "../src/lib/stores/importer.svelte";
import { memory } from "../src/lib/stores/memory.svelte";
import { api, resetFlights } from "../src/lib/api";
import { setTransport, type Transport } from "../src/lib/transport";

const deferred = <T,>() => { let resolve!: (v: T) => void; const promise = new Promise<T>((r) => (resolve = r)); return { promise, resolve }; };
const tick = (ms = 20) => new Promise((r) => setTimeout(r, ms));

interface Calls { sends: string[][]; statusCalls: number; statusInFlight: number; maxStatusInFlight: number }

function engine(opts: { holdFirstSend?: Promise<void>; holdStatus?: () => Promise<void>; settled?: () => boolean }): Calls {
  const calls: Calls = { sends: [], statusCalls: 0, statusInFlight: 0, maxStatusInFlight: 0 };
  let nextId = 0;
  const t: Transport = {
    kind: "mock", listen() {}, onDragDrop() {},
    async invoke<T>(_cmd: string, args?: Record<string, unknown>) {
      const path = String(args?.path ?? "");
      const body = args?.body as { paths?: string[] } | undefined;
      if (path.startsWith("/api/v1/imports") && body?.paths) {
        calls.sends.push(body.paths);
        if (calls.sends.length === 1 && opts.holdFirstSend) await opts.holdFirstSend;
        return { queued: body.paths.length, refused: 0, ids: body.paths.map(() => ++nextId) } as T;
      }
      if (path.startsWith("/api/v1/imports")) {
        calls.statusCalls++;
        calls.statusInFlight++;
        calls.maxStatusInFlight = Math.max(calls.maxStatusInFlight, calls.statusInFlight);
        try { await opts.holdStatus?.(); } finally { calls.statusInFlight--; }
        const q = new URLSearchParams(path.split("?")[1] ?? "");
        const ids = (q.get("ids") ?? "").split(",").filter(Boolean).map(Number);
        const done = opts.settled?.() ?? false;
        const items = ids.map((i) => ({ id: i, path: `/r/${i}.md`, name: `${i}.md`, doc_id: done ? `d${i}` : null, state: done ? "done" : "queued", reason: null }));
        return { items, counts: {}, total: items.length, stages: { searchable: { done: 0, total: items.length }, extracted: { done: 0, total: 0 } }, extraction: { paused: false }, waiting_for: null } as T;
      }
      return {} as T;
    },
  };
  setTransport(t);
  return calls;
}

beforeEach(() => { resetFlights(); memory.active = "Larch"; });
afterEach(() => { memory.active = null; vi.useRealTimers(); });

describe("s2 files dropped while a batch is being sent", () => {
  it("are sent when the batch finishes", async () => {
    const gate = deferred<void>();
    let settled = false;
    const calls = engine({ holdFirstSend: gate.promise, settled: () => settled });
    const s = new ImporterStore();
    s.enqueue(["/r/a.md"]);
    await tick();
    s.enqueue(["/r/b.md"]); // dropped while the first request is out
    await tick();
    gate.resolve();
    await tick(50);
    expect(calls.sends.flat().sort()).toEqual(["/r/a.md", "/r/b.md"]);
    expect(s.queue.every((it) => it.engineId != null)).toBe(true);
    settled = true; // let this store's poll finish so it cannot leak into the next test
    await tick(1500);
  });
});

describe("s2 the status poll", () => {
  it("never runs as two chains: poll() during a status request in flight starts nothing", async () => {
    const hold = deferred<void>();
    let settled = false;
    const calls = engine({ holdStatus: () => hold.promise, settled: () => settled });
    const s = new ImporterStore();
    s.enqueue(["/r/a.md"]);
    const asked = vi.spyOn(api, "importStatus");
    await tick(600); // past the first 400 ms tick: a status request is out
    expect(calls.statusInFlight).toBe(1);
    expect(asked).toHaveBeenCalledTimes(1);
    const poll = (s as unknown as { poll(): void }).poll.bind(s);
    poll(); poll();
    await tick(1500);
    expect(calls.maxStatusInFlight).toBe(1);
    expect(asked).toHaveBeenCalledTimes(1); // a second chain would have asked again (the transport joins the duplicate read, so count the asks)
    asked.mockRestore();
    settled = true;
    hold.resolve();
    await tick(1500);
  });

  it("stops asking once nothing is queued or active", async () => {
    let settled = false;
    const calls = engine({ settled: () => settled });
    const s = new ImporterStore();
    s.enqueue(["/r/a.md"]);
    await tick(600);
    settled = true;
    await tick(1500); // the next tick sees the row done and stops
    const after = calls.statusCalls;
    await tick(2500);
    expect(calls.statusCalls).toBe(after);
  });
});
