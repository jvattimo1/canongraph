// cg155 — Calls › To sort and Filed. A call recorded with "Decide later" waits, whole-Mac, until the
// person files it into one or more projects. Invented names only. Covers: the list split, the
// suggestion row, file / unfile / move / discard against the mock engine (cg154 contract), the
// shell's Cancel changing nothing, the rail count, recording with no project decision and the
// recording-drop offer.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it } from "vitest";
import { resetFlights } from "../src/lib/api";
import { setTransport, type Transport } from "../src/lib/transport";
import {
  fileResultText, filedProjects, jobDestination, jobsForMemory, sortDate, sortMeta, sortTitle, splitSorting, toSortCount, topSuggestion,
  type TranscribeJob,
} from "../src/lib/calls";
import { destinationOf, finishArgs } from "../src/lib/recorder";
import { SortingStore } from "../src/lib/stores/sorting.svelte";
import * as CALLS from "../src/mocks/calls";

const PROJECTS = ["project-beacon", "personal", "aldermoor-rfp"];

/** the mock engine's sorting routes behind `cg_call`; `cancel` plays the shell's dialog answered No */
function engine(opts: { cancel?: RegExp; busy?: boolean } = {}) {
  const calls: { path: string; body?: unknown }[] = [];
  const t: Transport = {
    kind: "mock",
    async invoke<T>(cmd: string, args?: Record<string, unknown>) {
      if (cmd !== "cg_call") throw new Error(`unexpected ${cmd}`);
      const path = String(args?.path);
      const body = args?.body as Record<string, unknown> | undefined;
      calls.push({ path, body });
      if (opts.busy) throw new Error("503: {\"error\":\"busy\"}");
      if (opts.cancel?.test(path)) throw "cancelled";
      return CALLS.sortRoute(path, body) as T;
    },
    listen() {},
    onDragDrop() {},
  };
  setTransport(t);
  return calls;
}

beforeEach(() => {
  resetFlights();
  CALLS.resetSorting(PROJECTS);
  CALLS.tx.jobs = [];
});

describe("the list split", () => {
  it("to sort on top, filed below, project-named calls in neither", () => {
    const named: TranscribeJob = { id: "n1", name: "x.m4a", state: "done", progress: 1, stage: "Done", created_at: 5, profile: "personal", unsorted: false, filed: [], suggestions: [] };
    const running: TranscribeJob = { id: "r1", name: "y.m4a", state: "transcribing", progress: 0.3, stage: "", created_at: 9, unsorted: true };
    const { toSort, filed } = splitSorting([...CALLS.sortSeed(), named, running]);
    expect(toSort.map((j) => j.id)).toEqual(["srt-aldermoor", "srt-none"]);   // newest first
    expect(filed.map((j) => j.id)).toEqual(["srt-filed"]);
    expect(toSortCount([...CALLS.sortSeed(), named, running])).toBe(2);
    expect(filedProjects(filed[0])).toEqual(["project-beacon", "aldermoor-rfp"]);
  });
  it("a sorted call leaves the per-project Recordings box; a running one says where it goes", () => {
    const seed = CALLS.sortSeed();
    const running: TranscribeJob = { id: "r1", name: "y.m4a", state: "transcribing", progress: 0.3, stage: "", created_at: 9, unsorted: true };
    expect(jobsForMemory([...seed, running], "project-beacon").map((j) => j.id)).toEqual(["r1"]);
    expect(jobDestination(running, "project-beacon")).toBe("Will wait in To sort");
  });
  it("title, date, length and who, in words", () => {
    const [a, b] = CALLS.sortSeed();
    expect(sortTitle(a)).toBe("Call with Nora Vance");
    expect(sortTitle({ name: "Tidewater intro.m4a" })).toBe("Tidewater intro");
    expect(sortDate(a)).toBe("19 Nov 2026");
    expect(sortMeta(a)).toBe("19 Nov 2026 · 34 min · 3 speakers");
    expect(sortMeta({ ...b, people: ["Nora Vance", "Ilan Brook"] })).toBe("18 Nov 2026 · 11 min · Nora Vance, Ilan Brook");
  });
});

