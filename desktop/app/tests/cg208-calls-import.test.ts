// cg208 — an imported call shows where it came from, and the other platform's summary as theirs.
import { describe, expect, it } from "vitest";
import { importedLine, metaText, safeLink, sourceText, theirSummaryTitle, type CallRow } from "../src/lib/calls";
import { list } from "../src/mocks/calls";

const base = list().calls[0];
const imported: CallRow = {
  ...base, platform: "Notion", duration_s: 1800, speakers: 2,
  imported_from: { platform: "Notion", url: "https://notion.example/larch-sync", id: "pg-001" },
};

describe("where an imported call came from", () => {
  it("the list line shows the source, never 'Recorded on this Mac'", () => {
    const recorded: CallRow = { ...imported, platform: "Recorded on this Mac", imported_from: null };
    expect(metaText(recorded)).toContain("Recorded on this Mac");
    expect(sourceText(imported)).toBe("Notion");
    // the import's own platform wins even if the stored platform label says otherwise
    expect(metaText({ ...imported, platform: "Recorded on this Mac" })).toBe("30 min · Notion · 2 speakers");
    expect(metaText(imported)).toBe("30 min · Notion · 2 speakers");
    expect(metaText(base)).toBe("5 min · Teams · 3 speakers");   // an ordinary call is unchanged
  });
  it("the call view says 'Imported from <platform>' with the link when there is one", () => {
    expect(importedLine(imported)).toEqual({ text: "Imported from Notion", url: "https://notion.example/larch-sync" });
    expect(importedLine({ imported_from: { platform: "Fireflies" } })).toEqual({ text: "Imported from Fireflies", url: null });
    expect(importedLine(base)).toBeNull();
    expect(importedLine({ imported_from: { platform: "  " } })).toBeNull();
  });
  it("only web links are ever links", () => {
    expect(safeLink("https://example.org/a")).toBe("https://example.org/a");
    expect(safeLink("javascript:alert(1)")).toBeNull();
    expect(safeLink("file:///etc/passwd")).toBeNull();
    expect(safeLink("https://x.example/a b")).toBeNull();
    expect(safeLink(null)).toBeNull();
  });
  it("the other platform's summary is labelled as theirs", () => {
    expect(theirSummaryTitle({ platform: "Notion" })).toBe("Summary from Notion");
  });
});
