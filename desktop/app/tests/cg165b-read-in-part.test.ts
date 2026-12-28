// cg165b — a file read in part (cg165's give-up ladder) is shown in plain words in Documents, with
// what the person can do ("Read it again"), and the words pass the cg153 list.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { readInPart, readInPartNote, readInPartShort } from "../src/lib/readinpart";
import { BANNED } from "./cg153-wordlist.test";

const part = { state: "done", reason: "Read in part: 3 of 9 sections. …", read_in_part: { read: 3, of: 9 } };
const none = { state: "done", reason: "Not read: …", read_in_part: { read: 0, of: 0 } };

describe("read in part", () => {
  it("is only a done file the engine marked so", () => {
    expect(readInPart(part)).toEqual({ read: 3, of: 9 });
    expect(readInPart({ state: "done", reason: null })).toBeNull();
    expect(readInPart({ state: "running", reason: null, read_in_part: { read: 1, of: 2 } })).toBeNull();
    expect(readInPart(null)).toBeNull();
    expect(readInPartShort({ state: "done", reason: null })).toBe("");
    expect(readInPartNote(undefined)).toBe("");
  });

  it("says how much was read, that the file is still searchable, and what to do", () => {
    expect(readInPartShort(part)).toBe("read in part: 3 of 9 sections");
    const note = readInPartNote(part);
    expect(note).toMatch(/^CanonGraph read 3 of 9 sections of this file\./);
    expect(note).toMatch(/still searchable/);
    expect(note).toMatch(/Read it again/);
  });

  it("a file nothing could be read from says so", () => {
    expect(readInPartShort(none)).toBe("read in part: searchable only");
    expect(readInPartNote(none)).toMatch(/could not read this file for facts and links/);
  });

  it("uses none of the cg153 developer words", () => {
    for (const s of [readInPartShort(part), readInPartNote(part), readInPartShort(none), readInPartNote(none)]) {
      for (const [w, re] of BANNED) expect(re.test(s), `${w} in "${s}"`).toBe(false);
    }
  });

  it("is wired into the Documents row and the file's details, with Read it again", () => {
    const src = readFileSync(new URL("../src/screens/Library.svelte", import.meta.url), "utf8");
    expect(src).toMatch(/readInPartShort\(d\.extraction\)/);
    expect(src).toMatch(/readInPartNote\(meta\.extraction\)/);
    expect(src).toMatch(/Read it again/);
    expect(src).toMatch(/api\.readAgain\(docId\)/);
  });
});
