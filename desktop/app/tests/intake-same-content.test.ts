// The same file under another name: the import result and the tray row say so (nothing is hidden).
import { describe, expect, it } from "vitest";
import { fromEngineItem, outcomeOf, outcomeText } from "../src/lib/stores/importer.svelte";
import type { EngineImportItem } from "../src/lib/types";

const row = (extra: Partial<EngineImportItem> = {}): EngineImportItem => ({
  id: 4, path: "/p/Harbor plan.md", name: "Harbor plan.md", state: "done", doc_id: "Harbor plan.md", reason: null, ...extra,
});
const outcome = (x: EngineImportItem) => {
  const f = fromEngineItem(x);
  return outcomeOf({ status: f.status, result: f.result, error: f.error, extraction: f.extraction });
};

describe("same content under another name", () => {
  it("is carried from the engine's row into the import result", () => {
    expect(fromEngineItem(row({ same_content_as: "Harbor plan v2 FINAL.md" })).result?.same_content_as).toBe("Harbor plan v2 FINAL.md");
    expect(fromEngineItem(row()).result?.same_content_as).toBeUndefined();
  });
  it("is said on the tray row, and the file still counts as added (indexed)", () => {
    const o = outcome(row({ same_content_as: "Harbor plan v2 FINAL.md", chunks: 3 }));
    expect(o.kind).toBe("indexed");
    expect(outcomeText(o)).toBe("3 passages indexed · same content as Harbor plan v2 FINAL.md");
  });
  it("adds nothing to an ordinary row", () => {
    expect(outcomeText(outcome(row({ chunks: 3 })))).toBe("3 passages indexed");
  });
});
