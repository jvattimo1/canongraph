// cg160 — the Briefing screen (page only, on the mock engine). Invented names only.
// Deliberate breaks (applied, failed, reverted): dropping the `seen` check in sectionsOf → "one line,
// one place" failed; counting documents instead of lines in newLineCount → "the rail counts new
// lines" failed; `openingScreen` returning "briefing" for 0 documents → "opening screen" failed.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";

const calls: { path: string; body: unknown }[] = [];
let answer: (path: string, body: unknown) => unknown = () => ({});
vi.mock("../src/lib/api", () => ({
  call: (path: string, body?: unknown) => {
    calls.push({ path, body });
    return Promise.resolve(answer(path, body));
  },
}));

import {
  earlierText, foldCaughtUp, headerLine, lineOrder, newLineCount, openingScreen, pendingCount, sectionsOf, settleRequest, withoutLine, workingText,
  type ArrivedLine, type Briefing, type DisagreeLine,
} from "../src/lib/briefing";
import { BriefingStore } from "../src/lib/stores/briefing.svelte";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
const at = (d: number, h = 12) => new Date(2026, 10, d, h, 0).toISOString();

function dis(id: string, isNew = true): DisagreeLine {
  return {
    id, question: `Question ${id}: 1 or 2?`, new: isNew, since: at(20), returned: null, entity_id: "e_larch", aspect: id,
    sides: [
      { value: "1", document: "Alder Plan.pdf", doc_id: "Alder Plan.pdf", date: at(10), where: "p.2", quote: "one" },
      { value: "2", document: "Birch Budget.xlsx", doc_id: "Birch Budget.xlsx", date: at(11), where: "A1", quote: "two" },
    ],
  };
}
const imp = (id: string, count: number): ArrivedLine => ({ id, count, at: at(28), from: "data room folder 8.3" });

function brief(over: Partial<Briefing> = {}): Briefing {
  return {
    header: { project: "Larch", since: at(27), as_of: at(30, 11), coverage: { read: 803, total: 803 }, state: "ready" },
    arrived: [imp("i1", 42), imp("i2", 6)],
    disagrees: [dis("d1"), dis("d2")],
    still_open: [dis("o1", false), dis("o2", false), dis("o3", false), dis("o4", false)],
    more_open: 4, possible: 0, earlier: null, working: null,
    ...over,
  };
}

describe("sections", () => {
  it("come in the fixed order Arrived, Now disagrees, Still open", () => {
    expect(sectionsOf(brief()).map((s) => s.key)).toEqual(["arrived", "disagrees", "still_open"]);
    expect(sectionsOf(brief()).map((s) => s.title)).toEqual(["Arrived", "Now disagrees", "Still open"]);
  });
  it("leave out a section with nothing to say (Still open moves up)", () => {
    expect(sectionsOf(brief({ arrived: [], disagrees: [] })).map((s) => s.key)).toEqual(["still_open"]);
    expect(sectionsOf(brief({ arrived: [] })).map((s) => s.key)).toEqual(["disagrees", "still_open"]);
    expect(sectionsOf(brief({ arrived: [], disagrees: [], still_open: [] }))).toEqual([]);
  });
  it("show at most five disagreements and the top three open items", () => {
    const b = brief({ disagrees: ["a", "b", "c", "d", "e", "f", "g"].map((x) => dis(x)) });
    const s = sectionsOf(b);
    expect(s.find((x) => x.key === "disagrees")!.lines).toHaveLength(5);
    expect(s.find((x) => x.key === "disagrees")!.note).toBe("5 new");
    expect(s.find((x) => x.key === "still_open")!.lines.map((l) => l.line.id)).toEqual(["o1", "o2", "o3"]);
  });
});

describe("one line, one place", () => {
  it("a line the engine sends twice is drawn once, in the first section", () => {
    const b = brief({ still_open: [dis("d1", false), dis("o1", false)] });
    const ids = lineOrder(b);
    expect(ids.filter((x) => x === "d1")).toHaveLength(1);
    expect(sectionsOf(b).find((s) => s.key === "still_open")!.lines.map((l) => l.line.id)).toEqual(["o1"]);
  });
  it("a line folded into Earlier is not also in Still open", () => {
    const b = brief({ arrived: [], disagrees: [], still_open: [dis("d1", false), dis("o1", false)], earlier: { at: at(30), arrived: [], disagrees: [dis("d1")] } });
    expect(lineOrder(b)).toEqual(["o1"]);
  });
  it("Later and Settle take a line out of every section", () => {
    const b = withoutLine(brief({ still_open: [dis("o1", false)] }), "o1");
    expect(lineOrder(b)).not.toContain("o1");
  });
});

