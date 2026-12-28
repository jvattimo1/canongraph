// cg344 - the project map's fake engine (invented names only). ?projects=one gives the one-project page.
// Mirrors canongraph/projectmap.py and cards.link closely enough for the page: a project set to "Not used
// by other projects" cannot be linked; groups are pictures and never touch links.

import type { MapData, MapGroup, MapProject, Pt } from "../lib/projectmap";
import { many as manyScenario, wide as wideScenario, type Scenario } from "./projectmapScenarios";

const scenario = typeof location !== "undefined" ? new URLSearchParams(location.search).get("projects") : null;
const one = scenario === "one";
// ?projects=wide: 14 projects in the arrangement of the Network mock-up. ?projects=many: 60 invented projects.
const wide = scenario === "wide";
const many = scenario === "many";
// cg359 ?projects=fresh: 9 projects, two with a kind (typed in lower case), none placed by hand, no groups: the first view of a map nobody has arranged.
const fresh = scenario === "fresh";

const STARTER = [
  "Technology due diligence", "Commercial due diligence", "Vendor due diligence (sell-side)", "Carve-out / separation", "Merger integration",
  "Cost take-out", "ERP implementation", "System selection", "IT strategy and roadmap", "Cloud or data-centre migration",
  "Operating model and organisation design", "Digital product build", "Data and AI", "Security assessment", "Performance improvement",
  "Programme management (PMO)", "Proposal or pursuit", "Methods and playbooks", "Internal", "Other",
];

const P = (name: string, kind: string | null, over: Partial<MapProject> = {}): MapProject => ({
  name, kind, kind_by: kind ? "person" : null, status: "active", note: "", share: "linked", links: [], reads: [], read_by: [], broken: [], active: false, read: true, documents: 12, ...over,
});

const extra: Scenario | null = wide ? wideScenario() : many ? manyScenario() : null;
const ago = (days: number): string => new Date(Date.now() - days * 86400000).toISOString();

const state = {
  saved: new Set<string>(),
  projects: (extra ? extra.projects : one
    ? [P("Larch", "Technology due diligence", { active: true, note: "Buy-side review for the Larch deal." })]
    : fresh ? [
        P("Larch", "due diligence", { active: true, links: ["Alder"], documents: 41 }), P("Alder", "due diligence", { links: ["Larch"], documents: 23 }),
        P("Juniper Carve-out Programme", null, { documents: 17 }), P("Sorrel", null, { documents: 9 }), P("Linden", null, { documents: 30 }),
        P("Birch", null, { documents: 52 }), P("Tamarisk", null, { documents: 14 }), P("Hawthorn", null, { documents: 6 }), P("Rowan", null, { documents: 0, read: false }),
      ]
    : [
        P("Larch", "Technology due diligence", { active: true, links: ["Alder"], note: "Buy-side review. Kick-off notes are in.", documents: 41 }),
        P("Alder", "Technology due diligence", { links: ["Larch", "Juniper"], note: "Add-on target, same sponsor.", documents: 23 }),
        P("Juniper", "Technology due diligence", { links: ["Alder"], documents: 17 }),
        P("Sorrel", "Carve-out / separation", { share: "off", links: ["Linden"], note: "Separate client. Keep apart.", documents: 9 }),
        P("Linden", "Carve-out / separation", { links: ["Tamarisk", "Sorrel"], reads: ["Hawthorn"], documents: 30 }),
        P("Birch", "Cost take-out", { status: "closed", links: ["Rowan"], note: "Finished in spring.", documents: 52 }),
        P("Tamarisk", "Cost take-out", { links: ["Linden"], reads: ["Hawthorn"], documents: 14 }),
        P("Hawthorn", "Methods and playbooks", { read_by: ["Linden", "Tamarisk"], note: "Playbooks that feed the client engagements.", documents: 6 }),
        P("Rowan", "Carve-out / separation", { links: ["Birch"], note: "Early pursuit, no documents read yet.", documents: 0, read: false }),
      ]) as MapProject[],
  positions: (extra ? extra.positions : one
    ? { Larch: { x: 0, y: 0 } }
    : { Larch: { x: 0, y: 40 }, Alder: { x: 240, y: 40 }, Juniper: { x: 480, y: 40 }, Sorrel: { x: 0, y: 190 }, Linden: { x: 240, y: 190 }, Birch: { x: 480, y: 190 },
        Tamarisk: { x: 0, y: 340 }, Hawthorn: { x: 240, y: 340 }, Rowan: { x: 520, y: 340 } }) as Record<string, Pt>,
  groups: (extra ? extra.groups : one || fresh ? [] : [
    { id: "g-client", name: "Retail client", x: -20, y: -10, w: 740, h: 170, members: ["Larch", "Alder", "Juniper"] },
    { id: "g-pursuits", name: "Pursuits", x: -20, y: 300, w: 500, h: 170, members: ["Tamarisk", "Hawthorn"] },
  ]) as MapGroup[],
  custom: [] as string[],
  use: (extra ? extra.use : [
    { a: "Alder", b: "Larch", uses_30d: 21 }, { a: "Linden", b: "Tamarisk", uses_30d: 4 }, { a: "Linden", b: "Hawthorn", uses_30d: 61 },
  ]) as { a: string; b: string; uses_30d: number }[],
};

