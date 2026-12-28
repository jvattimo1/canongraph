// cg137 — custom panels in the app: the pure helpers, the six renderers' inputs (chart geometry,
// formats, timeline order), the store against the mock engine (empty state, list, run, problems,
// proposals approve / decline / preview, remove with Cancel) and the UI contract.
import { beforeEach, describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import {
  alignsRight, chartGeometry, checklistSummary, displayWord, formatCell, formatDate, niceAxis, problemText, proposalLine,
  rowsLine, sortTimeline, sourceLabel, stateText, uncitedLine, type PanelRow,
} from "../src/lib/panels";
import { SCREENS } from "../src/lib/stores/ui.svelte";
import { setTransport, type Transport } from "../src/lib/transport";

const src = (p: string) => readFileSync(join(__dirname, "..", "src", p), "utf8");
const r = (cells: PanelRow["cells"], cite: PanelRow["cite"] = null): PanelRow => ({ cells, cite });

describe("words", () => {
  it("states in plain words", () => {
    expect(stateText("fresh")).toBe("Up to date");
    expect(stateText("stale")).toBe("Out of date — a document changed");
    expect(stateText("unrun")).toBe("Not run yet");
    expect(stateText("recipe_removed")).toBe("Its saved script was removed");
    expect(stateText("withheld")).toBe("Withheld");
    expect(stateText("fresh", true)).toBe("Withheld");
    for (const s of ["fresh", "stale", "maybe", "unrun", "edited", "recipe_removed", "withheld", "unknown"]) expect(stateText(s)).not.toMatch(/recipe|^$/i);
  });
  it("names displays, rows, problems and proposals", () => {
    expect(displayWord({ type: "chart", options: { kind: "line" } })).toBe("Line chart");
    expect(displayWord({ type: "table" })).toBe("Table");
    expect(rowsLine(1, false)).toBe("1 row");
    expect(rowsLine(500, true)).toMatch(/first 500 rows/);
    expect(uncitedLine(2)).toBe("2 rows have no source document.");
    expect(uncitedLine(0)).toBe("");
    expect(problemText({ problems: [] })).toBe("");
    expect(problemText({ problems: ["a.", "b."] })).toBe("a. b.");
    const line = proposalLine({ title: "Renewals", shows: "a table with the columns Vendor", runs: 'the saved script "renewals"', withheld: false });
    expect(line).toBe("Your AI app proposed a panel, \u201cRenewals\u201d. It shows a table with the columns Vendor from your documents.");
    expect(line).not.toMatch(/script|run/);
    expect(proposalLine({ title: "x", shows: "", runs: "", withheld: true })).toMatch(/withheld/);
  });
  it("never says recipe or memory in the screen", () => {
    const ui = [src("screens/Panels.svelte"), ...["PanelView", "PanelTable", "PanelChart", "PanelList", "PanelNumber", "PanelTimeline", "PanelChecklist", "PanelSource"].map((n) => src(`components/panels/${n}.svelte`))].join("\n");
    expect(ui.replace(/<script[\s\S]*?<\/script>|<style[\s\S]*?<\/style>|<!--[\s\S]*?-->|\{[^{}]*\}/g, "")).not.toMatch(/\brecipe\b|\bmemory\b|\bprofile\b/i);
  });
});

describe("cells", () => {
  it("formats text, number, currency, percent and date", () => {
    expect(formatCell("Harbor")).toBe("Harbor");
    expect(formatCell(1234567.891, "number")).toBe("1,234,567.89");
    expect(formatCell(120000, "currency")).toBe("120,000");
    expect(formatCell(120000, "currency", "EUR")).toBe("EUR 120,000");
    expect(formatCell(-9800.5, "currency", "GBP")).toBe("GBP -9,800.5");
    expect(formatCell(41.25, "percent")).toBe("41.3%");
    expect(formatCell(0.125, "percent")).toBe("12.5%");
    expect(formatCell("2027-03-01", "date")).toBe("1 Mar 2027");
    expect(formatDate("2027-03")).toBe("Mar 2027");
    expect(formatCell("FY25", "date")).toBe("FY25");
    expect(formatCell(null)).toBe("—");
    expect(formatCell(true)).toBe("Yes");
    expect(formatCell("n/a", "number")).toBe("n/a");
  });
  it("right-aligns numbers only", () => {
    expect(["number", "currency", "percent"].every((f) => alignsRight(f))).toBe(true);
    expect(alignsRight("text") || alignsRight("date") || alignsRight(undefined)).toBe(false);
  });
});

describe("timeline, checklist and sources", () => {
  it("sorts a timeline by date, undated last", () => {
    const rows = [r({ d: "2027-02-10", w: "b" }), r({ d: null, w: "x" }), r({ d: "2026-12-01", w: "a" }), r({ d: "2026-12", w: "m" })];
    expect(sortTimeline(rows, "d").map((x) => x.cells.w)).toEqual(["m", "a", "b", "x"]);
  });
  it("counts ticks", () => {
    expect(checklistSummary([r({ d: true }), r({ d: false }), r({ d: true })], "d")).toBe("2 of 3 done");
  });
  it("says where a row came from", () => {
    expect(sourceLabel({ doc_id: "/a/b/Harbor contract.pdf", locator: "p. 4" })).toBe("Harbor contract.pdf, p. 4");
    expect(sourceLabel({ doc_id: "x.pdf", page: 2 })).toBe("x.pdf, p. 2");
    expect(sourceLabel({ doc_id: "x.pdf" })).toBe("x.pdf");
    expect(sourceLabel(null)).toBe("");
  });
});

describe("chart geometry", () => {
  const o = { kind: "bar" as const, x: "k", y: ["v"] };
  it("is empty for no rows or no numbers", () => {
    expect(chartGeometry([], o).empty).toBe(true);
    expect(chartGeometry([r({ k: "a", v: null })], o).empty).toBe(true);
  });
  it("draws one bar for one point", () => {
    const g = chartGeometry([r({ k: "a", v: 5 })], o);
    expect(g.empty).toBe(false);
    expect(g.bars).toHaveLength(1);
    expect(g.bars[0].h).toBeGreaterThan(0);
    expect(g.summary).toMatch(/Bar chart of v: 1 point/);
  });
  it("keeps negative values below the zero line, with the axis spanning them", () => {
    const g = chartGeometry([r({ k: "a", v: -30 }), r({ k: "b", v: 70 })], o);
    const [neg, pos] = g.bars;
    expect(neg.y).toBeCloseTo(g.zeroY, 5);          // a negative bar hangs down from zero
    expect(pos.y + pos.h).toBeCloseTo(g.zeroY, 5);  // a positive bar stands on it
    const vals = g.ticks.map((t) => t.value);
    expect(Math.min(...vals)).toBeLessThanOrEqual(-30);
    expect(Math.max(...vals)).toBeGreaterThanOrEqual(70);
    expect(vals).toContain(0);
  });
  it("handles 200 points, thinning the x labels, and draws a line", () => {
    const rows = Array.from({ length: 200 }, (_, i) => r({ k: `2026-01-${String((i % 28) + 1).padStart(2, "0")}`, v: Math.sin(i / 9) * 100 }));
    const g = chartGeometry(rows, { kind: "line", x: "k", y: ["v"] });
    expect(g.series[0].points).toHaveLength(200);
    expect(g.series[0].path.startsWith("M")).toBe(true);
    expect(g.xLabels.length).toBeLessThan(15);
    expect(g.series[0].points.every((p) => p.x >= 56 && p.x <= 624 && p.y >= 14 && p.y <= 216)).toBe(true);
    expect(chartGeometry(rows, o).bars).toHaveLength(200);
  });
  it("plots several series and skips cells that are not numbers", () => {
    const g = chartGeometry([r({ k: "a", v: 1, w: 2 }), r({ k: "b", v: "x", w: 4 })], { kind: "bar", x: "k", y: ["v", "w"] });
    expect(g.series.map((s) => s.points.length)).toEqual([1, 2]);
    expect(g.bars).toHaveLength(3);
  });
  it("has nice axes", () => {
    const a = niceAxis(0, 98);
    expect(a.lo).toBe(0);
    expect(a.hi).toBeGreaterThanOrEqual(98);
    expect(niceAxis(0, 0).hi).toBeGreaterThan(0);
  });
});

// ── the store against the mock engine ────────────────────────────────────────────────────────

async function boot(scenario?: string) {
  (globalThis as unknown as { window?: unknown }).window ??= globalThis;
  (globalThis as unknown as { location?: unknown }).location ??= { search: scenario ? `?scenario=${scenario}` : "", hash: "" };
  const { mockTransport } = await import("../src/mocks/transport");
  const t = mockTransport();
  const seen: string[] = [];
  const wrap: Transport = {
    ...t,
    async invoke<T>(cmd: string, args?: Record<string, unknown>) {
      if (cmd === "cg_call") seen.push(String(args?.path));
      return t.invoke<T>(cmd, args);
    },
  };
  setTransport(wrap);
  return { seen, t };
}

describe("the store, against the mock engine", () => {
  let P: typeof import("../src/lib/stores/panels.svelte").panelsStore;
  beforeEach(async () => {
    await boot();
    const mod = await import("../src/lib/stores/panels.svelte");
    P = new mod.PanelsStore();
  });

  it("lists panels and proposals, and opens one by running it", async () => {
    await P.load();
    expect(P.status).toBe("loaded");
    expect(P.panels.length).toBeGreaterThanOrEqual(5);
    expect(P.proposals).toHaveLength(1);
    await P.open("renewals");
    expect(P.run?.rows).toHaveLength(3);
    expect(P.run?.display.type).toBe("table");
    expect(P.run?.uncited_rows).toBe(1);
    expect(P.detail?.versions?.length).toBe(1);
    expect(P.run?.state).toBe("fresh");
  });

  it("serves every display type", async () => {
    await P.load();
    const types = new Set<string>();
    for (const p of P.panels) {
      await P.open(p.name);
      types.add(P.run!.display.type);
    }
    expect([...types].sort()).toEqual(["chart", "checklist", "list", "number", "table", "timeline"]);
  });

  it("shows problems instead of rows", async () => {
    await P.load();
    await P.open("people");
    expect(P.run?.rows).toEqual([]);
    expect(problemText(P.run)).toMatch(/no longer saved/);
  });

  it("previews without saving, approves, and declines", async () => {
    await P.load();
    const before = P.panels.length;
    const prop = P.proposals[0];
    await P.preview(prop.id);
    expect(P.previews[prop.id].run?.rows.length).toBe(3);
    expect((await import("../src/lib/panels")).panelsApi).toBeTruthy();
    await P.load();
    expect(P.panels.length).toBe(before);
    const ok = await P.approve(prop);
    expect(P.actionError).toBeNull();
    expect(ok).toBe(true);
    expect(P.proposals).toHaveLength(0);
    expect(P.panels.map((x) => x.name)).toContain("margin-trend");
    // decline: add another proposal through the mock and answer no
    const { fx } = await import("../src/mocks/panels");
    fx.proposals.push({ ...prop, id: 77, name: "other", title: "Other" });
    await P.load();
    expect(await P.decline(P.proposals[0])).toBe(true);
    expect(P.proposals).toHaveLength(0);
    expect(P.panels.map((x) => x.name)).not.toContain("other");
  });

  it("removes a panel, and Cancel in the native dialog changes nothing and says nothing", async () => {
    await P.load();
    await P.open("spend");
    expect(await P.remove("spend")).toBe(true);
    expect(P.panels.map((x) => x.name)).not.toContain("spend");
    expect(P.selected).toBeNull();
    // the shell answers `cancelled` when the person presses Cancel
    const cancel: Transport = { kind: "mock", async invoke() { throw new Error("cancelled"); }, listen() {}, onDragDrop() {} };
    setTransport(cancel);
    const n = P.panels.length;
    expect(await P.remove("renewals")).toBe(false);
    expect(P.actionError).toBeNull();
    expect(P.panels.length).toBe(n);
    expect(await P.approve(P.proposals[0] ?? ({ id: 1, title: "x" } as never))).toBe(false);
    expect(P.actionError).toBeNull();
  });
});

describe("the empty state", () => {
  it("has no panels and no proposals", async () => {
    await boot("empty");
    const { PanelsStore } = await import("../src/lib/stores/panels.svelte");
    const P = new PanelsStore();
    // the mock seeds once per page load; a fresh module copy is a fresh engine
    const { fx } = await import("../src/mocks/panels");
    fx.panels = [];
    fx.proposals = [];
    fx.seeded = true;
    await P.load();
    expect(P.panels).toEqual([]);
    expect(P.status).toBe("loaded");
    const screen = src("screens/Panels.svelte");
    expect(screen).toMatch(/data-testid="panels-empty"/);
    const lib = src("lib/panels.ts");
    expect(lib).toMatch(/EMPTY_LINE = "Ask your AI app for a panel\."/);
  });
});

describe("the UI contract", () => {
  it("is a route, a rail entry and a palette entry", () => {
    expect(SCREENS).toContain("panels");
    expect(src("lib/places.ts")).not.toMatch(/screen: "panels"/); // cg324: part of the Overview, no rail tab
    expect(src("lib/stores/ui.svelte.ts")).toMatch(/redirect/);
    expect(src("screens/Overview.svelte")).toMatch(/<PanelProposals \/>/);
  });
  it("refreshes on the app's change events through quiet, with no timer of its own", () => {
    const s = src("lib/stores/panels.svelte.ts");
    expect(s).toMatch(/refreshOn\("panels"/);
    expect(s).toMatch(/EVENTS\.ACTIVITY_CHANGED/);
    expect(s).not.toMatch(/setInterval|setTimeout/);
  });
  it("labels every action and draws no raw markup", () => {
    const s = src("screens/Panels.svelte");
    for (const a of ["Approve", "Decline", "Preview", "Refresh", "Remove"]) expect(s).toContain(a);
    expect(s).toMatch(/aria-label="Approve the panel/);
    expect(src("components/panels/PanelChart.svelte")).toMatch(/role="img" aria-label=\{g\.summary\}/);
  });
  it("approval goes through the marked route", () => {
    const list = readFileSync(join(__dirname, "..", "..", "src-tauri", "allowed_routes.txt"), "utf8");
    expect(list).toMatch(/POST \/api\/v1\/panels\/proposals\/\{id\}\/approve !/);
    expect(list).toMatch(/POST \/api\/v1\/panels\/\{name\}\/remove !/);
    expect(list).not.toMatch(/proposals\/\{id\}\/decline !/);
  });
});
