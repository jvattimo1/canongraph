// dec28 — Findings served from the last answer: the page says it is updating, asks again until it is not, stops when
// the screen is left or the project switched, and an older read never lands over the person's mark. Invented names only.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const calls: string[] = [];
let reply: (path: string) => unknown = () => ({});
vi.mock("../src/lib/api", () => ({ call: (path: string) => { calls.push(path); return Promise.resolve().then(() => reply(path)); } }));

import { bus, EVENTS } from "../src/lib/bus";
import { findingsStore as F, FINDINGS_POLL_MS } from "../src/lib/stores/findings.svelte";

const item = (id: string, state = "open") => ({ id, kind: "open_question", state, title: id, where: [], people: [], since: "2026-03-02" });
const view = (items: unknown[], updating = false) => ({ items, counts: {}, line: "", as_of: "", skipped: [], ...(updating ? { updating: true } : {}) });
const reads = () => calls.filter((p) => !p.endsWith("/mark")).length;

beforeEach(() => { vi.useFakeTimers(); calls.length = 0; F.reset(); });
afterEach(() => { F.stop(); vi.useRealTimers(); });

describe("a list that is behind", () => {
  it("is shown at once with a note, and asked for again until it is current", async () => {
    let n = 0;
    reply = () => (++n < 3 ? view([item("larch")], true) : view([item("larch"), item("alder")]));
    await F.load();
    expect(F.items.length).toBe(1);
    expect(F.updating).toBe(true);
    await vi.advanceTimersByTimeAsync(FINDINGS_POLL_MS);
    expect(F.updating).toBe(true);
    await vi.advanceTimersByTimeAsync(FINDINGS_POLL_MS);
    expect(F.items.length).toBe(2);
    expect(F.updating).toBe(false);
    await vi.advanceTimersByTimeAsync(FINDINGS_POLL_MS * 5);
    expect(reads()).toBe(3);
  });
  it("is not asked for after the screen is left, or for the project before the switch", async () => {
    reply = () => view([item("larch")], true);
    await F.load();
    F.stop();
    await vi.advanceTimersByTimeAsync(FINDINGS_POLL_MS * 3);
    expect(reads()).toBe(1);
    await F.load();
    bus.emit(EVENTS.MEMORY_SWITCHED, { from: "Larch", to: "Alder" });
    expect(F.updating).toBe(false);
    await vi.advanceTimersByTimeAsync(FINDINGS_POLL_MS * 3);
    expect(reads()).toBe(2);
  });
  it("a reply that lands after the screen was left starts nothing", async () => {
    reply = () => view([item("larch")], true);
    const p = F.load();
    F.stop();
    await p;
    expect(F.items.length).toBe(1);
    await vi.advanceTimersByTimeAsync(FINDINGS_POLL_MS * 3);
    expect(reads()).toBe(1);
  });
  it("a read begun before the person's mark never lands over it", async () => {
    let release!: (v: unknown) => void;
    reply = () => view([item("larch")]);
    await F.load();
    reply = () => new Promise((r) => { release = r; });
    const older = F.load();
    await vi.advanceTimersByTimeAsync(0);
    reply = (p) => (p.endsWith("/mark") ? {} : view([item("larch", "done")]));
    await F.mark("larch", "done");
    release(view([item("larch")]));
    await older;
    expect(F.items[0].state).toBe("done");
  });
  it("a mark whose reply lands after the screen was left starts no asking", async () => {
    reply = () => view([item("larch")], true);
    await F.load();
    const marked = F.mark("larch", "done");
    F.stop();
    await marked;
    const n = reads();
    await vi.advanceTimersByTimeAsync(FINDINGS_POLL_MS * 4);
    expect(reads()).toBe(n);
  });
  it("a mark that fails while a read is on its way does not leave the note standing", async () => {
    let release!: (v: unknown) => void;
    reply = () => view([item("larch")], true);
    await F.load();
    reply = (p) => {
      if (p.endsWith("/mark")) throw new Error("no");
      return new Promise((r) => { release = r; });
    };
    await vi.advanceTimersByTimeAsync(FINDINGS_POLL_MS); // the poll is asking
    expect(await F.mark("larch", "done")).toBe(false);
    release(view([item("larch")]));
    reply = () => view([item("larch"), item("alder")]);
    await vi.advanceTimersByTimeAsync(FINDINGS_POLL_MS * 2);
    expect(F.updating).toBe(false);
    expect(F.items.length).toBe(2);
  });
});
