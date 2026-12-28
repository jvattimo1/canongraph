import { describe, expect, it } from "vitest";
import { eventsFor, nextDelay } from "../src/lib/stores/changes.svelte";
import { EVENTS } from "../src/lib/bus";
import { segmentsFromSpans } from "../src/lib/citations";
import { outcomeOf } from "../src/lib/stores/importer.svelte";
import { opTitle, toKey, validKey } from "../src/lib/stores/schema.svelte";

const none = { changed: true, full_refresh: false, kinds: {}, entity_ids: [], relationships: [], doc_ids: [], proposal_ids: [] };

describe("/changes → bus events", () => {
  it("publishes only what changed", () => {
    expect(eventsFor({ ...none, changed: false })).toEqual([]);
    expect(eventsFor({ ...none, kinds: { proposal_created: 3 }, proposal_ids: ["p"] })).toEqual([EVENTS.PROPOSALS_CHANGED]);
    expect(eventsFor({ ...none, kinds: { entity: 1 }, entity_ids: ["e"] })).toEqual([EVENTS.GRAPH_CHANGED]);
    expect(eventsFor({ ...none, kinds: { type_described: 1 } })).toEqual([EVENTS.SCHEMA_CHANGED]);
    expect(eventsFor({ ...none, kinds: { document: 1 }, doc_ids: ["d"] })).toEqual([EVENTS.DOCUMENTS_CHANGED]);
  });
  it("a full refresh invalidates everything", () => {
    expect(eventsFor({ ...none, full_refresh: true })).toHaveLength(4);
  });
  it("backs off while idle", () => {
    expect(nextDelay(0)).toBe(2000);
    expect(nextDelay(6)).toBe(5000);
    expect(nextDelay(30)).toBe(15000);
  });
});

describe("engine-side highlights", () => {
  it("merges overlapping spans and clips to the text", () => {
    const segs = segmentsFromSpans("Harbor Analytics CFO", [{ start: 0, end: 6 }, { start: 3, end: 16 }, { start: 17, end: 99 }]);
    expect(segs.filter((s) => s.hit).map((s) => s.text)).toEqual(["Harbor Analytics", "CFO"]);
  });
});

describe("background extraction in the tray", () => {
  const base = { status: "done" as const, error: null, result: { extracted: true, chunks_indexed: 4, extraction: { status: "queued" } } };
  it("shows extracting until the job finishes, then findings", () => {
    expect(outcomeOf(base)).toMatchObject({ kind: "extracting", state: "queued" });
    expect(outcomeOf({ ...base, extraction: { state: "running", reason: null } })).toMatchObject({ kind: "extracting", state: "running" });
    expect(outcomeOf({ ...base, extraction: { state: "done", reason: null, proposals: 17, auto_accepted: 13 } })).toEqual({ kind: "indexed", chunks: 4, findings: 17, autoAccepted: 13 });
    expect(outcomeOf({ ...base, extraction: { state: "skipped", reason: "no model" } })).toMatchObject({ kind: "skipped", reason: "no model" });
  });
});

describe("schema helpers", () => {
  it("normalises keys and titles ops", () => {
    expect(toKey("Work Stream!")).toBe("work_stream");
    expect(validKey("work_stream")).toBe(true);
    expect(validKey("9x")).toBe(false);
    expect(opTitle("retarget_relationship", { key: "owns", from_type: "person", to_type: "risk" })).toBe("Retarget owns → (person → risk)");
  });
});
