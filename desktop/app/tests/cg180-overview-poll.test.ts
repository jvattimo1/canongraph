// cg180 — the Overview's 5 s poll belongs to the screen: none after the screen is left or the
// project is switched; it resumes on return while the engine still says it is working.
// Deliberate break (applied, failed, reverted): stop() doing nothing -> "no request after leaving" failed.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const calls: string[] = [];
let state: "building" | "ready" = "building";
vi.mock("../src/lib/api", () => ({
  call: (path: string) => {
    calls.push(path);
    return Promise.resolve(overview());
  },
}));

import * as MOCK from "../src/mocks/overview";
import { bus, EVENTS } from "../src/lib/bus";
import { OverviewStore, POLL_MS } from "../src/lib/stores/overview.svelte";

function overview() {
  const o = MOCK.scenarioOverview("full");
  return { ...o, header: { ...o.header, state } };
}
const gets = () => calls.filter((p) => p === "/api/v1/overview").length;

describe("the Overview poll belongs to the screen", () => {
  let s: OverviewStore;
  beforeEach(() => {
    vi.useFakeTimers();
    calls.length = 0;
    state = "building";
    s = new OverviewStore();
  });
  afterEach(() => {
    s.stop();
    vi.useRealTimers();
  });

  it("polls while building, stops when the screen is left, resumes on return", async () => {
    s.start();
    await vi.advanceTimersByTimeAsync(0);
    const first = gets();
    expect(first).toBe(1);
    await vi.advanceTimersByTimeAsync(POLL_MS * 2 + 10);
    expect(gets()).toBe(first + 2);
    s.stop();
    const left = gets();
    await vi.advanceTimersByTimeAsync(POLL_MS * 6);
    expect(gets()).toBe(left);                       // nothing asked off the screen
    s.start();                                        // back on the screen: one read, then the poll
    await vi.advanceTimersByTimeAsync(0);
    void s.load();
    await vi.advanceTimersByTimeAsync(POLL_MS * 2 + 10);
    expect(gets()).toBeGreaterThanOrEqual(left + 3);
  });

  it("a read that lands after the screen was left starts no poll", async () => {
    s.start();
    s.stop();
    await vi.advanceTimersByTimeAsync(0);
    const n = gets();
    await vi.advanceTimersByTimeAsync(POLL_MS * 4);
    expect(gets()).toBe(n);
  });

  it("does not poll again on return when the engine is no longer working", async () => {
    s.start();
    await vi.advanceTimersByTimeAsync(0);
    s.stop();
    state = "ready";
    s.start();
    await vi.advanceTimersByTimeAsync(0);
    void s.load();
    await vi.advanceTimersByTimeAsync(0);
    const n = gets();
    await vi.advanceTimersByTimeAsync(POLL_MS * 4);
    expect(gets()).toBe(n);
  });

  it("a project switch stops the poll; off the screen it reads nothing", async () => {
    s.start();
    await vi.advanceTimersByTimeAsync(0);
    s.stop();
    const n = gets();
    bus.emit(EVENTS.MEMORY_SWITCHED);
    await vi.advanceTimersByTimeAsync(POLL_MS * 4);
    expect(gets()).toBe(n);
    expect(s.data).toBeNull();
  });
});
