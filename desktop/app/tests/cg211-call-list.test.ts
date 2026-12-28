// cg211 — the running list of every call (grouping, filters, paging, multi-select, the file control),
// and the summary a person reads (sections, the checklist, minute at the end of each line). Invented names.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it } from "vitest";
import { resetFlights } from "../src/lib/api";
import { setTransport, type Transport } from "../src/lib/transport";
import {
  actionProgress, dayLabel, fileable, fileOutcome, groupByDay, listPath, metaLine, peopleText, previewLines, resolveCall,
  shareText, sourceLabel, stateLine, stepIndex, tabs, timeOf, viewEmpty, whereText, type ListedCall, type SummaryView,
} from "../src/lib/calllist";
import { CallListStore } from "../src/lib/stores/callList.svelte";
import * as CL from "../src/mocks/calllist";

const NOW = new Date(2026, 11, 3, 15, 0, 0);
const row = (o: Partial<ListedCall>): ListedCall => ({
  id: "a", key: "@a", doc_id: null, job_id: "a", title: "Call", started: "2026-12-03T09:15:00Z", duration_s: 1800, source: "recorded",
  participants: ["Mara Lind", "Pat Okoro", "Dana Kline"], participants_total: 5, project: null, filed: false, state: "ready",
  has_summary: false, action_items_open: null, ...o,
});

describe("grouping by day", () => {
  it("Today, Yesterday, then dates; the year only when it is not this one; no date last", () => {
    expect(dayLabel("2026-12-03", NOW)).toBe("Today");
    expect(dayLabel("2026-12-02", NOW)).toBe("Yesterday");
    expect(dayLabel("2026-11-24", NOW)).toBe("Tue 24 Nov");
    expect(dayLabel("2025-03-02", NOW)).toBe("Sun 2 Mar 2025");
    expect(dayLabel(null, NOW)).toBe("No date");
    const g = groupByDay([row({ id: "1", started: "2026-12-03T10:00:00Z" }), row({ id: "2", started: "2026-12-03T08:00:00Z" }), row({ id: "3", started: "2026-12-02T08:00:00Z" }), row({ id: "4", started: null })], NOW);
    expect(g.map((x) => [x.label, x.calls.length])).toEqual([["Today", 2], ["Yesterday", 1], ["No date", 1]]);
  });
  it("a line: time, people (2 and N more), duration, source, where it is filed", () => {
    const c = row({});
    expect(timeOf(c.started)).toBe("09:15");
    expect(timeOf("2026-12-03")).toBe("");
    expect(peopleText(c)).toBe("Mara Lind, Pat Okoro and 3 more");
    expect(peopleText(row({ participants: ["Mara Lind"], participants_total: 1 }))).toBe("Mara Lind");
    expect(metaLine(c)).toBe("Mara Lind, Pat Okoro and 3 more · 30 min · Recorded here");
    expect(sourceLabel("file")).toBe("From a file");
    expect(sourceLabel("Larch Meet")).toBe("Larch Meet");
    expect(whereText(c)).toBe("Not filed");
    expect(whereText(row({ project: "project-beacon" }))).toBe("project-beacon");
    expect(stateLine(row({ state: "transcribing", progress: 0.42 }))).toBe("Transcribing 42%");
    expect(stateLine(row({ state: "failed", error: "The recording had no sound." }))).toBe("The recording had no sound.");
  });
});

