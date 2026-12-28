// cg318 — "Wrong" on a row, the reason picker, "Rows you removed" and the marks a row carries (invented names).
// The pieces are rendered on the server side of Svelte; the store is driven against the mock engine.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render } from "svelte/server";

const calls: { path: string; body: unknown }[] = [];
let handler: (path: string, body: unknown) => unknown = () => ({});
vi.mock("../src/lib/api", () => ({
  call: (path: string, body?: unknown) => {
    calls.push({ path, body });
    try {
      return Promise.resolve(handler(path, body));
    } catch (e) {
      return Promise.reject(e);
    }
  },
}));

import * as MOCK from "../src/mocks/overview";
import { attentionItems, customersTable, oneSourceLine, previewLines, removedFor, wrongChoices, WRONG_KIND, type RemovedRow, type RowTable, type RowWrong } from "../src/lib/overview";
import { OverviewStore } from "../src/lib/stores/overview.svelte";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
const TABLES = Object.keys(WRONG_KIND) as RowTable[];

describe("the one question", () => {
  it("has the six fixed choices, worded for the table", () => {
    for (const t of TABLES) {
      const c = wrongChoices(t);
      expect(c.map((x) => x.id)).toEqual(["other_company", "misheard", "out_of_date", "not_kind", "duplicate", "other"]);
      expect(c[0].label).toBe("Not about this company");
      expect(c[1].label).toBe("Misheard or misspelled");
      expect(c[2].label).toBe("Out of date");
      expect(c[4].label).toBe("Duplicate of another row");
      expect(c[5].label).toBe("Something else");
    }
    expect(wrongChoices("products")[3].label).toBe("Not a product");
    expect(wrongChoices("customers")[3].label).toBe("Not a customer");
    expect(wrongChoices("systems")[3].label).toBe("Not a system");
    expect(wrongChoices("vendors")[3].label).toBe("Not a vendor");
  });
  it("says what a choice would also do before it is applied", () => {
    expect(previewLines(null)).toEqual([]);
    expect(previewLines({ removes: [], earlier: [] })).toEqual([]);
    const l = previewLines({
      removes: [{ table: "systems", kind: "system", name: "Alder Mutual", how: "about Alder Mutual Inc" }, { table: "vendors", kind: "vendor", name: "Alder Mutual", how: "about Alder Mutual Inc" }],
      earlier: ["Beech Foods"],
    });
    expect(l[0]).toBe("This also removes 2 more rows: Alder Mutual (system, about Alder Mutual Inc); Alder Mutual (vendor, about Alder Mutual Inc).");
    expect(l[1]).toBe("This also marks 1 row as from an earlier version: Beech Foods.");
  });
});

const row = (over: Partial<RemovedRow> = {}): RemovedRow => ({ rid: "w1", table: "customers", kind: "customer", name: "Orchid Water", reason: "not_kind", reason_label: "Not a customer", also: [], earlier: 0, ...over });

describe("rows you removed", () => {
  it("lists a row with its reason, what else went with it, and an Undo", async () => {
    const { default: R } = await import("../src/components/overview/RemovedRows.svelte");
    const html = render(R, { props: { rows: [row({ reason: "other_company", reason_label: "Not about this company", also: [{ table: "vendors", kind: "vendor", name: "Alder Steel", how: "about Orchid Water" }], earlier: 2 })], onundo: () => {} } }).body;
    expect(html).toContain("Rows you removed");
    expect(html).toContain("Orchid Water");
    expect(html).toContain("Not about this company");
    expect(html).toContain("Also removed: Alder Steel (about Orchid Water).");
    expect(html).toContain("2 rows marked from an earlier version");
    expect(html).toContain('data-testid="removed-undo"');
  });
  it("draws nothing when nothing was removed, and a tab shows its own tables' rows", async () => {
    const { default: R } = await import("../src/components/overview/RemovedRows.svelte");
    expect(render(R, { props: { rows: [], onundo: () => {} } }).body).not.toContain("Rows you removed");
    const all = [row(), row({ rid: "w2", table: "systems" }), row({ rid: "w3", table: "products" })];
    expect(removedFor(all, "customers").map((r) => r.rid)).toEqual(["w1", "w3"]);
    expect(removedFor(all, "technology").map((r) => r.rid)).toEqual(["w2"]);
    expect(removedFor(undefined, "glance")).toEqual([]);
  });
});