describe("the suggestion row", () => {
  it("shows the best suggestion with its first reason", () => {
    const [a] = CALLS.sortSeed();
    expect(topSuggestion(a, PROJECTS)).toEqual({ project: "aldermoor-rfp", reason: "2 people on the call are in this project: Nora Vance, Ilan Brook" });
  });
  it("no suggestion, a removed project, or a project it is already in: only Choose project…", () => {
    const [a, b] = CALLS.sortSeed();
    expect(topSuggestion(b, PROJECTS)).toBeNull();
    expect(topSuggestion(a, ["project-beacon"])).toBeNull();
    expect(topSuggestion({ ...a, filed: [{ project: "aldermoor-rfp", doc_id: "d", at: 1 }] }, PROJECTS)).toBeNull();
  });
  it("the screen never files by itself: File it is a button, and the store files only when asked", () => {
    // cg211: the suggestion lives in the file control (CallSorting is gone)
    const src = readFileSync("src/components/CallFileControl.svelte", "utf8");
    expect(src).toMatch(/data-testid="file-suggested"/);
    expect(src).toContain("No project stands out from what was said.");
    // a call is only ever filed from a click on a button
    const fileCalls = src.split("\n").filter((l) => /\bpick\(/.test(l) && !/function pick/.test(l));
    expect(fileCalls.length).toBeGreaterThan(0);
    for (const l of fileCalls) expect(l).toMatch(/onclick=/);
    expect(readFileSync("src/lib/stores/sorting.svelte.ts", "utf8")).not.toMatch(/suggestions?\[0\][^\n]*fileJob/);
  });
});

describe("file, unfile, move and discard against the mock", () => {
  it("loads the whole-Mac list and the rail count", async () => {
    engine();
    const S = new SortingStore();
    await S.load();
    expect(S.toSort.length).toBe(2);
    expect(S.filed.length).toBe(1);
    expect(S.count).toBe(2);
  });
  it("files into several projects and says plainly what worked", async () => {
    const calls = engine();
    const S = new SortingStore();
    await S.load();
    await S.file("srt-none", ["personal", "aldermoor-rfp", "gone-project"]);
    expect(calls.at(-1)).toEqual({ path: "/api/v1/calls/jobs/srt-none/file", body: { projects: ["personal", "aldermoor-rfp", "gone-project"] } });
    expect(S.outcome).toEqual({ jobId: "srt-none", ok: false, text: "Filed in personal and aldermoor-rfp. Could not file in gone-project: there is no project by that name any more." });
    expect(S.count).toBe(1);
    expect(S.filed.map((j) => j.id)).toContain("srt-none");
  });
  it("File it on the suggestion files that one project", async () => {
    engine();
    const S = new SortingStore();
    await S.load();
    await S.file("srt-aldermoor", ["aldermoor-rfp"]);
    expect(S.outcome?.text).toBe("Filed in aldermoor-rfp.");
    expect(S.toSort.map((j) => j.id)).toEqual(["srt-none"]);
  });
  it("Remove from a project; removing the last sends it back to To sort", async () => {
    const calls = engine();
    const S = new SortingStore();
    await S.load();
    await S.unfile("srt-filed", "aldermoor-rfp");
    expect(calls.at(-1)).toEqual({ path: "/api/v1/calls/jobs/srt-filed/unfile", body: { project: "aldermoor-rfp" } });
    expect(S.outcome?.text).toBe("Removed from aldermoor-rfp.");
    await S.unfile("srt-filed", "project-beacon");
    expect(S.outcome?.text).toBe("Removed from project-beacon. It is back in To sort.");
    expect(S.toSort.map((j) => j.id)).toContain("srt-filed");
  });
  it("Move to… files first, then takes it out of the old project", async () => {
    const calls = engine();
    const S = new SortingStore();
    await S.load();
    await S.move("srt-filed", "aldermoor-rfp", "personal");
    expect(calls.slice(-2).map((c) => c.path)).toEqual(["/api/v1/calls/jobs/srt-filed/file", "/api/v1/calls/jobs/srt-filed/unfile"]);
    expect(S.outcome?.text).toBe("Moved from aldermoor-rfp to personal.");
    expect(filedProjects(S.filed[0])).toEqual(["project-beacon", "personal"]);
  });
  it("Move to… answered Cancel in the shell's dialog: filed in the new one, still in the old one", async () => {
    engine({ cancel: /unfile$/ });
    const S = new SortingStore();
    await S.load();
    await S.move("srt-filed", "aldermoor-rfp", "personal");
    expect(S.outcome).toEqual({ jobId: "srt-filed", ok: true, text: "Filed in personal. It is still in aldermoor-rfp too." });
  });
  it("Delete a waiting call; Cancel in the dialog keeps it and says nothing", async () => {
    engine({ cancel: /srt-none\/discard$/ });
    const S = new SortingStore();
    await S.load();
    await S.discard("srt-none");
    expect(S.toSort.map((j) => j.id)).toContain("srt-none");
    expect(S.outcome).toBeNull();
    await S.discard("srt-aldermoor");
    expect(S.toSort.map((j) => j.id)).toEqual(["srt-none"]);
    expect(S.count).toBe(1);
  });
  it("discarding a filed call is refused by the engine and the reason is shown", async () => {
    engine();
    const S = new SortingStore();
    await S.load();
    await S.discard("srt-filed");
    expect(S.outcome?.ok).toBe(false);
    expect(S.filed.length).toBe(1);
  });
  it("a busy engine is calm: waiting state, no error", async () => {
    engine({ busy: true });
    const S = new SortingStore();
    await S.load();
    expect(S.waiting).toBe(true);
    expect(S.error).toBeNull();
    expect(S.status).not.toBe("error");
    S.stop();
  });
  it("per-project results in words", () => {
    expect(fileResultText([{ project: "A", ok: true }])).toBe("Filed in A.");
    expect(fileResultText([{ project: "A", ok: true, already: true }, { project: "B", ok: false, code: "import_failed" }])).toBe("Filed in A. Could not file in B: the transcript could not be added.");
    expect(fileResultText([])).toBe("Nothing was filed.");
  });
});

describe("the rail count", () => {
  it("the Calls entry shows how many calls wait to be sorted", () => {
    const src = readFileSync("src/components/Rail.svelte", "utf8");
    expect(src).toMatch(/screens\.includes\("calls"\) && sorting\.count/);
    expect(src).toMatch(/data-testid="calls-to-sort-count"/);
    expect(src).toMatch(/sorting\.start\(\)/);
  });
  it("follows the store", async () => {
    engine();
    const S = new SortingStore();
    await S.load();
    expect(S.count).toBe(2);
    await S.file("srt-none", ["personal"]);
    expect(S.count).toBe(1);
  });
});

describe("recording without choosing a project", () => {
  it("Decide later is the default and needs no project", () => {
    expect(destinationOf("")).toEqual({ memory: null, unsorted: true });
    expect(destinationOf("personal")).toEqual({ memory: "personal", unsorted: false });
    const rp = readFileSync("src/components/RecordPanel.svelte", "utf8");
    expect(rp).toMatch(/<option value=\{DECIDE_LATER\}>\{DECIDE_LATER_LABEL\}<\/option>/);
    expect(rp).not.toMatch(/R\.draft\.memory = memory\.active/);
    expect(readFileSync("src/lib/stores/recorder.svelte.ts", "utf8")).not.toMatch(/draft\.memory = memory\.active/);
  });
  it("a stopped Decide-later recording is finished with unsorted; a project one exactly as before", () => {
    expect(finishArgs({ title: "Call with Nora Vance", memory: null, layout: "auto", unsorted: true })).toEqual({ title: "Call with Nora Vance", memory: null, layout: "auto", unsorted: true });
    expect(finishArgs({ title: "T", memory: "harbor", layout: "management" })).toEqual({ title: "T", memory: "harbor", layout: "management" });
  });
  it("a recording dropped on Calls asks, Decide later first", () => {
    const calls = readFileSync("src/screens/Calls.svelte", "utf8");
    expect(calls).toMatch(/importer\.onRecordingDrop = /);
    expect(calls.indexOf('data-testid="drop-later"')).toBeLessThan(calls.indexOf('data-testid="drop-active"'));
    expect(readFileSync("src/lib/stores/importer.svelte.ts", "utf8")).toMatch(/onRecordingDrop && ui\.route\.screen === "calls"/);
  });
});