describe("the filters", () => {
  it("tabs: All, Not filed with its count, This project", () => {
    expect(tabs(10, 3, "project-beacon")).toEqual([
      { id: "all", label: "All", count: null }, { id: "not", label: "Not filed", count: 3 }, { id: "project", label: "This project", count: null },
    ]);
    expect(tabs(10, 0, null).map((t) => t.id)).toEqual(["all", "not"]);
  });
  it("the engine query follows the tab and the search box", () => {
    expect(listPath({ tab: "all", project: "p", query: "" })).toBe("/api/v1/calls/all");
    expect(listPath({ tab: "not", project: "p", query: "" })).toBe("/api/v1/calls/all?filed=not");
    expect(listPath({ tab: "project", project: "project-beacon", query: " Mara ", offset: 50 })).toBe("/api/v1/calls/all?project=project-beacon&query=Mara&offset=50");
  });
  it("a route names a call: a row key, an @ call that waits, or a document of the open project", () => {
    const rows = [row({ id: "u1", key: "@u1" }), row({ id: "j", key: "aldermoor-rfp/call-3", doc_id: "call-3", project: "aldermoor-rfp" }), row({ id: "k", key: "project-beacon/call-4", doc_id: "call-4", project: "project-beacon" })];
    expect(resolveCall("@u1", rows, "project-beacon")).toMatchObject({ id: "@u1", project: null });
    expect(resolveCall("aldermoor-rfp/call-3", rows, "project-beacon")).toMatchObject({ id: "call-3", project: "aldermoor-rfp" });
    expect(resolveCall("project-beacon/call-4", rows, "project-beacon")).toMatchObject({ id: "call-4", project: null });
    expect(resolveCall("call-4", rows, "project-beacon")).toMatchObject({ id: "call-4", project: null });
    expect(resolveCall("old/legacy-doc.vtt", [], "project-beacon")).toEqual({ id: "old/legacy-doc.vtt", project: null, row: null });
    expect(resolveCall(null, rows, null)).toBeNull();
  });
  it("only unfiled, finished calls can be ticked for filing; the arrow keys stay in the list", () => {
    const rows = [row({ id: "a", key: "@a" }), row({ id: "b", key: "@b", state: "transcribing" }), row({ id: "c", key: "p/c", project: "p" })];
    expect(fileable(rows, new Set(["@a", "@b", "p/c"])).map((r) => r.id)).toEqual(["a"]);
    expect([stepIndex(-1, 1, 3), stepIndex(0, -1, 3), stepIndex(1, 1, 3), stepIndex(2, 1, 3), stepIndex(0, 1, 0)]).toEqual([0, 0, 2, 2, -1]);
    expect(previewLines([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], false)).toHaveLength(8);
    expect(previewLines([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], true)).toHaveLength(10);
  });
  it("what filing did, per call", () => {
    expect(fileOutcome({ project: "p", filed: 3, failed: 0, results: [] })).toEqual({ text: "Filed 3 calls into p.", ok: true });
    expect(fileOutcome({ project: "p", filed: 1, failed: 1, results: [{ id: "x", ok: false, error: "the kept transcript of this call is gone" }] }))
      .toEqual({ text: "Filed 1 call into p. 1 could not be filed: the kept transcript of this call is gone.", ok: false });
  });
});

/** the mock engine's list routes behind `cg_call` */
function engine() {
  const calls: { path: string; body?: unknown }[] = [];
  const t: Transport = {
    kind: "mock",
    async invoke<T>(cmd: string, args?: Record<string, unknown>) {
      if (cmd !== "cg_call") throw new Error(`unexpected ${cmd}`);
      const url = new URL(String(args?.path), "http://mock");
      const body = args?.body as Record<string, unknown> | undefined;
      calls.push({ path: String(args?.path), body });
      CL.seed(scn, "project-beacon");
      if (url.pathname === "/api/v1/calls/all") return CL.all(url.searchParams, "project-beacon") as T;
      if (url.pathname === "/api/v1/calls/file") return CL.file(body, ["project-beacon", "personal", "aldermoor-rfp"]) as T;
      if (url.pathname === "/api/v1/calls/unfile") return CL.unfile(body) as T;
      if (url.pathname === "/api/v1/calls/summary/tick") return CL.tick(body) as T;
      throw new Error(`unexpected ${url.pathname}`);
    },
    listen() {},
    onDragDrop() {},
  };
  setTransport(t);
  return calls;
}
let scn = "few";
beforeEach(() => {
  resetFlights();
  CL.L.seeded = "";
  scn = "few";
});

