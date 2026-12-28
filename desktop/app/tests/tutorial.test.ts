import { describe, expect, it } from "vitest";
import { SCREENS } from "../src/lib/stores/ui.svelte";
import { signalFor } from "../src/lib/tutorial/signals";
import { BEATS, CHECKLIST, STEPS, TIPS, stepOf } from "../src/lib/tutorial/steps";
import { completes, parsePersisted, ticks } from "../src/lib/tutorial/store.svelte";
import { SAMPLE_BASE, sampleName } from "../src/lib/tutorial/sample";

describe("tutorial signals", () => {
  it("maps successful engine calls to what the person did", () => {
    expect(signalFor("/api/v1/ingest_file", { path: "/x.md" }, { extracted: true })).toBe("doc-added");
    expect(signalFor("/api/v1/ingest_file", { path: "/x.png" }, { extracted: false })).toBe(null);
    expect(signalFor("/api/v1/imports", { paths: ["/x.md"] }, { queued: 1, refused: 0, ids: [4] })).toBe("doc-added");
    expect(signalFor("/api/v1/imports", { paths: ["/x.md"] }, { queued: 0, refused: 1, ids: [] })).toBe(null);
    expect(signalFor("/api/v1/imports", undefined, { items: [] })).toBe(null);
    expect(signalFor("/api/v1/answer", { query: "q" }, {})).toBe("asked");
    expect(signalFor("/api/v1/entity/abc", undefined, {})).toBe("fact-opened");
    expect(signalFor("/api/v1/activity/undo", { group_id: "g" }, {})).toBe("undone");
    expect(signalFor("/api/v1/spotcheck/answer", { id: "c", verdict: "right" }, {})).toBeNull();
    expect(signalFor("/api/v1/proposals/accept", { proposal_id: "p", mode: "record_history" }, {})).toBe("history-recorded");
    expect(signalFor("/api/v1/proposals/reject", { proposal_id: "p" }, {})).toBe("decided");
    expect(signalFor("/api/v1/clients/connect", { client: "claude_desktop", memory: "m" }, {})).toBe("connected");
    // a status READ of the same route is not a connection
    expect(signalFor("/api/v1/clients/connect", undefined, {})).toBe(null);
    expect(signalFor("/api/v1/proposals?status=pending", undefined, {})).toBe(null);
  });
});

describe("tour steps", () => {
  it("has seven steps; every beat is on a real screen and calm and brief", () => {
    expect(STEPS.length).toBe(7);
    for (const b of BEATS) {
      expect(SCREENS).toContain(b.screen);
      // calm and brief: at most two sentences
      expect((b.body.match(/[.!?](\s|$)/g) ?? []).length).toBeLessThanOrEqual(2);
    }
  });
  it("maps a beat back to its step", () => {
    expect(stepOf(0).n).toBe(1);
    expect(stepOf(1).n).toBe(2);
    expect(stepOf(2).n).toBe(2);
    expect(stepOf(BEATS.length - 1).n).toBe(7);
  });
  it("completes a beat only on its own signal", () => {
    const ask = BEATS.find((b) => b.id === "ask")!;
    expect(completes(ask, "asked")).toBe(true);
    expect(completes(ask, "doc-added")).toBe(false);
  });
  it("ticks the checklist from signals", () => {
    expect(ticks("doc-added")).toEqual(["doc"]);
    expect(ticks("history-recorded")).toEqual(["decide"]);
    expect(ticks("citation-hovered")).toEqual([]);
    expect(CHECKLIST.length).toBe(5);
    expect(Object.keys(TIPS).sort()).toEqual(["packs", "schema", "sources", "tables", "worlds"]);
  });
});

describe("tutorial persistence + sample", () => {
  it("parses stored progress defensively", () => {
    expect(parsePersisted(null).beat).toBe(null);
    expect(parsePersisted("not json").toured).toBe(false);
    const p = parsePersisted(JSON.stringify({ beat: 3, toured: true, done: { doc: true }, tipsSeen: { schema: true }, samples: ["s", 4] }));
    expect(p.beat).toBe(3);
    expect(p.done.doc).toBe(true);
    expect(p.samples).toEqual(["s"]);
    expect(parsePersisted(JSON.stringify({ beat: 999 })).beat).toBe(null);
  });
  it("names the sample project without colliding", () => {
    expect(sampleName([])).toBe(SAMPLE_BASE);
    expect(sampleName([SAMPLE_BASE])).toBe(`${SAMPLE_BASE}-2`);
    expect(sampleName([SAMPLE_BASE, `${SAMPLE_BASE}-2`])).toBe(`${SAMPLE_BASE}-3`);
    expect(/^[A-Za-z0-9._-]+$/.test(SAMPLE_BASE)).toBe(true);
  });
});
