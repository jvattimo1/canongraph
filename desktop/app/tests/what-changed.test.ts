// cg49 — the "What changed" cards (pure helpers): citations split out of the engine's sentences as
// buttons (never markup), the headline in words, the caps, the "new" mark and the conflicts link.
import { describe, expect, it } from "vitest";
import {
  citeText, conflictDoc, headline, hiddenCount, isFigureLine, isNew, segments, shownLines,
  type ChangeLine, type ChangeSet,
} from "../src/lib/whatChanged";
import { imports } from "../src/mocks/whatChanged";

const v2 = { doc_id: "v2.pdf", document: "IT cost plan v2", date: "12 Mar 2026", locator: "p.4" };
const v1 = { doc_id: "v1.pdf", document: "IT cost plan v1", date: "3 Feb 2026", locator: "p.14" };
const changed: ChangeLine = {
  kind: "changed", score: 2.2, citations: [v2, v1],
  text: "Northwind Foods’ IT run-rate cost is now $6.9M (IT cost plan v2, 12 Mar 2026, p.4), up from $6.4M (IT cost plan v1, 3 Feb 2026, p.14).",
};
const cs = (over: Partial<ChangeSet> = {}): ChangeSet => ({
  import_id: "imp:1", first_event_id: 10, last_event_id: 14, at: null, more: 0, conflicts_checked: true,
  documents: [{ doc_id: "v2.pdf", name: "IT cost plan v2" }, { doc_id: "adv.docx", name: "Advisor review" }],
  counts: { changed: 1, conflicts: 2, new_figures: 1 }, lines: [changed], ...over,
});

describe("citations", () => {
  it("reads exactly like the engine's sentence", () => {
    expect(citeText(v2)).toBe("(IT cost plan v2, 12 Mar 2026, p.4)");
    expect(citeText({ doc_id: "x", document: "Notes" })).toBe("(Notes)");
  });
  it("splits a line into text and citation buttons, in order, losing nothing", () => {
    const seg = segments(changed);
    expect(seg.map((s) => ("cite" in s ? `[${s.cite.doc_id}]` : s.text)).join("")).toBe(
      "Northwind Foods’ IT run-rate cost is now $6.9M [v2.pdf], up from $6.4M [v1.pdf].");
    expect(seg.map((s) => s.text).join("")).toBe(changed.text);
  });
  it("appends a citation the sentence does not contain instead of dropping it", () => {
    const seg = segments({ ...changed, text: "Something changed." });
    expect(seg.filter((s) => "cite" in s).length).toBe(2);
    expect(seg[0]).toEqual({ text: "Something changed." });
  });
  it("every figure line in the mock carries citations that appear in its text", () => {
    for (const l of imports().imports[0].lines) {
      if (!isFigureLine(l)) continue;
      expect(l.citations?.length).toBeGreaterThan(0);
      for (const c of l.citations ?? []) expect(l.text).toContain(citeText(c));
    }
  });
});

describe("the card", () => {
  it("says what arrived and what it changed, in words", () => {
    expect(headline(cs())).toBe("2 documents: 1 figure changed · 2 conflicts · 1 new figure");
    expect(headline(cs({ documents: [{ doc_id: "a", name: "Board pack" }], counts: {} })))
      .toBe("Board pack: nothing changed in what the project held");
  });
  it("shows lines without the document ones, capped, and counts the rest", () => {
    const mock = imports().imports[0];
    const shown = shownLines(mock, 3);
    expect(shown.map((l) => l.kind)).toEqual(["conflict", "changed", "explained"]);
    expect(hiddenCount(mock, 3)).toBe(3);                // explained.., new_figure, new_things, agree
    expect(hiddenCount({ ...mock, more: 4 }, 3)).toBe(7);
  });
  it("is new until the person has seen a later activity head", () => {
    expect(isNew(cs(), null)).toBe(true);
    expect(isNew(cs(), 13)).toBe(true);
    expect(isNew(cs(), 14)).toBe(false);
  });
  it("links 'Review the conflicts' to the first document a conflict cites", () => {
    expect(conflictDoc(imports().imports[0])).toBe("Advisor review.docx");
    expect(conflictDoc(cs())).toBe(null);
  });
});
