// cg171 — the Overview as a page you build on: the layout model is pure. Invented names only.
// Deliberate break (applied, failed, reverted): resolveLayout ignoring `hidden` on a saved tab → three
// tests failed ("restore the default", "a hidden default tab stays hidden", "…remembered for when it has").
import { describe, expect, it } from "vitest";
import { DEFAULT_TAB_DEFS, type SavedLayout } from "../src/lib/overview";
import * as L from "../src/lib/overviewLayout";

const all = () => L.defaultTabs(DEFAULT_TAB_DEFS, () => true);
const ids = (t: L.Tab[]) => t.map((x) => x.id);

describe("default tabs", () => {
  it("come in the design's order, and a block with nothing to show is left out", () => {
    expect(ids(all())).toEqual(["glance", "financials", "technology", "locations", "customers", "people", "vendors", "requests", "week"]);
    const noVendors = L.defaultTabs(DEFAULT_TAB_DEFS, (k) => k !== "vendors");
    expect(ids(noVendors)).not.toContain("vendors");
    const half = L.defaultTabs(DEFAULT_TAB_DEFS, (k) => k === "products" || k === "tiles");
    expect(half.find((t) => t.id === "customers")!.blocks.map((b) => b.key)).toEqual(["products"]);
  });
});

describe("edits", () => {
  it("add a tab and a block; ids are new", () => {
    const a = L.addTab(all(), "  My watch ");
    expect(a.tabs.at(-1)).toMatchObject({ id: a.id, title: "My watch", builtin: false, hidden: false, blocks: [] });
    const b = L.addBlock(a.tabs, a.id, { kind: "note", text: "hello" });
    const c = L.addBlock(b.tabs, a.id, { kind: "note", text: "again" });
    expect(b.id).not.toBe(c.id);
    expect(c.tabs.find((t) => t.id === a.id)!.blocks).toHaveLength(2);
    expect(L.addBlock(all(), "nope", { kind: "note" }).tabs).toEqual(all());
  });
  it("remove: yours goes, the app's is hidden", () => {
    const a = L.addTab(all(), "Mine");
    const b = L.addBlock(a.tabs, a.id, { kind: "note", text: "x" });
    expect(L.removeBlock(b.tabs, a.id, b.id).find((t) => t.id === a.id)!.blocks).toEqual([]);
    const g = L.removeBlock(all(), "glance", "b:tiles").find((t) => t.id === "glance")!;
    expect(g.blocks.find((x) => x.id === "b:tiles")).toMatchObject({ hidden: true });
    expect(L.removeTab(all(), "financials").find((t) => t.id === "financials")!.hidden).toBe(true);
    expect(L.removeTab(a.tabs, a.id).some((t) => t.id === a.id)).toBe(false);
  });
  it("reorder tabs and blocks past hidden ones; the ends do not wrap", () => {
    let t = L.moveTab(all(), "technology", -1);
    expect(ids(t).slice(0, 3)).toEqual(["glance", "technology", "financials"]);
    t = L.hideTab(all(), "financials");
    expect(ids(L.moveTab(t, "technology", -1)).slice(0, 3)).toEqual(["technology", "glance", "financials"]); // swaps with the next tab that is shown, past the hidden one
    expect(ids(L.moveTab(all(), "glance", -1))).toEqual(ids(all()));
    expect(ids(L.moveTab(all(), "week", 1))).toEqual(ids(all()));
    const g = L.moveBlock(all(), "glance", "b:keydates", -1).find((x) => x.id === "glance")!;
    expect(g.blocks.map((b) => b.key).slice(0, 4)).toEqual(["reading", "tiles", "keydates", "keydocs"]);
    expect(ids(L.placeTab(all(), "vendors", "financials")).slice(0, 3)).toEqual(["glance", "vendors", "financials"]);
    expect(L.placeBlock(all(), "glance", "b:newsince", "b:tiles").find((x) => x.id === "glance")!.blocks.map((b) => b.key).slice(0, 3)).toEqual(["reading", "newsince", "tiles"]);
  });
  it("width, hide, show, rename", () => {
    expect(L.setWidth(all(), "glance", "b:keydocs", "full").find((t) => t.id === "glance")!.blocks.find((b) => b.id === "b:keydocs")!.width).toBe("full");
    const h = L.hideBlock(all(), "glance", "b:keydates");
    expect(L.shownBlocks(h.find((t) => t.id === "glance")!).map((b) => b.key)).not.toContain("keydates");
    expect(L.showBlock(h, "glance", "b:keydates").find((t) => t.id === "glance")!.blocks.every((b) => !b.hidden)).toBe(true);
    expect(L.renameTab(all(), "customers", " Customers ").find((t) => t.id === "customers")!.title).toBe("Customers");
    expect(L.renameTab(all(), "customers", "   ")).toEqual(all());
    expect(L.shownTabs(L.hideTab(all(), "vendors"), false).map((t) => t.id)).not.toContain("vendors");
    expect(L.shownTabs(L.hideTab(all(), "vendors"), true).map((t) => t.id)).toContain("vendors");
  });
});

