// cg332: what re-reading learns about a document counts once it has earned it. The row line says what it changes
// and why, with "Not right"; an annotation that has not earned has a quiet "Right"; Settings > Project has the switch
// and the count. No innerHTML, no "dream", no "conflict".
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { affectedLine, becauseLine, FIELD_WORDS, notYetLine, SWITCH_HINT, SWITCH_LABEL } from "../src/lib/rereadNotes";
import type { RereadNote } from "../src/lib/api";

const read = (p: string) => readFileSync(new URL(p, import.meta.url), "utf8");

const note = (o: Partial<RereadNote> = {}): RereadNote => ({
  field: "status", value: "template", earned: true, applied: true, confirmed: false, seen_in_passes: 3,
  why: ["its quote is found word for word in the document"], missing: [],
  because: "because re-reading found it is a template (seen in 3 passes)",
  effect: "not chosen as a key document while a final version or another document covers the same ground", ...o,
});

describe("the row line", () => {
  it("says because re-reading found ... (seen in N passes) and what it changes", () => {
    const l = becauseLine(note());
    expect(l).toMatch(/^because re-reading found it is a template \(seen in 3 passes\): not chosen as a key document/);
  });
  it("is empty when the value has not earned, or the switch is off", () => {
    expect(becauseLine(note({ earned: false, applied: false, because: null, effect: null }))).toBe("");
    expect(becauseLine(note({ applied: false, because: null, effect: null }))).toBe("");
  });
  it("names the first unmet check for a value that has not earned", () => {
    expect(notYetLine(note({ earned: false, missing: ["only 1 pass gave it (needs 2, or one and the file's name)", "x"] })))
      .toBe("only 1 pass gave it (needs 2, or one and the file's name)");
    expect(notYetLine(note())).toBe("");
  });
  it("has plain words for every field", () => {
    expect(Object.keys(FIELD_WORDS).sort()).toEqual(["about", "kind", "period", "purpose", "status"]);
  });
});

describe("DocNotes", () => {
  const src = read("../src/components/DocNotes.svelte");
  it("offers Not right beside an effect and a quiet Right beside a note that has not earned", () => {
    expect(src).toMatch(/becauseLine\(n\)[\s\S]*doc-note-because[\s\S]*doc-note-notright/);
    expect(src).toMatch(/!n\.earned[\s\S]*doc-note-notyet[\s\S]*doc-note-right[\s\S]*doc-note-notright/);
    expect(src).toContain('rereading.judge(docId, n.field, verdict)');
    expect(src).toContain('judge(n, "right")');
    expect(src).toContain('judge(n, "not-right")');
  });
  it("says so when the switch is off and the note is only shown", () => {
    expect(src).toMatch(/n\.earned && !n\.applied[\s\S]*doc-note-off/);
  });
  it("shows user data as text, never as markup", () => {
    expect(src).not.toContain("{@html");
  });
  it("sits in the Library's document details, beside the connections", () => {
    const lib = read("../src/screens/Library.svelte");
    expect(lib).toMatch(/<Connections docId=\{library\.detailId!\} \/>\s*<DocNotes docId=\{library\.detailId!\} \/>/);
  });
});

describe("the switch in Settings > Project", () => {
  const src = read("../src/components/EarnSwitch.svelte");
  it("is on unless the engine says off, and saves act", () => {
    expect(src).toContain("checked={st?.act !== false}");
    expect(src).toContain("rereading.set({ act: on })");
  });
  it("carries the label, the hint and the count with 'see them'", () => {
    expect(SWITCH_LABEL).toBe("Let what re-reading learns about a document change how it is used once it has proved right");
    expect(SWITCH_HINT).toMatch(/Off: every note is only shown/);
    expect(src).toContain("affectedLine(n)");
    expect(src).toMatch(/see them/);
    expect(src).toContain('data-testid="earn-docs"');
  });
  it("counts in words", () => {
    expect(affectedLine(0)).toBe("No document is affected yet.");
    expect(affectedLine(1)).toBe("1 document is affected");
    expect(affectedLine(3)).toBe("3 documents are affected");
  });
  it("is part of the Project section of Settings", () => {
    const s = read("../src/screens/Settings.svelte");
    expect(s).toMatch(/<SourcesPanel bare \/><\/div>\s*<EarnSwitch \/>/);
  });
});

describe("plain words", () => {
  it.each(["../src/components/DocNotes.svelte", "../src/components/EarnSwitch.svelte", "../src/lib/rereadNotes.ts"])("%s", (f) => {
    const t = read(f).toLowerCase();
    expect(t).not.toContain("dream");
    expect(t).not.toContain("conflict");
    expect(t).not.toContain("innerhtml");
  });
});
