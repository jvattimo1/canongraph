// cg281 — an action on a call of ANOTHER project than the open one acts on the call in its own project,
// and "write it again" shows that it started and how it ended. Invented names.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";

const sent: { path: string; body: unknown }[] = [];
vi.mock("../src/lib/api", () => ({
  call: (path: string, body?: unknown) => {
    sent.push({ path, body });
    return Promise.resolve({ doc_id: "d1", is_call: false, undo: true, restored: true, calls: [], total: 0, speakers: [], lines: [], participants: [] });
  },
}));

import { callsApi } from "../src/lib/calls";
import { writeOutcomeText } from "../src/lib/recorder";
import { CallsStore } from "../src/lib/stores/calls.svelte";
import { ui } from "../src/lib/stores/ui.svelte";

const summary = readFileSync("src/components/CallSummary.svelte", "utf8");

beforeEach(() => {
  sent.length = 0;
  ui.toasts = [];
});

describe("not a call, its undo and the speakers name the call's own project", () => {
  it("the api sends the project only when there is one", async () => {
    await callsApi.notACall("d1", "tidewater");
    await callsApi.notACall("d1");
    await callsApi.undoNotACall("d1", "tidewater");
    await callsApi.nameSpeaker("d1", "Speaker 1", "Pat", "tidewater");
    await callsApi.speakers("d1", "tidewater");
    expect(sent.map((s) => s.body ?? s.path)).toEqual([
      { id: "d1", project: "tidewater" }, { id: "d1" }, { id: "d1", project: "tidewater" },
      { id: "d1", label: "Speaker 1", name: "Pat", project: "tidewater" },
      "/api/v1/calls/speakers?id=d1&project=tidewater",
    ]);
  });

  it("the open call's project goes with 'not a call', the toast names it, and the undo goes back to it", async () => {
    const s = new CallsStore();
    s.selected = "d1";
    s.selectedProject = "tidewater";
    expect(await s.notACall("d1")).toBe(true);
    expect(sent[0]).toEqual({ path: "/api/v1/calls/not-a-call", body: { id: "d1", project: "tidewater" } });
    expect(JSON.stringify(ui.toasts[0])).toContain("tidewater");
    expect(s.lastNotCallProject).toBe("tidewater");
    sent.length = 0;
    expect(await s.undoNotACall()).toBe(true);
    expect(sent[0]).toEqual({ path: "/api/v1/calls/not-a-call/undo", body: { id: "d1", project: "tidewater" } });
    expect(sent.some((x) => x.path.startsWith("/api/v1/calls/get") && x.path.includes("project=tidewater"))).toBe(true);
    expect(s.selectedProject).toBe("tidewater");
  });

  it("naming a speaker sends the call's project", async () => {
    const s = new CallsStore();
    s.selected = "d1";
    s.selectedProject = "tidewater";
    await s.nameSpeaker("Speaker 1", "Pat");
    expect(sent[0].body).toEqual({ id: "d1", label: "Speaker 1", name: "Pat", project: "tidewater" });
  });
});

describe("write it again says it started and how it ended", () => {
  it("one plain sentence per ending", () => {
    expect(writeOutcomeText({ ok: true, engine: "rules", at: 1 }, "Claude Code")).toEqual({ ok: true, text: "Written again by the built-in rules." });
    expect(writeOutcomeText({ ok: true, engine: "claude", at: 1 }, "Claude Code").text).toBe("Written again by Claude Code.");
    expect(writeOutcomeText({ ok: true, engine: "rules", note: "Summaries with a model are off.", at: 1 }, "Claude Code").text)
      .toBe("Written again by the built-in rules. Summaries with a model are off.");
    expect(writeOutcomeText({ ok: false, error: "The project is being deleted.", at: 1 }, "x")).toEqual({ ok: false, text: "The project is being deleted." });
    expect(writeOutcomeText({ ok: false, at: 1 }, "x").text).toMatch(/could not be written/);
  });

  it("the control shows running, then the ending, and is not silent", () => {
    expect(summary).toMatch(/data-testid="summary-writing"/);
    expect(summary).toMatch(/data-testid="summary-outcome"/);
    expect(summary).toMatch(/\{#if writing \|\| pending\}/);                // merged with cg279: its one "Writing the summary" line
    expect(summary).toMatch(/disabled=\{writing \|\| !!pending\}/);
    expect(summary).toMatch(/recApi\.summarize\(docId, .*project\)/);       // the call's own project goes with it
  });
});