describe("the rail counts new lines, not documents", () => {
  it("one import of 42 documents is one line", () => {
    expect(newLineCount(brief())).toBe(4); // 2 imports + 2 disagreements; Still open is not new
    expect(newLineCount(brief({ arrived: [imp("big", 1204)], disagrees: [] }))).toBe(1);
    expect(newLineCount(brief({ arrived: [], disagrees: [] }))).toBe(0);
    expect(newLineCount(null)).toBe(0);
    expect(newLineCount(brief({ header: { ...brief().header, state: "preparing" } }))).toBe(0);
  });
  it("the rail shows the store's count on the Briefing entry", () => {
    const rail = src("components/Rail.svelte");
    expect(rail).toMatch(/screens\.includes\("overview"\) && briefingStore\.count/);
    expect(rail).toMatch(/data-testid="briefing-count"/);
  });
});

describe("caught up: fold and undo", () => {
  it("foldCaughtUp moves the new sections into Earlier and moves the marker", () => {
    const now = new Date(2026, 10, 30, 11, 30);
    const f = foldCaughtUp(brief(), now);
    expect(f.arrived).toEqual([]);
    expect(f.disagrees).toEqual([]);
    expect(f.header.since).toBe(now.toISOString());
    expect(f.earlier!.arrived.map((a) => a.id)).toEqual(["i1", "i2"]);
    expect(earlierText(f.earlier)).toBe("Earlier: 48 documents, 2 disagreements");
    expect(newLineCount(f)).toBe(0);
    expect(sectionsOf(f).map((s) => s.key)).toEqual(["still_open"]);
  });
  let s: BriefingStore;
  beforeEach(() => {
    calls.length = 0;
    s = new BriefingStore();
    answer = (p) => (p === "/api/v1/briefing/caught-up" ? { marker: at(30), undo_token: "u1" } : { marker: at(27) });
  });
  it("the store folds at once, offers Undo, and Undo puts the lines back", async () => {
    s.shown = brief();
    await s.caughtUp();
    expect(s.count).toBe(0);
    expect(s.undo?.token).toBe("u1");
    expect(calls.map((c) => c.path)).toEqual(["/api/v1/briefing/caught-up"]);
    await s.undoCaughtUp();
    expect(s.count).toBe(4);
    expect(s.undo).toBeNull();
    expect(calls[1]).toEqual({ path: "/api/v1/briefing/caught-up/undo", body: { undo_token: "u1" } });
  });
  it("a refusal puts the lines back", async () => {
    answer = () => {
      throw new Error("500: {\"error\":\"no\"}");
    };
    s.shown = brief();
    await s.caughtUp();
    expect(s.count).toBe(4);
  });
});

describe("nothing moves while reading", () => {
  it("a newer briefing with more lines waits behind the bar", async () => {
    const s = new BriefingStore();
    answer = () => brief();
    await s.load();
    expect(s.count).toBe(4);
    answer = () => brief({ disagrees: [dis("d1"), dis("d2"), dis("d3")], arrived: [imp("i1", 42), imp("i2", 6), imp("i3", 120)] });
    await s.load();
    expect(lineOrder(s.shown!)).not.toContain("d3");
    expect(s.pending).toBe(2);
    s.showPending();
    expect(lineOrder(s.shown!)).toContain("d3");
    expect(s.pending).toBe(0);
  });
  it("pendingCount ignores Still open and lines already shown", () => {
    expect(pendingCount(brief(), brief({ still_open: [dis("new-open", false)] }))).toBe(0);
    expect(pendingCount(brief(), brief({ disagrees: [dis("d1"), dis("d9")] }))).toBe(1);
  });
});

describe("settle reuses the conflicts check", () => {
  it("sends the side's value, or both, with the optional reason", () => {
    const l = dis("transition");
    expect(settleRequest(l, "a", "  signed term sheet ")).toEqual({ entity_id: "e_larch", aspect: "transition", answer: "a", keep_value: "1", note: "signed term sheet" });
    expect(settleRequest(l, "b")).toEqual({ entity_id: "e_larch", aspect: "transition", answer: "b", keep_value: "2" });
    expect(settleRequest(l, "both")).toEqual({ entity_id: "e_larch", aspect: "transition", answer: "both" });
  });
});

