// cg34 — a burst of decisions folds into ONE refresh per store (lib/quiet.ts), and a store whose
// screen is not open waits longer. Deliberate break (applied, failed, reverted): `quiet` running
// `fn` at once (no trailing debounce) -> "ten changes, one refresh" fails.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushQuiet, HIDDEN_MS, MAX_WAIT, pendingQuiet, quiet, VISIBLE_MS, windowFor } from "../src/lib/quiet";

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  flushQuiet();
  vi.useRealTimers();
});

describe("quiet", () => {
  it("ten changes in a burst, one refresh after the last", () => {
    const fn = vi.fn();
    for (let i = 0; i < 10; i++) {
      quiet("k", fn);
      vi.advanceTimersByTime(300);
    }
    expect(fn).not.toHaveBeenCalled();
    vi.advanceTimersByTime(VISIBLE_MS);
    expect(fn).toHaveBeenCalledTimes(1);
    expect(pendingQuiet()).toEqual([]);
  });
  it("keys are independent", () => {
    const a = vi.fn();
    const b = vi.fn();
    quiet("a", a);
    quiet("b", b, HIDDEN_MS);
    vi.advanceTimersByTime(VISIBLE_MS);
    expect(a).toHaveBeenCalledTimes(1);
    expect(b).not.toHaveBeenCalled();
    vi.advanceTimersByTime(HIDDEN_MS);
    expect(b).toHaveBeenCalledTimes(1);
  });
  it("a reviewer who never pauses still sees a refresh every MAX_WAIT", () => {
    const fn = vi.fn();
    for (let t = 0; t < MAX_WAIT + 2000; t += 500) {
      quiet("k", fn);
      vi.advanceTimersByTime(500);
    }
    expect(fn).toHaveBeenCalled();
  });
  it("an open screen waits less than a hidden one", () => {
    expect(windowFor(true)).toBeLessThan(windowFor(false));
  });
  it("a refresh that throws or rejects does not break the next", () => {
    quiet("k", () => { throw new Error("x"); });
    vi.advanceTimersByTime(VISIBLE_MS);
    const fn = vi.fn();
    quiet("k", fn);
    vi.advanceTimersByTime(VISIBLE_MS);
    expect(fn).toHaveBeenCalledTimes(1);
  });
  it("flushQuiet runs what is waiting now (a screen was opened)", () => {
    const fn = vi.fn();
    quiet("k", fn, HIDDEN_MS);
    flushQuiet("k");
    expect(fn).toHaveBeenCalledTimes(1);
  });
});
