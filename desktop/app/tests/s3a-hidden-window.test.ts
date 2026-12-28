// s3a item 2: every page poll rests while the window is hidden and refreshes once when it is shown.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { resetFlights } from "../src/lib/api";
import { setTransport } from "../src/lib/transport";
import { CallsStore } from "../src/lib/stores/calls.svelte";
import { SortingStore } from "../src/lib/stores/sorting.svelte";
import { clearPoll, pollInterval, pollTimeout } from "../src/lib/visibleTimer";

// the test host has no DOM: a stand-in document with just what the helper reads
const fakeDoc = Object.assign(new EventTarget(), { visibilityState: "visible" });
(globalThis as unknown as { document: unknown }).document = fakeDoc;
function setVisibility(state: "hidden" | "visible") {
  fakeDoc.visibilityState = state;
  fakeDoc.dispatchEvent(new Event("visibilitychange"));
}

describe("s3a the shared visible timer", () => {
  beforeEach(() => { vi.useFakeTimers(); setVisibility("visible"); });
  afterEach(() => { setVisibility("visible"); vi.useRealTimers(); });

  it("a timeout that falls while hidden runs once, at once, when the window shows", async () => {
    const fn = vi.fn();
    setVisibility("hidden");
    pollTimeout(fn, 1000);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(fn).not.toHaveBeenCalled();
    setVisibility("visible");
    expect(fn).toHaveBeenCalledTimes(1);
  });

  it("an interval does nothing while hidden and collapses its missed ticks into one run on return", async () => {
    const fn = vi.fn();
    const id = pollInterval(fn, 1000);
    await vi.advanceTimersByTimeAsync(2500);
    expect(fn).toHaveBeenCalledTimes(2);
    setVisibility("hidden");
    await vi.advanceTimersByTimeAsync(60_000);
    expect(fn).toHaveBeenCalledTimes(2);
    setVisibility("visible");
    expect(fn).toHaveBeenCalledTimes(3);
    clearPoll(id);
  });

  it("a missed 'visible' event does not leave a poll parked for good: the slow re-check resumes it", async () => {
    const fn = vi.fn();
    setVisibility("hidden");
    pollTimeout(fn, 1000);
    await vi.advanceTimersByTimeAsync(5000);
    fakeDoc.visibilityState = "visible"; // the window is shown, but no event arrives
    expect(fn).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(31_000);
    expect(fn).toHaveBeenCalledTimes(1);
  });

  it("a cancelled poll that was waiting for the window never runs", async () => {
    const fn = vi.fn();
    setVisibility("hidden");
    const id = pollTimeout(fn, 10);
    await vi.advanceTimersByTimeAsync(100);
    clearPoll(id);
    setVisibility("visible");
    expect(fn).not.toHaveBeenCalled();
  });
});

describe("s3a stores stop asking while hidden", () => {
  beforeEach(() => { vi.useFakeTimers(); resetFlights(); setVisibility("visible"); });
  afterEach(() => { setVisibility("visible"); vi.useRealTimers(); });

  function rig() {
    const seen: string[] = [];
    setTransport({
      kind: "mock", onDragDrop() {}, listen() {},
      async invoke<T>(_c: string, args?: Record<string, unknown>) {
        const p = String(args?.path ?? "");
        seen.push(p);
        if (p.includes("/calls/transcription")) return { enabled: true, installed: true, jobs: [] } as T;
        if (p.includes("/calls/jobs")) return { jobs: [] } as T;
        return { moved: [], line: null } as T;
      },
    });
    return { n: (part: string) => seen.filter((p) => p.includes(part)).length };
  }

  it("the calls poll sends nothing while hidden and asks once on return", async () => {
    const r = rig();
    const s = new CallsStore();
    s.watch("calls-screen");
    await vi.advanceTimersByTimeAsync(100);
    setVisibility("hidden");
    const before = r.n("/calls/transcription");
    await vi.advanceTimersByTimeAsync(10 * 60_000);
    expect(r.n("/calls/transcription")).toBe(before);
    setVisibility("visible");
    await vi.advanceTimersByTimeAsync(100);
    expect(r.n("/calls/transcription")).toBe(before + 1);
    s.unwatch("calls-screen");
  });

  it("the rail's sorting poll sends nothing while hidden", async () => {
    const r = rig();
    const s = new SortingStore();
    s.start();
    await vi.advanceTimersByTimeAsync(100);
    setVisibility("hidden");
    const before = r.n("/calls/jobs");
    await vi.advanceTimersByTimeAsync(10 * 60_000);
    expect(r.n("/calls/jobs")).toBe(before);
    setVisibility("visible");
    await vi.advanceTimersByTimeAsync(100);
    expect(r.n("/calls/jobs")).toBe(before + 1);
    s.stop();
  });
});

// A guard so a new poll cannot be added with a bare timer: every recurring timer in the stores and
// components goes through visibleTimer, except the listed exemptions (each with its reason).
describe("s3a no bare poll timers in the page", () => {
  const ROOT = new URL("../src", import.meta.url).pathname;
  const walk = (d: string): string[] => readdirSync(d).flatMap((f) => {
    const p = join(d, f);
    return statSync(p).isDirectory() ? (f === "mocks" ? [] : walk(p)) : /\.(ts|svelte)$/.test(f) ? [p] : [];
  });
  // file suffix -> why a bare setInterval is allowed there
  const EXEMPT: Record<string, string> = {
    "components/SourcesPanel.svelte": "local clock for 'x minutes ago' labels; no request",
    "components/FirstBloom.svelte": "reads local stores only, finishes the arrival animation; no request",
    "components/tutorial/Tutorial.svelte": "DOM lookups for tip anchors; no request",
    "lib/tutorial/tipwatch.ts": "the tip look moved out of Tutorial.svelte: DOM lookups for tip anchors; no request",
    "lib/visibleTimer.ts": "the helper itself",
  };
  it("setInterval appears only in the helper and the local-only exemptions", () => {
    const bad = walk(ROOT).filter((f) => /\bsetInterval\(/.test(readFileSync(f, "utf8"))).map((f) => f.slice(ROOT.length + 1)).filter((f) => !(f in EXEMPT));
    expect(bad).toEqual([]);
  });
});
