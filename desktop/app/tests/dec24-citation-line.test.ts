import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { citationBits } from "../src/lib/citations";
import type { Passage } from "../src/lib/types";

const p = (over: Partial<Passage>) => ({ source: "/x/Security assessment — Tessellate.pdf", doc_id: "d", page: 7, ...over }) as Passage;

describe("where a passage stands", () => {
  it("leaves out a heading that only repeats the document's name", () => {
    expect(citationBits(p({ heading_path: "Security assessment — Tessellate" }))).toEqual(["p. 7"]);
    expect(citationBits(p({ heading_path: "Security assessment — Tessellate > Key risks" }))).toEqual(["p. 7", "Key risks"]);
    expect(citationBits(p({ heading_path: "Findings > Backups" }))).toEqual(["p. 7", "Findings > Backups"]);
  });
  it("Overview: the form under a key document starts at the text column", () => {
    const css = readFileSync("src/components/overview/KeyDocs.svelte", "utf8").match(/\.other \{[^}]*\}/)![0];
    expect(css).toContain("grid-column: 2 / -1");
    expect(css).not.toContain("all: unset");
  });
});
