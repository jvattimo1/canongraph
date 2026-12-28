// Graph 2.0 E2 — the upgrade offer on Home.
import { describe, expect, it } from "vitest";
import { backfillBusy, backfillText, g2Busy, g2ProgressText, previewText, recentlyUpgraded, showUndoRow, undoWarning, type Graph2Status } from "../src/lib/graph2";

const base: Graph2Status = {
  offer: true, state: "offered", reason: "", documents: 315, data_room_documents: 103,
  migrated: false, can_undo: false, run: null,
};

describe("the Graph 2.0 upgrade", () => {
  it("is idle when offered and nothing runs", () => {
    expect(g2Busy(base)).toBe(false);
    expect(backfillBusy(base)).toBe(false);
    expect(g2ProgressText(base)).toBe("");
  });

  it("says what it is doing, step by step", () => {
    expect(g2ProgressText({ ...base, task_pending: true })).toBe("Starting the upgrade…");
    expect(g2ProgressText({ ...base, task_pending: true, run: { run_id: "r", state: "backing_up" } })).toMatch(/copy/);
    expect(g2ProgressText({ ...base, task_pending: true, run: { run_id: "r", state: "switching" } })).toMatch(/schema/);
    const m: Graph2Status = { ...base, offer: false, state: "migrated", migrated: true, can_undo: true,
      run: { run_id: "r", state: "done" }, backfill: { state: "findings", documents: 86, done: 12 } };
    expect(g2Busy(m)).toBe(false);
    expect(backfillBusy(m)).toBe(true);
    expect(g2ProgressText(m)).toBe("Reading the tables this project already holds — 12/86 documents");
    expect(backfillBusy({ ...m, backfill: { state: "done", documents: 86, done: 86 } })).toBe(false);
    expect(backfillBusy({ ...m, backfill: null, backfill_pending: true })).toBe(true);
    expect(backfillText(null)).toMatch(/tables/);
  });

  it("keeps the undo line only for a few days after a finished upgrade", () => {
    const now = Date.parse("2026-10-18T12:00:00Z");
    const m: Graph2Status = { ...base, offer: false, migrated: true, can_undo: true,
      run: { run_id: "r", state: "done", finished_at: "2026-10-17T12:00:00Z" } };
    expect(recentlyUpgraded(m, now)).toBe(true);
    expect(recentlyUpgraded(m, now + 5 * 86400_000)).toBe(false);
    expect(recentlyUpgraded({ ...m, run: { ...m.run!, undone: true } }, now)).toBe(false);
    expect(recentlyUpgraded({ ...m, migrated: false }, now)).toBe(false);
  });

  it("shows the Undo row only while an upgrade needs attention", () => {
    const m: Graph2Status = { ...base, offer: false, state: "migrated", migrated: true, can_undo: true, run: null };
    expect(showUndoRow(m)).toBe(false);                                       // no run record: nothing to say
    for (const state of ["failed", "interrupted", "switching", "backfilling"]) {
      expect(showUndoRow({ ...m, run: { run_id: "r", state, backup: "/b" } })).toBe(true);
    }
    // a finished upgrade says nothing on Home: "This memory is on Graph 2.0" is gone
    expect(showUndoRow({ ...m, run: { run_id: "r", state: "done", finished_at: "2026-01-01T00:00:00Z" } })).toBe(false);
    expect(showUndoRow({ ...m, run: { run_id: "r", state: "done", undone: true } })).toBe(false);
    expect(showUndoRow({ ...m, migrated: false })).toBe(false);
    expect(showUndoRow(null)).toBe(false);
  });

  it("warns, with a count, about decisions that Undo would remove", () => {
    expect(undoWarning({ ...base, decisions_at_risk: 0 })).toBe("");
    expect(undoWarning(null)).toBe("");
    expect(undoWarning({ ...base, decisions_at_risk: 1 })).toMatch(/1 decision you made/);
    expect(undoWarning({ ...base, decisions_at_risk: 5 })).toMatch(/5 decisions you made/);
  });

  it("describes the preview", () => {
    expect(previewText(null)).toBe("");
    const t = previewText({ ...base, retire: [], kept_as_mentions: 2676, add_types: [], add_relationships: [], documents_with_tables: 86 });
    expect(t).toMatch(/86 documents' tables/);
    expect(t).toMatch(/2,676 names/);
  });
});
