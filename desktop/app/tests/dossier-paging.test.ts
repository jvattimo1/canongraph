// cg38 — the entity panel: lists arrive a page at a time, and the panel scrolls.
//
// The engine answers a dossier's first page of each list (Evidence / Relations / History) and
// `/entity/{id}?section=…&offset=…` for the rest; `graph.loadDossierMore` appends a page. The Graph tab's
// side panel used to put its properties box above a fixed-height tab list, so a dataset with a long
// property pushed Evidence / Relations / History out of reach with nothing to scroll.
//
// Deliberate-break checks (apply, run `npx vitest run tests/dossier-paging.test.ts`, see the named
// test fail, revert):
//   1. graph.svelte.ts loadDossierMore: history appended AFTER instead of before the existing rows
//        → "history pages come newest first and are kept oldest first" failed.
//   2. Dossier.svelte: `.pbody { overflow-y: auto }` → `hidden`
//        → "the whole body under the header is the one scroller" failed.
//   3. Dossier.svelte: FactActions moved back inside the scrolling body
//        → "the actions stay outside the scroller" failed.
import { beforeEach, describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { setTransport, type Transport } from "../src/lib/transport";
import { graph } from "../src/lib/stores/graph.svelte";

const calls: { path: string }[] = [];
function fake(h: (path: string) => unknown): Transport {
  return {
    kind: "mock",
    async invoke<T>(_cmd: string, args?: Record<string, unknown>) {
      calls.push({ path: String(args?.path) });
      return h(String(args?.path)) as T;
    },
    listen() {},
    onDragDrop() {},
  };
}
const src = readFileSync(join(__dirname, "..", "src", "components", "Dossier.svelte"), "utf8");
const rule = (sel: string) => {
  const m = src.match(new RegExp(`\\n  ${sel.replace(/[.]/g, "\\.")} \\{([^}]*)\\}`));
  if (!m) throw new Error(`no rule for ${sel}`);
  return m[1];
};

const ev = (n: number) => ({ evidence_id: `e${n}`, doc_id: "d", char_start: n, char_end: n + 1 });
const nb = (n: number) => ({ direction: "out", rel_key: "r", entity_id: `n${n}`, name: `N${n}` });
const hist = (n: number) => ({ event_id: n, ts: "t", properties: { v: n } });
function seed(over: Record<string, unknown> = {}) {
  graph.dossiers = {
    x: {
      status: "loaded",
      error: null,
      data: {
        found: true, entity_id: "x", entity_type: "dataset", name: "X", properties: {},
        evidence: [ev(1), ev(2)], evidence_total: 5, evidence_truncated: true,
        neighbors: [nb(1)], neighbors_total: 3, neighbors_truncated: true,
        history: [hist(8), hist(9)], history_total: 4, history_truncated: true,
        ...over,
      } as never,
    },
  };
}
beforeEach(() => {
  calls.length = 0;
  graph.moreBusy = {};
});

describe("loading the next page of a dossier list", () => {
  it("evidence continues from what is shown and keeps the engine's total", async () => {
    setTransport(fake(() => ({ found: true, section: "evidence", items: [ev(3), ev(4)], total: 5, offset: 2, next_offset: 4 })));
    seed();
    await graph.loadDossierMore("x", "evidence");
    expect(calls[0].path).toBe("/api/v1/entity/x?section=evidence&offset=2&limit=30");
    const d = graph.dossiers.x.data!;
    expect(d.evidence.map((e) => e.evidence_id)).toEqual(["e1", "e2", "e3", "e4"]);
    expect(d.evidence_total).toBe(5);
    expect(d.evidence_truncated).toBe(true);
  });

  it("the last page clears the 'more' flag", async () => {
    setTransport(fake(() => ({ found: true, section: "neighbors", items: [nb(2), nb(3)], total: 3, offset: 1, next_offset: null })));
    seed();
    await graph.loadDossierMore("x", "neighbors");
    expect(graph.dossiers.x.data!.neighbors.length).toBe(3);
    expect(graph.dossiers.x.data!.neighbors_truncated).toBe(false);
  });

  it("history pages come newest first and are kept oldest first", async () => {
    // the dossier shows events 8, 9 (oldest first); the engine pages newest first: 7, 6
    setTransport(fake(() => ({ found: true, section: "history", items: [hist(7), hist(6)], total: 4, offset: 2, next_offset: null })));
    seed();
    await graph.loadDossierMore("x", "history");
    expect(graph.dossiers.x.data!.history!.map((h) => h.event_id)).toEqual([6, 7, 8, 9]);
    expect(graph.dossiers.x.data!.history_truncated).toBe(false);
  });

  it("a second click while one is loading asks nothing", async () => {
    let resolve!: (v: unknown) => void;
    setTransport(fake(() => new Promise((r) => (resolve = r)) as never));
    seed();
    const first = graph.loadDossierMore("x", "evidence");
    await graph.loadDossierMore("x", "evidence");
    expect(calls.length).toBe(1);
    resolve({ found: true, section: "evidence", items: [], total: 2, offset: 2, next_offset: null });
    await first;
  });
});

describe("the side panel scrolls", () => {
  it("the whole body under the header is the one scroller", () => {
    expect(rule(".pbody")).toMatch(/overflow-y:\s*auto/);
    expect(rule(".pbody")).toMatch(/min-height:\s*0/);
    expect(rule(".pbody")).toMatch(/flex:\s*1/);
    expect(rule(".dossier")).toMatch(/display:\s*flex/);
    expect(rule(".dossier")).toMatch(/flex-direction:\s*column/);
    // the tab list no longer scrolls on its own inside a squeezed box
    expect(rule(".scroll")).not.toMatch(/overflow/);
  });

  it("the actions stay outside the scroller", () => {
    const body = src.slice(src.indexOf('<div class="pbody">'), src.indexOf("</aside>"));
    const closeAt = body.indexOf("</div>\n  {#if !isDoc && d}");
    expect(closeAt).toBeGreaterThan(0);
    expect(body.slice(0, closeAt)).not.toContain("<FactActions");
    expect(body.slice(closeAt)).toContain("<FactActions");
  });

  it("a long property value is clamped to six lines with a way to show it all", () => {
    expect(rule(".ptext.clamp")).toMatch(/-webkit-line-clamp:\s*6/);
    expect(rule(".ptext.clamp")).toMatch(/overflow:\s*hidden/);
    expect(src).toContain("Show all");
    expect(src).toMatch(/isLong\s*=\s*\(t: string\)\s*=>\s*t\.length > 240/);
  });
});
