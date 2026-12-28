// cg188 — the timeline is the person's: date parsing and ordering, the add form's rules, accept and
// dismiss (at once, and back with the engine's sentence on a failed save), the empty state.
// Invented project (Larch).
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { beforeEach, describe, expect, it, vi } from "vitest";

const calls: { path: string; body: unknown }[] = [];
let handler: (path: string, body: unknown) => unknown = () => ({});
vi.mock("../src/lib/api", () => ({
  call: (path: string, body?: unknown) => {
    calls.push({ path, body });
    try {
      return Promise.resolve(handler(path, body));
    } catch (e) {
      return Promise.reject(e);
    }
  },
}));

import { dateText, hasContent, nextDateId, parseDateInput, sortDates, whenText, type KeyDate } from "../src/lib/overview";
import type { OverviewStore } from "../src/lib/stores/overview.svelte";

const kd = (o: Partial<KeyDate> & { id: string; date: string }): KeyDate => ({ label: o.id, note: "", by: "you", precision: "day", state: "upcoming", ...o });
const ctx = { empty: false, fail: (st: number, b: Record<string, unknown>): never => { throw new Error(String((b as { error: string }).error ?? st)); } };

describe("date parsing and ordering", () => {
  it("accepts a day, a month and a year and nothing else", () => {
    expect(parseDateInput(" 2027-03-31 ")).toEqual({ ok: true, value: "2027-03-31", precision: "day" });
    expect(parseDateInput("2027-03")).toEqual({ ok: true, value: "2027-03", precision: "month" });
    expect(parseDateInput("2027")).toEqual({ ok: true, value: "2027", precision: "year" });
    for (const bad of ["Q1 2027", "next spring", "31/03/2027", "2027-13", "2027-02-30", "27", ""]) expect(parseDateInput(bad).ok, bad).toBe(false);
    const r = parseDateInput("Q1 2027");
    expect(!r.ok && r.error).toContain("day (2027-03-31), a month (2027-03) or a year (2027)");
    expect(parseDateInput("").ok).toBe(false);
  });
  it("shows a month or a year as such", () => {
    expect(dateText("2027-03-31")).toBe("31 Mar 2027");
    expect(dateText("2027-03")).toBe("Mar 2027");
    expect(dateText("2027")).toBe("2027");
  });
  it("sorts a month at its first day and a year at 1 January, the order added breaking a tie", () => {
    const ids = sortDates([kd({ id: "a", date: "2027-03-15" }), kd({ id: "b", date: "2027-03" }), kd({ id: "c", date: "2027" }), kd({ id: "d", date: "2026-12-31" }), kd({ id: "e", date: "2027-01-01" })]).map((d) => d.id);
    expect(ids).toEqual(["d", "c", "e", "b", "a"]);
  });
  it("marks the next date still ahead, today counting, and says when", () => {
    const ds = [kd({ id: "p", date: "2027-01-01", state: "past" }), kd({ id: "n", date: "2027-04-01", state: "upcoming", in_days: 12 }), kd({ id: "l", date: "2027-09-01", state: "upcoming", in_days: 200 })];
    expect(nextDateId(ds)).toBe("n");
    expect(nextDateId([ds[0]])).toBeNull();
    expect(nextDateId([kd({ id: "t", date: "2027-04-01", state: "today" }), ds[1]])).toBe("t");
    expect(whenText(ds[1])).toBe("in 12 days");
    expect(whenText({ state: "upcoming", in_days: 1 })).toBe("in 1 day");
    expect(whenText({ state: "today" })).toBe("today");
    expect(whenText(ds[0])).toBe("");
    expect(whenText({ state: "upcoming" })).toBe("");
  });
});

describe("the store: add, accept, dismiss", () => {
  let s: OverviewStore;
  beforeEach(async () => {
    calls.length = 0;
    vi.resetModules();                         // a fresh mock engine for each test
    const MOCK = await import("../src/mocks/overview");
    const { OverviewStore } = await import("../src/lib/stores/overview.svelte");
    handler = (p, body) => MOCK.route(p, body as Record<string, unknown>, ctx);
    s = new OverviewStore();
    await s.load();
  });
  it("the block is always there, even with no date, and the first view offers no auto-filled list", async () => {
    const o = { ...s.data!, key_dates: [] };
    expect(hasContent("keydates", o)).toBe(true);
    const src = readFileSync(join(__dirname, "../src/components/overview/Timeline.svelte"), "utf8");
    expect(src).toContain("Build the timeline of this project: add the dates that matter.");
    expect(src).toContain('aria-label="Add a date"');
    expect(src).toContain("found in the documents");
    expect(src).toMatch(/<details class="found"/);               // closed by default: no `open`
    expect(src).not.toMatch(/<details[^>]*\bopen\b/);
  });
  it("the suggestions are not key dates, and accept moves one up at once and sends its id", async () => {
    const sg = s.data!.date_suggestions![0];
    const before = s.data!.key_dates.length;
    expect(s.data!.key_dates.some((k) => k.label === sg.label)).toBe(false);
    const p = s.acceptDate(sg);
    expect(s.data!.date_suggestions!.some((x) => x.sid === sg.sid)).toBe(false);          // gone from the list now
    expect(s.data!.key_dates.length).toBe(before + 1);                                      // and on the timeline now
    expect(await p).toBeNull();
    expect(calls.at(-1)).toEqual({ path: "/api/v1/overview/dates", body: { action: "accept", sid: sg.sid } });
    expect(s.data!.key_dates.some((k) => k.label === sg.label && k.by === "accepted")).toBe(true);
  });
  it("dismiss hides it, and a failed save rolls back and returns the engine's sentence", async () => {
    const sg = s.data!.date_suggestions![0];
    expect(await s.dismissDate(sg)).toBeNull();
    expect(s.data!.date_suggestions!.some((x) => x.sid === sg.sid)).toBe(false);
    const other = s.data!.date_suggestions![0];
    const keep = s.data!.key_dates.length;
    handler = () => { throw new Error("That date is no longer among those found in the documents."); };
    const msg = await s.acceptDate(other);
    expect(msg).toContain("no longer among those found");
    expect(s.data!.date_suggestions!.some((x) => x.sid === other.sid)).toBe(true);        // back in the list
    expect(s.data!.key_dates.length).toBe(keep);                                            // and off the timeline
  });
  it("add sends the date as written and shows the engine's sentence when refused", async () => {
    expect(await s.addDate({ date: "2027-05", label: "Board", note: "Room 2" })).toBeNull();
    expect(calls.at(-1)!.body).toEqual({ action: "add", date: "2027-05", label: "Board", note: "Room 2" });
    expect(s.data!.key_dates.some((k) => k.label === "Board")).toBe(true);
    const n = s.data!.key_dates.length;
    expect(await s.addDate({ date: "Q3", label: "x" })).toContain("day (2027-03-31)");
    expect(s.data!.key_dates.length).toBe(n);
  });
  it("edit and remove go through the engine", async () => {
    const id = s.data!.key_dates[0].id;
    expect(await s.editDate(id, { label: "Offers in" })).toBeNull();
    expect(s.data!.key_dates.find((k) => k.id === id)!.label).toBe("Offers in");
    expect(await s.removeDate(id)).toBeNull();
    expect(s.data!.key_dates.some((k) => k.id === id)).toBe(false);
    expect(await s.removeDate("zz")).toContain("no such date");
  });
});