describe("the list store against the mock engine", () => {
  it("loads every call, counts the unfiled, filters by tab and search", async () => {
    engine();
    const S = new CallListStore();
    await S.load();
    expect(S.rows).toHaveLength(5);
    expect(S.notFiled).toBe(2);
    S.setTab("not");
    await new Promise((r) => setTimeout(r));
    expect(S.rows.every((r) => r.project === null)).toBe(true);
    S.setTab("all");
    S.setQuery("nora");
    await new Promise((r) => setTimeout(r));
    expect(S.rows.length).toBeGreaterThan(0);
    expect(S.rows.every((r) => r.title.toLowerCase().includes("nora") || r.participants.some((p) => p.toLowerCase().includes("nora")))).toBe(true);
  });
  it("pages 50 at a time out of 200", async () => {
    scn = "many";
    engine();
    const S = new CallListStore();
    await S.load();
    expect(S.rows).toHaveLength(50);
    expect(S.total).toBe(200);
    expect(S.hasMore).toBe(true);
    await S.more();
    expect(S.rows).toHaveLength(100);
    expect(new Set(S.rows.map((r) => r.key)).size).toBe(100);
  });
  it("tick several, file them into a project, the tab count falls and the answer is one line", async () => {
    const calls = engine();
    const S = new CallListStore();
    await S.load();
    const unfiled = S.rows.filter((r) => r.project === null);
    S.toggle(unfiled[0].key, true);
    S.toggle(unfiled[1].key, true);
    expect(S.selectedRows).toHaveLength(2);
    expect(await S.file("aldermoor-rfp")).toBe(true);
    const sent = calls.find((c) => c.path === "/api/v1/calls/file")!.body as { ids: string[]; project: string };
    expect(sent.ids).toEqual([unfiled[0].id, unfiled[1].id]);
    expect(sent.project).toBe("aldermoor-rfp");
    expect(S.outcome).toEqual({ text: "Filed 2 calls into aldermoor-rfp.", ok: true });
    expect(S.notFiled).toBe(0);
    expect(S.selected.size).toBe(0);
  });
  it("a project that does not exist is said, per call, and nothing is lost", async () => {
    engine();
    const S = new CallListStore();
    await S.load();
    const u = S.rows.find((r) => r.project === null)!;
    S.toggle(u.key, true);
    expect(await S.file("nowhere")).toBe(false);
    expect(S.outcome?.ok).toBe(false);
    expect(S.outcome?.text).toContain("there is no project with that name");
    expect(S.rows.find((r) => r.id === u.id)?.project).toBeNull();
  });
  it("take a call out of its project: it stays on the list, not filed; move files it elsewhere", async () => {
    engine();
    const S = new CallListStore();
    await S.load();
    const f = S.rows.find((r) => r.project === "project-beacon")!;
    expect(await S.unfile(f)).toBe(f.id);
    expect(S.rows.find((r) => r.id === f.id)?.project).toBeNull();
    expect(S.outcome?.text).toBe("Taken out of project-beacon. It is on your list, not filed.");
    const g = S.rows.find((r) => r.project === "aldermoor-rfp")!;
    expect(await S.move(g, "personal")).toBe(true);
    expect(S.rows.find((r) => r.id === g.id)?.project).toBe("personal");
    expect(S.outcome?.text).toBe("Moved from aldermoor-rfp to personal.");
  });
});

