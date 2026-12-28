// cg43 — the first graph load on a large memory never shows an error.
//
// Deliberate breaks (applied, seen to fail, reverted):
//   * load() treating `status: "building"` as data          -> "keeps preparing" fails (it reads as loaded, empty)
//   * load() not rescheduling after "building"              -> "retries by itself" fails
//   * load() ignoring `status: "failed"`                    -> "an engine that FAILED" fails
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setTransport, type Transport } from "../src/lib/transport";
import { GraphStore } from "../src/lib/stores/graph.svelte";
import { preparingText } from "../src/lib/graphPrep";

const READY = {
  profile: "memory",
  graph: { nodes: [{ id: "a", label: "Acme", type: "organization" }], edges: [], total_nodes: 1, shown_nodes: 1, truncated: false,
           counts: { by_type: { organization: 1 }, nodes: 1, edges: 0, relationships: 0, mentions: 0, isolated: 1 } },
};
const BUILDING = (phase = "checking trust", elapsed = 3) => ({
  status: "building", building: { phase, elapsed, retry_after: 1.5 },
  graph: { nodes: [], edges: [], total_nodes: 0, shown_nodes: 0, truncated: false },
});

let answers: unknown[] = [];
let asked = 0;
function transport(): Transport {
  return {
    kind: "mock",
    async invoke<T>() {
      asked++;
      const a = answers.length > 1 ? answers.shift() : answers[0];
      if (a instanceof Error) throw a;
      return a as T;
    },
    listen() {},
    onDragDrop() {},
  };
}

beforeEach(() => {
  vi.useFakeTimers();
  asked = 0;
  setTransport(transport());
});
afterEach(() => vi.useRealTimers());

describe("the first load while the engine builds the graph", () => {
  it("keeps preparing — status says so, no error, no empty graph — and says what it is doing", async () => {
    answers = [BUILDING("reading your documents and entities", 4)];
    const g = new GraphStore();
    await g.load();
    expect(g.status).toBe("preparing");
    expect(g.error).toBeNull();
    expect(g.building?.phase).toBe("reading your documents and entities");
    g.invalidate();                                     // leave no timer behind
  });

  it("retries by itself, then loads — never showing the error", async () => {
    answers = [BUILDING(), BUILDING(), READY];
    const g = new GraphStore();
    const seen: string[] = [];
    await g.load();
    seen.push(g.status);
    await vi.advanceTimersByTimeAsync(1600);
    seen.push(g.status);
    await vi.advanceTimersByTimeAsync(1600);
    seen.push(g.status);
    expect(seen).toEqual(["preparing", "preparing", "loaded"]);
    expect(asked).toBe(3);
    expect(g.nodes.length).toBe(1);
    expect(g.building).toBeNull();
    // and it stops: no more requests once loaded
    await vi.advanceTimersByTimeAsync(10000);
    expect(asked).toBe(3);
  });

  it("an engine that FAILED to build is an error, with its reason", async () => {
    answers = [{ status: "failed", error: "the build blew up", graph: { nodes: [], edges: [] } }];
    const g = new GraphStore();
    await g.load();
    expect(g.status).toBe("error");
    expect(g.error).toMatch(/blew up/);
    await vi.advanceTimersByTimeAsync(10000);
    expect(asked).toBe(1);                              // an error is not retried behind the person's back
  });

  it("a network error is still an error (the engine is not answering at all)", async () => {
    answers = [new Error("the engine did not answer")];
    const g = new GraphStore();
    await g.load();
    expect(g.status).toBe("error");
  });

  it("switching project stops the retry loop", async () => {
    answers = [BUILDING()];
    const g = new GraphStore();
    await g.load();
    g.invalidate();
    await vi.advanceTimersByTimeAsync(10000);
    expect(asked).toBe(1);
  });
});

describe("the preparing text", () => {
  it("reads like a person said it, with the seconds so far", () => {
    expect(preparingText({ phase: "checking trust", elapsed: 12.4 })).toBe("Preparing your graph… checking trust · 12 s");
    expect(preparingText({ phase: "starting", elapsed: 0 })).toBe("Preparing your graph…");
    expect(preparingText(null)).toBe("Preparing your graph…");
  });
});
