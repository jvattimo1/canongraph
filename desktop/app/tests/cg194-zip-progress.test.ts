// cg194 — a zip of a whole data room: the row says how far it is, how it ended and what was not
// opened, and the tray header counts documents as they land (never 0 while they are landing).
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { documentsAdded, fromEngineItem, insideFraction, insideText, notOpenedText, stageText } from "../src/lib/stores/importer.svelte";
import type { EngineImportItem } from "../src/lib/types";

const reading = (done: number, total: number, not_added = 0): EngineImportItem => ({
  id: 1, path: "/r/Larch data room.zip", name: "Larch data room.zip", state: "reading", doc_id: null, reason: null,
  inside: { done, total, not_added },
});
const row = (x: EngineImportItem) => ({ name: x.name ?? "", ...fromEngineItem(x) });
const finished: EngineImportItem = {
  id: 1, path: "/r/Larch data room.zip", name: "Larch data room.zip", state: "done", doc_id: "Larch data room.zip", reason: null,
  inside: {
    done: 640, total: 640, not_added: 8, imported: 612, unchanged: 20, finished: true, by_reason: { unsafe_path: 3, encrypted: 5 },
    not_opened: [
      { name: "a/../x.txt", reason: "not read: unsafe", reason_code: "unsafe_path" },
      { name: "vault.pdf", reason: "the file is password-protected", reason_code: "encrypted" },
    ],
  },
};

describe("a container row's line", () => {
  it("says how many files inside it have been read", () => {
    expect(insideText(row(reading(212, 640)))).toBe("Reading the zip · 212 of 640 files inside");
    expect(insideText(row(reading(0, 1500)))).toBe("Reading the zip · 0 of 1,500 files inside");
  });
  it("has its own thin progress line while reading, and none when done", () => {
    expect(insideFraction(row(reading(160, 640)))).toBeCloseTo(0.25);
    expect(insideFraction(row(finished))).toBeNull();
  });
  it("says how it ended: added, already there, not opened", () => {
    expect(insideText(row(finished))).toBe("640 files inside: 612 added, 20 already there, 8 not opened");
  });
  it("is nothing for a row that is not a container", () => {
    expect(insideText(row({ id: 2, path: "/r/a.md", name: "a.md", state: "reading", doc_id: null, reason: null }))).toBeNull();
  });
  it("lists the files not opened with their reasons in plain words", () => {
    const list = row(finished).inside!.not_opened!.map(notOpenedText);
    expect(list[0]).toContain("its path inside the zip is not safe to open");
    expect(list[1]).toBe("vault.pdf: password-protected");
    expect(list.join(" ")).not.toContain("unsafe_path");
  });
});

describe("documents added so far", () => {
  it("counts what has landed inside a zip while it is still being read", () => {
    expect(documentsAdded([row(reading(212, 640, 12))])).toBe(200);
  });
  it("adds loose files and what a finished zip added; unchanged and failed count for nothing", () => {
    const loose = { status: "done" as const, result: { extracted: true }, inside: null };
    const same = { status: "done" as const, result: { extracted: true, unchanged: true }, inside: null };
    const bad = { status: "failed" as const, result: null, inside: null };
    expect(documentsAdded([row(finished), loose, loose, same, bad])).toBe(614);
  });
  it("is the header's second number: the tray reads it, and never 0 while documents land", () => {
    const tray = readFileSync(new URL("../src/components/ImportTray.svelte", import.meta.url), "utf8");
    expect(tray).toContain("documents added so far");
    expect(tray).toContain("importer.documentsAdded");
    expect(tray).toContain("insideText(it)");
    expect(tray).toContain('data-testid="not-opened"');
  });
  it("is the same number the first-import overlay shows", () => {
    const bloom = readFileSync(new URL("../src/components/FirstBloom.svelte", import.meta.url), "utf8");
    expect(bloom).toContain("importer.documentsAdded");
  });
  it("keeps the searchable stage from sitting at 0 while documents are in", () => {
    const stages = { searchable: { done: 0, total: 1018 }, extracted: { done: 0, total: 0 } };
    expect(stageText(stages, 0)).toBe("Searchable 0/1018");
    expect(stageText(stages, 640)).toBe("Searchable 0/1018 (640 documents in)");
  });
});

describe("the Overview while documents arrive", () => {
  const src = readFileSync(new URL("../src/screens/Overview.svelte", import.meta.url), "utf8");
  it("says documents are arriving, with the count", () => {
    expect(src).toContain("Documents are arriving:");
    expect(src).toContain("o.header.documents");
  });
  it("never says there are no documents when there are some", () => {
    const i = src.indexOf('o.header.state === "empty" && o.header.documents');
    const j = src.indexOf('title="No documents in this project yet"');
    expect(i).toBeGreaterThan(0);
    expect(i).toBeLessThan(j);
  });
});
