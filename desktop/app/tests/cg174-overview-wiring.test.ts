// cg174 — the Overview on the real engine: the page tells the engine what the person DID (ops, never
// a snapshot), the mocks and the engine share ONE schema (tests/fixtures/overview.schema.json), and the
// map names every country that has a site.
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { SCENARIOS, scenarioOverview } from "../src/mocks/overview";
import { DEFAULT_TAB_DEFS, hasContent } from "../src/lib/overview";
import * as L from "../src/lib/overviewLayout";
import { boxOf, place } from "../src/lib/geo";

const SCHEMA: Record<string, any> = JSON.parse(readFileSync(join(__dirname, "..", "..", "..", "tests", "fixtures", "overview.schema.json"), "utf8"));

function check(v: unknown, s: Record<string, any> = SCHEMA, path = "$"): string[] {
  if (s.$ref) return check(v, SCHEMA.$defs[String(s.$ref).replace("#/$defs/", "")], path);
  const out: string[] = [];
  if (s.enum && !s.enum.includes(v as never)) return [`${path}: ${JSON.stringify(v)} not in ${JSON.stringify(s.enum)}`];
  if (s.type) {
    const types: string[] = Array.isArray(s.type) ? s.type : [s.type];
    const t = v === null ? "null" : Array.isArray(v) ? "array" : Number.isInteger(v) ? "integer" : typeof v;
    if (!types.some((x) => x === t || (x === "number" && t === "integer"))) return [`${path}: ${t} is not ${types.join("|")}`];
    if (t === "null") return [];
  }
  if (v && typeof v === "object" && !Array.isArray(v)) {
    const o = v as Record<string, unknown>;
    for (const k of s.required ?? []) if (!(k in o)) out.push(`${path}.${k}: missing`);
    for (const [k, x] of Object.entries(o)) {
      const sub = s.properties?.[k];
      if (!sub) {
        if (s.additionalProperties === false) out.push(`${path}.${k}: not in the schema`);
        continue;
      }
      out.push(...check(x, sub, `${path}.${k}`));
    }
  }
  if (Array.isArray(v) && s.items) v.forEach((x, i) => out.push(...check(x, s.items, `${path}[${i}]`)));
  return out;
}

/** every Fact-shaped object in the page (a `source` beside a `value`) against the Fact definition */
function facts(o: unknown, out: unknown[] = []): unknown[] {
  if (Array.isArray(o)) o.forEach((x) => facts(x, out));
  else if (o && typeof o === "object") {
    const r = o as Record<string, unknown>;
    if ("source" in r && "value" in r && "id" in r) out.push(r);
    Object.values(r).forEach((x) => facts(x, out));
  }
  return out;
}

/** the facts in any `our_leads` list of the page */
function leadsIn(o: unknown): unknown[] {
  if (!o || typeof o !== "object") return [];
  return Object.entries(o).flatMap(([k, v]) => (k === "our_leads" && Array.isArray(v) ? v : leadsIn(v)));
}

describe("cg174 one schema for the engine and the mocks", () => {
  it("every mock scenario validates, and every fact in it", () => {
    for (const sc of SCENARIOS) {
      const o = scenarioOverview(sc);
      expect(check(o), sc).toEqual([]);
      // an account's leads are facts with a role (and organisation) beside them: overview/account.py
      const leads = new Set<unknown>(leadsIn(o));
      for (const f of facts(o)) {
        const { role: _r, organisation: _o, ...bare } = f as Record<string, unknown>;
        expect(check(leads.has(f) ? bare : f, { $ref: "#/$defs/Fact" }), `${sc} fact`).toEqual([]);
      }
    }
  });
  it("the checker catches a wrong shape", () => {
    const o = scenarioOverview("full") as any;
    expect(check({ ...o, header: { ...o.header, state: "busy" } }).length).toBeGreaterThan(0);
    expect(check({ ...o, locations: [{ ...o.locations[0], lat: "x" }] }).length).toBeGreaterThan(0);
    expect(check({ ...o, tiles: undefined }).length).toBeGreaterThan(0);
  });
});

const defaults = (sc: Parameters<typeof scenarioOverview>[0]) => {
  const o = scenarioOverview(sc);
  return L.defaultTabs(DEFAULT_TAB_DEFS, (k) => hasContent(k, o, { newSince: true }));
};

describe("cg174 the page sends ops", () => {
  const start = defaults("full");
  const t0 = start[0].id;
  const edits: [string, (t: L.Tab[]) => L.Tab[]][] = [
    ["rename a tab", (t) => L.renameTab(t, "financials", "Numbers")],
    ["hide a tab", (t) => L.hideTab(t, "technology")],
    ["add a tab", (t) => L.addTab(t, "Mine").tabs],
    ["move a tab", (t) => L.moveTab(t, "locations", -1)],
    ["hide a block", (t) => L.hideBlock(t, t0, "b:keydocs")],
    ["resize a block", (t) => L.setWidth(t, t0, "b:keydocs", "full")],
    ["add a note", (t) => L.addBlock(t, t0, { kind: "note", text: "call Ana" }).tabs],
    ["add a panel", (t) => L.addBlock(t, t0, { kind: "panel", panel: "supplier-renewals" }).tabs],
    ["add a question", (t) => L.addBlock(t, t0, { kind: "question", question: "Who owns it?", shape: "value" }).tabs],
    ["move a block", (t) => L.moveBlock(t, t0, "b:keydates", -1)],
  ];
  for (const [name, edit] of edits) {
    it(`${name}: applying the ops to the old page gives the new one`, () => {
      const next = edit(start);
      const ops = L.diffOps(start, next);
      expect(ops.length, name).toBeGreaterThan(0);
      expect(L.applyOps(start, ops)).toEqual(next);
    });
  }
  it("a re-pointed panel and an edited note are block_edit ops", () => {
    const a = L.addBlock(L.addBlock(start, t0, { kind: "panel", panel: "a" }).tabs, t0, { kind: "note", text: "x" });
    const next = L.editBlock(L.editBlock(a.tabs, t0, "p:1", { panel: "b" }), t0, "n:1", { text: "y" });
    const ops = L.diffOps(a.tabs, next);
    expect(ops).toEqual([{ op: "block_edit", block: "p:1", panel: "b" }, { op: "block_edit", block: "n:1", text: "y" }]);
  });
  it("no change: no ops (nothing is sent)", () => {
    expect(L.diffOps(start, start)).toEqual([]);
  });
});

describe("cg174 the map", () => {
  it("a site with no coordinates has no dot, and does not move the map", () => {
    expect(place({ project: () => [1, 2] } as never, { lat: null, lon: 3 })).toBeNull();
    expect(boxOf([{ lat: null, lon: null }, { lat: 47, lon: 15 }]).west).toBeLessThan(15);
  });
});
