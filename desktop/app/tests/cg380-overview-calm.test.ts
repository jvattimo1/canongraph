// cg380 — a calmer Overview: one quiet menu per row (named after its row, reached by keyboard), the add-a-date form
// only when asked for, "From the documents" said once, one short list of what needs attention, a top bar that fits a
// narrow window, and a picture mode that exists only in the preview. Invented names only.
import { readFileSync } from "node:fs";
import { describe, expect, it, vi } from "vitest";
import { render } from "svelte/server";

vi.mock("../src/lib/api", () => ({ call: () => Promise.resolve({}), projectCard: {} }));

import KeyDocs from "../src/components/overview/KeyDocs.svelte";
import Timeline from "../src/components/overview/Timeline.svelte";
import MarkLabel from "../src/components/overview/MarkLabel.svelte";
import NeedsAttention from "../src/components/overview/NeedsAttention.svelte";
import RowMenu from "../src/components/RowMenu.svelte";
import { menuStep } from "../src/lib/rowMenu";
import { attentionItems, blockMark, PAGE_MARK_LINE, type Fact, type KeyDate, type KeyDocument, type Overview } from "../src/lib/overview";
import * as PIC from "../src/mocks/picture";
import { pictureMode } from "../src/lib/pictureMode";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
const text = (html: string) => html.replace(/<!--[\s\S]*?-->/g, "").replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();

const doc = (name: string, o: Partial<KeyDocument> = {}): KeyDocument => ({ doc_id: name, name, covers: "what the business is", pinned: false, ...o }) as KeyDocument;
const date = (id: string, label: string): KeyDate => ({ id, date: "2027-03-31", label, note: "", by: "you", precision: "day", state: "upcoming" });

describe("the row menu", () => {
  it("moves with the arrows, Home and End, and goes round", () => {
    expect(menuStep("ArrowDown", 0, 3)).toBe(1);
    expect(menuStep("ArrowDown", 2, 3)).toBe(0);
    expect(menuStep("ArrowUp", 0, 3)).toBe(2);
    expect(menuStep("Home", 2, 3)).toBe(0);
    expect(menuStep("End", 0, 3)).toBe(2);
    expect(menuStep("ArrowDown", -1, 3)).toBe(0);
    expect(menuStep("ArrowUp", -1, 3)).toBe(2);
    expect(menuStep("x", 0, 3)).toBeNull();
    expect(menuStep("ArrowDown", 0, 0)).toBeNull();
  });
  it("is a named button that says it opens a menu, closed at first", () => {
    const html = render(RowMenu, { props: { name: "Larch plan", items: [{ label: "Edit", run: () => {} }] } }).body;
    expect(html).toContain('aria-label="More for Larch plan"');
    expect(html).toContain('aria-haspopup="menu"');
    expect(html).toContain('aria-expanded="false"');
    expect(html).not.toContain('role="menuitem"');
  });
  it("closes on Escape and gives the focus back to its button", () => {
    const s = src("components/RowMenu.svelte");
    expect(s).toMatch(/Escape/);
    expect(s).toMatch(/btn\?\.focus\(\)/);
  });
});

describe("key documents", () => {
  it("keeps every action, with nothing standing under each row", () => {
    const html = render(KeyDocs, { props: { docs: [doc("Larch Memorandum.pdf"), doc("Larch Model.xlsx", { pinned: true })] } }).body;
    expect(html).toContain('aria-label="More for Larch Memorandum"');
    expect(html).toContain('aria-label="Pin Larch Memorandum"');
    expect(html).toContain('aria-label="Unpin Larch Model"');
    expect(text(html)).not.toContain("About another company");
    expect(src("components/overview/KeyDocs.svelte")).toContain('label: "About another company"');
  });
  it("shows a name as text, never as markup", () => {
    const html = render(KeyDocs, { props: { docs: [doc("<img src=x onerror=alert(1)>.pdf")] } }).body;
    expect(html).not.toContain("<img src=x");
  });
});

describe("the timeline", () => {
  const html = render(Timeline, { props: { dates: [date("a", "Signing"), date("pending:1", "Closing")] } }).body;
  it("shows one Add a date button and no form until asked", () => {
    expect(html).toContain('data-testid="add-date-open"');
    expect(html).not.toContain('data-testid="add-date"');
    expect(html).not.toContain("<input");
  });
  it("puts Edit and Remove in the row's menu, and none on a date still being saved", () => {
    expect(html).toContain('aria-label="More for Signing"');
    expect(html).not.toContain('aria-label="More for Closing"');
    expect(text(html)).not.toMatch(/Edit|Remove/);
    const s = src("components/overview/Timeline.svelte");
    expect(s).toContain('label: "Edit"');
    expect(s).toContain('label: "Remove"');
    expect(s).toContain("Remove this date?");
  });
});

describe("where the words come from", () => {
  it("is said once for the page; only what is not from the documents is marked on its block", () => {
    expect(PAGE_MARK_LINE).toBe("From your documents unless marked. Click a value to see its source.");
    expect(blockMark("documents")).toBeNull();
    expect(blockMark("view")).toBe("view");
    expect(blockMark("yours")).toBe("yours");
    expect(src("components/overview/BlockFrame.svelte")).toContain("blockMark(mark)");
    expect(src("screens/Overview.svelte").match(/\{PAGE_MARK_LINE\}/g)).toHaveLength(1);
    // the timeline holds the person's own dates: with the page line above, it must say so
    expect(src("screens/Overview.svelte")).toContain('b.key === "decisions" || b.key === "keydates" ? "yours"');
    expect(text(render(MarkLabel, { props: { mark: "yours" } }).body)).toContain("Yours");
  });
});

