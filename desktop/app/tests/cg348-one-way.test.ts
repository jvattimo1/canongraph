// cg348 - one-way links on the project map: "A reads B" (B feeds A). Pure helpers, the store, the mock engine,
// the screen's server render and its source rules.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render } from "svelte/server";

const calls: { path: string; body?: unknown }[] = [];
vi.mock("../src/lib/api", async (orig) => ({
  ...(await orig<typeof import("../src/lib/api")>()),
  call: (path: string, body?: unknown) => { calls.push({ path, body }); return Promise.resolve({ projects: [], positions: {}, groups: [], kinds: [], starter_kinds: [], statuses: [], active: null }); },
  projectCard: {
    link: (other: string, linked: boolean, from?: string, direction?: string) => {
      calls.push({ path: "/api/v1/reading/card", body: direction ? { link: other, linked, from, direction } : from ? { link: other, linked, from } : { link: other, linked } });
      return Promise.resolve({});
    },
  },
  projectMapApi: {
    get: () => Promise.resolve({ projects: [], positions: {}, groups: [], kinds: [], starter_kinds: [], statuses: [], active: null }),
    set: () => Promise.resolve({}),
  },
}));

import * as L from "../src/lib/projectmap";
import { projectMap } from "../src/lib/stores/projectmap.svelte";
import * as PMK from "../src/mocks/projectmap";

const P = (name: string, o: Partial<L.MapProject> = {}): L.MapProject => ({ name, kind: null, status: "active", note: "", share: "linked", links: [], reads: [], read_by: [], active: false, ...o });
const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");

describe("the question, in plain words", () => {
  it("offers both ways and each one-way direction for an unlinked pair", () => {
    const ps = [P("Linden"), P("Hawthorn")];
    const c = L.linkChoices("Linden", "Hawthorn", ps);
    expect(L.LINK_QUESTION).toBe("How should these be linked?");
    expect(c.map((x) => x.text)).toEqual([
      "Both ways: searches in each also look in the other",
      "Linden reads Hawthorn: searches in Linden also look in Hawthorn. Hawthorn never looks in Linden.",
      "Hawthorn reads Linden: searches in Hawthorn also look in Linden. Linden never looks in Hawthorn.",
    ]);
    expect(c.map((x) => [x.direction, x.from, x.other])).toEqual([["both", "Linden", "Hawthorn"], ["reads", "Linden", "Hawthorn"], ["reads", "Hawthorn", "Linden"]]);
  });
  it("offers only the one-way choices for a pair linked both ways, and says what it replaces", () => {
    const ps = [P("A", { links: ["B"] }), P("B", { links: ["A"] })];
    expect(L.linkChoices("A", "B", ps).map((x) => x.direction)).toEqual(["reads", "reads"]);
    expect(L.replacesNote("A", "B", "reads", ps)).toBe("This replaces the link in both ways between A and B.");
  });
  it("offers only both ways for a pair already one-way (the reverse is refused: remove it first)", () => {
    const ps = [P("A", { reads: ["B"] }), P("B", { read_by: ["A"] })];
    expect(L.linkChoices("A", "B", ps).map((x) => x.direction)).toEqual(["both"]);
    expect(L.linkChoices("B", "A", ps).map((x) => x.direction)).toEqual(["both"]);
    expect(L.replacesNote("A", "B", "both", ps)).toBe("This replaces the link where A reads B.");
  });
  it("labels a one-way line the way the page's hover says it", () => {
    expect(L.readsLabel("Linden", "Hawthorn")).toBe("Linden reads Hawthorn");
    expect(L.unreadQuestion("Linden", "Hawthorn")).toBe("Remove the link where Linden reads Hawthorn? Searches in Linden will no longer look in Hawthorn.");
  });
});

describe("lines and lists", () => {
  it("draws each one-way link once, from the source to the reader, and not when the pair is also linked both ways", () => {
    const ps = [P("Linden", { reads: ["Hawthorn"] }), P("Hawthorn", { read_by: ["Linden"] }), P("X", { reads: ["Hawthorn", "Linden"], links: ["Linden"] }), P("Gone2", { reads: ["Nobody"] })];
    expect(L.oneWayPairs(ps)).toEqual([{ source: "Hawthorn", reader: "Linden" }, { source: "Hawthorn", reader: "X" }]);
  });
  it("says it in words in the list's Linked to column", () => {
    expect(L.linkedToWords(P("A", { links: ["B"], reads: ["C"], read_by: ["D", "E"] }))).toBe("Both ways: B. Reads: C. Read by: D, E");
    expect(L.linkedToWords(P("A"))).toBe("");
  });
  it("counts a one-way link to a hidden project with the others", () => {
    const all = [P("A", { reads: ["B"], links: ["C"] }), P("B"), P("C")];
    expect(L.hiddenLinkCount(all[0], all, new Set(["A"]))).toBe(2);
  });
  it("a leftover is described without claiming anything is shared", () => {
    expect(L.brokenWords("A", { name: "B", side: "reads" })).toContain("Nothing is shared");
    expect(L.brokenWords("A", { name: "B", side: "read_by" })).toContain("B says it reads A");
  });
  it("is muted like a two-way line when sharing is off at either end", () => {
    expect(L.lineIsMuted("A", "B", [P("A", { share: "off" }), P("B")])).toBe(true);
  });
});

