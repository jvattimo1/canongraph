// cg324 — the strip and its dismissal, panels on the Overview, the old Panels address.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { parseHash } from "../src/lib/stores/ui.svelte";
import { PLACES } from "../src/lib/places";
import { redirect } from "../src/lib/panelsAddress";
import * as L from "../src/lib/overviewLayout";
import { setStripHidden, STRIP_BANNED, STRIP_LINES, stripHidden, visibleLines } from "../src/lib/workspaceStrip";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
const mem = () => { const m = new Map<string, string>(); return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v) }; };

describe("What you can do here", () => {
  it("has four short lines, each with a working control, in plain words", () => {
    expect(STRIP_LINES.length).toBe(4);
    for (const l of STRIP_LINES) {
      expect(l.controls.length).toBeGreaterThan(0);
      const words = (l.text + " " + l.controls.map((c) => c.label).join(" ")).toLowerCase().split(/\W+/);
      for (const w of STRIP_BANNED) expect(words, `${l.id}: ${w}`).not.toContain(w);
    }
    const kinds = STRIP_LINES.flatMap((l) => l.controls.map((c) => c.action));
    expect(kinds).toEqual(expect.arrayContaining(["page", "change", "text", "table", "diagram", "ai"]));
  });
  it("is put away and brought back, and survives storage that fails", () => {
    const s = mem();
    expect(stripHidden(s)).toBe(false);
    setStripHidden(s, true);
    expect(stripHidden(s)).toBe(true);
    setStripHidden(s, false);
    expect(stripHidden(s)).toBe(false);
    expect(stripHidden({ getItem() { throw new Error("no"); }, setItem() {} })).toBe(false);
  });
  it("the change line is off without the box, with the reason", () => {
    expect(visibleLines(false).find((l) => l.id === "change")!.disabled.change).toBeTruthy();
    expect(visibleLines(true).find((l) => l.id === "change")!.disabled.change).toBeUndefined();
  });
  it("the Overview shows it, hides it, brings it back from the page, and uses it as an empty page", () => {
    const o = src("screens/Overview.svelte");
    expect(o).toMatch(/<WhatYouCanDo changeOn=\{!!o.header.change_on\} onact=\{strip\} onhide/);
    expect(o).toMatch(/data-testid="what-show"/);
    expect(o).toMatch(/variant="empty"/);
  });
});

describe("Panels on the Overview", () => {
  it("the rail's Outputs place has no Panels tab", () => {
    expect(PLACES.find((p) => p.id === "outputs")!.tabs.map((t) => t.label)).toEqual(["Templates"]);
  });
  it("the old address lands on the Overview's Panels tab", () => {
    expect(parseHash("#/panels")).toEqual({ screen: "overview", param: "panels" });
    expect(redirect({ screen: "panels", param: null })).toEqual({ screen: "overview", param: "panels" });
    expect(redirect({ screen: "library", param: "x" })).toEqual({ screen: "library", param: "x" });
  });
  it("the Overview shows waiting panels and the saved panels, approved and declined with the same calls", () => {
    expect(src("screens/Overview.svelte")).toMatch(/<PanelProposals \/>/);
    const p = src("components/overview/PanelProposals.svelte");
    expect(p).toMatch(/P\.approve\(p\)/);
    expect(p).toMatch(/P\.decline\(p\)/);
    expect(p).toMatch(/P\.preview\(p\.id\)/);
    expect(src("lib/stores/overview.svelte.ts")).toMatch(/unplaced_panels/);
  });
  it("a panel the app put on its own tab is the app's, so it follows the engine and keeps the person's order", () => {
    const defaults: L.Tab[] = [{ id: "panels", title: "Panels", defaultTitle: "Panels", builtin: true, hidden: false, blocks: [
      { id: "b:panel:a", kind: "panel", panel: "a", width: "full", hidden: false }, { id: "b:panel:b", kind: "panel", panel: "b", width: "full", hidden: false }] }];
    const got = L.resolveLayout(defaults, { tabs: [{ id: "panels", blocks: [{ id: "b:panel:b" }, { id: "b:panel:a" }] }] } as never);
    expect(got[0].blocks.map((b) => b.id)).toEqual(["b:panel:b", "b:panel:a"]);
  });
});

describe("a written section and a diagram on the page", () => {
  it("the page draws a written section without raw markup and a diagram from its data", () => {
    expect(src("components/overview/TextView.svelte")).not.toMatch(/\{@html/);
    expect(src("components/overview/DiagramView.svelte")).not.toMatch(/\{@html/);
    expect(src("components/overview/DiagramView.svelte")).toMatch(/tabindex=\{src \? 0 : -1\}/);
    expect(src("components/overview/DiagramView.svelte")).toMatch(/ui\.go\("library"/);
  });
  it("saving the content is a block_edit that carries it", () => {
    const tabs: L.Tab[] = [{ id: "t", title: "T", defaultTitle: "T", builtin: false, hidden: false, blocks: [{ id: "x1", kind: "text", width: "full", hidden: false, content: { blocks: [] } }] }];
    const edited = L.applyOps(tabs, [{ op: "block_edit", block: "x1", content: { blocks: [{ t: "h", text: "Hi" }] } }]);
    expect(edited[0].blocks[0].content).toEqual({ blocks: [{ t: "h", text: "Hi" }] });
    const ops = L.diffOps(tabs, edited);
    expect(ops).toEqual([expect.objectContaining({ op: "block_edit", block: "x1", content: { blocks: [{ t: "h", text: "Hi" }] } })]);
  });
});

// cg331 — the strip is one compact row with plain labels; the empty state keeps the four lines
import { STRIP_COMPACT_LABELS, STRIP_HIDE_LABEL } from "../src/lib/workspaceStrip";
describe("cg331 compact strip", () => {
  it("plain labels, and Hide", () => {
    expect(Object.values(STRIP_COMPACT_LABELS)).toEqual(["Add a page", "Ask for a change", "Written section", "Table", "Diagram", "Ask your AI app"]);
    expect(STRIP_HIDE_LABEL).toBe("Hide");
    expect(STRIP_LINES).toHaveLength(4);
  });
});
