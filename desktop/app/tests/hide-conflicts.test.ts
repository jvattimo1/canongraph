// The Conflicts feature is paused (0 of 30 flagged disagreements confirmed on real projects): with the
// one switch (src/lib/features.ts) OFF, which is how the app ships, a person sees no conflict text,
// link, count or screen anywhere, and cannot reach the Conflicts screen. Nothing is deleted: with the
// switch ON everything is as it was (the rest of the suite runs that way, see tests/setup-conflicts-on.ts).
// Invented names only.
import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render } from "svelte/server";

vi.mock("../src/lib/api", async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  call: () => Promise.resolve({}),
}));

import { conflictsShown, setConflictsShown } from "../src/lib/features";
import { parseHash, ui } from "../src/lib/stores/ui.svelte";
import {
  earlierText, newLineCount, sectionsOf, visibleBriefing, withoutConflicts, judgeText, showPossible,
  type Briefing, type DisagreeLine,
} from "../src/lib/briefing";
import { conflictDoc, headline, hiddenCount, shownLines, visibleChanges, type ChangeSet } from "../src/lib/whatChanged";
import { sinceHasNews, sinceHeadline, sinceTotals } from "../src/lib/since";
import { conflictLine } from "../src/lib/graph/inspect";
import { visibleWeek, copyText, type WeekView } from "../src/lib/week";
import { hasContent } from "../src/lib/overview";
import { periodNoteText } from "../src/lib/calls";
import { BEATS, CHECKLIST, STEPS, refreshTutorial } from "../src/lib/tutorial/steps";
import { insightsStore } from "../src/lib/stores/insights.svelte";
import WhatChangedCard from "../src/components/WhatChangedCard.svelte";
import Shortcuts from "../src/components/Shortcuts.svelte";
import WorldPicker from "../src/components/WorldPicker.svelte";
import SinceCard from "../src/components/SinceCard.svelte";
import { since } from "../src/lib/stores/since.svelte";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
const at = (d: number) => new Date(2026, 10, d, 12, 0).toISOString();

const off = () => { setConflictsShown(false); refreshTutorial(); };
const on = () => { setConflictsShown(true); refreshTutorial(); };
beforeEach(off);
afterEach(on);

function dis(id: string): DisagreeLine {
  return {
    id, question: `Is the Cedar lease 5 or 6 years (${id})?`, new: true, since: at(20), returned: null, entity_id: "e_cedar", aspect: id,
    sides: [
      { value: "5", document: "Cedar Lease.pdf", doc_id: "Cedar Lease.pdf", date: at(10), where: "p.2", quote: "five years" },
      { value: "6", document: "Aspen Summary.pdf", doc_id: "Aspen Summary.pdf", date: at(11), where: "p.1", quote: "six years" },
    ],
  };
}
function brief(): Briefing {
  return {
    header: { project: "Aspen", since: at(27), as_of: at(30), coverage: { read: 10, total: 10 }, state: "ready", judge: { checked: 3, of: 9, running: false } },
    arrived: [{ id: "i1", count: 4, at: at(28), from: "folder" }],
    disagrees: [dis("d1")], still_open: [dis("o1")], more_open: 4, possible: 7,
    earlier: { at: at(20), arrived: [{ id: "i0", count: 2, at: at(19), from: "folder" }], disagrees: [dis("d0")] },
    working: null,
  };
}
function changes(): ChangeSet {
  return {
    import_id: "imp1", at: at(28), first_event_id: 1, last_event_id: 2, more: 0, conflicts_checked: false,
    documents: [{ doc_id: "Cedar Lease.pdf", name: "Cedar Lease.pdf" }],
    counts: { changed: 1, conflicts: 2, explained: 1, new_figures: 3 },
    lines: [
      { kind: "changed", score: 1, text: "Cedar rent moved from 4 to 5.", doc_id: "Cedar Lease.pdf" },
      { kind: "conflict", score: 3, text: "Cedar rent: 5 conflicts with 6.", doc_id: "Cedar Lease.pdf", citations: [{ doc_id: "Aspen Summary.pdf", document: "Aspen Summary.pdf", quote: "six" } as never] },
      { kind: "explained", score: 2, text: "Cedar rent: 5 vs 5.0, rounding." },
      { kind: "new_figure", score: 1, text: "Cedar deposit: 2." },
    ],
  };
}
const NO_CONFLICT_TEXT = /conflict|disagree|contradict|differ across/i;

describe("the switch", () => {
  it("is off unless a test (or a later release) turns it on", () => {
    expect(src("lib/features.ts")).toMatch(/let shown = false;/);
    setConflictsShown(false);
    expect(conflictsShown()).toBe(false);
  });
});

