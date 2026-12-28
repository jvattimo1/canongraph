// cg200 — review of cg194: the Overview says documents are "arriving" only while an upload runs.
import { describe, expect, it } from "vitest";

describe("the Overview's count of documents", () => {
  it("says documents are arriving only while an upload runs (the engine's `importing`)", async () => {
    const { readFileSync } = await import("node:fs");
    const src = readFileSync(new URL("../src/screens/Overview.svelte", import.meta.url), "utf8");
    // the engine sends `documents` also when nothing is being imported (a first build of a
    // project whose upload finished): "arriving" would not be true then
    const line = src.split("\n").find((l) => l.includes("Documents are arriving:")) ?? "";
    expect(line).toMatch(/o\.header\.documents && o\.header\.importing\}.*Documents are arriving:/);
    expect(line).toContain("in the project.");
  });
});
