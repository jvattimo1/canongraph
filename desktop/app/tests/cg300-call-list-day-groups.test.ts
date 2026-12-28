// cg300: stopping a recording put a call with no date yet at the top of the list while an undated
// call sat at the end. Two day groups shared one list key and the Calls screen failed to draw.
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { groupByDay, type ListedCall } from "../src/lib/calllist";

const row = (o: Partial<ListedCall>): ListedCall => ({
  id: "x", key: "@x", doc_id: null, job_id: null, title: "Call", started: null, date: null, duration_s: null,
  source: "recorded", project: null, filed: false, state: "ready", has_summary: false, action_items_open: null,
  participants: [], participants_total: 0, ...o,
} as ListedCall);

const NOW = new Date(2026, 11, 8, 13, 34);

describe("cg300 day groups of the call list", () => {
  it("a call still being transcribed, with no date yet, sits under today", () => {
    const g = groupByDay([
      row({ key: "@new", state: "transcribing" }),
      row({ key: "a", started: "2026-12-08T09:00:00" }),
      row({ key: "b", started: "2026-12-07T09:00:00" }),
      row({ key: "c" }),
    ], NOW);
    expect(g.map((x) => x.day)).toEqual(["2026-12-08", "2026-12-07", null]);
    expect(g[0].calls.map((c) => c.key)).toEqual(["@new", "a"]);
  });

  it("group ids are unique in whatever order the rows come", () => {
    const g = groupByDay([
      row({ key: "1" }), row({ key: "2", started: "2026-12-07T09:00:00" }), row({ key: "3" }),
      row({ key: "4", started: "2026-12-07T08:00:00" }), row({ key: "5", started: "2026-12-06" }), row({ key: "6" }),
    ], NOW);
    const ids = g.map((x) => x.id);
    expect(new Set(ids).size).toBe(ids.length);
    expect(g.flatMap((x) => x.calls).map((c) => c.key)).toEqual(["1", "2", "3", "4", "5", "6"]);
  });

  it("the screen keys the groups on that id", () => {
    const src = readFileSync(new URL("../src/screens/Calls.svelte", import.meta.url), "utf8");
    expect(src).toContain("{#each groups as g (g.id)}");
    expect(src).not.toContain('(g.day ?? "none")');
  });
});

describe("cg300 lists keyed on a name a call can repeat", () => {
  it("people, speakers and attendees are keyed with their position", () => {
    const calls = readFileSync(new URL("../src/screens/Calls.svelte", import.meta.url), "utf8");
    const sum = readFileSync(new URL("../src/components/CallSummary.svelte", import.meta.url), "utf8");
    for (const bad of ["(p.name)}", "(sp.label)}", "(sg.name)}"]) expect(calls).not.toContain(bad);
    expect(sum).not.toContain("(a.name)}");
  });
});
