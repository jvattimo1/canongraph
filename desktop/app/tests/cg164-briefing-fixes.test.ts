import { readFileSync } from "node:fs";
import { resolve } from "node:path";
// cg164 — four defects from the owner's screenshot of the live Briefing: the project title, the
// "as of" time of an older view, and the first briefing's Arrived section (the working-line count
// is the engine's: tests/test_cg164_briefing_fixes.py).
import { describe, expect, it } from "vitest";
import { arrivedText, asOfText, headerLine, projectTitle, sectionsOf, type Briefing } from "../src/lib/briefing";
import { scenarioBriefing } from "../src/mocks/briefing";

describe("cg164 briefing fixes", () => {
  it("never doubles the word Project in the title", () => {
    expect(projectTitle("ProjectLarch")).toBe("ProjectLarch");
    expect(projectTitle("project larch")).toBe("project larch");
    expect(projectTitle("Larch")).toBe("Project Larch");
    expect(projectTitle("")).toBe("");
  });
  it("shows the date with the time when the view is not from today", () => {
    const now = new Date(2026, 11, 1, 9, 0);
    expect(asOfText(new Date(2026, 11, 1, 8, 5).toISOString(), now)).toBe("08:05");
    expect(asOfText(new Date(2026, 10, 30, 13, 52).toISOString(), now)).toBe("30 Nov, 13:52");
    const h = { ...scenarioBriefing("up-to-date").header, as_of: new Date(2026, 10, 30, 13, 52).toISOString() };
    expect(headerLine(h, now)).toMatch(/as of 30 Nov, 13:52$/);
  });
  it("collapses every import into one line before the first caught-up", () => {
    const b: Briefing = scenarioBriefing("new");
    const day = (d: number) => new Date(2026, 10, d, 10, 0).toISOString();
    const first: Briefing = {
      ...b,
      header: { ...b.header, since: null },
      arrived: [
        { id: "imp:1", count: 512, at: day(18), from: "several folders" },
        { id: "imp:2", count: 700, at: day(20), from: "folder Data room" },
        { id: "imp:3", count: 39, at: day(21), from: "files you added" },
      ],
    };
    const arr = sectionsOf(first).find((s) => s.key === "arrived")!;
    expect(arr.lines).toHaveLength(1);
    const line = arr.lines[0];
    expect(line.kind).toBe("arrived");
    if (line.kind === "arrived") expect(arrivedText(line.line)).toEqual({ lead: "1,251 documents imported between 18 Nov and 21 Nov", from: "" });
    // with a marker: one line per import
    const later = { ...first, header: { ...first.header, since: day(17) } };
    expect(sectionsOf(later).find((s) => s.key === "arrived")!.lines).toHaveLength(3);
  });
});

describe("a file read only in part", () => {
  it("is said in the header, never hidden in 'all documents'", () => {
    const h = { project: "Larch", since: null, as_of: "2026-11-30T13:52:00", coverage: { read: 803, total: 803, partial: 1 }, state: "ready" as const };
    expect(headerLine(h, new Date("2026-11-30T15:00:00"))).toBe("Everything so far · based on all 803 documents (1 read in part), as of 13:52");
    expect(headerLine({ ...h, coverage: { read: 803, total: 803 } }, new Date("2026-11-30T15:00:00"))).not.toContain("in part");
  });
});

describe("a side without a date", () => {
  it("still fills its four grid cells, so the next side stays in its own row", () => {
    const src = readFileSync(resolve(__dirname, "../src/components/BriefingLine.svelte"), "utf8");
    const side = src.slice(src.indexOf('<li class="side">'), src.indexOf("</li>", src.indexOf('<li class="side">')));
    expect(side).toMatch(/<span class="letter/);
    expect(side).toMatch(/<span class="val"/);
    expect(side).toMatch(/<button type="button" class="src"/);
    expect(side).toMatch(/<span class="date">\{s\.date \? dayText\(s\.date\) : ""\}<\/span>/);
    expect(side).not.toMatch(/\{#if s\.date\}/);
    expect(src).toMatch(/grid-template-columns: 18px minmax\(0, max-content\) minmax\(0, 1fr\) auto;/);
  });
});

describe("a saved answer is confirmed in the person's own terms", () => {
  const line = { sides: [{ value: "up to 12 months" }, { value: "0–18 months" }] } as never;
  it("says which answer was saved and repeats the reason", async () => {
    const { settledText } = await import("../src/lib/briefing");
    expect(settledText(line, "both", " One is signing to close, the other the transition period ")).toBe(
      "Saved: both are right. Your reason: One is signing to close, the other the transition period");
    expect(settledText(line, "a")).toBe("Saved: A is right (up to 12 months).");
    expect(settledText(line, "b", "")).toBe("Saved: B is right (0–18 months).");
  });
  it("the page shows it with Undo, and the button says Saving… while it is in flight", () => {
    const page = readFileSync(resolve(__dirname, "../src/screens/Briefing.svelte"), "utf8");
    expect(page).toMatch(/data-testid="settled-undo"/);
    expect(page).toMatch(/\{B\.settledUndo\.saved\}/);
    const lineSrc = readFileSync(resolve(__dirname, "../src/components/BriefingLine.svelte"), "utf8");
    expect(lineSrc).toMatch(/B\.busyId === id \? "Saving…" : "Save"/);
  });
});
