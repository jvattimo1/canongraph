import { describe, expect, it } from "vitest";
import { fromEngineItem, notReadText } from "../src/lib/stores/importer.svelte";
import type { EngineImportItem } from "../src/lib/types";

const row = (over: Partial<EngineImportItem>) =>
  ({ id: 1, name: "larch.xlsx", path: "/x/larch.xlsx", state: "done", doc_id: "larch.xlsx", reason: null, ...over }) as EngineImportItem;

describe("a file that was added although part of it could not be read", () => {
  it("says what was not read", () => {
    const it = fromEngineItem(row({ warnings: ["3 formula cells saved without a value are not read"] }));
    expect(notReadText(it)).toBe("Added, but not all of it was read: 3 formula cells saved without a value are not read.");
  });
  it("says nothing for a file read whole, or one that was not added", () => {
    expect(notReadText(fromEngineItem(row({})))).toBeNull();
    expect(notReadText(fromEngineItem(row({ state: "failed", reason: "damaged", warnings: ["x"] })))).toBeNull();
  });
});
