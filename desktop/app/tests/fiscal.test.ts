// cg27 — the memory's fiscal-year start: the Settings helpers (options, the source line, the FY
// example), the request shapes, the mock engine's contract, and the panel's placement.
//
// DELIBERATE BREAK (applied, saw fail, restored): `fyExample` ignoring `start` (always the calendar
// reading) — "an April start reads FY2026 as Apr 2025 – Mar 2026" failed.
import { beforeEach, describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { setTransport, type Transport } from "../src/lib/transport";
import { fiscalYear } from "../src/lib/api";
import { canReset, disagreement, fyExample, monthName, monthOptions, sourceLine } from "../src/lib/fiscal";
import type { FiscalYearSetting } from "../src/lib/types";

const INF = { start_month: 4, doc_id: "a.pdf", document: "Annual report.pdf", evidence: "fiscal year ending 31 March" };

describe("the fiscal-year helpers", () => {
  it("offers twelve months, January as the calendar year", () => {
    const o = monthOptions();
    expect(o).toHaveLength(12);
    expect(o[0]).toEqual({ value: 1, label: "Calendar year (January)" });
    expect(o[3]).toEqual({ value: 4, label: "April" });
    expect(monthName(7)).toBe("July");
    expect(monthName(null)).toBe("January");
  });

  it("an April start reads FY2026 as Apr 2025 – Mar 2026", () => {
    expect(fyExample(1)).toBe("FY2026 = Jan – Dec 2026");
    expect(fyExample(4)).toBe("FY2026 = Apr 2025 – Mar 2026");
    expect(fyExample(7)).toBe("FY2026 = Jul 2025 – Jun 2026");
    expect(fyExample(10)).toBe("FY2026 = Oct 2025 – Sep 2026");
    expect(fyExample(2)).toBe("FY2026 = Feb 2025 – Jan 2026");
  });

  it("says where the setting came from", () => {
    const inferred: FiscalYearSetting = { start_month: 4, basis: "inferred", inferred: INF };
    expect(sourceLine(inferred)).toBe("Inferred from a document: 'fiscal year ending 31 March' — Annual report.pdf");
    expect(canReset(inferred)).toBe(false);
    const user: FiscalYearSetting = { start_month: 7, basis: "user", inferred: INF, set_by: "joe" };
    expect(sourceLine(user)).toBe("Set by joe. Your documents suggest April ('fiscal year ending 31 March').");
    expect(canReset(user)).toBe(true);
    expect(sourceLine({ start_month: 1, basis: "default" })).toMatch(/calendar years/);
    const split: FiscalYearSetting = { ...inferred, candidates: [{ start_month: 4, documents: 2, doc_ids: [] }, { start_month: 7, documents: 1, doc_ids: [] }] };
    expect(disagreement(split)).toBe("Other documents say July (1 document).");
    expect(disagreement(inferred)).toBe("");
  });
});

describe("the request shapes", () => {
  const calls: Record<string, unknown>[] = [];
  beforeEach(() => {
    calls.length = 0;
    setTransport({ kind: "mock", async invoke<T>(_c: string, a?: Record<string, unknown>) { calls.push(a ?? {}); return {} as T; }, listen() {}, onDragDrop() {} } as unknown as Transport);
  });
  it("GETs the setting and POSTs a month or null", async () => {
    await fiscalYear.get();
    await fiscalYear.set(4);
    await fiscalYear.set(null);
    expect(calls).toEqual([
      { path: "/api/v1/settings/fiscal-year" },
      { path: "/api/v1/settings/fiscal-year", body: { start_month: 4 } },
      { path: "/api/v1/settings/fiscal-year", body: { start_month: null } },
    ]);
  });
});

describe("the mock engine serves the contract", () => {
  it("inferred by default, a person's month wins, null goes back, bad months are refused", async () => {
    (globalThis as unknown as { window?: unknown }).window ??= globalThis;
    const { mockTransport } = await import("../src/mocks/transport");
    const t = mockTransport();
    const call = <T>(path: string, body?: unknown) => t.invoke<T>("cg_call", body === undefined ? { path } : { path, body });
    const got = await call<FiscalYearSetting>("/api/v1/settings/fiscal-year");
    expect(got.basis).toBe("inferred");
    expect(got.inferred?.evidence).toBeTruthy();
    const set = await call<FiscalYearSetting>("/api/v1/settings/fiscal-year", { start_month: 7 });
    expect([set.start_month, set.basis]).toEqual([7, "user"]);
    const back = await call<FiscalYearSetting>("/api/v1/settings/fiscal-year", { start_month: null });
    expect(back.basis).toBe("inferred");
    await expect(call("/api/v1/settings/fiscal-year", { start_month: 13 })).rejects.toBeTruthy();
  }, 15000);
});

describe("the Settings panel", () => {
  const src = (f: string) => readFileSync(join(__dirname, "..", "src", f), "utf8");
  it("sits under Projects and says that FY labels re-date", () => {
    expect(src("screens/Settings.svelte")).toContain("<FiscalYearPanel />");
    const panel = src("components/FiscalYearPanel.svelte");
    expect(panel).toContain("Fiscal year starts in");
    expect(panel).toContain("re-dates");
    expect(panel).toContain("EVENTS.DOCUMENTS_CHANGED");
    expect(panel).not.toContain("innerHTML");
  });
});