describe("needs attention", () => {
  const f = (id: string, extra: Partial<Fact> = {}): Fact => ({ id, value: "1", source: { document: "a.pdf", doc_id: "a", where: null, quote: "q", char_start: null, char_end: null }, ...extra });
  const later = { value: "2", source: f("z").source };
  const moved = f("t1", { corrected: { original: { value: "0", source: f("z").source }, at: "2026-12-01T00:00:00Z", note: null, newer: later } as Fact["corrected"] });
  const ov = (o: Partial<Overview>): Overview => ({ tiles: [], financials: null, one_source_count: 0, ...o }) as unknown as Overview;
  it("is empty when nothing does", () => expect(attentionItems(ov({ tiles: [{ key: "revenue", label: "Revenue", fact: f("t0") }] }))).toEqual([]));
  it("lists the rows on one source and the corrections a later document disagrees with, once each", () => {
    const got = attentionItems(ov({ one_source_count: 3, tiles: [{ key: "revenue", label: "Revenue", fact: moved }], financials: { metrics: [{ cells: { FY25: moved, FY24: null } }] } as unknown as Overview["financials"] }));
    expect(got.map((x) => x.kind)).toEqual(["one_source", "newer"]);
    expect(got[0].text).toBe("3 rows rest on one source");
    expect(got[1]).toMatchObject({ text: "1 value you corrected reads differently in a later document", fact: "t1" });
  });
  it("draws one list, and nothing at all when it is empty", () => {
    expect(text(render(NeedsAttention, { props: { items: [], only: false, onone: () => {}, onjump: () => {} } }).body)).toBe("");
    const h = render(NeedsAttention, { props: { items: [{ kind: "one_source", text: "3 rows rest on one source" }], only: false, onone: () => {}, onjump: () => {} } }).body;
    expect(text(h)).toContain("Needs attention");
    expect(h).toContain('data-testid="one-source-line"');
  });
  it("the side bar does not repeat, on the Overview itself, the count of new lines the page lists", () => {
    expect(src("components/Rail.svelte")).toMatch(/briefingStore\.count && ui\.route\.screen !== "overview"/);
  });
});

describe("the top bar in a narrow window", () => {
  const s = src("components/TopBar.svelte");
  it("gives way in steps, and never hides the project's name or search", () => {
    const narrow = [...s.matchAll(/@media \(max-width: (\d+)px\) \{([\s\S]*?)\n  \}/g)].map((m) => ({ w: +m[1], css: m[2] }));
    expect(narrow.some((n) => n.w <= 1100 && n.w >= 900)).toBe(true);
    expect(narrow.some((n) => n.w <= 820)).toBe(true);
    for (const n of narrow) for (const rule of n.css.split("}")) if (/display: none/.test(rule)) expect(rule).not.toMatch(/\.mem-name|\.palette-btn(?! \.kbd)|\.mem\b(?!-)/);
  });
  it("keeps the names of the buttons whose words are put away", () => {
    expect(s).toMatch(/class="btn btn--ghost btn--sm imp-btn"[^>]*aria-label="Import"/);
    expect(s).toMatch(/class="chip kind-\{chip\.kind\}"[^>]*aria-label=/);
    expect(s).toMatch(/class="palette-btn"[^>]*aria-label="Search, ask, or jump to"/);
  });
});

describe("picture mode", () => {
  it("needs the preview build, no real app and the flag", () => {
    expect(pictureMode({ dev: true, tauri: false, search: "?picture" })).toBe(true);
    expect(pictureMode({ dev: false, tauri: false, search: "?picture" })).toBe(false);
    expect(pictureMode({ dev: true, tauri: true, search: "?picture" })).toBe(false);
    expect(pictureMode({ dev: true, tauri: false, search: "?overview=full" })).toBe(false);
  });
  it("is off here, and its answer cites passages that say so", () => {
    expect(PIC.on).toBe(false);
    const passages = PIC.docs.flatMap((d) => d.chunks.map((c) => ({ doc_id: d.doc_id, page: c.page, text: c.text })));
    const got = PIC.answer(passages);
    expect(got).toHaveLength(4);
    for (const s of got) expect(s.citations.length).toBeGreaterThan(0);
    for (const n of got[0].citations) expect(passages[n - 1].text).toMatch(/twelve months/);
  });
  it("every document the pictures name is in the pictures' project", () => {
    const names = new Set(PIC.docs.map((d) => d.doc_id));
    for (const p of PIC.PARTS) if (p[4]) expect(names.has(p[4][0]), p[4][0]).toBe(true);
    for (const d of ["Information Memorandum.pdf", "Management Presentation.pdf", "Financial Model.xlsx", "Process Letter.pdf", "Separation Playbook.pdf", "IT Inventory.xlsx"]) expect(names.has(d), d).toBe(true);
  });
  it("hides only the preview tag in the top bar", () => {
    expect(src("components/TopBar.svelte")).toMatch(/\{#if !hasTauri\(\) && !pictureMode\(\)\}/);
  });
});