describe("saved layout", () => {
  it("restore the default layout is null saved: the app's tabs come back untouched", () => {
    const edited = L.renameTab(L.hideTab(all(), "technology"), "customers", "Customers");
    const saved = L.toSaved(edited, null);
    expect(L.resolveLayout(all(), saved)).toEqual(edited);
    expect(L.resolveLayout(all(), null)).toEqual(all());
    expect(L.isDefaultLayout(all(), all())).toBe(true);
    expect(L.isDefaultLayout(edited, all())).toBe(false);
  });
  it("a hidden default tab stays hidden when the app adds facts", () => {
    // the person hid Vendors while it had facts; it also had a rename on Locations
    const hidden = L.renameTab(L.hideTab(all(), "vendors"), "locations", "Sites");
    const saved = L.toSaved(hidden, null);
    // later the app finds Technology facts too (it had none when the layout was saved)
    const before = L.defaultTabs(DEFAULT_TAB_DEFS, (k) => k !== "technology");
    const savedBefore = L.toSaved(L.hideTab(before, "vendors"), null);
    const after = L.resolveLayout(all(), savedBefore);
    expect(after.find((t) => t.id === "vendors")!.hidden).toBe(true);
    expect(ids(after).indexOf("technology")).toBe(ids(after).indexOf("financials") + 1); // at its default place
    expect(after.find((t) => t.id === "technology")!.hidden).toBe(false);
    expect(L.resolveLayout(all(), saved).find((t) => t.id === "locations")!.title).toBe("Sites");
  });
  it("a hidden default tab with nothing to show now is remembered for when it has", () => {
    const first = L.toSaved(L.hideTab(all(), "vendors"), null);
    const without = L.defaultTabs(DEFAULT_TAB_DEFS, (k) => k !== "vendors");
    expect(ids(L.resolveLayout(without, first))).not.toContain("vendors");
    const second = L.toSaved(L.resolveLayout(without, first), first); // an edit made meanwhile
    expect(second.tabs.find((t) => t.id === "vendors")?.hidden).toBe(true);
    expect(L.resolveLayout(all(), second).find((t) => t.id === "vendors")!.hidden).toBe(true);
  });
  it("the person's own tabs and blocks survive a merge, and a new default block takes its default place", () => {
    const a = L.addTab(all(), "Watch");
    const b = L.addBlock(a.tabs, a.id, { kind: "question", question: "Who signs?", shape: "value" });
    const saved = L.toSaved(b.tabs, null);
    const back = L.resolveLayout(all(), saved);
    expect(back.at(-1)).toMatchObject({ id: a.id, builtin: false });
    expect(back.at(-1)!.blocks[0]).toMatchObject({ kind: "question", question: "Who signs?", shape: "value" });
    // key dates did not exist when the person saved; now they do: after Key documents
    const noDates = L.defaultTabs(DEFAULT_TAB_DEFS, (k) => k !== "keydates");
    const s2 = L.toSaved(L.moveBlock(noDates, "glance", "b:keydocs", 1), null);
    const g = L.resolveLayout(all(), s2).find((t) => t.id === "glance")!;
    expect(g.blocks.map((x) => x.key)).toContain("keydates");
    expect(g.blocks.findIndex((x) => x.key === "keydates")).toBe(g.blocks.findIndex((x) => x.key === "keydocs") + 1);
  });
  it("a saved layout from the engine merges the same way", () => {
    const saved: SavedLayout = { v: 1, tabs: [{ id: "people", blocks: [] }, { id: "glance", title: "Summary", blocks: [{ id: "b:tiles", kind: "builtin", key: "tiles", width: "half" }] }] };
    const t = L.resolveLayout(all(), saved);
    expect(ids(t)[0]).toBe("people");
    expect(ids(t).indexOf("glance")).toBeGreaterThan(0);
    expect(ids(t).sort()).toEqual(ids(all()).sort()); // nothing lost, nothing doubled
    const g = t.find((x) => x.id === "glance")!;
    expect(g.title).toBe("Summary");
    expect(g.blocks.find((b) => b.id === "b:tiles")!.width).toBe("half");
  });
  it("finds the tab that holds a fact, never a hidden one", () => {
    const f = (b: L.Block) => (b.key === "financials" ? ["rev"] : []);
    expect(L.tabOfFact(all(), f, "rev")?.tab.id).toBe("financials");
    expect(L.tabOfFact(L.hideTab(all(), "financials"), f, "rev")).toBeNull();
    expect(L.tabOfFact(all(), f, "zzz")).toBeNull();
  });
});