describe("the store", () => {
  beforeEach(() => { calls.length = 0; });
  it("default direction sends exactly the old body; reads adds the direction", async () => {
    await projectMap.link("Larch", "Alder", true);
    await projectMap.link("Linden", "Hawthorn", true, "reads");
    await projectMap.link("Linden", "Hawthorn", false, "reads");
    const posts = calls.filter((c) => c.path === "/api/v1/reading/card").map((c) => c.body);
    expect(posts).toEqual([
      { link: "Alder", linked: true, from: "Larch" },
      { link: "Hawthorn", linked: true, from: "Linden", direction: "reads" },
      { link: "Hawthorn", linked: false, from: "Linden", direction: "reads" },
    ]);
  });
});

describe("the mock engine mirrors the rules", () => {
  it("converts, refuses both directions in words, and never changes the source's own reads", () => {
    expect(PMK.link("Alder", "Hawthorn", true, "reads").converted).toBe(false);
    const d = () => PMK.route("/api/v1/projects/map", undefined) as L.MapData;
    const by = (n: string) => d().projects.find((p) => p.name === n)!;
    expect(by("Alder").reads).toEqual(["Hawthorn"]);
    expect(by("Hawthorn").read_by).toEqual(["Linden", "Tamarisk", "Alder"]);
    expect(by("Hawthorn").reads).toEqual([]);
    expect(() => PMK.link("Hawthorn", "Alder", true, "reads")).toThrow(/Use a two-way link\./);
    expect(PMK.link("Alder", "Hawthorn", true, "both").converted).toBe(false);          // now two-way: the one-way entries go
    expect(by("Alder").reads).toEqual([]);
    expect(by("Alder").links).toContain("Hawthorn");
    expect(PMK.link("Alder", "Hawthorn", true, "reads").converted).toBe(true);
    expect(by("Alder").links).not.toContain("Hawthorn");
    PMK.link("Alder", "Hawthorn", false, "reads");
    expect(by("Alder").reads).toEqual([]);
  });
});

describe("the screen", () => {
  it("draws arrowed one-way lines, a label for each, and Reads / Read by in the side panel", async () => {
    const Screen = (await import("../src/screens/Projects.svelte")).default;
    projectMap.data = PMK.route("/api/v1/projects/map", undefined) as L.MapData;
    projectMap.status = "loaded";
    projectMap.selected = "Hawthorn";
    projectMap.view = "map";
    projectMap.layoutMode = "cards";                     // cg355: Network is the default; this is the Cards canvas
    const html = render(Screen, { props: {} }).body;
    expect((html.match(/data-testid="line-one-way"/g) ?? []).length).toBeGreaterThanOrEqual(2);
    expect(html).toContain('marker-end="url(#pm-arrow)"');
    expect(html).toContain("Linden reads Hawthorn. Press Enter to remove it.");
    expect(html).toContain("Linked both ways");
    expect(html).toContain('data-testid="side-read-by"');
    expect(html).toContain("Read by");
    projectMap.selected = "Linden";
    expect(render(Screen, { props: {} }).body).toContain('data-testid="side-reads"');
    projectMap.view = "list";
    const list = render(Screen, { props: {} }).body;
    expect(list).toContain("Reads: Hawthorn");
    expect(list).toContain("Read by: Linden, Tamarisk");
  });
});

describe("page rules", () => {
  const files = ["screens/Projects.svelte", "lib/projectmap.ts", "lib/stores/projectmap.svelte.ts", "mocks/projectmap.ts", "components/ProjectPanel.svelte"];
  it("never builds markup from text and uses no em dash", () => {
    for (const f of files) {
      const s = src(f);
      expect(s, f).not.toMatch(/innerHTML|\{@html|insertAdjacentHTML|outerHTML/);
      expect(s, f).not.toContain("—");
    }
  });
  it("uses no new colours", () => {
    const s = src("screens/Projects.svelte");
    expect(s).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    expect(s).not.toMatch(/rgba?\(/);
  });
  it("never uses the engine's words in what a person reads", () => {
    const words = [L.LINK_QUESTION, L.brokenWords("A", { name: "B", side: "reads" }), L.brokenWords("A", { name: "B", side: "read_by" }),
      L.unreadQuestion("A", "B"), L.linkedToWords(P("A", { links: ["B"], reads: ["C"], read_by: ["D"] })), L.replacesNote("A", "B", "reads", [P("A", { links: ["B"] }), P("B")]),
      ...L.linkChoices("A", "B", [P("A"), P("B")]).map((c) => c.text)].join(" ");
    expect(words).not.toMatch(/\b(node|nodes|edge|edges|directed|graph|memory|profile)\b/i);
    const panel = src("components/ProjectPanel.svelte");
    const markup = panel.slice(panel.indexOf("{#if pc.others.some((o) => o.reads)}"), panel.indexOf("<style>")).replace(/\{[^}]*\}/g, " ").replace(/\b(data-testid|class|aria-label)="[^"]*"/g, " ");
    expect(markup).not.toMatch(/\b(node|nodes|edge|edges|directed|graph|memory|profile)\b/i);
  });
  it("a one-way link goes through the one card route, with a direction", () => {
    const s = src("lib/stores/projectmap.svelte.ts");
    expect(s).toContain('projectCard.link(b, on, a, "reads")');
    expect(src("lib/api.ts")).toContain("direction ? { link: other, linked, from, direction }");
  });
});
