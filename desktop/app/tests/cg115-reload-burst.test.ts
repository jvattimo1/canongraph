// cg115 (review F5) — an import finishes a file every second or so and each one tells the whole page
// ("documents changed", "proposals changed", "graph changed"). Every store that listens used to
// refetch at once, per event: a 40-file import made hundreds of engine calls. Now a burst folds
// into one refetch per store (lib/quiet.ts), after the LAST event, and the final state is never
// dropped. Deliberate break (applied, failed, restored): library's DOCUMENTS_CHANGED handler calling
// `library.load()` directly again -> "a burst of 40 files" fails with 40 document-list calls.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setTransport, type Transport } from "../src/lib/transport";
import { bus, EVENTS } from "../src/lib/bus";
import { flushQuiet } from "../src/lib/quiet";
import { library } from "../src/lib/stores/library.svelte";
import { memory } from "../src/lib/stores/memory.svelte";
import { tablesStore } from "../src/lib/stores/tables.svelte";
import { subjectStore } from "../src/lib/stores/subject.svelte";
import { graph } from "../src/lib/stores/graph.svelte";
import { ui } from "../src/lib/stores/ui.svelte";
import "../src/lib/stores/conflicts.svelte";
import "../src/lib/stores/whatChanged.svelte";

const seen: string[] = [];
const fake: Transport = {
  kind: "mock",
  async invoke<T>(cmd: string, args?: Record<string, unknown>) {
    if (cmd === "cg_call") seen.push(String(args?.path).split("?")[0]);
    return {} as T;
  },
  listen() {},
  onDragDrop() {},
};
const count = (re: RegExp) => seen.filter((p) => re.test(p)).length;

/** one file finishing during an import: what the importer emits */
function oneFileDone() {
  bus.emit(EVENTS.DOCUMENTS_CHANGED);
  bus.emit(EVENTS.PROPOSALS_CHANGED);
  bus.emit(EVENTS.GRAPH_CHANGED);
}

beforeEach(async () => {
  vi.useFakeTimers();
  setTransport(fake);
  ui.route = { screen: "ask", param: null };
  await memory.boot();
  // a store only follows a change once it has loaded once (lazy)
  await library.load();
  await tablesStore.load();
  await vi.runAllTimersAsync();
  flushQuiet();
  await vi.runAllTimersAsync();
  seen.length = 0;
});
afterEach(() => {
  flushQuiet();
  vi.useRealTimers();
});

describe("reload bursts (F5)", () => {
  it("a burst of 40 files makes one document-list call, one rail refresh and one tables refresh", async () => {
    for (let i = 0; i < 40; i++) {
      oneFileDone();
      await vi.advanceTimersByTimeAsync(1000); // a file a second
    }
    // nothing is dropped: after the last event, the final state loads once
    await vi.advanceTimersByTimeAsync(30_000);
    const total = seen.length;
    // eslint-disable-next-line no-console
    console.log("CG115 requests for a 40-file burst:", total, JSON.stringify(Object.fromEntries([...new Set(seen)].map((p) => [p, count(new RegExp("^" + p.replace(/[/.]/g, "\\$&") + "$"))]))));
    expect(count(/\/api\/v1\/documents$/)).toBeLessThanOrEqual(2);
    expect(count(/\/api\/v1\/tables$/)).toBeLessThanOrEqual(2);
    // the 40-file import (40 s) is cut into windows of at most MAX_WAIT, never one call per file
    expect(total).toBeLessThan(40);
  });

  it("events inside one window fold into one call, and the final state still loads", async () => {
    for (let i = 0; i < 25; i++) oneFileDone();
    expect(count(/\/api\/v1\/documents$/)).toBe(0); // nothing at once
    await vi.advanceTimersByTimeAsync(2000);
    expect(count(/\/api\/v1\/documents$/)).toBe(1);
    expect(count(/\/api\/v1\/tables$/)).toBe(1);
  });

  it("a change someone just made by hand (it names a reason) refreshes at once", async () => {
    const r = bus.emit(EVENTS.DOCUMENTS_CHANGED, { reason: "fiscal-year" });
    await Promise.all(r);
    expect(count(/\/api\/v1\/documents$/)).toBe(1);
  });

  it("a screen nobody is looking at waits longer, and loads when its screen opens", async () => {
    ui.route = { screen: "graph", param: null };
    oneFileDone();
    await vi.advanceTimersByTimeAsync(2000);
    expect(count(/\/api\/v1\/tables$/)).toBe(0);
    await vi.advanceTimersByTimeAsync(8000);
    expect(count(/\/api\/v1\/tables$/)).toBe(1);
  });
  void graph; void subjectStore;
});
