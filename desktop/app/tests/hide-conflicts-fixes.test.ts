// Review findings on the Conflicts switch (src/lib/features.ts): with it OFF no conflict request is made and
// nothing conflict-like is left in what is drawn, copied or counted; with it ON everything is as before.
// Invented names only.
import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const wire = vi.hoisted(() => ({ paths: [] as string[], reply: (_p: string): unknown => ({}) }));
vi.mock("../src/lib/api", async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  call: (path: string) => {
    wire.paths.push(path);
    return Promise.resolve(wire.reply(path));
  },
}));

import { setConflictsShown } from "../src/lib/features";
import { insights as insightsApi } from "../src/lib/api";
import { bus, EVENTS } from "../src/lib/bus";
import { conflictsStore } from "../src/lib/stores/conflicts.svelte";
import { insightsStore } from "../src/lib/stores/insights.svelte";
import { autopilotStore } from "../src/lib/stores/autopilot.svelte";
import { memory } from "../src/lib/stores/memory.svelte";
import { visibleContextPack } from "../src/lib/contextPack";
import { hiddenCount, type ChangeSet } from "../src/lib/whatChanged";
import { sinceApi } from "../src/lib/since";
import { withoutConflicts, type Briefing } from "../src/lib/briefing";
import { digestEmpty, type CallDigest } from "../src/lib/calls";
import { briefApi, briefSections, type BriefPage } from "../src/lib/brief";
import { findingsApi, visibleKinds, type Finding, type FindingsView } from "../src/lib/findings";
import type { ContextPack } from "../src/lib/types";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");

