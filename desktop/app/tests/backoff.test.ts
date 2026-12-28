// cg31 — the app backs off instead of re-firing slow requests. Deliberate break (applied, failed,
// reverted): SingleFlight.request starting a new run while one is running -> "folds a burst" fails
// (5 runs, not 2).
import { describe, expect, it, vi } from "vitest";
import { retryDelay, SingleFlight } from "../src/lib/backoff";

describe("backoff", () => {
  it("doubles from 5 s to a 60 s ceiling", () => {
    expect([0, 1, 2, 3, 4, 5, 9].map((n) => retryDelay(n))).toEqual([0, 5000, 10000, 20000, 40000, 60000, 60000]);
  });
  it("folds a burst into one follow-up run", async () => {
    let runs = 0;
    let release: () => void = () => {};
    const f = new SingleFlight(async () => {
      runs++;
      await new Promise<void>((r) => (release = r));
      return true;
    });
    const first = f.request();
    f.request(); f.request(); f.request(); f.request();
    release();
    await first;
    await Promise.resolve();
    release();
    await new Promise((r) => setTimeout(r, 0));
    expect(runs).toBe(2);
  });
  it("retries after a failure only when the back-off elapses, unless a person asks", async () => {
    vi.useFakeTimers();
    let runs = 0;
    const f = new SingleFlight(async () => (++runs, false), () => 5000);
    await f.request();
    expect(runs).toBe(1);
    void f.request(false);          // background: waits for the scheduled retry
    await Promise.resolve();
    expect(runs).toBe(1);
    await vi.advanceTimersByTimeAsync(5000);
    expect(runs).toBe(2);
    await f.request(true);          // a click: now
    expect(runs).toBe(3);
    vi.useRealTimers();
  });
});
