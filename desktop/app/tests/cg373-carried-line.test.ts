// cg373 — "Set up like your last project of this kind. Undo": the line (it names no project), the one call behind
// Undo, and its place on the page (Undo only for a reader who may write).
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { carriedLine } from "../src/lib/overview";

const src = (p: string) => readFileSync(join(__dirname, "..", "src", p), "utf8");

describe("cg373 carried line", () => {
  it("says it was set up like the last project of this kind, and names none", () => {
    const line = carriedLine({ at: "2026-12-16T10:00:00Z", items: { tabs: 2 }, undo: true });
    expect(line).toBe("Set up like your last project of this kind.");
  });
  it("is absent when the page is not set up like another project", () => {
    expect(carriedLine(null)).toBeNull();
    expect(carriedLine(undefined)).toBeNull();
  });
  it("Undo is the one engine call, and the screen shows it only when the engine says this reader may", () => {
    expect(src("lib/stores/overview.svelte.ts")).toContain('"/api/v1/overview/carried/undo"');
    const screen = src("screens/Overview.svelte");
    expect(screen).toContain('data-testid="carried-line"');
    expect(screen).toMatch(/\{#if o\.carried\?\.undo\}[^{]*<button[^>]*data-testid="carried-undo"[^>]*onclick=\{\(\) => void S\.undoCarried\(\)\}>Undo</);
    expect(screen).not.toMatch(/carried[^\n]*\{@html/);
  });
  it("the doc comment of hideMeasure is on hideMeasure", () => {
    const store = src("lib/stores/overview.svelte.ts");
    expect(store).toMatch(/\/\*\* "not a key measure"[^\n]*\*\/\n  async hideMeasure/);
  });
});
