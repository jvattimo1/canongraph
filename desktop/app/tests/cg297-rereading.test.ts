// cg297: re-reading on screen. A statement carries its mark; only a stated one opens its source; every
// statement has "Not right"; the changes line is closed and has Undo; no word "conflict" or "dream".
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { EARLIER_VERSION_WORDS, lastRunWithChanges, rereadingLine, UNDERSTANDING_MARKS } from "../src/lib/overview";

const read = (p: string) => readFileSync(new URL(p, import.meta.url), "utf8");

describe("the understanding block", () => {
  const src = read("../src/screens/Overview.svelte");
  it("marks every statement and offers Not right", () => {
    expect(src).toContain('data-testid="statement-mark"');
    expect(src).toContain('data-testid="statement-notright"');
    expect(UNDERSTANDING_MARKS).toEqual({ stated: "Stated", note: "From a note", deduced: "Deduced", assumed: "Assumed" });
  });
  it("opens a source only for a stated statement or one from a note", () => {
    expect(src).toMatch(/\(s\.mark === "stated" \|\| s\.mark === "note"\) && s\.source/);
    expect(src.match(/statement-open/g)?.length).toBe(1);
  });
  it("keeps the changes closed, with Undo and Undo this run", () => {
    expect(src).toMatch(/<details class="u-changes"(?![^>]*\bopen\b)/);
    expect(src).toContain('data-testid="rereading-undo"');
    expect(src).toContain('data-testid="rereading-undo-run"');
  });
  it("says 'from an earlier version' beside a statement whose only source has a later version (cg305)", () => {
    expect(EARLIER_VERSION_WORDS).toBe("from an earlier version");
    expect(src).toMatch(/\{#if s\.earlier\}<span[^>]*data-testid="statement-earlier">\{EARLIER_VERSION_WORDS\}/);
  });
  it("uses textContent-safe text, never innerHTML", () => {
    expect(src).not.toContain("{@html");
  });
});

describe("the closed line", () => {
  it("counts and dates", () => {
    expect(rereadingLine({ n: 1, since: null, recent: [], runs: [] })).toBe("Re-reading: 1 change");
    expect(rereadingLine({ n: 3, since: "2026-12-08", recent: [], runs: [] })).toMatch(/^Re-reading: 3 changes since /);
  });
  it("names the newest run that still has something to undo", () => {
    const c = { n: 1, since: null, runs: [], recent: [
      { id: "a", run: "r2", at: "", kind: "", summary: "", evidence: [], undone: true },
      { id: "b", run: "r1", at: "", kind: "", summary: "", evidence: [], undone: false }] };
    expect(lastRunWithChanges(c)).toBe("r1");
  });
});

describe("plain words", () => {
  it.each(["../src/components/RereadingPanel.svelte", "../src/components/Connections.svelte", "../src/screens/Overview.svelte"])(
    "%s has no 'dream' and the new parts no 'conflict'", (f) => {
      const t = read(f);
      expect(t.toLowerCase()).not.toContain("dream");
      if (!f.includes("Overview")) expect(t.toLowerCase()).not.toContain("conflict");
    });
  it("Settings shows the switch, limits, Re-read now and the runs", () => {
    const t = read("../src/components/RereadingPanel.svelte");
    for (const id of ["rereading-on", "rereading-per-run", "rereading-per-day", "rereading-now", "rereading-runs"]) expect(t).toContain(id);
    expect(read("../src/screens/Settings.svelte")).toContain('<RereadingPanel part="does" />');
  });
  it("says, where a project keeps its calls on this Mac, that notes written by hand about a call are still sent (cg299)", () => {
    expect(read("../src/components/RereadingPanel.svelte")).toMatch(/st\.calls_kept_note[\s\S]*rereading-calls-kept/);
  });
  it("asks for the agreement to Reading's current wording before the switch (cg298)", () => {
    const t = read("../src/components/RereadingPanel.svelte");
    expect(t).toMatch(/!st\.agreed && st\.agreement[\s\S]*rereading-agreement[\s\S]*rereading-agree"[\s\S]*rereading-on/);
    expect(t).toContain("agree: st?.agreement?.version");
  });
});