const wrong = (marks: RowWrong["marks"] = {}, editing = false): RowWrong => ({ table: "customers", editing, marks, onpreview: async () => null, onconfirm: async () => true });
const model = customersTable([{ id: "f_1", name: "Orchid Water", what: null, basis: null, share: null, source: { document: "memo.docx", doc_id: "memo.docx", where: null, quote: "", char_start: null, char_end: null } }] as never);

describe("the control on a row and the marks", () => {
  it("gives each row a quiet Wrong control, always shown in edit mode, closed until used", async () => {
    const { default: T } = await import("../src/components/overview/DataTable.svelte");
    const html = render(T, { props: { model, wrong: wrong() } }).body;
    expect(html).toContain('data-testid="wrong-open"');
    expect(html).toContain('aria-label="Wrong: Orchid Water"');
    expect(html).not.toContain('data-testid="wrong-picker"');
    expect(render(T, { props: { model, wrong: wrong({}, true) } }).body).toMatch(/class="wr svelte-\w+ on"/);
    expect(html).not.toMatch(/class="wr svelte-\w+ on"/);
    expect(render(T, { props: { model } }).body).not.toContain("wrong-open");
  });
  it("marks a row from an earlier version and a row resting on one source, in words", async () => {
    const { default: T } = await import("../src/components/overview/DataTable.svelte");
    const html = render(T, { props: { model, wrong: wrong({ f_1: { earlier: "from an earlier version", one_source: { document: "call 4.txt" } } }) } }).body;
    expect(html).toContain("from an earlier version");
    expect(html).toContain("From one source: call 4.txt");
    expect(oneSourceLine(3)).toBe("3 rows rest on one source");
    expect(oneSourceLine(1)).toBe("1 row rests on one source");
    expect(oneSourceLine(0)).toBeNull();
  });
  it("takes user data only as text and never as HTML", () => {
    for (const f of ["components/overview/WrongRow.svelte", "components/overview/RemovedRows.svelte", "components/overview/DataTable.svelte"]) {
      expect(src(f)).not.toMatch(/\{@html|innerHTML/);
    }
  });
});

describe("store", () => {
  let s: OverviewStore;
  const ctx = { empty: false, fail: (st: number, b: Record<string, unknown>): never => { throw new Error(`${st}: ${JSON.stringify(b)}`); } };
  beforeEach(() => {
    calls.length = 0;
    handler = (p, body) => MOCK.route(p, body as Record<string, unknown>, ctx);
    s = new OverviewStore();
  });
  it("asks what a reason would do before writing, writes with one more call, and undoes by the rule", async () => {
    await s.load();
    const pv = await s.wrongPreview("customers", "f_1", "other_company");
    expect(pv).toEqual({ removes: [], earlier: [] });
    expect(calls.find((c) => c.path === "/api/v1/overview/wrong")!.body).toEqual({ table: "customers", row_id: "f_1", reason: "other_company", preview: true });
    calls.length = 0;
    expect(await s.markWrong("customers", "f_1", "other", "not ours")).toBe(true);
    expect(calls.find((c) => c.path === "/api/v1/overview/wrong")!.body).toEqual({ table: "customers", row_id: "f_1", reason: "other", note: "not ours" });
    await s.undoWrong("w1");
    expect(calls.find((c) => c.path === "/api/v1/overview/wrong/undo")!.body).toEqual({ rid: "w1" });
  });
  it("cg319: the confirmation carries the preview the person was shown, so the engine can refuse a changed one", async () => {
    await s.load();
    const seen = { removes: [{ table: "vendors" as const, kind: "vendor", name: "Alder Steel", how: "about Alder Steel" }], earlier: [] };
    calls.length = 0;
    await s.markWrong("vendors", "f_1", "other_company", undefined, seen);
    expect((calls.find((c) => c.path === "/api/v1/overview/wrong")!.body as { expect: unknown }).expect).toEqual(seen);
  });
  it("cg319: Remove this row stays disabled until the effects are shown, and an old answer never shows under a new pick", () => {
    const w = src("components/overview/WrongRow.svelte");
    expect(w).toMatch(/const ready = \$derived\(!!reason && !!preview && !needsNote && !busy\)/);
    expect(w).toMatch(/disabled=\{!ready\}/);
    expect(w).toMatch(/if \(n === asked && reason === r\) preview = p;/);
  });
});

describe("part B: rows resting on one source", () => {
  const withMarks = { f_1: { one_source: { document: "call 4.txt" } } };
  const two = customersTable([
    { id: "f_1", name: "Cedar Retail", what: null, basis: null, share: null, source: { document: "call 4.txt", doc_id: "c4", where: null, quote: "", char_start: null, char_end: null } },
    { id: "f_2", name: "Orchid Water", what: null, basis: null, share: null, source: { document: "memo.docx", doc_id: "memo.docx", where: null, quote: "", char_start: null, char_end: null } },
  ] as never);
  it("shows the mark in words on the row and keeps the row", async () => {
    const { default: T } = await import("../src/components/overview/DataTable.svelte");
    const html = render(T, { props: { model: two, wrong: { ...wrong(withMarks), only: false } } }).body;
    expect(html).toContain("Cedar Retail");
    expect(html).toContain("Orchid Water");
    expect(html).toContain("From one source: call 4.txt");
    expect(html.match(/From one source/g)).toHaveLength(1);
  });
  it("the header line filters the tables to those rows, and says so where none is left", async () => {
    const { default: T } = await import("../src/components/overview/DataTable.svelte");
    const only = render(T, { props: { model: two, wrong: { ...wrong(withMarks), only: true } } }).body;
    expect(only).toContain("Cedar Retail");
    expect(only).not.toContain("Orchid Water");
    const none = render(T, { props: { model: two, wrong: { ...wrong({}), only: true } } }).body;
    expect(none).toContain("No row here rests on one source.");
  });
  it("the store toggles the filter and the page offers it only when rows exist", () => {
    const s = new OverviewStore();
    expect(s.oneSourceOnly).toBe(false);
    s.toggleOneSource();
    expect(s.oneSourceOnly).toBe(true);
    s.toggleOneSource();
    expect(s.oneSourceOnly).toBe(false);
    const page = src("screens/Overview.svelte");
    // cg380: the line now stands in the page's one "Needs attention" list
    expect(src("lib/overview.ts")).toMatch(/oneSourceLine\(o\.one_source_count \?\? 0\)/);
    expect(attentionItems({ one_source_count: 0, tiles: [] } as never).some((x) => x.kind === "one_source")).toBe(false);
    expect(attentionItems({ one_source_count: 2, tiles: [] } as never)[0]).toMatchObject({ kind: "one_source", text: "2 rows rest on one source" });
    expect(page).toMatch(/<NeedsAttention .*toggleOneSource/);
    expect(page).toMatch(/only: S\.oneSourceOnly/);
  });
});

describe("cg319 review", () => {
  it("'Not about this company' shows the engine's plain warning first", () => {
    const w = "Alder Steel is added to this project's other companies: documents about Alder Steel are set aside.";
    expect(previewLines({ removes: [], earlier: [], warning: w })).toEqual([w]);
  });
  it("the page's own words are not mis-encoded (UTF-8 read as Latin-1)", () => {
    const page = src("screens/Overview.svelte");
    expect(page).not.toMatch(/â€|â\u0080|â¦|Writingâ/);
    expect(page).toContain("Writing…");
  });
});

describe("cg319: Undo cannot be triggered twice", () => {
  it("a second Undo of the same rule while the first is on its way sends nothing", async () => {
    calls.length = 0;
    let release: (v: unknown) => void = () => {};
    handler = (p) => (p === "/api/v1/overview/wrong/undo" ? new Promise((r) => (release = r)) : {});
    const s = new OverviewStore();
    const first = s.undoWrong("w1");
    const second = s.undoWrong("w1");
    release({ rid: "w1" });
    await Promise.all([first, second]);
    expect(calls.filter((c) => c.path === "/api/v1/overview/wrong/undo")).toHaveLength(1);
  });
  it("the Undo button is disabled while its rule is being undone", () => {
    expect(src("components/overview/RemovedRows.svelte")).toMatch(/disabled=\{busy\?\.\(r\.rid\)\}/);
  });
});
