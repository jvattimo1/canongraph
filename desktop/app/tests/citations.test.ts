import { describe, expect, it } from "vitest";
import {
  cardEntities,
  cardsCiting,
  citationTarget,
  citedEntityIds,
  highlightSegments,
  parseAnswerMarkers,
  queryTerms,
  spanSegments,
  suggestQuestions,
} from "../src/lib/citations";
import type { Passage } from "../src/lib/types";

const p = (over: Partial<Passage>): Passage => ({ text: "", score: 1, mentions: [], ...over });

describe("citation mapping", () => {
  const passages = [
    p({ doc_id: "a", mentions: [{ id: "e1", name: "One" }, { id: "e2", name: "Two" }, { id: "e1", name: "One" }] }),
    p({ doc_id: "b", mentions: [{ id: "e2", name: "Two" }, { id: "e3", name: "Three" }] }),
    p({ doc_id: "c", mentions: [] }),
  ];

  it("maps each card to its de-duplicated entities", () => {
    expect(cardEntities(passages)).toEqual([["e1", "e2"], ["e2", "e3"], []]);
  });

  it("unions cited entities in first-seen order", () => {
    expect(citedEntityIds(passages)).toEqual(["e1", "e2", "e3"]);
  });

  it("reverse-maps an entity to the cards citing it", () => {
    expect(cardsCiting(passages, "e2")).toEqual([0, 1]);
    expect(cardsCiting(passages, "zz")).toEqual([]);
  });

  it("opens at a span only when the span was verified", () => {
    expect(citationTarget(p({ doc_id: "d", cited: true, char_start: 10, char_end: 20 }))).toEqual({ docId: "d", charStart: 10, charEnd: 20 });
    expect(citationTarget(p({ doc_id: "d", cited: false, char_start: 10, char_end: 20 }))).toEqual({ docId: "d" });
    expect(citationTarget(p({}))).toBeNull();
  });

  it("maps [n] answer markers to cards and never links past them", () => {
    const parts = parseAnswerMarkers("Dana is CFO [1] or COO [2][9].", 2);
    expect(parts.filter((x) => x.cite).map((x) => x.cite)).toEqual([1, 2]);
    expect(parts.some((x) => x.text === "[9]" && x.cite === null)).toBe(true);
  });
});

describe("query-term marking", () => {
  it("drops stopwords and short words", () => {
    expect(queryTerms("What risks affect the Gate?")).toEqual(["affect", "risks", "gate"]);
  });

  it("marks content words on word boundaries, case-insensitively", () => {
    const segs = highlightSegments("Risk: the gate risks; delegate.", "gate risk");
    expect(segs.filter((s) => s.hit).map((s) => s.text)).toEqual(["Risk", "gate", "risks"]);
    expect(segs.map((s) => s.text).join("")).toBe("Risk: the gate risks; delegate.");
  });

  it("returns the text untouched when there is nothing to mark", () => {
    expect(highlightSegments("abc", "the of")).toEqual([{ text: "abc", hit: false }]);
  });

  it("splits a document window around a full-body span", () => {
    expect(spanSegments("0123456789", 100, 103, 106)).toEqual({ before: "012", span: "345", after: "6789" });
    expect(spanSegments("0123", 0, 10, 20)).toEqual({ before: "0123", span: "", after: "" });
  });
});

describe("empty-state questions", () => {
  it("builds three questions from the most-connected entities", () => {
    const nodes = [
      { id: "1", type: "organization", label: "Acme" },
      { id: "2", type: "person", label: "Dana" },
      { id: "3", type: "document", label: "doc.pdf" },
      { id: "4", type: "risk", label: "Churn" },
    ];
    const deg: Record<string, number> = { "1": 9, "2": 5, "3": 50, "4": 2 };
    const qs = suggestQuestions(nodes, (id) => deg[id]);
    expect(qs).toHaveLength(3);
    expect(qs[0]).toContain("Acme");
    expect(qs.join(" ")).not.toContain("doc.pdf");
  });
});

import { inferMentions } from "../src/lib/citations";
describe("inferred mentions (engine sent none)", () => {
  const nodes = [
    { id: "1", type: "organization", label: "Harbor Analytics" },
    { id: "2", type: "product", label: "Harbor" },
    { id: "3", type: "person", label: "Maya Okonkwo" },
    { id: "4", type: "document", label: "Board Minutes.md" },
    { id: "5", type: "metric", label: "ARR" },
  ];
  it("matches whole names, longest first, without overlaps, and marks them inferred", () => {
    const m = inferMentions("Harbor Analytics was founded by Maya Okonkwo. BARRY is not ARR.", nodes);
    expect(m.map((x) => x.id)).toEqual(["1", "3", "5"]);
    expect(m.every((x) => x.inferred)).toBe(true);
  });
});
