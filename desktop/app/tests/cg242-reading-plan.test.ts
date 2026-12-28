// cg242 — the Overview page: the closed line "What was read for this page", a key document's coverage phrase,
// a market report's set-aside line, a number tile that shows a number (or "Stated in words"), "From quoted passages".
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { factsLine, readLine, setAsideLine, type ReadForPage } from "../src/lib/overview";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");

const read: ReadForPage = { label: "What was read for this page", documents: 30, fed: 12, more: 0, set_aside: 1, rows: [] };

describe("cg242 coverage on the page", () => {
  it("the closed line names the label and the counts", () => {
    expect(readLine(read)).toBe("What was read for this page: 12 of 30 documents gave facts");
  });
  it("facts by section read as one line, and none says none", () => {
    expect(factsLine({ systems: 12, vendors: 3, people: 0 })).toBe("systems 12 · vendors 3");
    expect(factsLine({})).toBe("none");
  });
  it("the table is text only: no {@html}, the reason and the phrase are plain text", () => {
    const s = src("components/overview/ReadForPage.svelte");
    expect(s).not.toMatch(/\{@html/);
    expect(s).toMatch(/data-testid="read-for-page-line"/);
    expect(s).toMatch(/\{r\.read \|\| "-"\}/);
    expect(s).toMatch(/\{r\.reason \?\? "nothing stated"\}/);
  });
  it("the page mounts it under Key documents, and a key document row carries its coverage", () => {
    expect(src("screens/Overview.svelte")).toMatch(/<ReadForPage read=\{ov\.read_for_page\} \/>/);
    expect(src("components/overview/KeyDocs.svelte")).toMatch(/\{d\.coverage\}/);
  });
  it("a market report is set aside as about the market", () => {
    const c = { name: "the market", market: true, documents: [{ doc_id: "a", name: "Sector.pdf" }] };
    expect(setAsideLine(c, { name: "Larch" })).toBe("1 document is about the market, not Larch: not used on this page");
  });
  it("a tile in words is small with the sentence as a note; the statement from passages says so", () => {
    const t = src("components/overview/Tiles.svelte");
    expect(t).toMatch(/class:words=\{t\.fact\.words\}/);
    expect(t).toMatch(/data-testid="tile-note"/);
    expect(src("screens/Overview.svelte")).toMatch(/data-testid="from-passages"/);
    expect(src("lib/overview.ts")).toMatch(/passages\?: \{ label: string; note: string \} \| null/);
  });
});
