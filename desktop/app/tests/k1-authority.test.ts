// Graph 2.0 K1 — conflict classes + source authority in the app: the Settings helpers (move, add,
// remove, the lines), the request shapes, the mock engine's contract, the Conflicts screen's
// Auto-resolved tab and "Send to me", and the panel's placement.
//
// DELIBERATE BREAK (applied, saw fail, restored): `move` swapping with index 0 instead of the
// neighbour — "moves one place up or down" failed. The mock's decorate ignoring `reopen` — the
// reopened conflict stayed "resolved" and "Send to me reopens it" failed.
import { beforeEach, describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { setTransport, type Transport } from "../src/lib/transport";
import { sourceAuthority } from "../src/lib/api";
import { add, basisLine, dirty, gapLine, labelOf, move, remove, unranked } from "../src/lib/authority";
import { autoSummary, classLabel, sideDates, type ConflictListing } from "../src/lib/conflicts";
import type { SourceAuthoritySetting } from "../src/lib/types";

const SET: SourceAuthoritySetting = {
  order: ["audited_accounts", "management_accounts", "deck"],
  ranked: [],
  classes: [
    { key: "audited_accounts", label: "Audited accounts / annual report" },
    { key: "management_accounts", label: "Management accounts" },
    { key: "deck", label: "Deck / marketing" },
    { key: "email", label: "Email" },
  ],
  material_gap: 0.05,
  basis: "default",
  kind: "data_room",
};

describe("the source-authority helpers", () => {
  it("moves one place up or down, never past the ends", () => {
    expect(move(SET.order, "deck", -1)).toEqual(["audited_accounts", "deck", "management_accounts"]);
    expect(move(SET.order, "audited_accounts", 1)).toEqual(["management_accounts", "audited_accounts", "deck"]);
    expect(move(SET.order, "audited_accounts", -1)).toBe(SET.order);
    expect(move(SET.order, "deck", 1)).toBe(SET.order);
    expect(move(SET.order, "nope", 1)).toBe(SET.order);
  });
  it("adds once, removes, offers what is unranked", () => {
    expect(add(SET.order, "email")).toEqual([...SET.order, "email"]);
    expect(add(SET.order, "deck")).toBe(SET.order);
    expect(remove(SET.order, "deck")).toEqual(["audited_accounts", "management_accounts"]);
    expect(unranked(SET).map((c) => c.key)).toEqual(["email"]);
    expect(labelOf(SET, "email")).toBe("Email");
    expect(labelOf(SET, "crm_export")).toBe("crm export");
  });
  it("says the material gap, where the order came from, and whether it changed", () => {
    expect(gapLine(0.05)).toBe("Figures more than 5% apart always come to you, whatever their sources.");
    expect(gapLine(0.125)).toContain("12.5%");
    expect(basisLine(SET)).toBe("The default for a data room.");
    expect(basisLine({ ...SET, basis: "user", set_by: "joe" })).toBe("Set by joe.");
    expect(basisLine({ ...SET, kind: "deal_flow" })).toBe("The default for project flow.");
    expect(dirty(SET, SET.order, 0.05)).toBe(false);
    expect(dirty(SET, move(SET.order, "deck", -1), 0.05)).toBe(true);
    expect(dirty(SET, SET.order, 0.1)).toBe(true);
  });
});

describe("the conflict-class helpers", () => {
  it("labels classes and summarises the auto-resolved ones", () => {
    expect(classLabel("authority")).toBe("Resolved by authority");
    expect(classLabel("different_period")).toBe("Different period");
    expect(classLabel(undefined)).toBe("Genuine contradiction");
    expect(classLabel("brand_new")).toBe("brand new");
    const l = { by_class: { genuine: 3, different_period: 212, authority: 5, superseded: 0 } } as Pick<ConflictListing, "by_class">;
    expect(autoSummary(l)).toBe("212 different period · 5 resolved by authority");
    expect(autoSummary(null)).toBe("");
    expect(sideDates({ period: "FY26-Q2", as_of: "8 Oct 2025" })).toBe("for FY26-Q2 · as of 8 Oct 2025");
    expect(sideDates({ period: null, as_of: "May 2026" })).toBe("as of May 2026");
  });
});

describe("the request shapes", () => {
  const calls: Record<string, unknown>[] = [];
  beforeEach(() => {
    calls.length = 0;
    setTransport({ kind: "mock", async invoke<T>(_c: string, a?: Record<string, unknown>) { calls.push(a ?? {}); return {} as T; }, listen() {}, onDragDrop() {} } as unknown as Transport);
  });
  it("GETs the setting, POSTs an order + gap, or a reset", async () => {
    await sourceAuthority.get();
    await sourceAuthority.set(["deck", "email"], 0.1);
    await sourceAuthority.reset();
    expect(calls).toEqual([
      { path: "/api/v1/settings/source-authority" },
      { path: "/api/v1/settings/source-authority", body: { order: ["deck", "email"], material_gap: 0.1 } },
      { path: "/api/v1/settings/source-authority", body: { reset: true } },
    ]);
  });
});

describe("the mock engine serves the contract", () => {
  it("authority: default, a person's order wins, bad orders are refused, reset goes back", async () => {
    (globalThis as unknown as { window?: unknown }).window ??= globalThis;
    const { mockTransport } = await import("../src/mocks/transport");
    const t = mockTransport();
    const call = <T>(path: string, body?: unknown) => t.invoke<T>("cg_call", body === undefined ? { path } : { path, body });
    const got = await call<SourceAuthoritySetting>("/api/v1/settings/source-authority");
    expect([got.basis, got.order[0]]).toEqual(["default", "audited_accounts"]);
    const set = await call<SourceAuthoritySetting>("/api/v1/settings/source-authority", { order: ["deck"], material_gap: 0.2 });
    expect([set.basis, set.order, set.material_gap]).toEqual(["user", ["deck"], 0.2]);
    await expect(call("/api/v1/settings/source-authority", { order: ["deck", "deck"] })).rejects.toBeTruthy();
    const back = await call<SourceAuthoritySetting>("/api/v1/settings/source-authority", { reset: true });
    expect(back.basis).toBe("default");
  }, 15000);

  it("auto-resolved conflicts are listed apart, and Send to me reopens one", async () => {
    (globalThis as unknown as { window?: unknown }).window ??= globalThis;
    const { mockTransport } = await import("../src/mocks/transport");
    const t = mockTransport();
    const call = <T>(path: string, body?: unknown) => t.invoke<T>("cg_call", body === undefined ? { path } : { path, body });
    const open = await call<ConflictListing>("/api/v1/conflicts?limit=50");
    const ids = (l: ConflictListing) => l.groups.flatMap((g) => g.conflicts.map((c) => c.id));
    expect(ids(open)).not.toContain("cf:mock-nw-revenue-authority");
    expect(open.auto).toBe(1);
    const auto = await call<ConflictListing>("/api/v1/conflicts?status=auto&limit=50");
    expect(ids(auto)).toEqual(["cf:mock-nw-revenue-authority"]);
    await expect(call("/api/v1/conflicts/resolve", { id: "cf:mock-nw-founded", resolution: "reopen" })).rejects.toBeTruthy();
    await call("/api/v1/conflicts/resolve", { id: "cf:mock-nw-revenue-authority", resolution: "reopen" });
    expect(ids(await call<ConflictListing>("/api/v1/conflicts?limit=50"))).toContain("cf:mock-nw-revenue-authority");
    await call("/api/v1/conflicts/undo", { id: "cf:mock-nw-revenue-authority" });
    expect((await call<ConflictListing>("/api/v1/conflicts?limit=50")).auto).toBe(1);
  }, 15000);
});

describe("the screens", () => {
  const src = (f: string) => readFileSync(join(__dirname, "..", "src", f), "utf8");
  it("the Settings panel sits under Projects, beside the fiscal year", () => {
    expect(src("screens/Settings.svelte")).toContain("<SourceAuthorityPanel />");
    const panel = src("components/SourceAuthorityPanel.svelte");
    expect(panel).toContain("Source authority");
    expect(panel).toContain("EVENTS.DOCUMENTS_CHANGED");
    expect(panel).not.toContain("innerHTML");
  });
  it("Conflicts keeps the auto-resolved list behind one quiet 'explained differences' line, with the reason and a way back", () => {
    const s = src("screens/Conflicts.svelte");
    expect(s).toContain('data-testid="explained-toggle"');
    expect(s).toContain("classLabel(c.klass)");
    expect(s).toContain("C.reopen(c)");
    expect(s).not.toContain("innerHTML");
  });
});
