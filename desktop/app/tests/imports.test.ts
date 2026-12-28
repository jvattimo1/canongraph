// cg29 — the engine-side import queue as the tray reads it. `fromEngineItem` maps an engine row to
// the shapes `outcomeOf` already understands; these pin every state, so the tray says what the
// engine says (and never softer: a failed file is "not added" with the engine's own reason).
//
// Deliberate break (applied, failed, reverted): mapping "extracting" to the job's own state
// instead of "running" — the extracting row read "waiting to extract".
import { describe, expect, it } from "vitest";
import { fromEngineItem, outcomeOf, outcomeText, stageText } from "../src/lib/stores/importer.svelte";
import type { EngineImportItem } from "../src/lib/types";

const base: EngineImportItem = { id: 1, path: "/x/a.pdf", name: "a.pdf", state: "queued", doc_id: null, reason: null };

function row(x: Partial<EngineImportItem>) {
  const got = fromEngineItem({ ...base, ...x });
  return { ...got, id: "r", path: base.path, name: "a.pdf", startedAt: null, finishedAt: null };
}

describe("engine import rows -> tray outcomes", () => {
  it("queued and reading stay in flight", () => {
    expect(outcomeOf(row({ state: "queued" })).kind).toBe("queued");
    expect(outcomeOf(row({ state: "reading" })).kind).toBe("reading");
  });

  it("searchable with extraction waiting, then extracting", () => {
    const waiting = row({ state: "searchable", doc_id: "a.pdf", chunks: 12, extraction: { state: "queued", reason: null } });
    expect(outcomeOf(waiting)).toEqual({ kind: "extracting", chunks: 12, state: "queued" });
    expect(outcomeText(outcomeOf(waiting))).toContain("waiting to extract");
    const running = row({ state: "extracting", doc_id: "a.pdf", chunks: 12, extraction: { state: "queued", reason: null } });
    expect(outcomeOf(running)).toEqual({ kind: "extracting", chunks: 12, state: "running" });
  });

  it("done carries the findings", () => {
    const o = outcomeOf(row({ state: "done", doc_id: "a.pdf", chunks: 3, extraction: { state: "done", reason: null, proposals: 7, auto_accepted: 2 } }));
    expect(o).toEqual({ kind: "indexed", chunks: 3, findings: 7, autoAccepted: 2 });
  });

  it("a skipped extraction says why", () => {
    const o = outcomeOf(row({ state: "done", doc_id: "a.pdf", extraction: { state: "skipped", reason: "the extraction model is not installed" } }));
    expect(o).toEqual({ kind: "skipped", chunks: null, reason: "the extraction model is not installed" });
  });

  it("extraction off: indexed, nothing pending", () => {
    expect(outcomeOf(row({ state: "done", doc_id: "a.pdf", extraction: { state: "off", reason: null } })).kind).toBe("indexed");
  });

  it("unchanged and failed", () => {
    expect(outcomeOf(row({ state: "unchanged", doc_id: "a.pdf" })).kind).toBe("unchanged");
    const f = outcomeOf(row({ state: "failed", reason: "the file is no longer there (moved or deleted?)" }));
    expect(f).toEqual({ kind: "not-added", reason: "the file is no longer there (moved or deleted?)" });
  });
});

describe("stage text", () => {
  it("shows both stages", () => {
    expect(stageText({ searchable: { done: 40, total: 42 }, extracted: { done: 12, total: 40 } })).toBe("Searchable 40/42 · extracted 12/40");
    expect(stageText(null)).toBeNull();
  });
});