describe("the Conflicts screen cannot be reached while it is off", () => {
  it("ui.go('conflicts') falls back to the default screen", () => {
    ui.go("ask");
    ui.go("conflicts");
    expect(ui.route.screen).toBe("ask");
    ui.go("library");
    ui.go("conflicts", "x");
    expect(ui.route).toEqual({ screen: "ask", param: null });
  });
  it("a saved link to #/conflicts lands on the default screen", () => {
    expect(parseHash("#/conflicts").screen).toBe("ask");
    expect(parseHash("#/conflicts/abc")).toEqual({ screen: "ask", param: null });
  });
  it("the screen is not mounted and ⌘7 does nothing", () => {
    const app = src("App.svelte");
    expect(app).toContain('ui.route.screen === "conflicts" && conflictsShown()}<Conflicts />');
    expect(app).toMatch(/KEYS\[e\.key\] === "conflicts" && !conflictsShown\(\)/);
  });
  it("with the switch on it opens as before", () => {
    on();
    ui.go("conflicts");
    expect(ui.route.screen).toBe("conflicts");
    expect(parseHash("#/conflicts/abc")).toEqual({ screen: "conflicts", param: "abc" });
  });
});

describe("the Briefing", () => {
  it("shows what arrived and nothing about disagreements", () => {
    const b = visibleBriefing(brief());
    expect(b.disagrees).toEqual([]);
    expect(b.still_open).toEqual([]);
    expect(b.more_open).toBe(0);
    expect(b.possible).toBe(0);
    expect(b.earlier?.disagrees).toEqual([]);
    expect(sectionsOf(b).map((s) => s.key)).toEqual(["arrived"]);
    expect(judgeText(b)).toBeNull();
    expect(showPossible(b)).toBe(false);
    expect(newLineCount(b)).toBe(1);
    expect(earlierText(b.earlier)).toBe("Earlier: 2 documents");
  });
  it("with the switch on the briefing is untouched", () => {
    on();
    const raw = brief();
    expect(visibleBriefing(raw)).toBe(raw);
    expect(sectionsOf(raw).map((s) => s.key)).toEqual(["arrived", "disagrees", "still_open"]);
  });
  it("withoutConflicts keeps the rest of the briefing", () => {
    const b = withoutConflicts(brief());
    expect(b.arrived).toHaveLength(1);
    expect(b.header.project).toBe("Aspen");
  });
  it("no link to Conflicts is drawn and the empty-state words do not promise it", () => {
    const s = src("screens/Briefing.svelte");
    expect(s).toContain("visibleBriefing(B.shown)");
    expect(s).toMatch(/conflictsShown\(\) \? "Add documents and the briefing tells you what arrived, where they disagree/);
    // the two links to Conflicts only exist inside lines that need data the visible briefing no longer has
    expect(s).toContain("b.more_open > 0");
    expect(s).toContain("showPossible(b)");
  });
  it("the Overview strip reads the same visible briefing", () => {
    expect(src("components/overview/NewSince.svelte")).toContain("visibleBriefing(B.shown)");
    expect(src("lib/stores/briefing.svelte.ts")).toContain("visibleBriefing(got)");
  });
});

describe("What changed and Since you were last here", () => {
  it("drops the conflict and explained lines, counts and the 'still checking' note", () => {
    const cs = changes();
    const v = visibleChanges(cs);
    expect(v.lines.map((l) => l.kind)).toEqual(["changed", "new_figure"]);
    expect(v.counts.conflicts).toBe(0);
    expect(headline(cs)).not.toMatch(NO_CONFLICT_TEXT);
    expect(headline(cs)).toContain("1 figure changed");
    expect(shownLines(cs, 5).map((l) => l.text).join(" ")).not.toMatch(NO_CONFLICT_TEXT);
    expect(hiddenCount(cs, 5)).toBe(0);
    expect(conflictDoc(cs)).toBeNull();
  });
  it("the card renders no conflict text and no Review button", () => {
    const h = render(WhatChangedCard, { props: { cs: changes(), checked: false } }).body;
    expect(h).not.toMatch(NO_CONFLICT_TEXT);
    expect(h).toContain("Cedar rent moved from 4 to 5.");
    expect(h).toContain("What changed");
  });
  it("with the switch on the card is as before", () => {
    on();
    const h = render(WhatChangedCard, { props: { cs: changes(), checked: false } }).body;
    expect(h).toMatch(/Review the conflicts/);
    expect(h).toMatch(/Still checking these documents for conflicts/);
  });
  it("Since: no conflict count in the headline, and a card with only conflicts is not news", () => {
    const d = { counts: { documents: 2, conflicts: 3 } };
    expect(sinceTotals(d as never).conflicts).toBe(0);
    expect(sinceHeadline(d as never)).toBe("2 new documents");
    expect(sinceHasNews({ counts: { conflicts: 3 } } as never)).toBe(false);
    on();
    expect(sinceHeadline(d as never)).toBe("2 new documents · 3 conflicts");
  });
  it("the Since card has no Review button", () => {
    since.status = "loaded";
    since.digest = { counts: { documents: 2, conflicts: 3 }, documents: [{ doc_id: "a", name: "a" }], lines: [changes().lines[1], changes().lines[0]] } as never;
    const h = render(SinceCard, { props: {} }).body;
    expect(h).toContain("Since you were last here");
    expect(h).toContain("Cedar rent moved from 4 to 5.");
    expect(h).not.toMatch(NO_CONFLICT_TEXT);
    on();
    expect(render(SinceCard, { props: {} }).body).toMatch(/Review 3 conflicts/);
  });
});

describe("the Overview", () => {
  it("has no 'Your decisions' block (settled disagreements)", () => {
    const o = { decisions: [{ id: "x", question: "q", answer: "a", reason: "", at: null }] } as never;
    expect(hasContent("decisions", o)).toBe(false);
    on();
    expect(hasContent("decisions", o)).toBe(true);
  });
  it("This week drops the 'Disagreements to check' section and the engine's pre-written copy text", () => {
    const wk: WeekView = {
      from: "2026-11-20T00:00:00", to: "2026-11-27T00:00:00", days: 7, skipped: [], empty: false,
      text: "This week\n\nDisagreements to check\n- Sorrel headcount: 40 conflicts with 44.",
      sections: [
        { key: "arrived", title: "New documents", more: 0, lines: [{ text: "2 documents arrived." }] },
        { key: "disagreements", title: "Disagreements to check", more: 0, lines: [{ text: "Sorrel headcount: 40 conflicts with 44." }] },
      ],
    };
    const v = visibleWeek(wk);
    expect(v.sections.map((s) => s.key)).toEqual(["arrived"]);
    expect(copyText(v)).not.toMatch(NO_CONFLICT_TEXT);
    on();
    expect(visibleWeek(wk)).toBe(wk);
  });
});

describe("Dossier, graph and inspector", () => {
  it("the dossier hears of no dispute", () => {
    insightsStore.contradictions = [{ entity_type: "organization", natural_key: "k", name: "Aspen", property: "founded", values: [{ value: 1990 }, { value: 1991 }], source_count: 2, gap_days: 0, reason: "" }];
    expect(insightsStore.disputes).toEqual([]);
    expect(insightsStore.contradictionsFor("Aspen", "organization")).toEqual([]);
    on();
    expect(insightsStore.disputes).toHaveLength(1);
    expect(insightsStore.contradictionsFor("Aspen", "organization")).toHaveLength(1);
    insightsStore.contradictions = [];
  });
  it("the dossier hides the contested chip, the quiet suggestion link and the 'sources disagree' tooltip", () => {
    const s = src("components/Dossier.svelte");
    expect(s).toContain("{#if conflictsShown() && (pt?.reopened || pt?.contested)}");
    expect(s).toMatch(/\{#if conflictsShown\(\)\}\s*<button type="button" class="sugg" onclick=\{\(\) => ui\.go\("conflicts"\)\}/);
    expect(s).toMatch(/title=\{conflictsShown\(\) \? "Sources disagree;/);
  });
  it("the inspector has no conflict line", () => {
    expect(conflictLine({ open: 2, items: [{ measure: "rent" }] } as never)).toBe("");
    expect(conflictLine({ open: 0, items: [] } as never)).toBe("");
    on();
    expect(conflictLine({ open: 2, items: [{ measure: "rent" }] } as never)).toBe("2 open conflicts · rent");
    expect(conflictLine({ open: 0, items: [] } as never)).toBe("No open conflict");
  });
  it("the graph has no 'Show conflicts' filter, no warm rings, and no 'disagree' links", () => {
    expect(src("screens/Graph.svelte")).toMatch(/\{#if conflictsShown\(\)\}\s*<label class="toggle" data-tour="graph-conflicts">/);
    expect(src("components/GraphCanvas.svelte")).toContain("conflictsShown() ? conflictsStore.openEntities : new Set<string>()");
    expect(src("lib/stores/graph.svelte.ts")).toContain('e.kind === "read" && e.rel === "conflict"');
  });
});

describe("navigation, search, shortcuts, tutorial", () => {
  it("no Conflicts in the command palette or the shortcut list", () => {
    const pal = src("components/CommandPalette.svelte");
    expect(pal).toContain('if (n.s === "conflicts" && !conflictsShown()) continue;');
    expect(pal).toContain('if (conflictsShown()) push({ id: "conflicts-next"');
    ui.shortcutsOpen = true;
    const h = render(Shortcuts, { props: {} }).body;
    expect(h).not.toMatch(/Conflicts/);
    expect(h).toContain("Findings › Links");
    on();
    expect(render(Shortcuts, { props: {} }).body).toContain("Findings › Conflicts");
    ui.shortcutsOpen = false;
  });
  it("the world picker's sample card shows no 'conflict' chip", () => {
    expect(render(WorldPicker, { props: {} }).body).not.toMatch(/conflict/);
    on();
    expect(render(WorldPicker, { props: {} }).body).toMatch(/conflict/);
  });
  it("the tour has no Conflicts step, the steps are numbered 1..n, and the checklist has no Conflicts item", () => {
    expect(STEPS.map((s) => s.n)).toEqual([1, 2, 3, 4, 5]);
    expect(JSON.stringify(STEPS)).not.toMatch(NO_CONFLICT_TEXT);
    expect(BEATS.every((b) => b.screen !== "conflicts")).toBe(true);
    expect(CHECKLIST.map((c) => c.id)).toEqual(["doc", "ask", "fact", "connect"]);
    expect(JSON.stringify(CHECKLIST)).not.toMatch(NO_CONFLICT_TEXT);
    expect(STEPS[STEPS.length - 1].title).toBe("Connect your AI");
    on();
    expect(STEPS).toHaveLength(7);
    expect(CHECKLIST).toHaveLength(5);
  });
});

describe("Ask, Documents, Activity, imports, Settings, Calls", () => {
  it("Ask draws the 'Sources disagree' box and its link only with the switch on", () => {
    const s = src("screens/Ask.svelte");
    expect(s).toContain("{#if showDisputed && disputedTotal}");
    expect(s).toContain("{#if showDisputed && p.disputed?.length}");
    expect(s).toContain("const showDisputed = $derived(conflictsShown());");
  });
  it("Documents: no reliability row and no 'disagrees with N things' button", () => {
    const s = src("screens/Library.svelte");
    expect(s).toMatch(/\{#if conflictsShown\(\)\}\s*<dt>Reliability<\/dt>/);
    expect(s).toContain("{#if conflictsShown() && cons && (cons.disagrees || cons.changes)}");
    expect(s).toContain("if (!id || !conflictsShown()) return;");
  });
  it("History leaves out the per-document consistency entries and their button", () => {
    expect(src("screens/Activity.svelte")).toContain('AP.items.filter((i) => i.kind !== "consistency")');
  });
  it("the import tray shows no 'disagrees with' line and asks nothing", () => {
    expect(src("components/ImportTray.svelte")).toContain("{#if conflictsShown() && it.consistency && it.result?.doc_id}");
    expect(src("lib/stores/importer.svelte.ts")).toMatch(/if \(!conflictsShown\(\)\) return;/);
  });
  it("Daily brief says nothing about values that differ", () => {
    expect(src("components/DailyBrief.svelte")).toContain("conflictsShown() ? IN.disputes : []");
  });
  it("Settings: no Source authority panel, no 'same Conflicts' promise; Health: no open-conflicts row; Reading: no disagreement counts", () => {
    const st = src("screens/Settings.svelte");
    expect(st).toMatch(/\{#if conflictsShown\(\)\}\s*<details class="more" id="set-more"/);
    expect(st).toContain('{conflictsShown() ? " and the same Conflicts" : ""}');
    expect(src("components/HealthPanel.svelte")).toContain("{#if conflictsShown()}<div><dt>Open conflicts");
    const rp = src("components/ReadingPanel.svelte");
    expect(rp).not.toMatch(/\{st\.last\.conflicts\} disagreements \·/);
    expect(rp.match(/\{#if conflictsShown\(\)\}, \{st\.last\.conflicts\} disagreements\{\/if\}/g)).toHaveLength(2);
  });
  it("Calls: the 'not a conflict' remarks drop the word", () => {
    const n = { label: "Rent", call: { speaker: "Ana", text: "5", period: "2025" }, document: { document: "Cedar Lease.pdf", text: "6", period: "2024" }, why: "different years" } as never;
    expect(periodNoteText(n)).not.toMatch(/conflict/i);
    on();
    expect(periodNoteText(n)).toMatch(/not a conflict/);
  });
});
