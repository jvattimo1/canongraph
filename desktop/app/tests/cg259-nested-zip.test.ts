// cg259 — the tray line for a zip inside a zip.
import { describe, expect, it } from "vitest";
import { fromEngineItem, insideText } from "../src/lib/stores/importer.svelte";
import type { EngineImportItem } from "../src/lib/types";

const row = (inside: EngineImportItem["inside"]) => {
  const x: EngineImportItem = { id: 1, path: "/r/Room.zip", name: "Room.zip", state: "reading", doc_id: null, reason: null, inside };
  return { name: "Room.zip", ...fromEngineItem(x) };
};

describe("a zip inside a zip", () => {
  it("names the inner archive and its own done of total, after the (grown) outer count", () => {
    const r = row({ done: 14, total: 52, not_added: 0, inner: { name: "Inner Room.zip", done: 10, total: 48 } });
    expect(insideText(r)).toBe("Reading the zip · 14 of 52 files inside · inside Inner Room.zip: 10 of 48");
  });
  it("is the ordinary line when no inner zip is being read", () => {
    expect(insideText(row({ done: 3, total: 5, not_added: 0 }))).toBe("Reading the zip · 3 of 5 files inside");
  });
});
