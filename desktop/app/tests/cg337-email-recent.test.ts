// cg337 — "Copy as email" on a call's summary, and the Overview's quiet "recent changes" line.
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { moreLine, recentLine, whenText, type RecentChange } from "../src/lib/direct";

const src = (p: string) => readFileSync(new URL(p, import.meta.url), "utf8");
const row = (o: Partial<RecentChange> = {}): RecentChange => ({ id: "pr1", by: "Larch app", at: "2026-12-05T10:00:00", text: "a note on Alder", undone: false, undo: true, ...o });

describe("Copy as email", () => {
  const comp = src("../src/components/CallSummary.svelte");
  it("copies the engine's text, and says so when the clipboard refuses", () => {
    expect(comp).toMatch(/navigator\.clipboard\.writeText\(t\)/);
    expect(comp).toMatch(/data\?\.email_text/);
    expect(comp).toContain("The clipboard refused. Nothing was copied.");
    expect(comp).toContain(">Copy as email<");
  });
  it("shows no button when the engine sent no text", () => {
    expect(comp).toMatch(/\{#if data\?\.email_text\}\s*<button[^>]*summary-copy-email/);
  });
  it("the page builds no email wording of its own", () => {
    expect(comp).not.toMatch(/Hi all|Subject:/);
  });
  it("the type carries the field", () => {
    expect(src("../src/lib/recorder.ts")).toMatch(/email_text\?: string/);
  });
});

describe("the recent changes line", () => {
  it("words the first row", () => {
    expect(recentLine(row())).toBe("Added by an AI app without asking: a note on Alder · 5 Dec");
    expect(recentLine(row({ at: null, text: "" }))).toBe("Added by an AI app without asking: a change to the page");
    expect(whenText("not a date")).toBe("");
  });
  it("collapses the others behind 'and N more'", () => {
    expect(moreLine(0)).toBe("");
    expect(moreLine(2)).toBe("and 2 more");
  });
  it("is drawn near the top only when the list is not empty, and Undo is the block mark's call", () => {
    const o = src("../src/screens/Overview.svelte");
    expect(o).toMatch(/\{#if o\.recent_changes\?\.length\}<RecentChanges rows=\{o\.recent_changes\} onundo=\{\(id\) => void S\.undoDirect\(id\)\}/);
    expect(o.indexOf("<RecentChanges")).toBeLessThan(o.indexOf('data-testid="overview-tabs"'));
    const c = src("../src/components/overview/RecentChanges.svelte");
    expect(c).toMatch(/r\.undone/);
    expect(c).toContain(">Undone<");
    expect(c).toMatch(/else if r\.undo/);
    expect(c).not.toMatch(/innerHTML|\{@html/);
  });
});
