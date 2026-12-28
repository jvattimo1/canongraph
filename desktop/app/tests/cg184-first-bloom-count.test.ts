// cg184: the import overlay said "Adding 14 documents" for every import of 14 or more, because the
// title counted the tiles the animation draws (capped at 14), not the documents being added.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const src = readFileSync(new URL("../src/components/FirstBloom.svelte", import.meta.url), "utf8");

describe("the import overlay's count", () => {
  it("is the number of documents queued, not the number of tiles drawn", () => {
    expect(src).toContain("adding = Math.max(1, importer.current.length - before);");
    expect(src).toContain("if (on) adding = Math.max(adding, n - before);"); // a folder still being listed (cg189: only the rows of the project on screen)
    expect(src).toContain("files = importer.current.map((q) => q.name).slice(0, TILES);");
  });
  it("is what the title shows", () => {
    const title = src.slice(src.indexOf('<h2 id="fb-t">'), src.indexOf("</h2>", src.indexOf('<h2 id="fb-t">')));
    expect(title).toContain("adding <= 1");
    expect(title).toContain("adding.toLocaleString()");
    expect(title).not.toContain("files.length");
  });
});
