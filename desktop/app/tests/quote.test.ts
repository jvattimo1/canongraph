import { describe, expect, it } from "vitest";
import { contextWindow, tidyQuote, tidyText, trimContext } from "../src/lib/quote";

const span = (t: { text: string; start: number; end: number }) => t.text.slice(t.start, t.end);
const q = (text: string, cited: string) => {
  const s = text.indexOf(cited);
  return tidyQuote(text, s, s + cited.length);
};

describe("tidyQuote", () => {
  it("stops the context at the next heading (flattened text)", () => {
    const t = q("Harbor Analytics is a Boston-based company. It employs 214 people across Boston and Lisbon. ## Leadership Maya Okonkwo is CEO.", "Harbor Analytics");
    expect(t.text).toBe("Harbor Analytics is a Boston-based company. It employs 214 people across Boston and Lisbon.");
    expect(span(t)).toBe("Harbor Analytics");
  });

  it("stops at a heading / list / table line and drops a heading line before the span", () => {
    const text = "# Company\n\nIntro line.\n## Leadership\nDaniel Ferreira is the CFO.\n- bullet one\n| a | b |";
    const t = q(text, "Daniel Ferreira");
    expect(t.text).toBe("Daniel Ferreira is the CFO.");
    expect(span(t)).toBe("Daniel Ferreira");
  });

  it("strips markdown syntax and keeps the highlight on the same words", () => {
    const t = q("Revenue: **ARR** was `$38.4M` in Q2.", "**ARR** was `$38.4M`");
    expect(t.text).toBe("Revenue: ARR was $38.4M in Q2.");
    expect(span(t)).toBe("ARR was $38.4M");
  });

  it("strips a heading span's own hashes and bullets, pipes and separators", () => {
    expect(span(q("# Technical Due Diligence — Platform Findings Prepared by Ashgrove.", "Technical Due Diligence — Platform Findings"))).toBe("Technical Due Diligence — Platform Findings");
    expect(q("# Title here", "Title here").text).toBe("Title here");
    expect(q("- Kestrel owns the fleet", "Kestrel").text).toBe("Kestrel owns the fleet");
    const row = q("| Q2 | 38.4 |", "38.4");
    expect(row.text).toBe("Q2 38.4");
    expect(span(row)).toBe("38.4");
    expect(tidyText("| a | b |\n|---|:---:|\n| 1 | 2 |")).toBe("a b 1 2");
  });

  it("starts after an inline heading that precedes the span", () => {
    const t = q("Prepared by Ashgrove. ## Architecture Harbor Route and Harbor Fleet share a database.", "Harbor Route");
    expect(t.text).toBe("Architecture Harbor Route and Harbor Fleet share a database.");
    expect(span(t)).toBe("Harbor Route");
  });

  it("leaves plain prose alone", () => {
    const text = "Daniel Ferreira, Chief Financial Officer, presented the Q2 results.";
    const t = q(text, "Daniel Ferreira");
    expect(t.text).toBe(text);
    expect(t.start).toBe(0);
    expect(t.end).toBe(15);
  });

  it("drops a passage's leading heading line when a body follows", () => {
    expect(tidyText("## Leadership\nMaya Okonkwo is the **Chief** Executive Officer.")).toBe("Maya Okonkwo is the Chief Executive Officer.");
    expect(tidyText("## Leadership Maya Okonkwo is CEO.")).toBe("Leadership Maya Okonkwo is CEO.");
  });
});

describe("evidence context", () => {
  it("asks for a window of paragraph context around the span", () => {
    expect(contextWindow(500, 520)).toEqual({ offset: 220, maxChars: 580 });
    expect(contextWindow(10, 20).offset).toBe(0);
  });
  it("trims evidence context to whole sentences and re-bases the span", () => {
    const text = "One. Two two. The span is here. Four. Five.";
    const s = text.indexOf("span");
    const t = trimContext(text, s, s + 4);
    expect(t.text.slice(t.start, t.end)).toBe("span");
    expect(t.text.startsWith("Two two.")).toBe(true);
    expect(t.text.endsWith("Four.")).toBe(true);
  });
  it("drops a markdown heading from the lead-in of a quote", () => {
    const text = "## Company\nHarbor Analytics is a Boston-based company. It sells telematics.";
    const s = text.indexOf("Harbor");
    const t = trimContext(text, s, s + 16);
    expect(t.text.startsWith("Harbor Analytics")).toBe(true);
    expect(t.text.slice(t.start, t.end)).toBe("Harbor Analytics");
  });
});