describe("words and header", () => {
  it("states coverage always, plainly", () => {
    expect(headerLine(brief().header, new Date(brief().header.as_of))).toBe("Since Fri 27 Nov · based on all 803 documents, as of 11:00");
    expect(headerLine({ ...brief().header, coverage: { read: 666, total: 803 } })).toContain("based on 666 of 803 documents");
    expect(workingText({ read: 666, total: 803 })).toBe("Reading 137 more files. This page covers the 666 already read.");
    expect(workingText(null)).toBeNull();
  });
});

describe("long text", () => {
  const line = src("components/BriefingLine.svelte");
  it("every clipped part carries its full text in a title", () => {
    expect(line).toMatch(/class="q" id=\{qid\} title=\{item\.line\.question\}/);
    expect(line).toMatch(/class="val" title=\{s\.value\}/);
    expect(line).toMatch(/class="src"[^>]*title="Open \{s\.document\}/);
    expect(line).toMatch(/class="doc truncate"/);
  });
  it("the question clamps to two lines; places ellipsize; a value wraps and is never cut", () => {
    expect(line).toMatch(/\.q \{[^}]*-webkit-line-clamp: 2;[^}]*overflow: hidden;/s);
    expect(line).toMatch(/\.where \{[^}]*text-overflow: ellipsis;/s);
    expect(line).toMatch(/\.val \{[^}]*overflow-wrap: anywhere;/s);
    expect(line).not.toMatch(/\.val \{[^}]*(nowrap|ellipsis)/s);
    expect(line).toMatch(/grid-template-columns: 18px minmax\(0, max-content\) minmax\(0, 1fr\) auto;/);
  });
  it("the question is the largest text on a line", () => {
    expect(line).toMatch(/\.q \{[^}]*font-size: var\(--fs-15\)/s);
    expect(line).not.toMatch(/font-size: var\(--fs-(18|24|32)\)/);
  });
});

describe("keyboard", () => {
  it("reading order is section order, then line order", () => {
    expect(lineOrder(brief())).toEqual(["i1", "i2", "d1", "d2", "o1", "o2", "o3"]);
  });
  it("arrows move between lines, Enter opens the source, the menu is a real menu", () => {
    const screen = src("screens/Briefing.svelte");
    expect(screen).toMatch(/\["ArrowDown", "ArrowUp", "Home", "End"\]/);
    expect(screen).toMatch(/querySelectorAll<HTMLElement>\("\[data-bline\]"\)/);
    const line = src("components/BriefingLine.svelte");
    expect(line).toMatch(/tabindex="0"\s+data-bline=\{id\}/);
    expect(line).toMatch(/e\.key !== "Enter"/);
    expect(line).toMatch(/aria-haspopup="menu"/);
    expect(line).toMatch(/role="menuitem"/);
    expect(line).toMatch(/e\.key === "Escape"/);
    expect(line).toMatch(/aria-labelledby=\{qid\}/);
  });
  it("one primary action is visible per line type; the rest are in the menu", () => {
    const line = src("components/BriefingLine.svelte");
    expect(line.match(/data-testid="see-them"/g)).toHaveLength(1);
    expect(line.match(/data-testid="settle"/g)).toHaveLength(1);
    for (const label of ["Ask about this", "Add to client questions", "Later (3 days)", "Open ${sideLetter(i)}"]) expect(line).toContain(label);
  });
});

describe("opening screen", () => {
  it("a project with documents opens on Overview (cg171), an empty one on Documents", () => {
    expect(openingScreen(803)).toBe("overview");
    expect(openingScreen(1)).toBe("overview");
    expect(openingScreen(0)).toBe("library");
    expect(openingScreen(null)).toBe("library");
    expect(openingScreen(undefined)).toBe("library");
  });
  it("the app applies it when no screen is in the address, and on a project switch", () => {
    const app = src("App.svelte");
    expect(app).toMatch(/if \(!\/\^#\\\/\[a-z\]\/\.test\(location\.hash\)\) ui\.go\(openingScreen\(memory\.activeRow\?\.documents\), null, true\)/);
    expect(app).toMatch(/bus\.on\(EVENTS\.MEMORY_SWITCHED, \(\) => ui\.go\(openingScreen/);
  });
});
