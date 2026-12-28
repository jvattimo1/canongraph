// cg317 — "Since the last call": the block's grouping, the person's own status (shown at once, sent, put back),
// and what the summary page draws. Invented names.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it } from "vitest";
import { resetFlights } from "../src/lib/api";
import { setTransport, type Transport } from "../src/lib/transport";
import { SINCE_CHOICES, listApi, sinceGroups, sinceHeading, sinceNote, sinceShown, withSinceMark, type SinceItem, type SinceLast } from "../src/lib/calllist";

const src = (p: string) => readFileSync(p, "utf8");
const page = src("src/components/CallSummary.svelte");

const it_ = (o: Partial<SinceItem>): SinceItem => ({
  id: "i1", text: "Send the marked-up agreement to Fernley Mill", owner: "Hazel Birchfield", status: "not mentioned", overdue: false,
  mark: null, ticked: false, shown: "not_mentioned", ...o,
});
const block = (): SinceLast => ({
  call: { id: "c1", title: "Agreement markup", date: "2026-03-02" },
  items: [
    it_({ id: "a", status: "done", shown: "done", ts: "01:40" }),
    it_({ id: "b", text: "Check the notice period", status: "mentioned", shown: "open", ts: "03:20" }),
    it_({ id: "c", text: "Draft the cap wording", status: "mentioned", shown: "open", overdue: true, due: "Tue 3 Mar", due_date: "2026-03-03", ts: "05:00" }),
    it_({ id: "d", text: "Collect the insurer letter", owner: null }),
  ],
  counts: { done: 1, open: 2, not_mentioned: 1, dropped: 0 },
});

describe("the block", () => {
  it("opens with the date and title of the earlier call", () => {
    expect(sinceHeading(block())).toBe("Since the last call (2026-03-02, Agreement markup)");
  });
  it("groups the items Done, Still open, Not mentioned, and leaves an empty group out", () => {
    const g = sinceGroups(block());
    expect(g.map((x) => [x.label, x.items.map((i) => i.id)])).toEqual([["Done", ["a"]], ["Still open", ["b", "c"]], ["Not mentioned", ["d"]]]);
    expect(sinceGroups(null)).toEqual([]);
  });
  it("says why an item is where it is, in plain words", () => {
    expect(sinceNote(block().items[1])).toBe("mentioned, no sign it is finished");
    expect(sinceNote(block().items[2])).toBe("due 2026-03-03 · overdue · mentioned, no sign it is finished");
    expect(sinceNote(it_({ mark: "dropped", shown: "dropped" }))).toBe("marked dropped by you");
    expect(sinceNote(it_({ ticked: true, shown: "done" }))).toBe("ticked by you");
    expect(sinceNote(block().items[3])).toBe("");
  });
});

describe("the person's own status", () => {
  it("wins over the code's: done turns an unmentioned item done, open turns a done one open, dropped sets it aside", () => {
    expect(sinceShown({ status: "not mentioned", mark: "done", ticked: false })).toBe("done");
    expect(sinceShown({ status: "done", mark: "open", ticked: false })).toBe("open");
    expect(sinceShown({ status: "mentioned", mark: "dropped", ticked: false })).toBe("dropped");
    expect(sinceShown({ status: "mentioned", mark: null, ticked: true })).toBe("done");
    expect(sinceShown({ status: "mentioned", mark: null, ticked: false })).toBe("open");
  });
  it("setting a mark moves the item at once, keeps the code's verdict, and clearing puts it back", () => {
    const b = withSinceMark(block(), "d", "dropped");
    expect(b.items[3]).toMatchObject({ mark: "dropped", shown: "dropped", status: "not mentioned" });
    expect(b.counts).toEqual({ done: 1, open: 2, not_mentioned: 0, dropped: 1 });
    expect(sinceGroups(b).map((g) => g.key)).toEqual(["done", "open", "dropped"]);
    const done = withSinceMark(block(), "c", "done");
    expect(done.items[2].overdue).toBe(false);               // a finished item is no longer late
    const back = withSinceMark(b, "d", null);
    expect(back.items[3]).toMatchObject({ mark: null, shown: "not_mentioned" });
    expect(back.counts).toEqual(block().counts);
  });
  it("offers Automatic, Done, Open and Dropped", () => {
    expect(SINCE_CHOICES.map((c) => c.label)).toEqual(["Automatic", "Done", "Open", "Dropped"]);
  });
});

describe("the route", () => {
  let sent: { path: string; body?: unknown }[] = [];
  beforeEach(() => {
    resetFlights();
    sent = [];
    const t: Transport = {
      kind: "mock",
      async invoke<T>(cmd: string, args?: Record<string, unknown>) {
        sent.push({ path: String(args?.path), body: args?.body });
        return { ok: true } as T;
      },
      listen() {},
      onDragDrop() {},
    };
    setTransport(t);
  });
  it("sends the earlier call's id, the item and the status, and the project when it is not the open one", async () => {
    await listApi.markSince("c1", "i1", "dropped", null);
    await listApi.markSince("c1", "i1", null, "project-beacon");
    expect(sent).toEqual([
      { path: "/api/v1/calls/summary/since", body: { id: "c1", item: "i1", status: "dropped" } },
      { path: "/api/v1/calls/summary/since", body: { id: "c1", item: "i1", status: null, project: "project-beacon" } },
    ]);
  });
});

describe("the page", () => {
  it("draws the block with a minute that opens the transcript, and a status control per item", () => {
    expect(page).toContain('data-testid="sum-since"');
    expect(page).toContain("sinceHeading(since)");
    expect(page).toContain('data-testid="since-mark"');
    expect(page).toMatch(/\{@render min\(i\.ts\)\}/);
    expect(page.indexOf('data-testid="sum-since"')).toBeLessThan(page.indexOf('data-testid="sum-actions"'));
  });
  it("puts a choice back when it could not be kept, and never writes markup", () => {
    expect(page).toMatch(/since_last: before/);
    expect(page).not.toMatch(/\{@html/);
  });
});
