// cg365: several failed calls of one project came with one list key and the Calls screen failed to
// draw, saying only "this request" (the framework's error is an address, and addresses are hidden).
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { uniqueByKey } from "../src/lib/calllist";
import { plainText } from "../src/lib/errors";

describe("cg365 the call list never holds one key twice", () => {
  it("keeps the first row of each key, in order", () => {
    const rows = [{ key: "larch/None", n: 1 }, { key: "@a", n: 2 }, { key: "larch/None", n: 3 }, { key: "@b", n: 4 }];
    expect(uniqueByKey(rows).map((r) => r.n)).toEqual([1, 2, 4]);
    expect(uniqueByKey([])).toEqual([]);
  });

  it("the store passes every page of rows through it", () => {
    const src = readFileSync(new URL("../src/lib/stores/callList.svelte.ts", import.meta.url), "utf8");
    expect(src.match(/this\.rows = uniqueByKey\(/g)?.length).toBe(2);
  });
});

describe("cg365 a drawing error keeps its name", () => {
  it("names the framework's error instead of hiding all of it", () => {
    expect(plainText("https://svelte.dev/e/each_key_duplicate")).toBe("(each key duplicate)");
    expect(plainText("https://svelte.dev/e/effect_update_depth_exceeded")).toContain("effect update depth exceeded");
  });

  it("still hides every other address", () => {
    expect(plainText("GET http://127.0.0.1:54316/api/v1/x failed")).toBe("GET this request failed");
  });
});