describe("the summary a person reads", () => {
  const sm = CL.summary("project-beacon/call-1");
  it("the mock serves sections in the real shape", () => {
    CL.seed("few", "project-beacon");
    const v = (CL.summary(CL.L.rows[1].key) as { view: SummaryView }).view;
    expect(Object.keys(v).sort()).toEqual(expect.arrayContaining(["what", "decisions", "action_items", "open_questions", "figures", "topics", "attendees", "written_by", "kind"]));
    expect(v.what.lines.length).toBeLessThanOrEqual(2);
    expect(v.action_items[0]).toEqual(expect.objectContaining({ id: expect.any(String), text: expect.any(String), done: false, minute: expect.any(String) }));
    expect(actionProgress(v.action_items)).toEqual({ done: 0, total: 3 });
    expect(shareText(46)).toBe("46%");
    expect(shareText(null)).toBe("");
    expect(viewEmpty(v)).toBe(false);
    expect(viewEmpty(null)).toBe(true);
    void sm;
  });
  it("ticking an item is kept and shows on the next read", async () => {
    engine();
    CL.seed("few", "project-beacon");
    const key = CL.L.rows[1].key;
    const { listApi } = await import("../src/lib/calllist");
    await listApi.tick(key, "a2", true, null);
    const v = (CL.summary(key) as { view: SummaryView }).view;
    expect(v.action_items.map((a) => a.done)).toEqual([false, true, false]);
    expect(actionProgress(v.action_items)).toEqual({ done: 1, total: 3 });
  });
  it("the page: sections in order, a checklist with ticks, the minute at the END of each line, who wrote it once", () => {
    const src = readFileSync("src/components/CallSummary.svelte", "utf8");
    const order = ["summary-what", "summary-by", "sum-actions", "sum-figures", "sum-context", "sum-topics", "sum-positions", "sum-decisions", "sum-questions", "sum-attendees"].map((t) => src.indexOf(`data-testid="${t}"`));
    expect(order.every((i) => i > 0)).toBe(true);
    expect([...order].sort((a, b) => a - b)).toEqual(order);
    expect(src).toMatch(/type="checkbox"[^>]*data-testid="action-tick"/);
    // the minute button comes after the text span in every list line
    for (const m of src.matchAll(/<li[^>]*>(?:(?!<\/li>).)*<\/li>/gs)) {
      const li = m[0];
      if (!li.includes('class="min"')) continue;
      expect(li.indexOf('class="t"')).toBeGreaterThanOrEqual(0);
      expect(li.indexOf('class="min"')).toBeGreaterThan(li.indexOf('class="t"'));
    }
    expect(src).toMatch(/data\?\.writer/);
    expect(src).toMatch(/aria-busy=\{!data\}/);
  });
});

describe("the screen", () => {
  const src = readFileSync("src/screens/Calls.svelte", "utf8");
  it("the 'To sort and filed' box is gone; the tabs, search, bulk filing and keys are there", () => {
    expect(src).not.toContain("To sort and filed");
    expect(src).not.toContain("CallSorting");
    for (const t of ["call-tabs", "tab-", "count-", "bulk-bar", "bulk-file", "call-tick", "live-line", "more-calls", "show-all", "copy-link", "source-address"]) expect(src).toContain(t);
    expect(src).toMatch(/e\.key === "f"/);
    expect(src).toMatch(/ArrowDown/);
    expect(src).toMatch(/File \{picked\.length\} \{picked\.length === 1 \? "call" : "calls"\} into/);
  });
  it("the title is editable and saved on Enter or blur", () => {
    expect(src).toMatch(/data-testid="call-title"/);
    expect(src).toMatch(/listApi\.title\(/);
    expect(src).toMatch(/e\.key === "Enter"/);
  });
  it("an imported call's address is selectable text with a Copy link button, never a link that does nothing", () => {
    expect(src).not.toMatch(/target="_blank"/);
    expect(src).toMatch(/class="addr"/);
    expect(src).toMatch(/navigator\.clipboard\.writeText/);
  });
  it("the transcript starts collapsed and has Show all; find-in-call is still there", () => {
    expect(src).toMatch(/Transcript<\/h3>/);
    expect(src).toMatch(/Find in this call/);
    expect(src).toMatch(/previewLines\(t\.lines, false/);
  });
  it("the file control: suggestion only on a click, move and take out, the rules of the old sorting kept", () => {
    const fc = readFileSync("src/components/CallFileControl.svelte", "utf8");
    expect(fc).toContain("Take it out of");
    expect(fc).toContain("topSuggestion");
    expect(fc).toMatch(/data-testid="file-select"/);
  });
  it("no innerHTML anywhere in the new files", () => {
    for (const f of ["src/screens/Calls.svelte", "src/components/CallSummary.svelte", "src/components/CallFileControl.svelte", "src/lib/stores/callList.svelte.ts"]) {
      expect(readFileSync(f, "utf8")).not.toMatch(/innerHTML|\{@html/);
    }
  });
});
