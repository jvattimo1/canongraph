// cg277 — pages: an open page stops saying "Being updated" when the build ends, says "Being prepared" for the
// first build, and shows the facts of one register row together (invented names).
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { factGroups, nextPollMs, POLL_MAX_ATTEMPTS, type SubjectPage } from "../src/lib/pages";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
const source = { document: "Plant Register.xlsx", doc_id: "d1", where: "Systems!A2", quote: "x" };

describe("asking again while a page is updating", () => {
  it("the interval grows from 3 s and is never more than 30 s; the asks are bounded", () => {
    const ms = [0, 1, 2, 3, 4, 5, 6, 7, 20].map(nextPollMs);
    expect(ms[0]).toBe(3000);
    expect(ms.every((m, i) => i === 0 || m >= ms[i - 1])).toBe(true);
    expect(Math.max(...ms)).toBe(30000);
    expect(nextPollMs(-5)).toBe(3000);
    expect(POLL_MAX_ATTEMPTS).toBeGreaterThan(0);
    expect(POLL_MAX_ATTEMPTS).toBeLessThanOrEqual(100);
  });
  const page = src("components/overview/SubjectPage.svelte");
  it("the open page asks again while the reply says updating or preparing, and stops on close", () => {
    expect(page).toMatch(/p\.updating \|\| p\.preparing\) && attempt < POLL_MAX_ATTEMPTS\) timer = pollTimeout\(ask, nextPollMs\(attempt\+\+\)\)/);
    expect(page).toMatch(/return \(\) => \{ alive = false; clearPoll\(timer\); \}/);
    expect(page).toMatch(/data-testid="page-preparing"/);
    expect(page).toMatch(/\{#if page\?\.updating\}/);
    expect(page).not.toMatch(/\{@html/);
  });
  it("the Overview asks for the list again while the pages are being prepared", () => {
    const o = src("screens/Overview.svelte");
    expect(o).toMatch(/l\.preparing && attempt < POLL_MAX_ATTEMPTS/);
    expect(o).toMatch(/clearPoll\(timer\)/);
  });
});

describe("the facts of one register row stay together", () => {
  const f = (id: string, label: string, value: string, row?: string) => ({ id, role: "other", label, value, source, ...(row ? { row } : {}) });
  const base = { id: "system:larch-portal", kind: "system" as const, title: "Larch Portal", names: ["Larch Portal"], documents: [], quotes: [], yours: {} };
  it("a system with one row per environment is shown as one group per row, never a version beside another row's environment", () => {
    const p: SubjectPage = { ...base, rows: [{ id: "r1", where: "Systems!A2" }, { id: "r2", where: "Systems!A3" }],
      facts: [f("a", "Environment", "Production", "r1"), f("b", "Version", "4.2", "r1"), f("c", "Environment", "Staging", "r2"), f("d", "Version", "5.0-beta", "r2")] };
    const g = factGroups(p);
    expect(g.map((x) => x.row?.id)).toEqual(["r1", "r2"]);
    expect(g[0].facts.map((x) => x.value)).toEqual(["Production", "4.2"]);
    expect(g[1].facts.map((x) => x.value)).toEqual(["Staging", "5.0-beta"]);
  });
  it("facts with no row come first and unnamed; a page with one row or none is one group as before", () => {
    const loose = f("z", "Hosting", "cloud");
    const p: SubjectPage = { ...base, rows: [{ id: "r1" }, { id: "r2" }], facts: [f("a", "Version", "1", "r1"), loose, f("c", "Version", "2", "r2")] };
    expect(factGroups(p).map((x) => x.row?.id ?? null)).toEqual([null, "r1", "r2"]);
    expect(factGroups({ ...base, facts: [loose, f("a", "Version", "1", "r1")] })).toHaveLength(1);
    expect(factGroups({ ...base, rows: [{ id: "r1" }], facts: [f("a", "Version", "1", "r1")] })).toHaveLength(1);
    expect(factGroups({ ...base, facts: [] })).toEqual([]);
  });
});
