// cg200 — review of cg194: the tray header's "N documents added so far" counts NEW documents. While
// a zip is read the engine says how many of the files done were added (`added`); `done - not_added`
// also counted the files already in the project, which a loose file or a finished zip never do.
import { describe, expect, it } from "vitest";
import { documentsAdded, fromEngineItem } from "../src/lib/stores/importer.svelte";
import type { EngineImportItem } from "../src/lib/types";

const reading = (inside: EngineImportItem["inside"]): EngineImportItem => ({
  id: 1, path: "/r/Larch data room.zip", name: "Larch data room.zip", state: "reading", doc_id: null, reason: null, inside,
});
const row = (x: EngineImportItem) => ({ name: x.name ?? "", ...fromEngineItem(x) });

describe("documents added so far, while a zip is read again", () => {
  it("counts only the files new to the project, not those already there", () => {
    // 640 files done, 12 not opened, 600 were already in the project: 28 are new
    expect(documentsAdded([row(reading({ done: 640, total: 900, not_added: 12, added: 28 }))])).toBe(28);
  });
  it("falls back to done - not_added for an engine that does not say", () => {
    expect(documentsAdded([row(reading({ done: 212, total: 640, not_added: 12 }))])).toBe(200);
  });
});
