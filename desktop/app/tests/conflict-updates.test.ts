// CG 2.7 — "Updated": the newer-source rule's items (verdict change_over_time, basis newer_source,
// `current` side, `update`) listed apart from conflicts, with one-click "Keep older" (pick the OLDER
// side = 1 - current) and Undo; the count badge; the consistency wording read as "updated".
//
// Deliberate-break checks actually performed (apply the break, run `npx vitest run
// tests/conflict-updates.test.ts`, see the named test fail, revert):
//   1. keepOlderRequest: sent `pick: c.current` (the newer side)
//        → "Keep older picks the older side …" failed.
//   2. mocks/conflicts listing: dropped `!keptOlder(c)` from the open-updates filter
//        → "the mock engine's updates listing …" failed.
import { beforeEach, describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { setTransport, type Transport } from "../src/lib/transport";
import { conflictsPath, keepOlderRequest, keptOlder, olderIndex, updatedWording, updateLine, updateSentence, type Conflict, type ConflictListing } from "../src/lib/conflicts";
import { conflictsStore, updateRows } from "../src/lib/stores/conflicts.svelte";
import * as CF from "../src/mocks/conflicts";
import { feedItem } from "../src/lib/autopilot";

const calls: Record<string, unknown>[] = [];
let reply: (args?: Record<string, unknown>) => unknown = () => ({});
beforeEach(() => {
  calls.length = 0;
  reply = () => ({});
  setTransport({
    kind: "mock",
    async invoke<T>(_c: string, a?: Record<string, unknown>) {
      calls.push(a ?? {});
      return reply(a) as T;
    },
    listen() {},
    onDragDrop() {},
  } as Transport);
});

const side = (value: string, date: string, doc: string) => ({ claim_id: doc + value, value, doc_id: doc, document: doc, document_date_display: date });
const upd = (over: Partial<Conflict> = {}): Conflict => ({
  id: "cf:u1",
  detector: "property",
  entity_id: "e_nw",
  entity: "Northwind Mobility",
  aspect: "headcount",
  verdict: "change_over_time",
  basis: "newer_source",
  current: 1,
  reason: "",
  materiality: 0.4,
  status: "open",
  sides: [side("410", "Mar 2026", "old.pdf"), side("620", "May 2026", "new.pdf")],
  update: {
    from: { value: "410", date: "Mar 2026", doc_id: "old.pdf", document: "old.pdf" },
    to: { value: "620", date: "May 2026", doc_id: "new.pdf", document: "new.pdf" },
    sentence: "updated from 410 (Mar 2026) to 620 (May 2026)",
  },
  ...over,
});
const listing = (cs: Conflict[], updates = cs.length): ConflictListing => ({
  groups: cs.length ? [{ entity_id: "e_nw", entity: "Northwind Mobility", conflicts: cs, max_materiality: 0.4 }] : [],
  count: cs.length,
  total: cs.length,
  by_verdict: {},
  updates,
});

describe("updates — the contract", () => {
  it("asks for the updates listing with status=updates", () => {
    expect(conflictsPath({ status: "updates", limit: 300 })).toBe("/api/v1/conflicts?status=updates&limit=300");
  });

  it("Keep older picks the older side (1 - current), whichever side won", () => {
    expect(keepOlderRequest(upd())).toEqual({ id: "cf:u1", resolution: "pick", pick: 0 });
    expect(keepOlderRequest(upd({ current: 0 }))).toEqual({ id: "cf:u1", resolution: "pick", pick: 1 });
    expect(olderIndex({ current: 1 })).toBe(0);
  });

  it("reads 'kept older' only from a pick of the older side", () => {
    expect(keptOlder(upd())).toBe(false);
    expect(keptOlder(upd({ status: "resolved", resolution: { resolution: "pick", pick: 0 } }))).toBe(true);
    expect(keptOlder(upd({ status: "resolved", resolution: { resolution: "pick", pick: 1 } }))).toBe(false);
    expect(keptOlder(upd({ status: "resolved", resolution: { resolution: "history" } }))).toBe(false);
  });

  it("says '<entity> · <aspect>: updated from X (date) to Y (date)', from the engine's sentence or the sides", () => {
    expect(updateLine(upd())).toBe("Northwind Mobility · headcount: updated from 410 (Mar 2026) to 620 (May 2026)");
    expect(updateSentence(upd({ update: null }))).toBe("updated from 410 (Mar 2026) to 620 (May 2026)");
    expect(updateSentence(upd({ update: null, current: 0 }))).toBe("updated from 620 (May 2026) to 410 (Mar 2026)");
  });
});

describe("updates — the store", () => {
  it("loads the updates listing, keeps older, and undoes it, with the engine's bodies", async () => {
    const S = conflictsStore;
    reply = (a) => (String(a?.path ?? "").startsWith("/api/v1/conflicts?") ? listing([upd()]) : {});
    await S.loadUpdates();
    expect(calls[0]).toEqual({ path: "/api/v1/conflicts?status=updates&limit=300" });
    expect(S.updateRows.map((c) => c.id)).toEqual(["cf:u1"]);
    expect(S.updatesCount).toBeGreaterThanOrEqual(1);

    calls.length = 0;
    // after Keep older the engine's listing (open = not reverted) no longer returns it
    reply = (a) => (String(a?.path ?? "").startsWith("/api/v1/conflicts?") ? listing([], 0) : {});
    await S.keepOlder(upd());
    expect(calls[0]).toEqual({ path: "/api/v1/conflicts/resolve", body: { id: "cf:u1", resolution: "pick", pick: 0 } });
    // …but the row stays in place, marked "Kept older", so Undo is one click away
    const row = S.updateRows.find((c) => c.id === "cf:u1")!;
    expect(keptOlder(row)).toBe(true);

    calls.length = 0;
    await S.undoKeep(row);
    expect(calls[0]).toEqual({ path: "/api/v1/conflicts/undo", body: { id: "cf:u1" } });
    expect(S.kept.length).toBe(0);
  });

  it("merges the session's kept items into the listing's rows", () => {
    const kept = upd({ status: "resolved", resolution: { resolution: "pick", pick: 0 } });
    const other = upd({ id: "cf:u2", aspect: "cities" });
    expect(updateRows(listing([other]), [kept]).map((c) => [c.id, keptOlder(c)])).toEqual([["cf:u1", true], ["cf:u2", false]]);
    // a listing that still returns the kept item (stale, open) shows the kept copy in place
    expect(updateRows(listing([upd(), other]), [kept]).map((c) => [c.id, keptOlder(c)])).toEqual([["cf:u1", true], ["cf:u2", false]]);
  });
});

describe("updates — the mock engine", () => {
  it("the mock engine's updates listing holds open updates only, and every listing carries the count", () => {
    const live = new Set(["e_org_6d3f0c1bd6", "e_per_7f66e6f648"]);
    const u = CF.listing(new URLSearchParams("status=updates"), live);
    const ids = u.groups.flatMap((g) => g.conflicts.map((c) => c.id));
    expect(ids).toContain("cf:mock-nw-staff-newer");
    expect(ids).toContain("cf:mock-nw-cities-newer");
    expect(u.groups.flatMap((g) => g.conflicts).every((c) => c.basis === "newer_source" && c.update?.sentence)).toBe(true);
    expect(CF.listing(new URLSearchParams(), live).updates).toBe(u.count);

    CF.resolve({ id: "cf:mock-nw-cities-newer", resolution: "pick", pick: 0 });
    const after = CF.listing(new URLSearchParams("status=updates"), live);
    expect(after.groups.flatMap((g) => g.conflicts.map((c) => c.id))).not.toContain("cf:mock-nw-cities-newer");
    expect(after.updates).toBe(u.count - 1);
    CF.undo({ id: "cf:mock-nw-cities-newer" });
    expect(CF.listing(new URLSearchParams("status=updates"), live).count).toBe(u.count);
  });
});

describe("updates — the screen and the wording", () => {
  const src = (f: string) => readFileSync(join(__dirname, "..", "src", f), "utf8");

  it("Conflicts stays the default view; Updated is a calm tab with a count badge and Keep older / Undo", () => {
    expect(conflictsStore.tab === "conflicts" || conflictsStore.tab === "updates").toBe(true);
    const s = src("screens/Conflicts.svelte");
    expect(src("lib/stores/conflicts.svelte.ts")).toMatch(/tab = \$state<"conflicts" \| "updates">\("conflicts"\)/);
    expect(s).toMatch(/Updated\{#if C\.updatesCount\}<span class="n mono num" data-testid="updates-count">/);
    expect(s).toMatch(/onclick=\{\(\) => C\.keepOlder\(c\)\}>Keep older<\/button>/);
    expect(s).toMatch(/<span class="u-kept">Kept older<\/span>/);
    expect(s).toMatch(/onclick=\{\(\) => C\.undoKeep\(c\)\}/);
    // not styled as a blocking conflict: no danger border on the update rows
    expect(s).not.toMatch(/\.upd[^{]*\{[^}]*danger/);
  });

  it("reads 'changes over time' as 'updated' in a document's consistency report", () => {
    expect(updatedWording("This document disagrees with 2 things you know · 3 changes over time")).toBe("This document disagrees with 2 things you know · 3 updated");
    expect(updatedWording("1 change over time")).toBe("1 updated");
    // a 2.7 engine's own wording is left alone (its "changes over time" are dated histories)
    expect(updatedWording("disagrees with 1 thing you know · 2 updated · 1 change over time"))
      .toBe("disagrees with 1 thing you know · 2 updated · 1 change over time");
    const f = feedItem({ group_id: "g1", kind: "consistency", title: "Board deck disagrees with 1 thing you know · 2 changes over time", at: "2026-09-01T10:00:00Z", counts: { doc_id: "deck.pdf" } } as never);
    expect(f.title + " " + f.parts.join(" ")).toMatch(/2 updated/);
    expect(f.title + " " + f.parts.join(" ")).not.toMatch(/over time/);
  });
});
