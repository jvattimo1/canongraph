// cg216 — the review of cg211: the page's own defects, each with the test that fails without its fix.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

describe("the file control's Move", () => {
  const src = readFileSync("src/screens/Calls.svelte", "utf8");
  it("a call that is in a project is moved (taken out, then filed), never filed into a second project", () => {
    const fn = /async function fileOne\([^)]*\)[^{]*\{([\s\S]*?)\n  \}/.exec(src)?.[1] ?? "";
    expect(fn).toMatch(/c\.project \? await L\.move\(/);
    // the control hands fileOne the project the open call is in
    expect(src).toMatch(/onfile=\{\(p\) => void fileOne\(.*project: d\.project \?\? C\.selectedProject \?\? memory\.active \}, p\)\}/);
  });
});

describe("what this call was", () => {
  it("the said sentences are drawn with their minute at the end, opening the transcript there", () => {
    const src = readFileSync("src/components/CallSummary.svelte", "utf8");
    expect(src).toMatch(/\{#each rest\.items as h, i \(i\)\}\s*<li><span class="t">\{@render text\(h\.text\)\}<\/span>\{@render min\(h\.minute\)\}<\/li>/);
    expect(src).toMatch(/\{#snippet min\(m[^)]*\)\}\{#if m\}<button[^>]*onclick=\{\(\) => onjump\(m\)\}/);
  });
});