const clean = (s: unknown, n: number) => String(s ?? "").replace(/[\u0000-\u001f\u007f-\u009f]+/g, " ").replace(/ {2,}/g, " ").trim().slice(0, n).trim();

// the engine places a project with no saved position by itself and lists it in `placed`
function read(): MapData {
  const days: Record<string, number> = { Larch: 0.2, Alder: 1, Linden: 2, Hawthorn: 3, Birch: 200 };
  return JSON.parse(JSON.stringify({
    projects: state.projects.map((p) => ({ ...p, last_used: p.last_used !== undefined ? p.last_used : p.name in days ? ago(days[p.name]) : null })),
    positions: state.positions, placed: state.projects.map((p) => p.name).filter((n) => !state.saved.has(n)).sort(), groups: state.groups,
    link_use: state.use.filter((u) => { const A = state.projects.find((p) => p.name === u.a); return !!A && (A.links.includes(u.b) || (A.reads ?? []).includes(u.b)); }), link_use_since: ago(40).slice(0, 10),
    kinds: [...STARTER, ...state.custom], starter_kinds: STARTER, statuses: ["active", "closed"], active: "Larch",
  }));
}

export function link(a: string, b: string, on: boolean, direction = "both"): { converted: boolean } {
  const A = state.projects.find((p) => p.name === a), B = state.projects.find((p) => p.name === b);
  if (!A || !B || a === b) throw new Error('400: {"error":"link needs two different projects that exist"}');
  for (const x of [A, B]) {
    if (on && x.share === "off") throw new Error(`400: ${JSON.stringify({ error: `${x.name} is set to "Not used by other projects", so it cannot be linked. Change its sharing first.` })}`);
  }
  const drop = (p: MapProject, key: "links" | "reads" | "read_by", n: string) => { p[key] = (p[key] ?? []).filter((x) => x !== n); };
  if (direction === "reads") {
    // A reads B: `a` is the reader, `b` the source. Both directions one-way is refused; a two-way pair is converted.
    if (on && (B.reads ?? []).includes(a)) throw new Error('400: {"error":"Use a two-way link."}');
    const converted = on && A.links.includes(b);
    if (on) { drop(A, "links", b); drop(B, "links", a); }
    drop(A, "reads", b); drop(B, "read_by", a);
    if (on) { A.reads = [...(A.reads ?? []), b]; B.read_by = [...(B.read_by ?? []), a]; }
    return { converted };
  }
  A.links = A.links.filter((n) => n !== b);
  B.links = B.links.filter((n) => n !== a);
  if (on) {
    A.links.push(b); B.links.push(a);
    for (const [x, y] of [[A, B], [B, A]] as [MapProject, MapProject][]) { drop(x, "reads", y.name); drop(x, "read_by", y.name); }
  }
  return { converted: false };
}

export function route(p: string, body: Record<string, unknown> | undefined): unknown {
  if (p !== "/api/v1/projects/map") return undefined;
  if (body) {
    if (body.positions) { Object.assign(state.positions, body.positions as Record<string, Pt>); for (const n of Object.keys(body.positions as object)) state.saved.add(n); }
    if (Array.isArray(body.groups)) state.groups = (body.groups as MapGroup[]).map((g) => ({ ...g, name: clean(g.name, 60) || "Group" }));
    const k = body.kinds as { add?: string; rename?: { from: string; to: string }; remove?: string } | undefined;
    if (k?.add) { const t = clean(k.add, 60); if (t && ![...STARTER, ...state.custom].includes(t)) state.custom.push(t); }
    if (k?.rename) { state.custom = state.custom.map((c) => (c === k.rename!.from ? clean(k.rename!.to, 60) : c)); for (const pr of state.projects) if (pr.kind === k.rename.from) pr.kind = clean(k.rename.to, 60); }
    if (k?.remove) state.custom = state.custom.filter((c) => c !== k.remove);
    for (const [name, f] of Object.entries((body.projects ?? {}) as Record<string, { kind?: string | null; status?: "active" | "closed"; note?: string }>)) {
      const pr = state.projects.find((x) => x.name === name);
      if (!pr) throw new Error('400: {"error":"that project does not exist"}');
      if ("kind" in f) { pr.kind = f.kind ? clean(f.kind, 60) : null; pr.kind_by = pr.kind ? "person" : null; }
      if (f.status) pr.status = f.status;
      if ("note" in f) pr.note = clean(f.note, 280);
    }
  }
  return read();
}