beforeEach(() => {
  setConflictsShown(false);
  wire.paths.length = 0;
  wire.reply = () => ({});
});
afterEach(() => {
  setConflictsShown(true);
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const conflictRequests = () => wire.paths.filter((p) => /\/conflicts|\/reliability/.test(p));

describe("1. no conflict request with the switch off", () => {
  async function fiveEvents() {
    vi.useFakeTimers();
    for (const ev of [EVENTS.GRAPH_CHANGED, EVENTS.PROPOSALS_CHANGED, EVENTS.DOCUMENTS_CHANGED, EVENTS.ACTIVITY_CHANGED, EVENTS.MEMORY_SWITCHED]) bus.emit(ev);
    await vi.advanceTimersByTimeAsync(120_000);
  }
  it("the five change events ask nothing", async () => {
    await fiveEvents();
    expect(conflictRequests()).toEqual([]);
  });
  it("the same five events ask with the switch on", async () => {
    setConflictsShown(true);
    await fiveEvents();
    expect(wire.paths.some((p) => p.startsWith("/api/v1/conflicts?"))).toBe(true);
    expect(wire.paths.some((p) => p.startsWith("/api/v1/conflicts/issues"))).toBe(true);
  });
  it("none of the loaders asks when called directly", async () => {
    conflictsStore.supported = null;
    await conflictsStore.loadOpen();
    await conflictsStore.load();
    await conflictsStore.loadUpdates();
    await conflictsStore.loadAuto();
    await conflictsStore.loadReliability();
    expect(conflictRequests()).toEqual([]);
  });
});

describe("2. the context pack", () => {
  const pack = {
    facts: [
      {
        id: "e1", name: "Cedar Ltd", type: "organization",
        properties: [
          { key: "founded", value: 1990, contested: true, time_scope: null, trust: "auto" },
          { key: "motto", value: "never (yet, contested)", contested: false },
          { key: "seat", value: "Aspen", contested: true },
        ],
      },
      { id: "e2", name: "Sorrel plc", type: "organization", properties: [{ key: "founded", value: "as argued (contested)", contested: false }] },
    ],
    sources: [{ n: 1, document: "Cedar Lease.pdf", text: "⚠ disputed: this sentence is in the document, contested)", disputed: [{}] }],
  } as unknown as ContextPack;
  const md = [
    "# Context pack — Cedar",
    "",
    "## Key facts",
    "",
    "- **Cedar Ltd** (organization) — added automatically (earned) [1]",
    "  - founded: 1990 (as of 2026, added automatically (earned), contested)",
    "  - motto: never (yet, contested)",
    "  - seat: Aspen (contested)",
    "",
    "- **Sorrel plc** (organization) — unknown trust",
    "  - founded: as argued (contested)",
    "",
    "## Sources",
    "",
    "[1] Cedar Lease.pdf · undated",
    "> ⚠ disputed: this sentence is in the document, contested)",
    "Names: Cedar Ltd (no graph fact)",
    "⚠ disputed: Cedar Ltd founded is 1990 here but 1991 in Aspen Summary.pdf",
    "⚠ older — may be out of date: 2019",
    "",
  ].join("\n");

  it("drops the engine's disputed lines and 'contested' words, never a document's own text", () => {
    const v = visibleContextPack({ pack, markdown: md });
    expect(v.markdown).toBe(
      md
        .replace("⚠ disputed: Cedar Ltd founded is 1990 here but 1991 in Aspen Summary.pdf\n", "")
        .replace("(earned), contested)", "(earned))")
        .replace("seat: Aspen (contested)", "seat: Aspen"),
    );
    expect(v.pack.facts.flatMap((f) => f.properties).some((p) => p.contested)).toBe(false);
    expect(v.pack.sources[0]).not.toHaveProperty("disputed");
    expect(v.pack.sources[0].text).toContain("⚠ disputed:");
  });
  it("is untouched with the switch on", () => {
    setConflictsShown(true);
    const v = visibleContextPack({ pack, markdown: md });
    expect(v.markdown).toBe(md);
    expect(v.pack).toBe(pack);
  });
  it("is what the dialog shows, copies and hands on", () => {
    const s = src("components/ContextPack.svelte");
    expect(s).toContain("const v = visibleContextPack(r);");
    expect(s).toContain("pack = v.pack;");
    expect(s).toContain("md = v.markdown;");
  });
});

describe("3. what changed counts no hidden line", () => {
  const cs = {
    lines: [{ kind: "changed", score: 1, text: "Cedar rent moved." }],
    counts: { conflicts: 20 }, more: 9, conflicts_checked: true,
  } as unknown as ChangeSet;
  it("has no 'and N more' made of the engine's cut, which may be all conflicts", () => {
    expect(hiddenCount(cs, 5)).toBe(0);
    expect(hiddenCount({ ...cs, lines: [cs.lines[0], cs.lines[0]] }, 1)).toBe(1);
    setConflictsShown(true);
    expect(hiddenCount(cs, 5)).toBe(9);
  });
  it("Since asks for more lines, so conflicts cannot crowd out the rest", async () => {
    await sinceApi.digest(4);
    setConflictsShown(true);
    await sinceApi.digest(4);
    expect(wire.paths).toEqual(["/api/v1/what-changed?since=4&limit=200", "/api/v1/what-changed?since=4&limit=6"]);
  });
});

describe("4. the unread dot", () => {
  it("ignores consistency entries", () => {
    autopilotStore.seen = { [memory.active ?? ""]: 1 };
    autopilotStore.entries = [{ kind: "consistency", last_event_id: 5 }] as never;
    expect(autopilotStore.unread).toBe(0);
    setConflictsShown(true);
    expect(autopilotStore.unread).toBe(1);
    autopilotStore.entries = [];
  });
});

describe("5. the Briefing", () => {
  it("drops the 'plain rules only' note with the lines it describes", () => {
    const b = { header: { project: "Aspen", rules_only: true }, arrived: [], disagrees: [], still_open: [], earlier: null } as unknown as Briefing;
    expect(withoutConflicts(b).header.rules_only).toBeUndefined();
    expect(withoutConflicts(b).header.project).toBe("Aspen");
  });
});

describe("6. insights", () => {
  it("asks for gaps only", async () => {
    const gaps = vi.spyOn(insightsApi, "gaps").mockResolvedValue({ gaps: [], gaps_total: 0 } as never);
    const con = vi.spyOn(insightsApi, "contradictions").mockResolvedValue({ contradictions: [] } as never);
    await insightsStore.load(true);
    expect(gaps).toHaveBeenCalledTimes(1);
    expect(con).not.toHaveBeenCalled();
    expect(insightsStore.status).toBe("loaded");
    setConflictsShown(true);
    await insightsStore.load(true);
    expect(con).toHaveBeenCalledTimes(1);
  });
});

describe("calls against documents", () => {
  const digest = { figures: [], decisions: [], action_items: [], differences: [{}] } as unknown as CallDigest;

  it("the call page has no 'Differs from your documents' block, and no empty box in its place", () => {
    expect(digestEmpty(digest)).toBe(true);
    expect(src("screens/Calls.svelte")).toContain("{#if conflictsShown() && dg.differences.length}");
    setConflictsShown(true);
    expect(digestEmpty(digest)).toBe(false);
  });

  const call = { id: "c1", title: "Cedar review", date: "19 Nov" };
  const page = (): BriefPage => ({
    with: ["Ana"], people: [], last_call: call, lines: 1, open_items: [], waiting_on_us: [], questions: [],
    contradicted: [{ what: "rent", said: "5", documents_say: "6", call, ts: "00:21", cite: "Cedar review" }],
    text: [
      "Before this call: Ana",
      "Last call: 19 Nov, Cedar review",
      "",
      "Figures they stated that the documents contradict",
      "- Ana said rent: 5; Cedar Lease.pdf says 6 [Cedar review]",
    ].join("\n"),
  });

  it("Before this call leaves the contradicted figures out of the page and of the copied text", async () => {
    wire.reply = () => page();
    const p = await briefApi.get(["Ana"]);
    expect(p.contradicted).toEqual([]);
    expect(briefSections(p)).toEqual([]);
    expect(p.text).toBe("Before this call: Ana\nLast call: 19 Nov, Cedar review\nNothing is open from those calls.");
    setConflictsShown(true);
    const q = await briefApi.get(["Ana"]);
    expect(q).toEqual(page());
    expect(briefSections(q).map((s) => s.key)).toEqual(["contradicted"]);
  });
  it("keeps the other sections of the copied text", async () => {
    const raw = page();
    raw.questions = [{ text: "Who signs?", source: "call", call, ts: null, cite: "Cedar review" }];
    raw.text = raw.text.replace("\n\nFigures", "\n\nOpen questions\n- Who signs? [Cedar review]\n\nFigures");
    wire.reply = () => raw;
    expect((await briefApi.get(["Ana"])).text).toBe("Before this call: Ana\nLast call: 19 Nov, Cedar review\n\nOpen questions\n- Who signs? [Cedar review]");
  });

  const item = (id: string, kind: Finding["kind"], state: Finding["state"] = "open") =>
    ({ id, kind, state, title: id, where: [], since: "", people: ["Ana"] }) as Finding;
  const view = (): FindingsView => ({
    items: [item("a", "action_open"), item("s", "said_vs_documents"), item("t", "said_vs_documents", "done")],
    counts: { open: 2, done: 1, dismissed: 0, by_kind: { action_open: 1, said_vs_documents: 1 } },
    line: "2 things to look at: 1 open action, 1 figure said differently",
    as_of: "", skipped: ["figures said on calls", "requests"],
  });

  it("Findings has no 'said on a call, different in the documents' items, counts or filter", async () => {
    wire.reply = () => view();
    const v = await findingsApi.get();
    expect(v.items.map((i) => i.id)).toEqual(["a"]);
    expect(v.counts).toEqual({ open: 1, done: 0, dismissed: 0, by_kind: { action_open: 1 } });
    expect(v.line).toBe("1 thing to look at: 1 open action");
    expect(v.skipped).toEqual(["requests"]);
    expect(visibleKinds()).not.toContain("said_vs_documents");
    expect(src("screens/Findings.svelte")).toContain("{#each visibleKinds() as k}");
    setConflictsShown(true);
    expect(await findingsApi.get()).toEqual(view());
    expect(visibleKinds()).toContain("said_vs_documents");
  });
});
