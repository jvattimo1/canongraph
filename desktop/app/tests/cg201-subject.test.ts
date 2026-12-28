// cg201 — the Overview is about the project's subject: the "About" control, the set-aside list and the
// tile's scale and other-value rule, on the mock engine and the store (invented names: Larch, Alder).
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";

const calls: { path: string; body: unknown }[] = [];
let handler: (path: string, body: unknown) => unknown = () => ({});
vi.mock("../src/lib/api", () => ({
  call: (path: string, body?: unknown) => {
    calls.push({ path, body });
    try {
      return Promise.resolve(handler(path, body));
    } catch (e) {
      return Promise.reject(e);
    }
  },
}));

import * as MOCK from "../src/mocks/overview";
import { aboutLabel, moreInSources, parseSubject, setAsideLine, tileOthers, type Alt, type Fact } from "../src/lib/overview";
import { OverviewStore } from "../src/lib/stores/overview.svelte";

const src = (p: string) => readFileSync(new URL(`../src/${p}`, import.meta.url), "utf8");
const alt = (v: string): Alt => ({ value: v, source: { document: "Alder report.pdf", doc_id: "d", where: "p.1", quote: "q", char_start: 0, char_end: 1 } });

beforeEach(() => {
  calls.length = 0;
  handler = () => ({});
});

describe("About", () => {
  it("reads 'About: <name>' and parses the form", () => {
    expect(aboutLabel({ name: "Larch Parking B.V." })).toBe("About: Larch Parking B.V.");
    expect(parseSubject("  Larch   Parking ", "Larch, Larch-Parking; ")).toEqual({ ok: true, name: "Larch Parking", aliases: ["Larch", "Larch-Parking"] });
    expect(parseSubject("", "")).toMatchObject({ ok: false });
    expect(parseSubject("x".repeat(121), "")).toMatchObject({ ok: false });
    expect(parseSubject("A", Array.from({ length: 11 }, (_, i) => "n" + i).join(","))).toMatchObject({ ok: false });
  });
  it("the page wires the control beside the project name, with Change and 'Use the documents' answer'", () => {
    const ov = src("screens/Overview.svelte");
    expect(ov).toMatch(/<About subject=\{o\.header\.subject\} \/>/);
    const a = src("components/overview/About.svelte");
    expect(a).toMatch(/Change/);
    expect(a).toMatch(/Use the documents' answer/);
    expect(a).toMatch(/S\.setSubject\(null\)/);
    expect(a).toMatch(/NOTE_UPDATING/);
  });
  it("the store posts the person's word and goes back to automatic with null", async () => {
    const seen: unknown[] = [];
    handler = (path, body) => (seen.push([path, body]), { ok: true });
    const S = new OverviewStore();
    const first = S.setSubject({ name: "Larch Parking", aliases: ["Larch"] });
    expect(S.aboutPending).toBe(true);                       // the page says "Updating…" while the engine works behind
    expect(await first).toBeNull();
    expect(await S.setSubject(null)).toBeNull();
    expect(await S.markAbout("Alder report.pdf", "other", "Alder Mobility")).toBeNull();
    expect(await S.markAbout("Alder report.pdf", "subject")).toBeNull();
    expect((seen as [string, unknown][]).filter((x) => x[0].endsWith("/about"))).toEqual([
      ["/api/v1/overview/about", { subject: { name: "Larch Parking", aliases: ["Larch"] } }],
      ["/api/v1/overview/about", { subject: null }],
      ["/api/v1/overview/about", { doc_id: "Alder report.pdf", about: "other", company: "Alder Mobility" }],
      ["/api/v1/overview/about", { doc_id: "Alder report.pdf", about: "subject", company: null }],
    ]);
  });
  it("a refused change gives the engine's sentence back and clears 'Updating'", async () => {
    handler = () => {
      throw new Error("That document is not in this project any more.");
    };
    const S = new OverviewStore();
    expect(await S.markAbout("gone.pdf", "other", "X")).toMatch(/not in this project/);
    expect(S.aboutPending).toBe(false);
  });
});

describe("the set-aside list", () => {
  it("one closed line per company with the count, the subject and what it means", () => {
    const c = { name: "Alder Mobility", documents: [{ doc_id: "a", name: "a.pdf" }, { doc_id: "b", name: "b.pdf" }, { doc_id: "c", name: "c.pdf" }] };
    expect(setAsideLine(c, { name: "Larch Parking" })).toBe("3 documents are about Alder Mobility, not Larch Parking: not used on this page");
    expect(setAsideLine({ ...c, documents: c.documents.slice(0, 1) }, { name: "Larch Parking" })).toMatch(/^1 document is about/);
  });
  it("sits under Key documents, lists the documents and offers 'This is about <subject>'", () => {
    const ov = src("screens/Overview.svelte");
    expect(ov).toMatch(/<KeyDocs docs=\{ov\.key_documents\} \/>\{#if ov\.other_companies\?\.length\}<SetAside/);
    const s = src("components/overview/SetAside.svelte");
    expect(s).toMatch(/<details/);
    expect(s).toMatch(/This is about \{subject\.name\}/);
    expect(s).toMatch(/S\.markAbout\(d\.doc_id, "subject"\)/);
    expect(src("components/overview/KeyDocs.svelte")).toMatch(/About another company/);
    expect(src("components/overview/KeyDocs.svelte")).toMatch(/company = d\.company \?\? ""/);        // prefilled with its own answer
  });
  it("the mock engine serves the subject and the set-aside documents", () => {
    const o = MOCK.scenarioOverview("full");
    expect(o.header.subject?.by).toBe("documents");
    expect(o.other_companies?.[0].name).toBe("Alder Mobility");
    expect(MOCK.scenarioOverview("general").other_companies).toEqual([]);
  });
});

describe("a tile shows at most one other value", () => {
  it("the first other value, and 'N more in the sources' for the rest", () => {
    const f = { also: [alt("1"), alt("2"), alt("3")] } as Pick<Fact, "also">;
    expect(tileOthers(f)).toEqual({ first: alt("1"), more: 2 });
    expect(moreInSources(2)).toBe("2 more in the sources");
    expect(tileOthers({ also: [alt("1")] })).toEqual({ first: alt("1"), more: 0 });
    expect(tileOthers({})).toEqual({ first: null, more: 0 });
  });
  it("the tile draws one value and a button that opens the existing pop-up", () => {
    const t = src("components/overview/Tiles.svelte");
    expect(t).toMatch(/tileOthers\(t\.fact\)/);
    expect(t).toMatch(/moreInSources\(o\.more\)/);
    expect(t).toMatch(/peek\.toggle\(t\.fact!/);
    expect(t).not.toMatch(/#each t\.fact\.also/);
  });
});
